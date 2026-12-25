"""Per-receiver independent delivery state and frontier deltas (R40.1 Phase H).

Each target provider has its OWN delivery frontier on a WorkThread.  Receiving
an update in Claude must never advance Codex's, Grok's or Antigravity's frontier,
and a reverse switch A -> B -> A must not re-dump history that A already got.

Stored in the existing ``meta`` KV table (no schema migration) under
``r401:receiver_delivery:<thread_id>`` as JSON ``{provider: record}``.

Honest boundaries (never conflated):
  * ``prepared_frontier``     : context bundle / payload compiled for this receiver.
  * ``delivered_frontier``    : context handed to a runtime delivery channel
                                (launch argv inline text, hook stdout, plugin
                                payload cache).  A bundle file on disk alone
                                never advances ``delivered_frontier``.
  * ``runtime_ack``           : ``hook_emitted`` when a hook run returned the
                                context for stdout emission, or
                                ``launch_argv_prepared`` for an argv payload
                                whose process launch/execution we do not observe.
  * ``model_consumption``     : ALWAYS ``"unknown"`` — no local hook/argv signal
                                proves the target model read or understood it.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .delta import build_frontier, collect_delta_events, parse_frontier
from .util import event_ref

META_PREFIX = "r401:receiver_delivery:"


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


def get_receiver_record(store: Any, thread_id: str, provider: str) -> Dict[str, Any]:
    rec = _load_all(store, thread_id).get(provider)
    out: Dict[str, Any] = {
        "prepared_frontier": None,
        "delivered_frontier": None,
        "pending_delivery": False,
        "inline_delivered": False,
        "delivery_count": 0,
        "model_consumption": "unknown",
        "runtime_ack": "none",
    }
    if isinstance(rec, dict):
        out.update(rec)
    return out


def _put_receiver_record(store: Any, thread_id: str, provider: str,
                        rec: Dict[str, Any]) -> Dict[str, Any]:
    all_recs = _load_all(store, thread_id)
    rec["model_consumption"] = "unknown"
    all_recs[provider] = rec
    _save_all(store, thread_id, all_recs)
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
) -> Dict[str, Any]:
    rec = get_receiver_record(store, thread_id, provider)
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
        rec["delivered_frontier"] = snapshot
        rec["delivered_at"] = now
        rec["delivery_count"] = int(rec.get("delivery_count") or 0) + 1
        rec["delivered_basis"] = ("launch_argv_inline" if inline_delivered
                                  else f"{channel}_payload_ready")
        rec["runtime_ack"] = ("launch_argv_prepared" if inline_delivered
                              else "published_pending_runtime_hook")
        if not inline_delivered:
            rec["pending_delivery"] = False
    _put_receiver_record(store, thread_id, provider, rec)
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
) -> Dict[str, Any]:
    rec = get_receiver_record(store, thread_id, provider)
    snap = frontier if frontier is not None else build_frontier(store, thread_id)
    rec["delivered_frontier"] = snap
    rec["delivered_at"] = time.time()
    rec["delivery_count"] = int(rec.get("delivery_count") or 0) + 1
    rec["delivery_channel"] = channel
    rec["delivered_basis"] = "context_handed_to_runtime_channel"
    rec["runtime_ack"] = runtime_ack
    if native_session_id:
        rec["target_session_id"] = native_session_id
    if clear_pending:
        rec["pending_delivery"] = False
    _put_receiver_record(store, thread_id, provider, rec)
    return rec


def clear_pending_delivery(store: Any, thread_id: str, provider: str) -> None:
    rec = get_receiver_record(store, thread_id, provider)
    rec["pending_delivery"] = False
    _put_receiver_record(store, thread_id, provider, rec)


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
            body = str(raw)[:2000]
            lines.append(f"- [{ev.get('kind')}] {body} [{ev.get('sid')}{event_ref(ev)}]")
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
        body = str(raw)[:2000]
        tag = " [newly attached session history]" if (ev.get("sid") or "") not in known else ""
        lines.append(
            f"- [{ev.get('kind')}] {body} [{ev.get('sid')}{event_ref(ev)}]{tag}")
    return "\n".join(lines)


def compute_receiver_delivery(
    store: Any,
    thread_id: str,
    provider: str,
    *,
    full_text: Optional[str] = None,
) -> Dict[str, Any]:
    """Compute (without mutating) what ``provider`` still needs for ``thread_id``."""
    rec = get_receiver_record(store, thread_id, provider)
    base = parse_frontier(rec.get("delivered_frontier"))
    # Snapshot first: anything appended after this snapshot has a higher
    # (seq, id) than the snapshot's boundary and is never skipped by advancing
    # to this snapshot after delivery.
    snapshot = build_frontier(store, thread_id)
    goal, _ = _thread_goal_and_members(store, thread_id)

    if base is None:
        ctx = full_text if full_text is not None else _render_full(store, thread_id, goal)
        return {
            "mode": "full", "context": ctx, "frontier": snapshot,
            "base_frontier": None, "event_count": None,
            "model_consumption": "unknown",
        }
    events = collect_delta_events(store, thread_id, frontier=base)
    if not events:
        return {
            "mode": "already_delivered", "context": None, "frontier": snapshot,
            "base_frontier": base, "event_count": 0,
            "model_consumption": "unknown",
        }
    return {
        "mode": "delta", "context": _render_delta(thread_id, goal, events, base),
        "frontier": snapshot, "base_frontier": base, "event_count": len(events),
        "model_consumption": "unknown",
    }
