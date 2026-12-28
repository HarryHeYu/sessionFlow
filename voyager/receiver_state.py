"""Per-receiver independent delivery state and frontier deltas (R40.1 / R40.2).

Each target provider has its OWN delivery frontier on a WorkThread, AND each
native session of that provider has its OWN frontier.  Receiving an update in
Claude session c1 must never advance Claude session c3's frontier, Codex's,
Grok's or Antigravity's, and a reverse switch A -> B -> A must not re-dump
history that A already got *in the same native session*.

Stored in the existing ``meta`` KV table (no schema migration) under
``r401:receiver_delivery:<thread_id>`` as JSON ``{provider: record}``.  A
provider record may carry ``"sessions": {native_session_id: overlay}``; when a
native session id is known, its overlay is authoritative and never inherits
another session's frontier.

Honest boundaries (never conflated):
  * ``prepared_frontier``     : context bundle / payload compiled for this receiver.
  * ``delivered_frontier``    : context handed to a runtime delivery channel
                                (launch argv inline text, hook stdout, plugin
                                payload actually consumed).  A bundle file or
                                plugin cache written on disk NEVER advances it.
  * ``runtime_ack``           : ``hook_emitted`` when a hook run returned the
                                context for stdout emission, or
                                ``launch_argv_prepared`` for an argv payload
                                whose process launch/execution we do not observe.
  * ``model_consumption``     : ALWAYS ``"unknown"`` — no local hook/argv signal
                                proves the target model read or understood it.

R40.2 correctness fixes (red-first: tests/test_r402_correctness.py):
  * session-scoped frontier overlays (C1);
  * no body truncation before frontier advance (C4);
  * atomic BEGIN IMMEDIATE read-modify-write on the single meta row (C3);
  * plugin cache publish no longer claims delivered_frontier (C2).
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .delta import build_frontier, collect_delta_events, parse_frontier
from .util import event_ref

META_PREFIX = "r401:receiver_delivery:"
SESSION_OVERLAY_KEYS = (
    "prepared_frontier", "prepared_at", "delivered_frontier", "delivered_at",
    "delivery_count", "delivered_basis", "runtime_ack", "pending_delivery",
    "inline_delivered", "inline_target_session_id", "inline_consumed",
    "target_session_id", "emission_chain_id", "expect_stdout_emit",
)
DEFAULT_RECORD: Dict[str, Any] = {
    "prepared_frontier": None,
    "delivered_frontier": None,
    "pending_delivery": False,
    "inline_delivered": False,
    "delivery_count": 0,
    "model_consumption": "unknown",
    "runtime_ack": "none",
}


def _load_all(store: Any, thread_id: str) -> Dict[str, Any]:
    raw = store.meta_get(META_PREFIX + str(thread_id), None)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError):
        return {}


def _save_all(store: Any, thread_id: str, data: Dict[str, Any]) -> bool:
    return bool(store.meta_set(
        META_PREFIX + str(thread_id),
        json.dumps(data, ensure_ascii=False, sort_keys=True)))


def _mutate_all(store: Any, thread_id: str, mutate: Callable[[Dict[str, Any]], Any]) -> Any:
    """Atomically read-modify-write the single receiver-state meta row.

    ``BEGIN IMMEDIATE`` serialises concurrent writers across processes so two
    receivers updating the same WorkThread cannot clobber each other's records.
    When the caller already owns a transaction, we join it and leave commit to
    the caller (the UPDATE is still protected by that transaction's lock).
    """
    key = META_PREFIX + str(thread_id)
    con = store.con
    owns_txn = not con.in_transaction
    if owns_txn:
        con.execute("BEGIN IMMEDIATE")
    try:
        row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        try:
            data = json.loads(row[0]) if row and row[0] else {}
        except (TypeError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        result = mutate(data)
        con.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(data, ensure_ascii=False, sort_keys=True)))
        if owns_txn:
            con.commit()
        return result
    except Exception:
        if owns_txn:
            con.rollback()
        raise


def get_receiver_record(store: Any, thread_id: str, provider: str,
                        native_session_id: Optional[str] = None) -> Dict[str, Any]:
    """Return the receiver record for ``provider`` (and native session if known).

    A known ``native_session_id`` with no stored overlay returns a clean default
    record: an unknown native session NEVER inherits another session's frontier.
    """
    data = _load_all(store, thread_id)
    prov = data.get(provider)
    out: Dict[str, Any] = dict(DEFAULT_RECORD)
    if isinstance(prov, dict):
        out.update({k: v for k, v in prov.items() if k != "sessions"})
    if native_session_id:
        sessions = prov.get("sessions") if isinstance(prov, dict) else None
        overlay = sessions.get(str(native_session_id)) if isinstance(sessions, dict) else None
        if isinstance(overlay, dict):
            out.update({k: v for k, v in overlay.items() if k != "sessions"})
            # An unbound provider-level pending delivery prepared after this
            # session's last delivery is not shadowed by the session's stale
            # ``pending_delivery=False``.  ``_put_receiver_record`` clears the
            # provider flag atomically as soon as ANY native session claims it,
            # so only the first claiming session observes True.
            if prov.get("pending_delivery"):
                out["pending_delivery"] = True
        else:
            # No frontier for this native session: never inherit another
            # session's delivered_frontier.  An *unbound* pending hook delivery
            # (prepared before the native session existed) may still be claimed
            # by its first consumer, so carry only pending/delivery metadata.
            fresh = dict(DEFAULT_RECORD)
            for k in ("pending_delivery", "delivery_strategy", "delivery_channel",
                      "bundle_path", "prepared_frontier"):
                if k in out:
                    fresh[k] = out[k]
            return fresh
    out.pop("sessions", None)
    return out


def _put_receiver_record(store: Any, thread_id: str, provider: str,
                         rec: Dict[str, Any],
                         native_session_id: Optional[str] = None) -> Dict[str, Any]:
    rec["model_consumption"] = "unknown"
    # Never infer the session from a stale `target_session_id` inherited from
    # the provider record: an unbound preparation would hijack the previous
    # native session's overlay and wipe its delivered_frontier.
    sid = native_session_id

    def _mutate(data: Dict[str, Any]) -> None:
        prov = data.get(provider)
        if not isinstance(prov, dict):
            prov = {}
        sessions = prov.get("sessions")
        if not isinstance(sessions, dict):
            sessions = {}
        prov["sessions"] = sessions
        if sid:
            overlay = {k: rec.get(k) for k in SESSION_OVERLAY_KEYS if k in rec}
            sessions[str(sid)] = overlay
            # Provider-level metadata is shared, but another native session
            # must never inherit this session's delivered_frontier.
            for k in ("delivery_strategy", "delivery_channel", "bundle_path",
                      "prepared_frontier"):
                if k in rec:
                    prov[k] = rec[k]
            # Once a specific native session claims the unbound pending
            # delivery, no other native session may claim it too.
            prov["pending_delivery"] = False
        else:
            for k, v in rec.items():
                if k != "sessions":
                    prov[k] = v
        data[provider] = prov

    _mutate_all(store, thread_id, _mutate)
    return rec


def record_receiver_prepared(
    store: Any,
    thread_id: str,
    provider: str,
    *,
    strategy: str,
    channel: str,
    target_session_id: Optional[str] = None,
    inline_delivered: bool = False,
    bundle_path: Optional[str] = None,
    pending_delivery: bool = True,
    mark_delivered: bool = False,
    native_session_id: Optional[str] = None,
) -> Dict[str, Any]:
    sid = native_session_id or target_session_id
    rec = get_receiver_record(store, thread_id, provider, native_session_id=sid)
    snapshot = build_frontier(store, thread_id)
    now = time.time()
    rec.update({
        "prepared_frontier": snapshot,
        "prepared_at": now,
        "delivery_strategy": strategy,
        "delivery_channel": channel,
        "bundle_path": bundle_path,
        "pending_delivery": bool(pending_delivery),
        "inline_delivered": bool(inline_delivered),
        "inline_target_session_id": target_session_id if inline_delivered else None,
    })
    if target_session_id:
        rec["target_session_id"] = target_session_id
    if mark_delivered or inline_delivered:
        snapshot = dict(snapshot)
        snapshot["session_digest"] = _session_digests(store, thread_id, snapshot)
        rec["delivered_frontier"] = snapshot
        rec["delivered_at"] = now
        rec["delivery_count"] = int(rec.get("delivery_count") or 0) + 1
        rec["delivered_basis"] = ("launch_argv_inline" if inline_delivered
                                  else f"{channel}_payload_ready")
        rec["runtime_ack"] = ("launch_argv_prepared" if inline_delivered
                              else "published_pending_runtime_hook")
        if not inline_delivered:
            rec["pending_delivery"] = False
    _put_receiver_record(store, thread_id, provider, rec, native_session_id=sid)
    return rec


def mark_receiver_delivered(
    store: Any,
    thread_id: str,
    provider: str,
    *,
    channel: str = "hook",
    native_session_id: Optional[str] = None,
    frontier: Optional[Dict[str, Any]] = None,
    clear_pending: bool = True,
    runtime_ack: str = "hook_emitted",
    emission_chain_id: Optional[str] = None,
    expect_stdout_emit: Optional[bool] = None,
) -> Dict[str, Any]:
    rec = get_receiver_record(store, thread_id, provider, native_session_id=native_session_id)
    snap = dict(frontier if frontier is not None else build_frontier(store, thread_id))
    snap["session_digest"] = _session_digests(store, thread_id, snap)
    rec["delivered_frontier"] = snap
    if emission_chain_id is not None:
        rec["emission_chain_id"] = emission_chain_id
    if expect_stdout_emit is not None:
        rec["expect_stdout_emit"] = expect_stdout_emit
    rec["delivered_at"] = time.time()
    rec["delivery_count"] = int(rec.get("delivery_count") or 0) + 1
    rec["delivery_channel"] = channel
    rec["delivered_basis"] = "context_handed_to_runtime_channel"
    rec["runtime_ack"] = runtime_ack
    if native_session_id:
        rec["target_session_id"] = native_session_id
    if clear_pending:
        rec["pending_delivery"] = False
    _put_receiver_record(store, thread_id, provider, rec, native_session_id=native_session_id)
    return rec


def consume_inline_delivery(store: Any, thread_id: str, provider: str,
                            native_session_id: str) -> None:
    """Consume the one-shot launch-argv inline flag for this native session.

    Only the first SessionStart of that exact launch may skip context; later
    SessionStart callbacks (compact/resume/restart) must re-deliver.
    """
    rec = get_receiver_record(store, thread_id, provider,
                              native_session_id=native_session_id)
    rec["inline_consumed"] = True
    _put_receiver_record(store, thread_id, provider, rec,
                         native_session_id=native_session_id)


def clear_pending_delivery(store: Any, thread_id: str, provider: str,
                           native_session_id: Optional[str] = None) -> None:
    rec = get_receiver_record(store, thread_id, provider, native_session_id=native_session_id)
    rec["pending_delivery"] = False
    _put_receiver_record(store, thread_id, provider, rec, native_session_id=native_session_id)


def _thread_goal_and_members(store: Any, thread_id: str) -> tuple:
    trow = store.thread_get(thread_id)
    goal = None
    if trow is not None:
        goal = dict(trow).get("goal") or dict(trow).get("title")
    members = [m for m in store.thread_members(thread_id)
               if m["id"] in store.thread_member_ids(thread_id)]
    return goal, members


def _render_full(store: Any, thread_id: str, goal: Optional[str]) -> str:
    lines = [
        "## Voyager Continuation (Full — first delivery to this receiver)",
        "",
        f"Goal: {goal or '(unspecified)'}",
        f"Thread: {thread_id}",
        "",
        "### Indexed evidence",
    ]
    for sid in store.thread_member_ids(thread_id):
        # event_ref() needs every event column (tool_output, exit_code, ...);
        # a partial SELECT silently raises KeyError when rendering references.
        rows = store.q(
            "SELECT * FROM events WHERE sid=? "
            "ORDER BY (seq IS NULL) ASC, seq ASC, id ASC",
            (sid,))
        for r in rows:
            ev = dict(r)
            raw = ev.get("content") or ev.get("command") or ev.get("file_path") or ""
            # R40.2/C4: never truncate an event body while advancing the
            # frontier; partial rendering is a silent omission of key history.
            lines.append(f"- [{ev.get('kind')}] {raw} [{ev.get('sid')}{event_ref(ev)}]")
    return "\n".join(lines)


def _render_delta(thread_id: str, goal: Optional[str],
                  events: List[Dict[str, Any]], base: Dict[str, Any]) -> str:
    known = (base or {}).get("sessions") or {}
    lines = [
        "## Voyager Continuation Delta (new since THIS receiver's last delivery)",
        "",
        f"Goal: {goal or '(unspecified)'}",
        f"Thread: {thread_id}",
        f"New events delivered: {len(events)} (history this receiver already received is omitted)",
        "",
        "### New / not-yet-delivered evidence",
    ]
    for ev in events:
        raw = ev.get("content") or ev.get("command") or ev.get("file_path") or ""
        tag = " [newly attached session history]" if (ev.get("sid") or "") not in known else ""
        lines.append(
            f"- [{ev.get('kind')}] {raw} [{ev.get('sid')}{event_ref(ev)}]{tag}")
    return "\n".join(lines)


def _utf16_len(text: str) -> int:
    if text.isascii():
        return len(text)
    return len(text) + sum(1 for ch in text if ord(ch) > 0xFFFF)


def _session_digests(store: Any, thread_id: str,
                     frontier: Dict[str, Any]) -> Dict[str, str]:
    """Content digest of the delivered event prefix per member session.

    Only events inside ``frontier`` boundaries are hashed, so appending new
    events does not invalidate a delta baseline, whereas amending an
    already-delivered event's content forces a Full re-delivery.

    R41/C6: hashes stable logical/content fields only — never ``events.id``
    (rowid changes on non-Codex full-replace re-indexing) and never ``ts`` (a
    re-parser may recompute timestamps without changing the evidence text).
    """
    from .delta import event_after_boundary
    out: Dict[str, str] = {}
    known = (frontier.get("sessions") or {})
    # Hash ONLY sessions that belonged to this frontier.  A session attached
    # after delivery is new delta material, not a tamper of delivered history.
    for sid in sorted(known):
        h = hashlib.sha256()
        boundary = known.get(sid)
        if isinstance(boundary, dict):
            rows = store.q(
                "SELECT id, seq, kind, role, content, command, tool_output, "
                "tool_call_id, exit_code FROM events "
                "WHERE sid=? ORDER BY (seq IS NULL) ASC, seq ASC, id ASC", (sid,))
            cut_seq = boundary.get("max_seq", -1)
            for r in rows:
                d = dict(r)
                # event_after_boundary tests "after"; invert to select prefix.
                if not event_after_boundary(d, boundary):
                    h.update(json.dumps([
                        d.get("seq"), d.get("kind"), d.get("role"),
                        d.get("content"), d.get("command"),
                        d.get("tool_output"), d.get("tool_call_id"),
                        d.get("exit_code"),
                    ], ensure_ascii=False, default=str).encode("utf-8"))
                    h.update(b"\n")
        out[sid] = h.hexdigest()
    return out


def _fit_delivery_to_budget(store: Any, thread_id: str, goal: Optional[str],
                            base: Optional[Dict[str, Any]], mode: str,
                            max_chars: int) -> tuple:
    """Return ``(context, frontier, event_count)`` fitting ``max_chars``.

    Events are taken as an unbroken prefix per member session and the walk stops
    globally at the first event that would overflow the budget. Because events
    of each session are visited in ascending ``(seq, id)`` order, advancing each
    included session's frontier to its last included event can NEVER skip an
    omitted event — every omitted event remains strictly after the new frontier.
    """
    member_ids = list(store.thread_member_ids(thread_id))
    known = (base or {}).get("sessions") or {}
    if mode == "full":
        by_sid: Dict[str, List[Dict[str, Any]]] = {}
        for sid in member_ids:
            by_sid[sid] = [dict(r) for r in store.q(
                "SELECT id, sid, ts, seq, kind, role, content, command, "
                "tool_output, tool_call_id, file_path, exit_code "
                "FROM events WHERE sid=? ORDER BY (seq IS NULL) ASC, seq ASC, id ASC",
                (sid,))]
        lines = [
            "## Voyager Continuation (Full — first delivery to this receiver)",
            "",
            f"Goal: {goal or '(unspecified)'}",
            f"Thread: {thread_id}",
            "",
            "### Indexed evidence",
        ]
        count_idx = None
    else:
        evs = collect_delta_events(store, thread_id, frontier=base)
        by_sid = {sid: [] for sid in member_ids}
        for ev in evs:
            by_sid.setdefault(ev.get("sid") or "", []).append(ev)
        lines = [
            "## Voyager Continuation Delta (new since THIS receiver's last delivery)",
            "",
            f"Goal: {goal or '(unspecified)'}",
            f"Thread: {thread_id}",
            "New events delivered: 0 (history this receiver already received is omitted)",
            "",
            "### New / not-yet-delivered evidence",
        ]
        count_idx = 4

    # Leave headroom for the final count line and event reference suffixes.
    hard_budget = max(0, int(max_chars) - 128)
    kept_by_sid: Dict[str, List[Dict[str, Any]]] = {}
    n_kept = 0
    overflowed = False
    for sid in member_ids:
        for ev in by_sid.get(sid, []):
            raw = ev.get("content") or ev.get("command") or ev.get("file_path") or ""
            tag = (" [newly attached session history]"
                   if (mode == "delta" and (ev.get("sid") or "") not in known) else "")
            line = f"- [{ev.get('kind')}] {raw} [{ev.get('sid')}{event_ref(ev)}]{tag}"
            candidate = "\n".join(lines + [line])
            if _utf16_len(candidate) > hard_budget:
                overflowed = True
                break
            lines.append(line)
            kept_by_sid.setdefault(sid, []).append(ev)
            n_kept += 1
        if overflowed:
            break

    if count_idx is not None:
        lines[count_idx] = (
            f"New events delivered: {n_kept} "
            "(history this receiver already received is omitted)")

    if n_kept == 0:
        return None, base, 0

    if base is None:
        partial_sessions: Dict[str, Any] = {}
    else:
        partial_sessions = {
            k: dict(v) for k, v in ((base.get("sessions") or {}).items())
            if isinstance(v, dict)
        }
    for sid, kept in kept_by_sid.items():
        last_ev = kept[-1]
        partial_sessions[sid] = {
            "max_seq": int(last_ev["seq"]) if last_ev.get("seq") is not None else -1,
            "max_event_id": int(last_ev.get("id") or 0),
            "max_ts": float(last_ev["ts"]) if last_ev.get("ts") is not None else None,
        }
    partial: Dict[str, Any] = {
        "version": base.get("version", 1) if base else 1,
        "sessions": partial_sessions,
        "thread_events": dict(base.get("thread_events") or {}) if base else {},
    }
    partial["session_digest"] = _session_digests(store, thread_id, partial)
    ctx = "\n".join(lines)
    if _utf16_len(ctx) > max_chars:
        # Pathological single oversized header/event_ref line: refuse to emit
        # something that cannot fit rather than advance an unproven frontier.
        return None, base, 0
    return ctx, partial, n_kept


def compute_receiver_delivery(
    store: Any,
    thread_id: str,
    provider: str,
    *,
    full_text: Optional[str] = None,
    native_session_id: Optional[str] = None,
    max_chars: Optional[int] = None,
) -> Dict[str, Any]:
    """Compute (without mutating) what ``provider`` still needs for ``thread_id``.

    When ``max_chars`` is given, the returned ``context`` is guaranteed to fit
    within ``max_chars`` UTF-16 units AND ``frontier`` only covers events whose
    lines are actually present in that ``context`` (``emitted_frontier``).
    """
    rec = get_receiver_record(store, thread_id, provider, native_session_id=native_session_id)
    base = parse_frontier(rec.get("delivered_frontier"))
    # Snapshot first: anything appended after this snapshot has a higher
    # (seq, id) than the snapshot's boundary and is never skipped by advancing
    # to this snapshot after delivery.
    snapshot = build_frontier(store, thread_id)
    digests = _session_digests(store, thread_id, snapshot)
    snapshot["session_digest"] = digests
    goal, _ = _thread_goal_and_members(store, thread_id)

    if base is None:
        if full_text is not None:
            # Caller supplied opaque text: we cannot map an interior cut to an
            # exact event boundary, so never advance past it blindly.
            return {
                "mode": "full", "context": full_text, "frontier": snapshot,
                "base_frontier": None, "event_count": None,
                "model_consumption": "unknown",
            }
        ctx = _render_full(store, thread_id, goal)
        if max_chars is None or _utf16_len(ctx) <= max_chars:
            return {
                "mode": "full", "context": ctx, "frontier": snapshot,
                "base_frontier": None, "event_count": None,
                "model_consumption": "unknown",
            }
        bctx, bfront, _ = _fit_delivery_to_budget(
            store, thread_id, goal, None, "full", max_chars)
        return {
            "mode": "full", "context": bctx, "frontier": bfront or snapshot,
            "base_frontier": None, "event_count": None,
            "budget_limited": bctx is not None,
            "model_consumption": "unknown",
        }
    base_dig = base.get("session_digest")
    if isinstance(base_dig, dict) and base_dig != _session_digests(store, thread_id, base):
        ctx = full_text if full_text is not None else _render_full(store, thread_id, goal)
        if max_chars is not None and full_text is None and _utf16_len(ctx) > max_chars:
            bctx, bfront, _ = _fit_delivery_to_budget(
                store, thread_id, goal, None, "full", max_chars)
            return {
                "mode": "full", "context": bctx, "frontier": bfront or snapshot,
                "base_frontier": base, "event_count": None,
                "budget_limited": bctx is not None,
                "model_consumption": "unknown",
            }
        return {
            "mode": "full", "context": ctx, "frontier": snapshot,
            "base_frontier": base, "event_count": None,
            "model_consumption": "unknown",
        }
    events = collect_delta_events(store, thread_id, frontier=base)
    if not events:
        return {
            "mode": "already_delivered", "context": None, "frontier": snapshot,
            "base_frontier": base, "event_count": 0,
            "model_consumption": "unknown",
        }
    ctx = _render_delta(thread_id, goal, events, base)
    if max_chars is not None and _utf16_len(ctx) > max_chars:
        bctx, bfront, bcount = _fit_delivery_to_budget(
            store, thread_id, goal, base, "delta", max_chars)
        return {
            "mode": "delta", "context": bctx, "frontier": bfront or base,
            "base_frontier": base, "event_count": bcount,
            "budget_limited": True, "remaining_undelivered": max(0, len(events) - bcount),
            "model_consumption": "unknown",
        }
    return {
        "mode": "delta", "context": ctx, "frontier": snapshot,
        "base_frontier": base, "event_count": len(events),
        "model_consumption": "unknown",
    }
