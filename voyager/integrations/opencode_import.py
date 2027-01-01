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
  and verifies by re-exporting.  ``session delete`` is a rollback for a session
  THIS call created and then failed verification; a session that already
  existed is the host's (and the user's) and is never deleted (R47.3).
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

#: Host contract this wrapper is written against, pinned to the OpenCode
#: release installed on the maintainer machine and read from the upstream
#: source at that tag (anomalyco/opencode @ 042d0832):
#: ``packages/cli/src/commands/handlers/session/import.ts`` and
#: ``packages/core/src/session/transfer.ts``.  ``SessionTransfer.import`` checks
#: the id before any write and fails with ``ImportConflictError``; the server
#: maps that to HTTP 409 and the CLI prints the conflict text on stderr with
#: exit code 0 -- the SAME exit code as a successful import.  There is no
#: force/overwrite flag.  Both outcomes must therefore be told apart by text.
HOST_CONTRACT: Dict[str, Any] = {
    "opencode_version": "2.0.29",
    "source_commit": "042d0832f5f3a73eaa039a58a7d565776f6d4290",
    "import_route": "POST /api/experimental/session/import",
    "conflict_status": 409,
    "overwrites_existing": False,
    "cli": {
        "created_stdout": "Imported session: ",
        "conflict_stderr": "Session already exists",
    },
}

#: Two text events from different member sessions with the same role, the same
#: text and timestamps within this window (seconds) are one imported copy, not
#: two turns.  The host re-exports millisecond timestamps and the float round
#: trip can move an event by one millisecond.
COPY_TS_WINDOW_S = 0.002


def parse_import_outcome(completed: Any) -> str:
    """Classify one ``session import`` run: ``created`` / ``already_exists`` /
    ``unknown`` (neither marker: a future CLI, not this contract)."""
    out = _text(getattr(completed, "stdout", ""))
    err = _text(getattr(completed, "stderr", ""))
    if HOST_CONTRACT["cli"]["created_stdout"] in out:
        return "created"
    if HOST_CONTRACT["cli"]["conflict_stderr"] in err:
        return "already_exists"
    return "unknown"


class _VerificationError(RuntimeError):
    def __init__(self, message: str, *, rollback: bool, skipped: Optional[str] = None):
        super().__init__(message)
        self.rollback = rollback
        self.rollback_skipped = skipped


def _message_texts(messages: Sequence[Any]) -> List[tuple]:
    """(role, text) for user/assistant transfer messages."""
    out: List[tuple] = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        if m.get("type") == "user":
            out.append(("user", (m.get("text") or "").strip()))
        elif m.get("type") == "assistant":
            text = "\n".join(
                (p.get("text") or "") for p in (m.get("content") or [])
                if isinstance(p, dict) and p.get("type") == "text").strip()
            out.append(("assistant", text))
    return out


def _is_prefix(prefix: Sequence[tuple], full: Sequence[tuple]) -> bool:
    return len(full) >= len(prefix) and list(prefix) == list(full[:len(prefix)])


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

    outcome = "failed"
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
                    "loss_report": loss, "import_outcome": "failed"}
        # Exit code 0 means "created" OR "already existed" (409); only the
        # text tells them apart, and only a session we created may be rolled
        # back by deletion.  The host never overwrites an existing session.
        outcome = parse_import_outcome(imp)
        created = outcome == "created"

        def fail(message: str) -> _VerificationError:
            return _VerificationError(
                message, rollback=created,
                skipped=None if created else (
                    "session_pre_existing" if outcome == "already_exists"
                    else "import_outcome_unknown"))

        exp = run([opencode, "session", "export", sid, "--standalone"],
                  capture_output=True, timeout=timeout_s, env=sub_env,
                  creationflags=CREATE_NO_WINDOW)
        if getattr(exp, "returncode", 1) != 0:
            raise fail(f"export verify failed rc={exp.returncode}: "
                       f"{_text(getattr(exp, 'stderr', ''))[:300]}")
        exported = json.loads(_text(getattr(exp, "stdout", "")))
        msgs = exported.get("messages") or []
        # Host-confirmed identity and project ownership come from the exported
        # info, so callers never have to trust a `ses_` string prefix alone.
        exp_info = exported.get("info") or {}
        exp_loc = exp_info.get("location") or {}
        exp_sid = exp_info.get("id") or ""
        if exp_sid != sid:
            raise fail(f"exported session id mismatch: requested {sid}, exported {exp_sid!r}")
        exp_dir = exp_loc.get("directory") or ""
        payload_count = len(api_payload["messages"])
        if outcome == "already_exists":
            # The existing session is this payload plus whatever the user went
            # on to say in the host; it must start with the payload's turns.
            if not _is_prefix(_message_texts(api_payload["messages"]),
                              _message_texts(msgs)):
                return {"ok": False, "native_session_id": sid,
                        "error": "existing_session_content_mismatch: a native "
                                 f"session {sid} already exists with other content",
                        "rolled_back": False,
                        "rollback_skipped": "session_pre_existing",
                        "import_outcome": outcome, "already_existed": True,
                        "verified_session_id": exp_sid,
                        "verified_directory": exp_dir,
                        "loss_report": loss}
        elif len(msgs) != payload_count and outcome == "created":
            # Every imported message must survive the round trip (same count).
            raise fail(
                f"round-trip message count mismatch: imported {payload_count}, "
                f"exported {len(msgs)}")
        elif len(msgs) != payload_count:
            # Unknown CLI text: cannot prove this call created the session.
            return {"ok": False, "native_session_id": sid,
                    "error": "round-trip message count mismatch with an "
                             f"unrecognised import outcome: imported {payload_count}, "
                             f"exported {len(msgs)}",
                    "rolled_back": False,
                    "rollback_skipped": "import_outcome_unknown",
                    "import_outcome": outcome, "already_existed": False,
                    "verified_session_id": exp_sid,
                    "verified_directory": exp_dir,
                    "loss_report": loss}
        return {
            "ok": True,
            "native_session_id": sid,
            "resume_argv": [opencode, "--session", sid],
            "resume_display": f"opencode --session {sid}",
            "verified_export": True,
            "verified_session_id": exp_sid,
            "verified_directory": exp_dir,
            "roundtrip_message_count": len(msgs),
            "payload_message_count": payload_count,
            # > 0: the user already continued this chat inside the host.
            "message_delta": len(msgs) - payload_count,
            "import_outcome": outcome,
            "already_existed": outcome == "already_exists",
            "host_contract": dict(HOST_CONTRACT["cli"]),
            "loss_report": loss,
            "import_file": str(json_file),
        }
    except Exception as e:
        # Rollback only when THIS call created the session and verification
        # then failed.  A pre-existing session is the user's: never deleted.
        rollback_ok = False
        rollback_wanted = isinstance(e, _VerificationError) and e.rollback
        if rollback_wanted:
            try:
                rb = run([opencode, "session", "delete", sid, "--standalone"],
                         capture_output=True, timeout=timeout_s, env=sub_env,
                         creationflags=CREATE_NO_WINDOW)
                rollback_ok = getattr(rb, "returncode", 1) == 0
            except Exception:
                rollback_ok = False
        return {"ok": False, "native_session_id": sid,
                "error": f"{type(e).__name__}: {e}",
                "rolled_back": rollback_ok,
                "rollback_skipped": (None if rollback_wanted else
                                     (e.rollback_skipped if isinstance(e, _VerificationError)
                                      else "import_outcome_unknown")),
                "import_outcome": outcome,
                "already_existed": outcome == "already_exists",
                "loss_report": loss}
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


def _field(row: Any, key: str) -> Any:
    if isinstance(row, dict):
        return row.get(key)
    return row[key] if key in row.keys() else None


def _text_turn_role(row: Any) -> Optional[bool]:
    """True for a user text turn, False for an assistant one, None otherwise
    (same classification as :func:`build_import_payload`)."""
    if _field(row, "tool_name"):
        return None
    kind = (_field(row, "kind") or "").lower()
    role = (_field(row, "role") or "").lower()
    if kind in ("tool", "tool_call", "tool_result"):
        return None
    if kind == "user" or role == "user":
        return True
    if kind == "assistant" or role == "assistant":
        return False
    return None


def _drop_imported_copies(events: List[Any]) -> List[Any]:
    """Remove cross-session copies of the same text turn (R47.3).

    An official OpenCode import copies a thread's text turns into a native
    session; once that session is indexed and attached to the same thread, the
    copy sits beside its original with the same role, the same text and (within
    a millisecond) the same timestamp.  Left in place it would be copied AGAIN
    into the next import payload, every further switch would double the
    duplicates, and the model would be fed repeated turns.  Only a copy from a
    DIFFERENT member session is dropped: two events inside one session are
    always distinct turns and both stay.  ``events`` must already be in ts
    order; the row seen first is the one kept.
    """
    kept_by_key: Dict[tuple, List[tuple]] = {}
    out: List[Any] = []
    for row in events:
        is_user = _text_turn_role(row)
        text = (_field(row, "content") or "").strip()
        if is_user is None or not text:
            out.append(row)
            continue
        ts = float(_field(row, "ts") or 0)
        sid = _field(row, "sid")
        copies = kept_by_key.get((is_user, text), [])
        is_copy = False
        # Kept timestamps are non-decreasing, so only the tail can be in range.
        for other_ts, other_sid in reversed(copies):
            if other_ts < ts - COPY_TS_WINDOW_S:
                break
            if other_sid != sid and abs(other_ts - ts) <= COPY_TS_WINDOW_S:
                is_copy = True
                break
        if is_copy:
            continue
        copies.append((ts, sid))
        kept_by_key[(is_user, text)] = copies
        out.append(row)
    return out


def collect_thread_text_events(store: Any, thread_id: str) -> tuple:
    """Return (events, member_session_ids) for all member sessions in ts order.

    Imported copies of a turn (see :func:`_drop_imported_copies`) are returned
    once.  This only shapes the import payload; the Shared Timeline keeps every
    indexed row by design.
    """
    sids = list(store.thread_member_ids(thread_id))
    all_events: List[Any] = []
    for member_ord, sid in enumerate(sids):
        rows = store.q(
            "SELECT kind, role, content, ts, seq, sid, tool_name "
            "FROM events WHERE sid=? ORDER BY ts, seq, id", (sid,))
        all_events.extend((member_ord, r) for r in rows)
    all_events.sort(key=lambda item: ((_field(item[1], "ts") or 0),
                                      (_field(item[1], "seq") or 0), item[0]))
    return _drop_imported_copies([r for _, r in all_events]), sids
