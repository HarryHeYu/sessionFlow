"""Structured current state for WorkThread checkpoints (R26).

This module is deterministic and offline. It derives state from the local
index, git and explicit CLI flags. It never calls a model and never invents a
blocker, decision or completed TODO.
"""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .store import Store, lease_state

ITEM_MAX_CHARS = 2000
STATE_MAX_BYTES = 32 * 1024
NOTE_RENDER_MAX_CHARS = 300

_VERIFICATION_PREFIXES = (
    "pytest", "py.test", "python -m pytest", "ctest", "npm test",
    "npm run test", "cargo test", "go test", "make test", "lint",
    "flake8", "ruff", "mypy", "eslint",
)


class StateTooLargeError(ValueError):
    """Explicit or derived state exceeded the documented checkpoint bounds."""


def _has_checkpoint_table(store: Store) -> bool:
    return bool(store.q(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='checkpoints'"))


def _json_load(value: Any, default=None):
    if value is None:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _explicit_item(text: str) -> Dict[str, Any]:
    text = str(text)
    if not text.strip():
        raise ValueError("checkpoint item must not be empty")
    if len(text) > ITEM_MAX_CHARS:
        raise StateTooLargeError(
            "checkpoint item too long (max {0} chars)".format(ITEM_MAX_CHARS))
    return {
        "text": text,
        "source": "explicit",
        "source_session_id": None,
        "source_event_id": None,
        "source_event_seq": None,
        "source_digest": None,
    }


def _derived_item(text: str, sid=None, event_id=None, seq=None,
                  digest=None) -> Dict[str, Any]:
    return {
        "text": str(text),
        "source": "derived",
        "source_session_id": sid,
        "source_event_id": event_id,
        "source_event_seq": seq,
        "source_digest": digest,
    }


def _validate_state_size(state: Dict[str, Any]) -> None:
    encoded = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > STATE_MAX_BYTES:
        raise StateTooLargeError(
            "checkpoint state too large (max {0} bytes)".format(STATE_MAX_BYTES))


def _recognized_test_command(command: Optional[str]) -> bool:
    if not command:
        return False
    text = str(command).strip().lower()
    return any(text.startswith(prefix) for prefix in _VERIFICATION_PREFIXES)


def find_last_verification(store: Store, thread_id: str) -> Dict[str, Any]:
    """Newest recognized command with a result, restricted to thread members.

    A non-zero exit code is FAIL even when stdout says "passed". A recognized
    command without a result is UNKNOWN; no recognizable command is UNKNOWN
    with ``command=None``.
    """
    unknown = {"status": "UNKNOWN", "command": None, "exit_code": None,
               "timestamp": None, "session_id": None, "event_id": None,
               "source": "derived"}
    try:
        rows = store.q(
            "SELECT e.id AS event_id, e.sid, e.ts, e.command, e.exit_code, "
            "e.raw_json FROM events e "
            "JOIN thread_sessions ts ON ts.session_id=e.sid "
            "WHERE ts.thread_id=? AND e.command IS NOT NULL "
            "ORDER BY e.ts DESC, e.id DESC", (thread_id,))
    except sqlite3.Error:
        return unknown
    for row in rows:
        if not _recognized_test_command(row["command"]):
            continue
        code = row["exit_code"]
        status = "UNKNOWN" if code is None else ("PASS" if int(code) == 0
                                                 else "FAIL")
        digest = None
        raw = _json_load(row["raw_json"], {}) or {}
        if isinstance(raw, dict):
            digest = raw.get("digest") or raw.get("fingerprint")
        return {"status": status, "command": row["command"],
                "exit_code": None if code is None else int(code),
                "timestamp": row["ts"], "session_id": row["sid"],
                "event_id": row["event_id"], "source": "derived",
                "source_digest": digest}
    return unknown


def git_state(repo_root: Optional[str]) -> Dict[str, Any]:
    """Fail-soft git snapshot. A missing repo/git binary is never an error."""
    out: Dict[str, Any] = {"ok": False, "repo_root": repo_root,
                           "branch": None, "head": None, "dirty": None,
                           "modified_files": [], "untracked_count": 0,
                           "error": None}
    if not repo_root or not Path(repo_root).exists():
        out["error"] = "repo unavailable"
        return out
    cwd = str(repo_root)

    def run(args):
        return subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                              timeout=5, check=False)

    try:
        branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"])
        head = run(["git", "rev-parse", "HEAD"])
        status = run(["git", "status", "--porcelain"])
        if branch.returncode or head.returncode or status.returncode:
            out["error"] = "git probe failed"
            return out
        lines = [line for line in status.stdout.splitlines() if line.strip()]
        modified = [line[3:] for line in lines if not line.startswith("??")]
        untracked = [line for line in lines if line.startswith("??")]
        out.update({
            "ok": True, "branch": branch.stdout.strip(),
            "head": head.stdout.strip(), "dirty": bool(lines),
            "modified_files": modified[:100], "untracked_count": len(untracked),
        })
    except (OSError, subprocess.SubprocessError) as e:
        out["error"] = str(e)
    return out


def derive_files_state(store: Store, thread_id: str,
                       repo: Optional[Dict[str, Any]] = None
                       ) -> Dict[str, List[str]]:
    """Only reliable file categories; mentioned is never called modified."""
    mentioned: List[str] = []
    touched: List[str] = []
    # files has no thread id; resolve member sids explicitly so the query stays
    # thread-scoped and bounded.
    try:
        sids = [r["session_id"] for r in store.q(
            "SELECT session_id FROM thread_sessions WHERE thread_id=? "
            "ORDER BY ord", (thread_id,))]
    except sqlite3.Error:
        sids = []
    for sid in sids:
        try:
            for row in store.q(
                    "SELECT DISTINCT path FROM files WHERE sid=? AND path "
                    "IS NOT NULL ORDER BY path LIMIT 100", (sid,)):
                if row["path"] not in mentioned:
                    mentioned.append(row["path"])
            for row in store.q(
                    "SELECT DISTINCT file_path FROM events WHERE sid=? AND "
                    "file_path IS NOT NULL ORDER BY file_path LIMIT 100", (sid,)):
                if row["file_path"] not in touched:
                    touched.append(row["file_path"])
        except sqlite3.Error:
            continue
    changed = list((repo or {}).get("modified_files") or [])[:100]
    return {"mentioned": mentioned[:100], "touched": touched[:100],
            "git_changed": changed}


def derive_runtime_state(store: Store, thread_id: str) -> Dict[str, Any]:
    """Lightweight live facts for `status`; no provider scan, no lease."""
    lease_row = store.thread_lease_get(thread_id)
    lease = lease_state(lease_row)
    if lease_row is not None:
        lease["holder"] = lease_row["holder"]
        lease["native_session_id"] = lease_row["native_session_id"]
        lease["pid"] = lease_row["pid"]
    try:
        pending = [{"provider": r["provider"], "status": r["status"],
                    "created_at": r["created_at"]}
                   for r in store.thread_pending_list(thread_id)]
    except sqlite3.Error:
        pending = []
    members = store.thread_members(thread_id)
    latest = members[-1] if members else None
    latest_info = None
    if latest is not None:
        latest_info = {"session_id": latest["id"], "provider": latest["provider"],
                       "title": latest["title"], "updated_at": latest["updated_at"]}
    return {"lease": lease, "pending_attach": pending,
            "latest_session": latest_info, "member_count": len(members)}


def derive_through_ts(store: Store, thread_id: str) -> float:
    """Newest timestamp covered by the checkpoint."""
    values: List[float] = []
    for sql in (
        "SELECT MAX(s.updated_at) AS m FROM sessions s JOIN thread_sessions ts "
        "ON ts.session_id=s.id WHERE ts.thread_id=?",
        "SELECT MAX(e.ts) AS m FROM events e JOIN thread_sessions ts "
        "ON ts.session_id=e.sid WHERE ts.thread_id=?",
        "SELECT MAX(ts) AS m FROM thread_events WHERE thread_id=?",
    ):
        try:
            row = store.q(sql, (thread_id,))
            if row and row[0]["m"] is not None:
                values.append(float(row[0]["m"]))
        except sqlite3.Error:
            continue
    return max(values) if values else 0.0


def build_current_state(
    store: Store,
    thread_id: str,
    *,
    goal: Optional[str] = None,
    decisions: Iterable[str] = (),
    constraints: Iterable[str] = (),
    todo: Iterable[str] = (),
    blockers: Iterable[str] = (),
    notes: Iterable[str] = (),
) -> Dict[str, Any]:
    """Build one deterministic, bounded current-state snapshot."""
    thread = store.thread_get(thread_id)
    if thread is None:
        raise ValueError("thread_not_found: {0}".format(thread_id))
    effective_goal = goal if goal is not None else thread["goal"]

    members = []
    for row in store.thread_members(thread_id)[:20]:
        members.append({"session_id": row["id"], "provider": row["provider"],
                        "title": row["title"], "updated_at": row["updated_at"]})
    latest_activity = max((m["updated_at"] or 0) for m in members) if members else None
    runtime = derive_runtime_state(store, thread_id)
    repo_root = thread["repo_root"]
    if not repo_root and members:
        repo_root = None
    repo = git_state(repo_root)
    files = derive_files_state(store, thread_id, repo)
    verification = find_last_verification(store, thread_id)

    state: Dict[str, Any] = {
        "goal": effective_goal,
        "decisions": [_explicit_item(x) for x in decisions],
        "constraints": [_explicit_item(x) for x in constraints],
        "todo": [_explicit_item(x) for x in todo],
        "blockers": [_explicit_item(x) for x in blockers],
        "last_verification": verification,
        "files": files,
        "notes": [_explicit_item(x) for x in notes],
        "runtime": runtime,
        "git": repo,
        "members": members,
        "latest_activity": latest_activity,
        "through_ts": derive_through_ts(store, thread_id),
    }
    _validate_state_size(state)
    return state


def _legacy_state(row) -> Dict[str, Any]:
    keys = set(row.keys())
    def items(key):
        if key not in keys:
            return []
        return [_derived_item(str(x)) for x in (_json_load(row[key], []) or [])]
    return {
        "goal": row["goal"] if "goal" in keys else None,
        "decisions": items("decisions_json"),
        "constraints": [],
        "todo": items("next_actions"),
        "blockers": items("blockers_json"),
        "last_verification": {"status": "UNKNOWN", "command": None,
                              "exit_code": None, "timestamp": None,
                              "session_id": None, "event_id": None,
                              "source": "derived", "source_digest": None},
        "files": {"mentioned": _json_load(row["changed_files"], []) or []
                  if "changed_files" in keys else [],
                  "touched": [], "git_changed": []},
        "notes": [],
        "runtime": {}, "git": {}, "members": [], "latest_activity": None,
    }


def latest_checkpoint_state(store: Store, thread_id: str
                            ) -> Tuple[Optional[str], Optional[Dict[str, Any]],
                                       Optional[Dict[str, Any]]]:
    """Return ``(id, state, meta)`` for the newest checkpoint, or Nones."""
    if not _has_checkpoint_table(store):
        return None, None, None
    try:
        rows = store.q(
            "SELECT * FROM checkpoints WHERE thread_id=? "
            "ORDER BY created_at DESC, id DESC LIMIT 1", (thread_id,))
    except sqlite3.Error:
        return None, None, None
    if not rows:
        return None, None, None
    row = rows[0]
    keys = set(row.keys())
    state = _json_load(row["state_json"], None) if "state_json" in keys else None
    if not isinstance(state, dict):
        state = _legacy_state(row)
    meta = {
        "id": row["id"],
        "created_at": row["created_at"],
        "through": row["through_ts"] if "through_ts" in keys else None,
        "phase": row["phase"] if "phase" in keys else None,
        "frontier": _json_load(row["frontier_json"], None)
        if "frontier_json" in keys else None,
    }
    return row["id"], state, meta


def _fmt_time(value: Optional[float]) -> str:
    if value is None:
        return "unknown"
    try:
        return datetime.fromtimestamp(float(value)).isoformat(timespec="seconds")
    except (TypeError, ValueError, OSError):
        return str(value)


def _source_note(item: Dict[str, Any]) -> str:
    if item.get("source") == "explicit":
        return "explicit checkpoint state"
    sid = item.get("source_session_id")
    event_id = item.get("source_event_id")
    seq = item.get("source_event_seq")
    if sid or event_id is not None:
        return "source: {0} event {1}".format(sid or "?", seq if seq is not None
                                              else event_id)
    return "derived"


def _render_item_list(title: str, items: List[Dict[str, Any]]) -> List[str]:
    lines = [title]
    if not items:
        lines.append("- None.")
    for item in items:
        lines.append("- {0}  [{1}]".format(item.get("text", ""),
                                           _source_note(item)))
    lines.append("")
    return lines


def _note_provenance(item: Any) -> str:
    """Conservative provenance label for one checkpoint note.

    A source reference proves where a note was recorded; it does not prove the
    note is still a current decision or an externally verified fact.
    """
    if not isinstance(item, dict):
        return "UNVERIFIED: missing provenance"
    if item.get("source") == "explicit":
        return "source: explicit checkpoint note"
    sid = item.get("source_session_id")
    seq = item.get("source_event_seq")
    event_id = item.get("source_event_id")
    if sid or seq is not None or event_id is not None:
        origin = str(sid) if sid else "?"
        if seq is not None:
            return "source: {0} seq {1}".format(origin, seq)
        if event_id is not None:
            return "source: {0} event {1}".format(origin, event_id)
        return "source: {0}".format(origin)
    return "UNVERIFIED: missing provenance"


def _render_state_notes(notes: Iterable[Any]) -> List[str]:
    """Render provenance-bound checkpoint notes outside Current Task State."""
    rendered: List[str] = []
    for raw in notes or []:
        if isinstance(raw, dict):
            text = str(raw.get("text", "") or "")
        else:
            text = str(raw or "")
        text = " ".join(text.split())
        if len(text) > NOTE_RENDER_MAX_CHARS:
            text = (text[:NOTE_RENDER_MAX_CHARS].rstrip()
                    + " … [note truncated]")
        if not text:
            text = "(empty note)"
        rendered.append("- {0} [{1}]".format(text, _note_provenance(raw)))
    if not rendered:
        return []
    return [
        "## State Notes",
        "",
        "Historical notes; not current decisions or verified facts unless "
        "restated in Current Task State above.",
        "",
    ] + rendered + [""]


def render_bundle_section(state: Dict[str, Any], checkpoint_id: Optional[str],
                          meta: Optional[Dict[str, Any]] = None,
                          live_head: Optional[str] = None) -> str:
    """The first section of a Continuation Bundle when a checkpoint exists.

    ``live_head`` (optional, short or full sha) is the HEAD observed live at
    compile time by the caller -- never probed here. When supplied, one compact
    line distinguishes the checkpoint's recorded HEAD (HISTORICAL) from the
    observed current HEAD. A checkpoint that did not record a HEAD reports
    ``unknown``; no drift is ever inferred from a missing value. Live
    branch/dirty state is already delivered by ``[Runtime State]`` and the
    live snapshot section, so it is not duplicated here.
    """
    lines = ["## Current Task State", ""]
    lines.append("Checkpoint: {0}".format(checkpoint_id or "none"))
    if meta and meta.get("through") is not None:
        lines.append("Through: {0}".format(_fmt_time(meta["through"])))
    if live_head is not None:
        cp_git = state.get("git") or {}
        cp_head = cp_git.get("head") if isinstance(cp_git, dict) else None
        cur = str(live_head)[:7]
        if cp_head:
            cp_short = str(cp_head)[:7]
            verdict = "same" if cp_short == cur else "drifted"
            lines.append("Workspace Freshness: {0} (checkpoint HEAD {1} "
                         "vs current HEAD {2})".format(verdict, cp_short, cur))
        else:
            lines.append("Workspace Freshness: unknown (checkpoint did not "
                         "record HEAD; current HEAD {0})".format(cur))
    lines.append("")
    lines.append("Goal:")
    lines.append("- {0}".format(state.get("goal") or "None."))
    lines.append("")
    lines.extend(_render_item_list("Decisions:", state.get("decisions") or []))
    lines.extend(_render_item_list("Constraints:", state.get("constraints") or []))
    lines.extend(_render_item_list("Open TODO:", state.get("todo") or []))
    lines.extend(_render_item_list("Blockers:", state.get("blockers") or []))
    verification = state.get("last_verification") or {}
    lines.append("Last Verification:")
    lines.append("- status: {0}".format(verification.get("status") or "UNKNOWN"))
    if verification.get("command"):
        lines.append("- command: {0}".format(verification["command"]))
        lines.append("- exit code: {0}".format(verification.get("exit_code")))
        lines.append("- {0}".format(_source_note(
            {"source": "derived",
             "source_session_id": verification.get("session_id"),
             "source_event_id": verification.get("event_id"),
             "source_event_seq": verification.get("event_id")})))
    lines.append("")
    note_lines = _render_state_notes(state.get("notes") or [])
    if note_lines:
        lines.extend(note_lines)
    return "\n".join(lines).rstrip() + "\n"


def render_status(thread: Dict[str, Any], state: Optional[Dict[str, Any]],
                  meta: Optional[Dict[str, Any]],
                  runtime: Dict[str, Any]) -> str:
    lines = ["THREAD", "  {0}  [{1}]".format(thread["id"],
                                            thread["status"] or "active")]
    lines.append("")
    if state is None:
        lines.extend([
            "GOAL", "  {0}".format(thread["goal"] or "None."), "",
            "No checkpoint yet.", "Run:",
            "voyager thread checkpoint {0}".format(thread["id"]), "",
        ])
    else:
        lines.append("GOAL")
        lines.append("  {0}".format(state.get("goal") or "None."))
        lines.append("")
        lines.extend(_render_item_list("DECISIONS", state.get("decisions") or []))
        lines.extend(_render_item_list("CONSTRAINTS", state.get("constraints") or []))
        lines.extend(_render_item_list("TODO", state.get("todo") or []))
        lines.extend(_render_item_list("BLOCKERS", state.get("blockers") or []))
        verification = state.get("last_verification") or {}
        lines.append("LAST VERIFICATION")
        lines.append("  {0}  {1}".format(
            verification.get("status") or "UNKNOWN",
            verification.get("command") or "(none)"))
        lines.append("")
        files = state.get("files") or {}
        lines.append("FILES")
        for key in ("git_changed", "touched", "mentioned"):
            values = files.get(key) or []
            lines.append("  {0}: {1}".format(
                key, ", ".join(values[:10]) if values else "none"))
        lines.append("")
        lines.append("CHECKPOINT")
        lines.append("  id: {0}".format((meta or {}).get("id") or "none"))
        lines.append("  created_at: {0}".format(_fmt_time(
            (meta or {}).get("created_at"))))
        lines.append("  through: {0}".format(_fmt_time((meta or {}).get("through"))))
        lines.append("")
    lines.append("RUNTIME")
    lease = runtime.get("lease") or {}
    lines.append("  lease: {0}".format(
        "held by {0} ({1})".format(lease.get("holder"), lease.get("why"))
        if lease.get("held") else "free"))
    pending = runtime.get("pending_attach") or []
    lines.append("  pending attach: {0}".format(
        ", ".join(p.get("provider", "?") for p in pending) if pending else "none"))
    latest = runtime.get("latest_session") or {}
    lines.append("  latest provider/session: {0}".format(
        "{0}/{1}".format(latest.get("provider"), latest.get("session_id"))
        if latest else "none"))
    return "\n".join(lines).rstrip() + "\n"
