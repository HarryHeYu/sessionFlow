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

#: Marker written by both official OpenCode import paths into the existing
#: pending-attach record (``bind_native_session`` and the handoff branch).
#: It is the provenance that a member session's history is an imported copy of
#: this thread, not an independent chat (R50-A).
IMPORT_NOTE_PREFIX = "opencode official session import ("

#: ``origin`` values that say a user-channel record was NOT typed by the human:
#: AGENTS.md sent through the user channel (``provider_bootstrap``), SessionStart
#: ``additionalContext`` (``hook_injection``), a child session's prompt
#: (``provider_synthetic``).  Only USER-kind records are affected; the OpenCode
#: scanner labels real assistant output ``provider_system``.  NULL / ``unknown``
#: means "not classified" (``origin`` is filled by ``provenance enrich`` only)
#: and is kept.
INJECTED_USER_ORIGINS = frozenset({
    "provider_bootstrap", "hook_injection", "provider_synthetic"})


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
        if _text_turn_role(ev) is None:
            continue
        text = (_field(ev, "content") or "").strip()
        if not text:
            continue
        canon.append([_field(ev, "ts"), _text_turn_role(ev) is True, text])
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
        "reasoning_events_not_migrated": 0,
        "injected_user_records_skipped": 0,
        "other_events_skipped": 0,
        "empty_text_messages_skipped": 0,
    }
    for idx, ev in enumerate(events):
        kind = (_field(ev, "kind") or "").lower()
        text = (_field(ev, "content") or "").strip()
        ts = _field(ev, "ts")
        try:
            ms = int(float(ts) * 1000) if ts else base_ms + idx * 1000
        except (TypeError, ValueError):
            ms = base_ms + idx * 1000
        is_user = _text_turn_role(ev)
        if is_user is None:
            # Never migrated, never forged: a tool operation stays a tool
            # operation in sessionFlow, reasoning stays reasoning, and an
            # injected user-channel record is not a turn the human typed.
            if kind in ("tool", "tool_call", "tool_result") or _field(ev, "tool_name"):
                loss["tool_events_not_migrated_as_native_calls"] += 1
            elif kind == "user":
                loss["injected_user_records_skipped"] += 1
            elif kind == "reasoning":
                loss["reasoning_events_not_migrated"] += 1
            else:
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
    """True for a human text turn, False for an assistant reply, None otherwise.

    ONE classification for the planned id, the copy detector and the payload
    (R47.4).  ``kind`` decides: every adapter tags a real message ``user`` or
    ``assistant`` and everything else ``reasoning`` / ``tool_call`` / ``file`` /
    ..., even when the record carries the ``assistant`` or ``user`` role
    (reasoning blocks, file parts).  Classifying by role imported a model's
    reasoning as a reply and a file part's text as something the human said.
    A user record whose ``origin`` says it was injected is not a human turn;
    an unclassified one (NULL / ``unknown``) is kept.
    """
    kind = (_field(row, "kind") or "").lower()
    if kind in ("tool", "tool_call", "tool_result") or _field(row, "tool_name"):
        return None
    if kind == "user":
        return None if _field(row, "origin") in INJECTED_USER_ORIGINS else True
    if kind == "assistant":
        return False
    return None


def import_records(store: Any, thread_id: str) -> Dict[str, Optional[float]]:
    """Confirmed official-import member sessions of a thread (R50-A).

    Returns ``{session_id: import_recorded_at}`` for OpenCode member sessions
    that the existing pending-attach records identify as the target of an
    official ``session import`` for this thread (note marker written by
    ``host_adapters.opencode.bind_native_session`` and the handoff branch).
    No new table or column is added: the evidence is already persisted there.

    A session not returned here is NOT a confirmed copy; its text turns are
    never deduplicated against another session (only text, role and timestamp
    matching is not proof of a copy).
    """
    if not store or not thread_id:
        return {}
    pattern = IMPORT_NOTE_PREFIX + "%"
    rows: List[Any] = []
    for table in ("thread_pending_sessions", "thread_pending"):
        try:
            rows.extend(store.q(
                "SELECT native_session_id, resolved_sid, created_at "
                "FROM " + table + " WHERE thread_id=? AND provider='opencode' "
                "AND note LIKE ?", (thread_id, pattern)))
        except Exception:
            continue
    by_native: Dict[str, Optional[float]] = {}
    by_sid: Dict[str, Optional[float]] = {}
    for r in rows:
        native = _field(r, "native_session_id") or ""
        sid = _field(r, "resolved_sid") or ""
        created = _field(r, "created_at")
        if native:
            prev = by_native.get(native)
            by_native[native] = (max(created or 0.0, prev or 0.0)
                                 if (created is not None or prev is not None)
                                 else None)
        if sid:
            prev = by_sid.get(sid)
            by_sid[sid] = (max(created or 0.0, prev or 0.0)
                           if (created is not None or prev is not None)
                           else None)
    if not by_native and not by_sid:
        return {}
    out: Dict[str, Optional[float]] = {}
    try:
        members = store.q(
            "SELECT id, native_id FROM sessions WHERE provider='opencode'")
    except Exception:
        return {}
    for s in members:
        sid = _field(s, "id")
        native = _field(s, "native_id") or ""
        if sid in by_sid:
            out[sid] = by_sid[sid]
        elif native and native in by_native:
            out[sid] = by_native[native]
    return out


def _copy_pair(a: tuple, b: tuple) -> bool:
    """True when two text turns are an original/copy pair (R50-A).

    ``a``/``b`` are ``(ts, sid, imported, import_at)``.  Only an event from a
    confirmed official-import session may pair with another session's event:
    two ordinary sessions are independent messages and never deduplicate.
    Within the host round-trip window a pair is a copy even if the import
    record's clock is skewed; outside the window the imported event must
    predate its own import record and the other event must predate it too --
    an official import only carries history that already existed when it ran.
    """
    ts_a, sid_a, imp_a, at_a = a
    ts_b, sid_b, imp_b, at_b = b
    if sid_a == sid_b:
        return False
    if abs(ts_a - ts_b) <= COPY_TS_WINDOW_S and (imp_a or imp_b):
        return True
    if imp_a and at_a is not None and ts_a <= at_a and ts_b <= at_a:
        return True
    if imp_b and at_b is not None and ts_b <= at_b and ts_a <= at_b:
        return True
    return False


def _drop_imported_copies(events: List[Any],
                          import_records: Optional[Dict[str, Optional[float]]] = None
                          ) -> List[Any]:
    """Remove copies of a text turn that an official OpenCode import created.

    An official OpenCode import copies a thread's text turns into a native
    session; once that session is indexed and attached to the same thread, the
    copy sits beside its original.  Left in place it would be copied AGAIN
    into the next import payload and the model would be fed repeated turns.

    R50-A provenance rule: only a session recorded by :func:`import_records`
    is a copy candidate.  Two independent messages in ordinary sessions that
    share role, text and a timestamp within the window are BOTH kept -- that
    coincidence is not proof either is a copy.  When an original and a copy
    collide the original is kept whatever their timestamp order (host
    millisecond rounding can put the copy first).  Two events inside one
    session are always distinct turns and both stay.  ``events`` must already
    be in ts order; a missing/empty provenance map keeps every row.
    """
    records = import_records or {}
    if not records:
        return list(events)
    kept_by_key: Dict[tuple, List[list]] = {}
    entries: List[list] = []          # [row, alive]
    for row in events:
        is_user = _text_turn_role(row)
        text = (_field(row, "content") or "").strip()
        if is_user is None or not text:
            entries.append([row, True])
            continue
        ts = float(_field(row, "ts") or 0)
        sid = _field(row, "sid")
        imported = sid in records
        import_at = records.get(sid)
        current = (ts, sid, imported, import_at)
        copies = kept_by_key.get((is_user, text), [])
        match = None
        for ent in reversed(copies):
            if ent[1] and _copy_pair(ent[0], current):
                match = ent
                break
        if match is None:
            entries.append([row, True])
            copies.append([current, True, len(entries) - 1])
            kept_by_key[(is_user, text)] = copies
        elif imported and not match[0][2]:
            # Current is the confirmed copy; the original stays.
            continue
        elif (not imported) and match[0][2]:
            # The copy sorted first (rounding); keep the original instead.
            entries[match[2]][1] = False
            match[1] = False
            entries.append([row, True])
            copies.append([current, True, len(entries) - 1])
            kept_by_key[(is_user, text)] = copies
        else:
            # Both confirmed imports: keep the earliest, drop the later copy.
            continue
    return [row for row, alive in entries if alive]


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
            "SELECT kind, role, content, ts, seq, sid, tool_name, origin "
            "FROM events WHERE sid=? ORDER BY ts, seq, id", (sid,))
        all_events.extend((member_ord, r) for r in rows)
    all_events.sort(key=lambda item: ((_field(item[1], "ts") or 0),
                                      (_field(item[1], "seq") or 0), item[0]))
    return _drop_imported_copies(
        [r for _, r in all_events], import_records(store, thread_id)), sids


def _turn_list(events: Sequence[Any]) -> List[tuple]:
    """(is_user, text) of the text turns, in the given order."""
    return [(_text_turn_role(ev) is True, (_field(ev, "content") or "").strip())
            for ev in events
            if _text_turn_role(ev) is not None and (_field(ev, "content") or "").strip()]


def existing_native_sessions(store: Any, thread_id: str,
                             thread_events: Sequence[Any]) -> List[Dict[str, Any]]:
    """Indexed OpenCode member sessions of the thread, newest first, each with
    whether it already holds every current turn of the shared chat.

    Decides what a second switch into OpenCode can do (R47.4).  On the pinned
    host (2.0.29) the official import never appends to an existing native
    session (same id -> 409 before any write), so a native session that is
    already current must be RESUMED, not duplicated by a fresh snapshot, and a
    stale one cannot be updated -- only a new snapshot can carry the newer
    turns.  ``missing_turns`` counts the thread's turns the native session
    lacks after the common prefix.  The store is only read.
    """
    rows = store.q(
        "SELECT s.id, s.native_id FROM thread_sessions ts "
        "JOIN sessions s ON s.id = ts.session_id "
        "WHERE ts.thread_id=? AND s.provider='opencode' ORDER BY ts.ord DESC",
        (thread_id,))
    thread_turns = _turn_list(thread_events)
    out: List[Dict[str, Any]] = []
    for r in rows:
        native = store.q(
            "SELECT kind, role, content, ts, seq, sid, tool_name, origin "
            "FROM events WHERE sid=? ORDER BY ts, seq, id", (r["id"],))
        native_turns = _turn_list(native)
        common = 0
        for want, have in zip(thread_turns, native_turns):
            if want != have:
                break
            common += 1
        out.append({
            "native_session_id": r["native_id"],
            "member_session_id": r["id"],
            "up_to_date": _is_prefix(thread_turns, native_turns),
            "missing_turns": len(thread_turns) - common,
        })
    return out
