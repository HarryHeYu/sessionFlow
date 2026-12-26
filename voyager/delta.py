"""Checkpoint-based Delta Continuation (R27).

A delta is canonical evidence after an immutable checkpoint frontier. It is not
a timestamp cutoff, a transcript diff, a git diff or an LLM summary. The module
is deliberately offline and deterministic: every boundary comes from indexed
Store rows.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from .checkpoint_state import latest_checkpoint_state
from .store import Store
from .util import event_ref

FRONTIER_VERSION = 1


def build_frontier(store: Store, thread_id: str) -> Dict[str, Any]:
    """Build an immutable canonical frontier from current indexed state.

    Session events are ordered by ``(seq, id)``. Timestamps are recorded only
    for debuggability; they never decide before/after. Thread lifecycle events
    use their append-only integer id.
    """
    sessions: Dict[str, Dict[str, Any]] = {}
    for sid in store.thread_member_ids(thread_id):
        rows = store.q(
            "SELECT seq, id, ts FROM events WHERE sid=? "
            "ORDER BY (seq IS NULL) ASC, seq DESC, id DESC LIMIT 1", (sid,))
        row = rows[0] if rows else None
        sessions[sid] = {
            "max_seq": int(row["seq"]) if row and row["seq"] is not None else -1,
            "max_event_id": int(row["id"]) if row and row["id"] is not None else 0,
            "max_ts": float(row["ts"]) if row and row["ts"] is not None else None,
        }

    trow = store.q(
        "SELECT MAX(id) AS max_id, MAX(ts) AS max_ts FROM thread_events "
        "WHERE thread_id=?", (thread_id,))
    t = dict(trow[0]) if trow else {}
    return {
        "version": FRONTIER_VERSION,
        "sessions": sessions,
        "thread_events": {
            "max_id": int(t.get("max_id") or 0),
            "max_ts": float(t["max_ts"]) if t.get("max_ts") is not None else None,
        },
    }


def parse_frontier(value: Any) -> Optional[Dict[str, Any]]:
    """Parse a stored frontier, returning None for absent/legacy/invalid data."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return None
    if not isinstance(value, dict) or value.get("version") != FRONTIER_VERSION:
        return None
    sessions = value.get("sessions")
    if not isinstance(sessions, dict):
        return None
    thread_events = value.get("thread_events")
    if not isinstance(thread_events, dict):
        return None
    return value


def _event_key(ev: Dict[str, Any]) -> tuple:
    seq = ev.get("seq")
    return (int(seq) if seq is not None else -1, int(ev.get("id") or 0))


def event_after_boundary(ev: Dict[str, Any], boundary: Dict[str, Any]) -> bool:
    """Whether ``ev`` lies after a session boundary in ``frontier``.

    R41/C6: SQLite rowids (``events.id``) are reassigned by non-Codex DELETE+INSERT
    re-indexing. Comparing ``(seq, id)`` against ``max_event_id`` therefore marks
    an unchanged ``seq == max_seq`` row as "new" whenever its new rowid exceeds an
    old rowid from another session. When both sides carry a non-negative logical
    ``seq``, compare by ``seq`` alone; only NULL/legacy boundaries fall back to
    the historical ``(seq, id)`` tuple rule.
    """
    try:
        cut_seq = int(boundary.get("max_seq", -1))
    except (TypeError, ValueError):
        cut_seq = -1
    if ev.get("seq") is not None and cut_seq >= 0:
        try:
            return int(ev["seq"]) > cut_seq
        except (TypeError, ValueError):
            pass
    try:
        max_id = int(boundary.get("max_event_id") or 0)
    except (TypeError, ValueError):
        max_id = 0
    return _event_key(ev) > (cut_seq, max_id)


def collect_delta_events(store: Store, thread_id: str,
                         frontier: Optional[Dict[str, Any]] = None
                         ) -> List[Dict[str, Any]]:
    """Return canonical events after ``frontier`` in deterministic order.

    A session absent from the frontier was attached after checkpoint creation,
    so all of its events are new. A known session contributes only events whose
    ``(seq, id)`` key is after its stored boundary.
    """
    if frontier is None:
        _, _, meta = latest_checkpoint_state(store, thread_id)
        frontier = parse_frontier((meta or {}).get("frontier")) if meta else None
    frontier = parse_frontier(frontier)
    if frontier is None:
        return []

    known = frontier.get("sessions") or {}
    out: List[Dict[str, Any]] = []
    # Store membership order is the canonical WorkThread handoff order.
    for sid in store.thread_member_ids(thread_id):
        boundary = known.get(sid)
        rows = [dict(r) for r in store.q(
            "SELECT id, sid, ts, seq, kind, role, content, command, "
            "tool_output, tool_call_id, file_path, exit_code, origin "
            "FROM events WHERE sid=? "
            "ORDER BY (seq IS NULL) ASC, seq ASC, id ASC", (sid,))]
        if boundary is None:
            out.extend(rows)
            continue
        try:
            cut = (int(boundary.get("max_seq", -1)),
                   int(boundary.get("max_event_id", 0)))
        except (TypeError, ValueError):
            # Unknown boundary shape: treat the session as new rather than
            # silently dropping evidence.
            out.extend(rows)
            continue
        for ev in rows:
            if event_after_boundary(ev, boundary):
                out.append(ev)
    return out


def latest_delta_context(store: Store, thread_id: Optional[str]
                         ) -> Dict[str, Any]:
    """Resolve the latest usable delta baseline and its new events.

    Never guesses a frontier for a legacy R26 checkpoint. Missing or invalid
    frontiers are reported as an observable full-mode fallback.
    """
    info: Dict[str, Any] = {
        "available": False,
        "checkpoint_id": None,
        "state": None,
        "frontier": None,
        "events": [],
        "fallback_reason": "no_checkpoint",
    }
    if not thread_id:
        return info

    cid, state, meta = latest_checkpoint_state(store, thread_id)
    if not cid or state is None:
        return info

    info["checkpoint_id"] = cid
    info["state"] = state
    frontier = parse_frontier((meta or {}).get("frontier"))
    if frontier is None:
        info["fallback_reason"] = "legacy_checkpoint_without_frontier"
        return info

    info.update({
        "available": True,
        "frontier": frontier,
        "events": collect_delta_events(store, thread_id, frontier),
        "fallback_reason": None,
    })
    return info


def render_delta_section(events: List[Dict[str, Any]],
                         checkpoint_id: Optional[str] = None,
                         frontier: Optional[Dict[str, Any]] = None) -> str:
    """Render new indexed evidence with existing session/seq/digest provenance.

    ``frontier`` (optional) lets the renderer distinguish two kinds of entry
    that ``collect_delta_events`` returns in one canonical order:

    * events from a session absent from the frontier -- a session newly
      attached after checkpoint creation whose ENTIRE history is included by
      design (no silent drop). These are marked ``newly attached history``
      rather than presented as recent new work (R39 CE4).
    * events after the stored boundary of a known session -- genuinely new
      events since the checkpoint.

    Event count, order, content and ``event_ref`` provenance are unchanged.
    Without ``frontier`` the output is byte-identical to the pre-R39 renderer.
    """
    lines = ["## Changes Since Checkpoint", ""]
    lines.append("Base checkpoint: {0}".format(checkpoint_id or "none"))
    lines.append("")
    if not events:
        lines.extend(["No indexed events since checkpoint", ""])
        return "\n".join(lines)

    known = (frontier or {}).get("sessions") or {}
    for ev in events:
        raw = ev.get("content") or ev.get("command") or ev.get("file_path")
        text = " ".join(str(raw or "").split())[:300] or "(no body)"
        ref = event_ref(ev)
        tag = ""
        if frontier is not None and (ev.get("sid") or "?") not in known:
            tag = " [newly attached history: not new events after checkpoint]"
        lines.append(
            "- [{kind}] {text} [{sid}{ref} · event {eid}]{tag}".format(
                kind=ev.get("kind") or "event",
                text=text,
                sid=ev.get("sid") or "?",
                ref=ref,
                eid=ev.get("id") or "?",
                tag=tag))
    lines.append("")
    return "\n".join(lines)
