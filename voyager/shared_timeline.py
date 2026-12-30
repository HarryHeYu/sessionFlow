"""R46.1 — unified read-only Shared Timeline over one WorkThread.

A WorkThread is the shared logical conversation identity.  Its Native Sessions
remain distinct provider-owned chats: this module projects their *canonical
raw indexed events* into one bounded, stably paginated timeline with explicit
switch boundaries, provenance and content versions.

Boundaries (deliberate):

* Never reads ``events`` for writing, never creates a Project/WorkThread or
  changes membership.
* Never presents a Continuation Bundle, checkpoint summary or hook injection
  as raw chat.  System/bootstrap/hook injections are emitted with
  ``entry_type="system_injection"`` and ``is_raw_chat=False``.
* Member order (``thread_sessions.ord``) is a deterministic presentation
  order, NOT a claim of causality.  A consecutive pair joined by an append-only
  ``SWITCH_CONFIRMED`` fact is marked ``sequential``; all other joins are
  marked ``parallel`` with ``causal_order_claimed=False``.
* Logical event identity is ``(session_id, seq)``; ``content_version`` is the
  content digest.  Re-indexing may change SQLite ``events.id`` without
  changing the logical event; a rewrite at the same ``seq`` keeps the logical
  identity and changes the content version.  Neither is silently treated as a
  new chat message.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from .util import event_digest, event_ref

DEFAULT_LIMIT = 100
MAX_LIMIT = 500
MAX_TOTAL_ENTRIES = 20000

RAW_CHAT_KINDS = frozenset({"user", "assistant"})
TOOL_KINDS = frozenset({"tool_call", "tool_result"})
INJECTION_ORIGINS = frozenset({"hook_injection", "provider_bootstrap"})


def _clamp(value: Any, default: int, maximum: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, min(maximum, n))


def _confirmed_switches(store: Any, thread_id: str) -> List[Dict[str, Any]]:
    """Durable confirmed switch boundaries from the append-only log."""
    try:
        rows = store.q(
            "SELECT id, ts, provider, session_id, detail_json "
            "FROM thread_events WHERE thread_id=? AND kind='SWITCH_CONFIRMED' "
            "ORDER BY ts, id", (thread_id,))
    except Exception:
        return []
    out = []
    for r in rows:
        try:
            detail = json.loads(r["detail_json"] or "{}")
        except (TypeError, ValueError):
            detail = {}
        if not isinstance(detail, dict):
            detail = {}
        out.append({
            "log_id": r["id"],
            "ts": r["ts"],
            "from_provider": detail.get("from"),
            "to_provider": r["provider"] or detail.get("to"),
            "source_session": detail.get("source_session"),
            "target_session": r["session_id"] or detail.get("target_session"),
            "stage": "switch_confirmed",
            "slot_id": detail.get("slot_id"),
        })
    return out


def _failed_switches(store: Any, thread_id: str) -> List[Dict[str, Any]]:
    """Explicitly failed/stale/cancelled switch requests (never a success)."""
    try:
        rows = store.q(
            "SELECT id, provider, created_at, status, resolved_at "
            "FROM thread_pending_sessions WHERE thread_id=? "
            "AND status IN ('stale','failed','cancelled') ORDER BY created_at, id",
            (thread_id,))
    except Exception:
        return []
    return [{"slot_id": r["id"], "to_provider": r["provider"],
             "ts": r["resolved_at"] or r["created_at"],
             "status": r["status"], "stage": "switch_failed"} for r in rows]


def _version(kind: Any, content: Any, command: Any, tool_output: Any,
             tool_call_id: Any, exit_code: Any) -> str:
    return event_digest(kind, content, command, tool_output,
                        tool_call_id, exit_code)


def build_shared_timeline(
    store: Any,
    thread_id: str,
    *,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    include_tools: bool = True,
    include_system: bool = True,
) -> Dict[str, Any]:
    """Return one WorkThread's bounded, stably ordered raw history projection."""
    thread = store.thread_get(thread_id)
    if thread is None:
        return {"error": "no such WorkThread: %s" % thread_id}

    limit = _clamp(limit, DEFAULT_LIMIT, MAX_LIMIT)
    offset = _clamp(offset, 0, MAX_TOTAL_ENTRIES)
    if limit == 0:
        limit = DEFAULT_LIMIT

    switches = _confirmed_switches(store, thread_id)
    failures = _failed_switches(store, thread_id)
    switch_by_target: Dict[str, Dict[str, Any]] = {}
    for sw in switches:
        if sw["target_session"]:
            switch_by_target.setdefault(sw["target_session"], sw)

    member_rows = list(store.q(
        "SELECT ts.session_id, ts.ord, ts.attached_at, "
        "s.provider, s.native_id, s.title, s.source_state, "
        "s.message_count, s.started_at, s.updated_at "
        "FROM thread_sessions ts LEFT JOIN sessions s ON s.id=ts.session_id "
        "WHERE ts.thread_id=? ORDER BY ts.ord, ts.session_id", (thread_id,)))

    entries: List[Dict[str, Any]] = []
    sessions: List[Dict[str, Any]] = []
    prev_session: Optional[Dict[str, Any]] = None
    for idx, m in enumerate(member_rows):
        sid = m["session_id"]
        provider = m["provider"] or sid.split(":", 1)[0]
        native_id = m["native_id"] or (sid.split(":", 1)[1]
                                       if ":" in sid else sid)
        sw = switch_by_target.get(sid)
        # A confirmed switch is the only basis for claiming sequential
        # causality between two native sessions.  Overlapping time windows
        # also force the parallel label.
        overlap = False
        if prev_session is not None and prev_session["last_ts"] and m["started_at"]:
            overlap = (float(prev_session["first_ts"] or 0)
                       <= float(m["started_at"])
                       <= float(prev_session["last_ts"]))
        if sw is None:
            branch = "independent" if idx == 0 else "parallel"
            causal = False
        elif overlap:
            branch = "parallel"
            causal = False
        else:
            branch = "sequential"
            causal = True

        availability = {
            "ACTIVE_SOURCE": "raw",
            "SOURCE_MISSING": "retained_no_source",
            "ARCHIVED_CANONICAL": "archived",
        }.get(m["source_state"] or "ACTIVE_SOURCE", "raw")

        if sw is not None:
            entries.append({
                "entry_type": "switch_boundary",
                "logical_event_id": "switch:%s" % sw["log_id"],
                "ts": sw["ts"],
                "session_id": sid,
                "provider": sw["to_provider"] or provider,
                "native_session_id": native_id,
                "from_provider": sw["from_provider"],
                "to_provider": sw["to_provider"] or provider,
                "source_session": sw["source_session"],
                "target_session": sid,
                "stage": "switch_confirmed",
                "slot_id": sw["slot_id"],
                "causal_order_claimed": causal,
            })

        if m["provider"] is None:
            entries.append({
                "entry_type": "history_gap",
                "logical_event_id": "gap:pruned:%s" % sid,
                "ts": m["attached_at"],
                "session_id": sid,
                "provider": provider,
                "native_session_id": native_id,
                "status": "session_pruned",
                "detail": "member session no longer in index",
                "causal_order_claimed": False,
            })
            sessions.append({
                "session_id": sid, "provider": provider,
                "native_session_id": native_id, "title": None,
                "source_state": "SOURCE_MISSING", "availability": "retained_no_source",
                "event_count": 0, "expected_messages": None,
                "first_ts": None, "last_ts": None, "ord": m["ord"],
                "branch": branch, "causal_order_claimed": False,
                "switch_boundary": sw,
            })
            prev_session = None
            continue

        rows = list(store.q(
            "SELECT id, sid, ts, seq, kind, role, content, tool_name, "
            "tool_call_id, tool_input, tool_output, command, exit_code, "
            "file_path, origin FROM events WHERE sid=? "
            "ORDER BY (seq IS NULL) ASC, seq ASC, id ASC", (sid,)))
        first_ts = rows[0]["ts"] if rows else None
        last_ts = rows[-1]["ts"] if rows else None
        sessions.append({
            "session_id": sid, "provider": provider,
            "native_session_id": native_id, "title": m["title"],
            "source_state": m["source_state"] or "ACTIVE_SOURCE",
            "availability": availability,
            "event_count": len(rows), "expected_messages": m["message_count"],
            "first_ts": first_ts, "last_ts": last_ts, "ord": m["ord"],
            "branch": branch, "causal_order_claimed": causal,
            "switch_boundary": sw,
        })

        for ev in rows:
            kind = ev["kind"]
            origin = ev["origin"]
            if not include_tools and kind in TOOL_KINDS:
                continue
            is_injection = (origin in INJECTION_ORIGINS
                            or kind in ("meta", "snapshot"))
            if is_injection and not include_system:
                continue
            version = _version(kind, ev["content"], ev["command"],
                               ev["tool_output"], ev["tool_call_id"],
                               ev["exit_code"])
            dig = version[:8]
            seq = ev["seq"]
            logical_id = "%s:%s" % (sid, seq) if seq is not None else \
                "%s:row:%s" % (sid, ev["id"])
            entries.append({
                "entry_type": "system_injection" if is_injection else "raw_event",
                "is_raw_chat": bool(kind in RAW_CHAT_KINDS and not is_injection),
                "logical_event_id": logical_id,
                "row_id": ev["id"],
                "session_id": sid,
                "provider": provider,
                "native_session_id": native_id,
                "seq": seq,
                "ts": ev["ts"],
                "kind": kind,
                "role": ev["role"],
                "origin": origin,
                "content_version": version,
                "event_ref": event_ref(ev),
                "event_digest": dig,
                "digest": dig,
                "content": ev["content"],
                "tool_name": ev["tool_name"],
                "tool_call_id": ev["tool_call_id"],
                "command": ev["command"],
                "tool_output": ev["tool_output"],
                "exit_code": ev["exit_code"],
                "file_path": ev["file_path"],
                "availability": availability,
                "branch": branch,
                "causal_order_claimed": causal,
            })

        # Provider compaction/reindex can shrink the event set relative to the
        # session's recorded message_count.  Report the gap, never invent rows.
        expected = m["message_count"]
        if expected and len(rows) < expected:
            entries.append({
                "entry_type": "history_gap",
                "logical_event_id": "gap:compacted:%s" % sid,
                "ts": last_ts or m["updated_at"],
                "session_id": sid,
                "provider": provider,
                "native_session_id": native_id,
                "status": "history_compacted_or_missing",
                "expected_messages": expected,
                "indexed_events": len(rows),
                "detail": "provider history rewritten/compacted or unavailable",
                "causal_order_claimed": False,
            })
        prev_session = {
            "first_ts": first_ts, "last_ts": last_ts,
        }

    for f in failures:
        entries.append({
            "entry_type": "switch_failed",
            "logical_event_id": "switch-failed:%s" % f["slot_id"],
            "ts": f["ts"],
            "provider": f["to_provider"],
            "status": f["status"],
            "stage": "switch_failed",
            "causal_order_claimed": False,
        })

    # Deterministic presentation order: thread order, then per-session seq/row,
    # with boundary/gap markers anchored at their session's first position.
    entries.sort(key=lambda e: (
        e.get("ts") if e.get("ts") is not None else -1.0,
        0 if e["entry_type"] == "switch_boundary" else
        1 if e["entry_type"] == "history_gap" else
        2 if e["entry_type"] == "switch_failed" else 3,
        e.get("session_id") or "",
        e.get("seq") if e.get("seq") is not None else -1,
        e.get("row_id") or 0,
        e["logical_event_id"],
    ))

    total = len(entries)
    capped = total > MAX_TOTAL_ENTRIES
    if capped:
        entries = entries[:MAX_TOTAL_ENTRIES]
        total = len(entries)
    page = entries[offset:offset + limit]
    return {
        "thread_id": thread_id,
        "title": thread["title"],
        "goal": thread["goal"],
        "repo_root": thread["repo_root"],
        "status": thread["status"],
        "total": total,
        "returned": len(page),
        "limit": limit,
        "offset": offset,
        "truncated": capped or (offset + len(page) < total),
        "entries_capped": capped,
        "session_count": len(sessions),
        "sessions": sessions,
        "switches": switches,
        "failed_switches": failures,
        "entries": page,
        "contract": {
            "logical_event_id": "<session_id>:<seq>",
            "content_version": "event_digest(kind,content,command,tool_output,tool_call_id,exit_code)",
            "presentation_order": "session attach order + seq; NOT a causality claim",
            "raw_chat": "only entry_type=raw_event with is_raw_chat=true",
            "continuation_included": False,
        },
    }
