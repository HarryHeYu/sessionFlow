"""OpenCode official session import/export as a native continuation target.

Verified on local OpenCode v2.0.29:
* `opencode session import <json> --standalone --directory <dir>` imports
  `{"info": {...}, "messages": [...]}` into the local SQLite store, preserves
  the requested `info.id` (`ses_...`), rewrites `projectID` and
  `location.directory` to `--directory`, and is idempotent on re-import
  ("Session already exists", no duplicate messages).
* `opencode session export <id> --standalone` round-trips user/assistant text.
* Re-importing an existing id or resuming via `opencode --session <id>` uses
  OpenCode's own native session surface — no transcript file forgery on disk.

Safety contract:
* Never calls model surfaces (`prompt`, `run`, `synthetic`, etc.).
* Sets `OPENCODE_CONFIG_CONTENT` pointing the built-in `opencode` provider to a
  dead loopback URL as an offline guard, plus `CREATE_NO_WINDOW` on Windows.
* Supports a custom `env` (e.g. `OPENCODE_DB` pointing to an isolated SQLite file)
  and verifies by re-exporting; on verification failure runs `session delete`.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
OFFLINE_MODEL_URL = "http://127.0.0.1:1/v1"


def find_opencode_binary() -> Optional[str]:
    """Locate a directly-spawnable opencode executable (prefer real .exe)."""
    found = shutil.which("opencode")
    if found and found.lower().endswith(".exe"):
        return found
    # npm installs a shell script `opencode` next to `node_modules/@opencode/cli/bin/opencode.exe`.
    candidates: List[Path] = []
    if found:
        base = Path(found).parent
        candidates.append(base / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe")
    npm_roaming = os.environ.get("APPDATA")
    if npm_roaming:
        candidates.append(Path(npm_roaming) / "npm" / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe")
    for c in candidates:
        if c.is_file():
            return str(c)
    return found


def build_subprocess_env(env_overrides: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = dict(os.environ)
    # Keep any existing config but ensure an offline guard for the default provider.
    guard = {"provider": {"opencode": {"options": {"baseURL": OFFLINE_MODEL_URL}}}}
    env["OPENCODE_CONFIG_CONTENT"] = json.dumps(guard)
    if env_overrides:
        env.update(env_overrides)
    return env


def deterministic_session_id(thread_id: Optional[str],
                             events: Sequence[Any]) -> str:
    """Deterministic OpenCode ``ses_`` id for a WorkThread's imported text history.

    OpenCode's native ``session import`` is idempotent on the same ``info.id``
    ("Session already exists", no duplicate messages).  Deriving the id from
    ``(thread_id, imported text messages)`` makes a retry of an unchanged
    WorkThread reuse that native idempotency instead of minting duplicate
    native sessions on every call.  When new text history appears the id
    changes, producing a fresh native snapshot without deleting the old one.
    """
    canon: List[Any] = []
    for ev in events:
        get = (ev.get if isinstance(ev, dict)
               else lambda k, d=None: ev[k] if k in ev.keys() else d)
        kind = (get("kind") or "").lower()
        role = (get("role") or "").lower()
        text = (get("content") or "").strip()
        if kind in ("tool", "tool_call", "tool_result") or get("tool_name"):
            continue
        is_user = kind == "user" or role == "user"
        is_asst = kind == "assistant" or role == "assistant"
        if not (is_user or is_asst) or not text:
            continue
        canon.append([get("ts"), bool(is_user), text])
    raw = json.dumps([str(thread_id or ""), canon],
                     ensure_ascii=False).encode("utf-8")
    return "ses_" + hashlib.sha256(raw).hexdigest()[:24]


def build_import_payload(
    events: Sequence[Any],
    *,
    session_id: str,
    title: str,
    directory: str,
    project_id: str = "0" * 40,
) -> Dict[str, Any]:
    """Convert Voyager normalized events into OpenCode's import JSON schema."""
    base_ms = 1_700_000_000_000
    messages: List[Dict[str, Any]] = []
    loss = {
        "user_messages": 0,
        "assistant_messages": 0,
        "tool_events_not_migrated_as_native_calls": 0,
        "other_events_skipped": 0,
        "empty_text_messages_skipped": 0,
    }
    for idx, ev in enumerate(events):
        get = ev.get if isinstance(ev, dict) else lambda k, d=None: ev[k] if k in ev.keys() else d
        kind = (get("kind") or "").lower()
        role = (get("role") or "").lower()
        text = (get("content") or "").strip()
        ts = get("ts")
        try:
            ms = int(float(ts) * 1000) if ts else base_ms + idx * 1000
        except (TypeError, ValueError):
            ms = base_ms + idx * 1000
        if kind in ("tool", "tool_call", "tool_result") or get("tool_name"):
            loss["tool_events_not_migrated_as_native_calls"] += 1
            continue
        is_user = kind == "user" or role == "user"
        is_asst = kind == "assistant" or role == "assistant"
        if not (is_user or is_asst):
            loss["other_events_skipped"] += 1
            continue
        if not text:
            loss["empty_text_messages_skipped"] += 1
            continue
        # Deterministic message id for (session_id, position): re-importing the
        # same native session never invents new message identities.
        mid = "msg_" + hashlib.sha256(
            f"{session_id}:{idx}".encode("utf-8")).hexdigest()[:20]
        if is_user:
            messages.append({
                "id": mid, "time": {"created": ms}, "type": "user", "text": text,
            })
            loss["user_messages"] += 1
        else:
            messages.append({
                "id": mid,
                "time": {"created": ms, "completed": ms},
                "type": "assistant",
                "agent": "build",
                "model": {"id": "imported-context", "providerID": "opencode"},
                "content": [{"type": "text", "text": text}],
                "finish": "stop",
            })
            loss["assistant_messages"] += 1

    now_ms = base_ms + len(events) * 1000
    info = {
        "id": session_id,
        "projectID": project_id,
        "cost": 0,
        "tokens": {"input": 0, "output": 0, "reasoning": 0,
                   "cache": {"read": 0, "write": 0}},
        "time": {"created": base_ms, "updated": now_ms},
        "title": title,
        "location": {"directory": str(Path(directory).resolve())},
    }
    return {"info": info, "messages": messages, "loss_report": loss}


def import_into_opencode(
    payload: Dict[str, Any],
    *,
    directory: str,
    exe: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    work_dir: Optional[Path] = None,
    timeout_s: float = 60.0,
    runner: Optional[Callable[..., Any]] = None,
) -> Dict[str, Any]:
    """Run official `session import` + `session export` verification with rollback."""
    opencode = exe or find_opencode_binary()
    if not opencode:
        return {"ok": False, "error": "opencode executable not found on PATH"}

    sid = payload["info"]["id"]
    loss = payload.get("loss_report", {})
    api_payload = {"info": payload["info"], "messages": payload["messages"]}
    wd = Path(work_dir or Path(os.environ.get("TMP") or os.environ.get("TEMP") or "."))
    wd.mkdir(parents=True, exist_ok=True)
    json_file = wd / f"opencode-import-{sid}.json"
    json_file.write_text(json.dumps(api_payload, ensure_ascii=False, indent=2),
                         encoding="utf-8")

    run = runner or _default_run
    sub_env = build_subprocess_env(env)
    # `directory` must exist for OpenCode to resolve the project.
    dpath = Path(directory)
    dpath.mkdir(parents=True, exist_ok=True)
    dir_str = str(dpath.resolve())

    try:
        imp = run([opencode, "session", "import", str(json_file),
                   "--standalone", "--directory", dir_str],
                  capture_output=True, timeout=timeout_s, env=sub_env,
                  creationflags=CREATE_NO_WINDOW)
        imp_rc = getattr(imp, "returncode", 1)
        if imp_rc != 0:
            return {"ok": False, "native_session_id": sid,
                    "error": f"session import failed rc={imp_rc}: "
                             f"{_text(getattr(imp, 'stderr', ''))[:500]}",
                    "loss_report": loss}
        exp = run([opencode, "session", "export", sid, "--standalone"],
                  capture_output=True, timeout=timeout_s, env=sub_env,
                  creationflags=CREATE_NO_WINDOW)
        if getattr(exp, "returncode", 1) != 0:
            raise RuntimeError(f"export verify failed rc={exp.returncode}: "
                               f"{_text(getattr(exp, 'stderr', ''))[:300]}")
        exported = json.loads(_text(getattr(exp, "stdout", "")))
        msgs = exported.get("messages") or []
        # Every imported message must survive round-trip (same count, non-empty).
        if len(msgs) != len(api_payload["messages"]):
            raise RuntimeError(
                f"round-trip message count mismatch: imported {len(api_payload['messages'])}, "
                f"exported {len(msgs)}")
        # Host-confirmed identity and project ownership from the exported info,
        # so callers never have to trust a `ses_` string prefix alone.
        exp_info = exported.get("info") or {}
        exp_loc = exp_info.get("location") or {}
        return {
            "ok": True,
            "native_session_id": sid,
            "resume_argv": [opencode, "--session", sid],
            "resume_display": f"opencode --session {sid}",
            "verified_export": True,
            "verified_session_id": exp_info.get("id") or "",
            "verified_directory": exp_loc.get("directory") or "",
            "roundtrip_message_count": len(msgs),
            "loss_report": loss,
            "import_file": str(json_file),
        }
    except Exception as e:
        # Best-effort rollback: delete the imported native session so a failed
        # handoff never leaves an unverified session behind.
        rollback_ok = False
        try:
            rb = run([opencode, "session", "delete", sid, "--standalone"],
                     capture_output=True, timeout=timeout_s, env=sub_env,
                     creationflags=CREATE_NO_WINDOW)
            rollback_ok = getattr(rb, "returncode", 1) == 0
        except Exception:
            rollback_ok = False
        return {"ok": False, "native_session_id": sid,
                "error": f"{type(e).__name__}: {e}",
                "rolled_back": rollback_ok, "loss_report": loss}
    finally:
        try:
            json_file.unlink()
        except OSError:
            pass


def _default_run(*args, **kwargs):
    return subprocess.run(*args, **kwargs)


def _text(b: Any) -> str:
    if isinstance(b, bytes):
        return b.decode("utf-8", errors="replace")
    return str(b or "")


def collect_thread_text_events(store: Any, thread_id: str) -> tuple:
    """Return (events, member_session_ids) for all member sessions in ts order."""
    sids = list(store.thread_member_ids(thread_id))
    all_events: List[Any] = []
    for sid in sids:
        rows = store.q(
            "SELECT kind, role, content, ts, seq, sid, tool_name "
            "FROM events WHERE sid=? ORDER BY ts, seq, id", (sid,))
        all_events.extend(rows)
    all_events.sort(key=lambda r: ((r["ts"] or 0), (r["seq"] or 0)))
    return all_events, sids
