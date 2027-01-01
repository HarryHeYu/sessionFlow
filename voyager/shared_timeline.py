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
* Two event identities are deliberately separate (R47.1):

  * ``entry_id`` is the **unique identity within one current projection**,
    used by the UI as a render/pagination key.  It includes the SQLite
    ``events.id`` (``row_id``) so two genuinely distinct rows can never
    collapse onto the same DOM key, even when their ``seq`` and content
    are identical.
  * ``logical_event_id`` is the **content-addressed logical identity** that
    stays stable across re-indexing (when ``events.id`` changes) and
    distinguishes events that share a ``seq`` but differ in content or
    occurrence.  ``content_version`` is the content digest.
  * Real data falsified the global ``(session_id, seq)`` uniqueness
    assumption: duplicate ``seq`` rows are *never* deduplicated.  Colliding
    rows keep every event, gain ``seq_collision=True`` plus
    ``occurrence``/``occurrence_total``, and receive a content-and-occurrence
    qualified ``logical_event_id``.  Non-colliding rows keep the legacy
    ``<session_id>:<seq>`` format for API compatibility.
"""
from __future__ import annotations

import base64
import hashlib
import json
from typing import Any, Dict, List, Optional

from .util import event_digest, event_ref

DEFAULT_LIMIT = 100
MAX_LIMIT = 500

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


def _type_rank(entry_type: str) -> int:
    return {"switch_boundary": 0, "history_gap": 1,
            "switch_failed": 2}.get(entry_type, 3)


def _sort_key(e: Dict[str, Any]) -> tuple:
    ts = e.get("ts")
    seq = e.get("seq")
    return (
        float(ts) if ts is not None else -1.0,
        _type_rank(e["entry_type"]),
        str(e.get("session_id") or ""),
        int(seq) if seq is not None else -1,
        int(e.get("row_id") or 0),
        str(e.get("entry_id") or e["logical_event_id"]),
    )


def _assign_entry_identities(entries: List[Dict[str, Any]]) -> None:
    """Give every projected entry a unique render key and a stable logical key.

    ``(session_id, seq)`` is NOT globally unique in real provider histories.
    Counting colliding ``seq`` groups among the emitted raw rows and qualifying
    their logical ids with occurrence + content digest preserves every event
    while keeping re-indexed (row_id-changed) contents stable.
    """
    counts: Dict[tuple, int] = {}
    for e in entries:
        if e["entry_type"] == "raw_event" and e.get("seq") is not None:
            key = (e.get("session_id"), int(e["seq"]))
            counts[key] = counts.get(key, 0) + 1
    seen: Dict[tuple, int] = {}
    used_ids: set = set()
    for e in entries:
        logical = e["logical_event_id"]
        if e["entry_type"] == "raw_event" and e.get("seq") is not None:
            key = (e.get("session_id"), int(e["seq"]))
            total = counts.get(key, 1)
            occ = seen.get(key, 0) + 1
            seen[key] = occ
            e["seq_collision"] = total > 1
            e["occurrence"] = occ
            e["occurrence_total"] = total
            if total > 1:
                digest = (e.get("content_version") or "")[:8]
                logical = "%s:%s#%s:%s" % (
                    e.get("session_id"), e["seq"], occ, digest)
                e["logical_event_id"] = logical
            e["entry_id"] = "%s:row:%s" % (logical, e.get("row_id"))
        else:
            e["seq_collision"] = False
            e["occurrence"] = 1
            e["occurrence_total"] = 1
            e["entry_id"] = logical
        unique = e["entry_id"]
        suffix = 2
        while unique in used_ids:
            unique = "%s#dup%s" % (e["entry_id"], suffix)
            suffix += 1
        e["entry_id"] = unique
        used_ids.add(unique)


def _entry_fingerprint(e: Dict[str, Any]) -> str:
    # Deliberately excludes row_id / entry_id: a pure re-index that keeps
    # content, order and timestamps must not invalidate a tail cursor.
    payload = [e["logical_event_id"], e.get("entry_type"),
               e.get("session_id"), e.get("seq"), e.get("ts"),
               e.get("content_version"), e.get("branch"),
               e.get("availability"), e.get("seq_collision"),
               e.get("occurrence"), e.get("occurrence_total")]
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


def _prefix_hash(entries: List[Dict[str, Any]], upto_key: tuple) -> str:
    h = hashlib.sha256()
    for e in entries:
        if _sort_key(e) > upto_key:
            break
        h.update(_entry_fingerprint(e).encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def _encode_cursor(after_key: tuple, prefix_hash: str) -> str:
    raw = json.dumps({"v": 1, "k": list(after_key), "h": prefix_hash},
                     separators=(",", ":"), ensure_ascii=True)
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def _decode_cursor(token: str) -> Optional[tuple]:
    if not isinstance(token, str) or not token.strip():
        return None
    try:
        pad = "=" * (-len(token) % 4)
        raw = base64.urlsafe_b64decode(token + pad).decode("utf-8")
        obj = json.loads(raw)
        if not isinstance(obj, dict) or obj.get("v") != 1:
            return None
        k = obj.get("k")
        h = obj.get("h")
        if not isinstance(k, list) or len(k) != 6:
            return None
        if not isinstance(h, str) or len(h) != 64:
            return None
        key = (float(k[0]), int(k[1]), str(k[2]), int(k[3]),
               int(k[4]), str(k[5]))
        return key, h
    except (TypeError, ValueError, KeyError):
        return None


def build_shared_timeline(
    store: Any,
    thread_id: str,
    *,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    cursor: str = "",
    include_tools: bool = True,
    include_system: bool = True,
) -> Dict[str, Any]:
    """Return one WorkThread's bounded, stably ordered raw history projection.

    Pagination contracts:

    * ``cursor`` (opaque token from ``next_cursor``) is consistent for a
      growing tail: appends after the cursor keep the prefix hash unchanged and
      the next page continues with no duplicate or gap.
    * If history at or before the cursor is inserted, rewritten, deleted or
      re-indexed with different content/timestamps, the call returns
      ``error="stale_cursor"`` with ``stale=True`` / ``refresh_required=True``
      instead of silently serving a shifted page.
    * ``offset`` remains supported for compatibility but has no cross-call
      consistency guarantee on a concurrently changing thread.
    * Every currently indexed event is reachable by bounded pages; nothing is
      truncated at a fixed total, and each page is capped at ``MAX_LIMIT``.
    """
    thread = store.thread_get(thread_id)
    if thread is None:
        return {"error": "no such WorkThread: %s" % thread_id}

    limit = _clamp(limit, DEFAULT_LIMIT, MAX_LIMIT)
    if limit == 0:
        limit = DEFAULT_LIMIT
    try:
        offset_n = max(0, int(offset))
    except (TypeError, ValueError):
        offset_n = 0
    cursor = cursor.strip() if isinstance(cursor, str) else ""
    if cursor and offset_n:
        return {"error": "invalid_request", "thread_id": thread_id,
                "message": "cursor and offset are mutually exclusive"}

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

    # Resolve unique projection keys and collision-qualified logical keys
    # before sorting: `_sort_key` uses `entry_id` as its final tie-breaker.
    _assign_entry_identities(entries)
    # Deterministic presentation order: thread order, then per-session seq/row,
    # with boundary/gap markers anchored at their session's first position.
    entries.sort(key=_sort_key)

    total = len(entries)
    offset_out = offset_n
    if cursor:
        parsed = _decode_cursor(cursor)
        if parsed is None:
            return {
                "error": "invalid_cursor",
                "thread_id": thread_id,
                "message": "cursor is not a valid pagination token; "
                           "restart without a cursor",
            }
        after_key, want_hash = parsed
        if _prefix_hash(entries, after_key) != want_hash:
            return {
                "error": "stale_cursor",
                "stale": True,
                "refresh_required": True,
                "thread_id": thread_id,
                "total": total,
                "message": "history changed before this cursor "
                           "(insert, rewrite, delete or re-index); "
                           "restart without a cursor",
            }
        remaining = [e for e in entries if _sort_key(e) > after_key]
        page = remaining[:limit]
        has_more = len(remaining) > limit
        offset_out = None
    else:
        page = entries[offset_n:offset_n + limit]
        has_more = offset_n + len(page) < total
    next_cursor = None
    if has_more and page:
        last_key = _sort_key(page[-1])
        next_cursor = _encode_cursor(last_key, _prefix_hash(entries, last_key))
    return {
        "thread_id": thread_id,
        "title": thread["title"],
        "goal": thread["goal"],
        "repo_root": thread["repo_root"],
        "status": thread["status"],
        "total": total,
        "returned": len(page),
        "limit": limit,
        "offset": offset_out,
        "cursor": cursor or None,
        "next_cursor": next_cursor,
        "has_more": has_more,
        "truncated": has_more,
        "entries_capped": False,
        "session_count": len(sessions),
        "sessions": sessions,
        "switches": switches,
        "failed_switches": failures,
        "entries": page,
        "contract": {
            "entry_id": "unique key within this projection (includes row_id; use for render keys)",
            "logical_event_id": "<session_id>:<seq> for unique rows; "
                                "<session_id>:<seq>#<occurrence>:<digest8> "
                                "for duplicate seq rows; stable across re-index",
            "seq_collision": "true when >1 emitted raw row shares (session_id, seq)",
            "duplicate_policy": "no deduplication; every indexed row is emitted",
            "content_version": "event_digest(kind,content,command,tool_output,tool_call_id,exit_code)",
            "presentation_order": "session attach order + seq; NOT a causality claim",
            "raw_chat": "only entry_type=raw_event with is_raw_chat=true",
            "continuation_included": False,
            "pagination": "cursor is stable for tail append and returns "
                          "stale_cursor/refresh_required when history at or "
                          "before the cursor changes; offset is kept for "
                          "compatibility but is only stable on static history",
        },
    }
