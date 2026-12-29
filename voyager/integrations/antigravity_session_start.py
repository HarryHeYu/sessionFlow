"""Antigravity hook handler (native hooks, SessionStart / PreInvocation).

Antigravity's shared ``~/.gemini/config/hooks.json`` supports both the current
``voyager.SessionStart + PreInvocation`` shape and the earlier pilot's legacy
``voyager-continuity.PreInvocation`` shape.  ``PreInvocation`` fires before
each model call and carries ``invocationNum``: 0 is the first call (the
session-start equivalent, injected once), and later turns deliver only
undelivered receiver deltas.  See ``antigravity.py`` for the configuration
contract verified against the local ``hooks.md``.

  config   ``~/.gemini/config/hooks.json`` (global) or ``.agents/hooks.json``
           (workspace).  The shape maps a hook *name* to its events, and
           ``PreInvocation`` takes handlers directly (no matcher):

             {"voyager-continuity": {"PreInvocation": [
                {"type": "command", "command": "<shell string>", "timeout": 30}]}}

  stdin    ``{"conversationId": ..., "workspacePaths": [...],
              "transcriptPath": ..., "modelName": ..., "invocationNum": 0}``
  stdout   ``{"injectSteps": [{"ephemeralMessage": "..."}]}`` — context reaches
           the conversation only through ``injectSteps``; ``PreInvocation`` is
           the earliest point at which it can.

Antigravity documents no exit-code semantics and no size limit, so this handler
always exits 0 and applies the shared cap.

Thin by design: WorkThread resolution, tiered context, cache, pending attach and
ambiguity rules live in :func:`voyager.startup.startup_continuity`.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

def _prefer_own_voyager_tree() -> None:
    """Ensure this script imports its OWN sibling ``voyager`` package (R41/C9)."""
    own_root = str(Path(__file__).resolve().parent.parent.parent)
    own_pkg = Path(own_root).resolve() / "voyager"
    cached = sys.modules.get("voyager")
    cached_file = getattr(cached, "__file__", None) if cached is not None else None
    if cached_file:
        try:
            cached_pkg = Path(cached_file).resolve().parent
        except Exception:
            cached_pkg = None
        if cached_pkg is not None and cached_pkg != own_pkg:
            for _n in [n for n in list(sys.modules)
                       if n == "voyager" or n.startswith("voyager.")]:
                sys.modules.pop(_n, None)
    while own_root in sys.path:
        sys.path.remove(own_root)
    sys.path.insert(0, own_root)


_prefer_own_voyager_tree()

try:
    from voyager.continuity import CONTEXT_FORMAT_TIERED
    from voyager.integrations.hook_payload import (
        cap_tiered_with_note, payload_len, repair_decoding)
    from voyager.integrations.hook_result import build_result, classify
    from voyager.verification_harness import (
        begin_hook, note_context_emitted, note_result)
    from voyager.startup import startup_continuity
except ImportError:  # running as a standalone script from the hooks config
    sys.path.insert(0, str(Path(__file__).parent.parent.parent))
    from voyager.continuity import CONTEXT_FORMAT_TIERED
    from voyager.integrations.hook_payload import (
        cap_tiered_with_note, payload_len, repair_decoding)
    from voyager.integrations.hook_result import build_result, classify
    from voyager.verification_harness import (
        begin_hook, note_context_emitted, note_result)
    from voyager.startup import startup_continuity

PROVIDER = "antigravity"

#: No documented size limit; the shared cap keeps the window buildable without a
#: later cut.
PROVIDER_L1_BUDGET = 7600

LOG_MAX_BYTES = 1_000_000
LOG_KEEP_BYTES = 200_000


def _log_dir() -> Path:
    override = os.environ.get("VOYAGER_LOG_DIR")
    if override:
        return Path(override).expanduser()
    try:
        from ..paths import app_home
    except ImportError:
        from voyager.paths import app_home
    return app_home() / "logs"


def _log_event(event: Dict[str, Any]) -> None:
    try:
        log = _log_dir() / "antigravity-hooks.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        if log.exists() and log.stat().st_size > LOG_MAX_BYTES:
            log.write_bytes(log.read_bytes()[-LOG_KEEP_BYTES:])
        with open(log, "a", encoding="utf-8") as f:
            # ASCII-escaped: a path carrying a lone surrogate cannot be written
            # as UTF-8, and losing the line would hide the run it explains.
            f.write(json.dumps(event, ensure_ascii=True) + "\n")
    except Exception:
        pass


def _read_stdin() -> str:
    try:
        if sys.stdin is not None and not sys.stdin.isatty():
            return sys.stdin.read()
    except Exception:
        pass
    return ""


def normalize_event(stdin_raw: str, cwd: Optional[str] = None) -> Dict[str, Any]:
    """Antigravity's PreInvocation payload -> the fields the shared core needs.

    ``workspacePaths`` is the documented source of the repository; there is no
    ``cwd``.  ``invocationNum`` decides whether this is the first model call, and
    only that call may inject.
    """
    try:
        event = json.loads(stdin_raw) if stdin_raw.strip() else {}
        if not isinstance(event, dict):
            event = {}
    except Exception:
        event = {}

    roots: List[str] = []
    raw_roots = event.get("workspacePaths")
    if isinstance(raw_roots, list):
        roots = [r for r in raw_roots if isinstance(r, str) and r.strip()]
    # `invocationNum` decides whether this is the first model call.  JSON gives no
    # guarantee about its numeric shape, so accept int, float and a numeric string
    # -- a `2.0` or a `"2"` that normalised to None would be read as "first" and
    # re-inject the whole window on every single turn.  A value that is present but
    # unusable maps to -1 (definitely not the first call); only an absent field
    # means a provider version that does not send one, which is treated as first.
    num = event.get("invocationNum")
    if isinstance(num, bool):
        invocation_num: Optional[int] = -1
    elif isinstance(num, int):
        invocation_num = num
    elif isinstance(num, float) and num.is_integer():
        invocation_num = int(num)
    elif isinstance(num, str) and num.strip().lstrip("+-").isdigit():
        invocation_num = int(num.strip())
    elif num is None:
        invocation_num = None
    else:
        invocation_num = -1
    return {
        "cwd": cwd or (roots[0] if roots else None) or event.get("cwd") or os.getcwd(),
        "native_session_id": (event.get("conversationId")
                              or event.get("conversation_id") or None),
        "invocation_num": invocation_num,
    }


def _handle_later_invocation(store: Optional[Any], payload: Dict[str, Any],
                             require_stdout_emit: bool = False
                             ) -> Dict[str, Any]:
    """R41/C2: deliver ONLY undelivered new thread events on turns > 0.

    Never re-dumps unchanged history (frontier is per native conversation),
    and never injects without a prior baseline for this native session.
    """
    from voyager import receiver_state as _rs
    from voyager.store import Store as _Store

    session_id = payload["native_session_id"]
    own_store = store is None
    st = store or _Store()
    try:
        if not session_id:
            return {"status": "skipped", "reason": "not_first_invocation"}
        with contextlib.redirect_stdout(io.StringIO()):
            res = startup_continuity(
                provider=PROVIDER, cwd=payload["cwd"],
                native_session_id=session_id, auto_attach=False,
                store=st, compile_context=False)
        if not res.continuity_available or not res.thread_id:
            return {"status": "skipped", "reason": "no_single_continuity_thread",
                    "attach_status": getattr(res, "attach_status", None)}
        tid = res.thread_id
        rec = _rs.get_receiver_record(st, tid, PROVIDER, native_session_id=session_id)
        if not rec.get("delivered_frontier"):
            # This native session has no recorded first-turn delivery: injecting
            # mid-conversation from an arbitrary turn index would be a surprise.
            return {"status": "skipped", "reason": "not_first_invocation"}

        # R44: a hard kill between frontier commit and stdout leaves an
        # advanced frontier with no CONTEXT_EMITTED for its chain.  Recover
        # through the existing Full Context path instead of omitting it forever.
        _clear_unconfirmed_frontier(st, tid, session_id)

        d = _rs.compute_receiver_delivery(
            st, tid, PROVIDER, native_session_id=session_id,
            max_chars=PROVIDER_L1_BUDGET)
        if d.get("mode") in ("delta", "full") and d.get("context"):
            correlation_id = None
            try:
                correlation_id = begin_hook(
                    PROVIDER, cwd=payload["cwd"], native_session_id=session_id,
                    store=st)
            except Exception:
                correlation_id = None
            # R43/C3: snapshot the pre-delivery frontier + dedup stamp so
            # emit() can roll them back if protocol stdout fails. Direct
            # handler callers keep the R41 baseline advancement contract.
            before = _snapshot_delivery_state(st, tid, session_id)
            _rs.mark_receiver_delivered(
                st, tid, PROVIDER, channel="hook",
                native_session_id=session_id, frontier=d["frontier"],
                clear_pending=True, runtime_ack="hook_context_compiled_for_emit",
                emission_chain_id=correlation_id,
                expect_stdout_emit=require_stdout_emit)
            _mark_delivered_now(session_id)
            after = _snapshot_delivery_state(st, tid, session_id)
            _log_event({"ts": time.time(), "event": "context_ready_delta",
                        "cwd": payload["cwd"], "session_id": session_id,
                        "thread_id": tid, "mode": d.get("mode"),
                        "event_count": d.get("event_count")})
            return {"status": "context_ready", "context": d["context"],
                    "thread": {"id": tid, "goal": res.goal, "repo": res.repo_root},
                    "native_session_id": session_id,
                    "_verification_correlation_id": correlation_id,
                    "_dedup_session_id": session_id,
                    "_delivery_state_before": before,
                    "_delivery_state_after": after}
        return {"status": "skipped", "reason": "no_new_events_since_last_delivery"}
    finally:
        if own_store:
            try:
                st.close()
            except Exception:
                pass


def handle_antigravity_pre_invocation(
    cwd: Optional[str] = None,
    store: Optional[Any] = None,
    stdin_raw: Optional[str] = None,
    require_stdout_emit: bool = False,
) -> Dict[str, Any]:
    """PreInvocation -> persistent context: full on first turn, delta later."""
    if stdin_raw is None:
        stdin_raw = _read_stdin()
    stdin_raw = repair_decoding(stdin_raw)
    payload = normalize_event(stdin_raw, cwd=cwd)

    invocation_num = payload["invocation_num"]
    if invocation_num is not None and invocation_num != 0:
        try:
            return _handle_later_invocation(
                store, payload, require_stdout_emit=require_stdout_emit)
        except Exception as e:
            _log_event({"ts": time.time(), "event": "later_invocation_error",
                        "error": str(e), "session_id": payload["native_session_id"]})
            return {"status": "skipped", "reason": "later_invocation_check_failed"}

    session_id = payload["native_session_id"]
    # Evidence: this code running is proof the provider fired its hook,
    # and the chain id ties the later resolution back to this session.
    result = None
    try:
        correlation_id = begin_hook(PROVIDER, cwd=payload["cwd"],
                                    native_session_id=session_id, store=store)
    except Exception:
        correlation_id = None
    try:
        # Anything the core prints would splice into our protocol stdout, so the
        # call is buffered; the envelope is written afterwards, on purpose.
        with contextlib.redirect_stdout(io.StringIO()):
            result = startup_continuity(
                provider=PROVIDER,
                cwd=payload["cwd"],
                native_session_id=session_id,
                auto_attach=True,
                store=store,
                context_format=CONTEXT_FORMAT_TIERED,
                l1_hard_max=PROVIDER_L1_BUDGET,
        )
    except Exception as e:
        _log_event({"ts": time.time(), "event": "startup_continuity_error",
                    "error": str(e), "cwd": payload["cwd"], "session_id": session_id})
        return {"status": "error", "message": str(e)}

    # Evidence for the lifecycle that actually happened.  This has to sit
    # after the call returns: it used to live inside the except branch, so a
    # successful run recorded nothing and a failed one raised
    # UnboundLocalError on `result`.
    try:
        note_result(PROVIDER, correlation_id, result, native_session_id=session_id,
                    store=store)
    except Exception:
        pass

    if not result.continuity_available or not result.context:
        attach_status = getattr(result, "attach_status", None) or ""
        # One shared classification: `no_thread` means the core confirmed there is
        # nothing here, `ambiguous` means several threads matched and none may be
        # chosen, and any other failure is an `error`.  They are not the same claim,
        # and folding them together is what used to hide both.
        classification = classify(result)
        _log_event({"ts": time.time(), "event": classification,
                    "cwd": payload["cwd"], "session_id": session_id,
                    "attach_status": attach_status})
        return build_result(result, classification, payload["cwd"])

    # De-duplicate across SessionStart and PreInvocation(invocationNum=0) for
    # the same conversationId (120 s window). Persistent `systemMessage` steps
    # stay in the trajectory across turns, so injecting twice would double them.
    if session_id and _recently_delivered(session_id):
        _log_event({"ts": time.time(), "event": "duplicate_delivery_skipped",
                    "session_id": session_id, "thread_id": result.thread_id})
        return {"status": "skipped", "reason": "already_delivered_for_conversation"}
    # R43/C3: snapshot before advancing; emit() rolls back on stdout failure.
    before = _snapshot_delivery_state(
        store, result.thread_id, session_id) if (session_id and store is not None) else None
    if session_id:
        _mark_delivered_now(session_id)
    if session_id and store is not None:
        try:
            from voyager import receiver_state as _rs
            if not _rs.get_receiver_record(
                    store, result.thread_id, PROVIDER,
                    native_session_id=session_id).get("delivered_frontier"):
                _rs.mark_receiver_delivered(
                    store, result.thread_id, PROVIDER, channel="hook",
                    native_session_id=session_id, clear_pending=False,
                    runtime_ack="hook_context_compiled_for_emit",
                    emission_chain_id=correlation_id,
                    expect_stdout_emit=require_stdout_emit)
        except Exception:
            pass

    after = _snapshot_delivery_state(
        store, result.thread_id, session_id) if (session_id and store is not None) else None
    _log_event({"ts": time.time(), "event": "context_ready", "cwd": payload["cwd"],
                "session_id": session_id, "thread_id": result.thread_id,
                "context_chars": len(result.context),
                "attach_status": getattr(result, "attach_status", None)})
    return {"status": "context_ready", "context": result.context,
            "thread": {"id": result.thread_id, "goal": result.goal,
                       "repo": result.repo_root},
            "native_session_id": session_id,
            # internal verification metadata: consumed by emit(), never part of
            # the provider stdout payload
            "_verification_correlation_id": correlation_id,
            "_dedup_session_id": session_id,
            "_delivery_state_before": before,
            "_delivery_state_after": after}


#: Window during which a second hook event (e.g. PreInvocation right after
#: SessionStart) for the same conversation must not inject a duplicate copy.
_DEDUP_WINDOW_S = 120.0


def _stamp_file() -> Path:
    return _log_dir() / "antigravity-delivery-stamps.json"


def _read_stamps() -> Dict[str, float]:
    try:
        p = _stamp_file()
        if not p.is_file():
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))
        return {str(k): float(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except Exception:
        return {}


def _recently_delivered(session_id: str) -> bool:
    ts = _read_stamps().get(session_id)
    return bool(ts and (time.time() - ts) < _DEDUP_WINDOW_S)


def _write_stamps(stamps: Dict[str, float]) -> None:
    p = _stamp_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(stamps), encoding="utf-8")
    os.replace(tmp, p)


def _mark_delivered_now(session_id: str) -> None:
    try:
        stamps = _read_stamps()
        now = time.time()
        stamps = {k: v for k, v in stamps.items() if now - v < 3600}
        stamps[session_id] = now
        _write_stamps(stamps)
    except Exception:
        pass


def emit(result: Dict[str, Any]) -> int:
    """Write ``injectSteps`` with a persistent ``systemMessage``; always exit 0.

    Per Antigravity's official `hooks.md`, `systemMessage` MUST be a nested
    object (`{"systemMessage": {"systemMessage": text}}`) and persists in the
    conversation trajectory across turns.  R40's `ephemeralMessage` is a
    transient message dropped after the current turn, losing the continuation
    from turn 2 onward.

    On success, records CONTEXT_EMITTED on the chain ``begin_hook`` opened.
    """
    try:
        if result.get("status") == "context_ready" and result.get("context"):
            # R41/C12: strip lone surrogate codepoints BEFORE any UTF-8 byte
            # measurement so a broken transcript char cannot abort stdout.
            raw_ctx = result["context"].encode("utf-8", "replace").decode("utf-8")
            context, spilled = cap_tiered_with_note(raw_ctx, PROVIDER)
            if spilled:
                _log_event({"ts": time.time(), "event": "payload_capped",
                            "original_chars": payload_len(result["context"]),
                            "delivered_chars": payload_len(context),
                            "spilled": str(spilled)})
            nbytes = len(context.encode("utf-8"))
            payload = {"injectSteps": [{"systemMessage": {"systemMessage": context}}]}
            sys.stdout.write(json.dumps(payload, ensure_ascii=True))
            sys.stdout.flush()

            # Success path: the protocol was really written. This is the
            # canonical evidence writer; CONTEXT_PREPARED alone never promotes
            # a chain, so no emission means no LIVE_VERIFIED.
            correlation_id = result.get("_verification_correlation_id")
            if correlation_id:
                note_context_emitted(PROVIDER, correlation_id, nbytes)
    except Exception as e:
        _log_event({"ts": time.time(), "event": "emit_error", "error": str(e)})
        # R43/C3: stdout was not confirmed; undo the frontier + dedup stamp so
        # the undelivered delta is not lost on the next invocation.
        _rollback_delivery_state(result)
    return 0


def _chain_emitted(chain_id: Optional[str]) -> bool:
    """Has emit() actually written protocol stdout for this verification chain?"""
    if not chain_id:
        return False
    from voyager.store import Store as _Store
    from voyager.verification_harness import CONTEXT_EMITTED
    st = _Store()
    try:
        row = st.con.execute(
            "SELECT 1 FROM verification_events "
            "WHERE event_type=? AND correlation_id=? LIMIT 1",
            (CONTEXT_EMITTED, chain_id)).fetchone()
        return bool(row)
    except Exception:
        return False
    finally:
        try:
            st.close()
        except Exception:
            pass


def _clear_unconfirmed_frontier(store: Any, thread_id: str,
                                session_id: str) -> bool:
    """Clear a frontier whose owning chain never emitted stdout (R44).

    Uses the existing atomic receiver-state transaction; no new table, ACK
    service or queue.  Once cleared, ``compute_receiver_delivery`` automatically
    falls back to its Full Context path on the next invocation.
    """
    from voyager import receiver_state as _rs
    try:
        def _maybe_clear(data: Dict[str, Any]) -> bool:
            prov = data.get(PROVIDER)
            sessions = prov.get("sessions") if isinstance(prov, dict) else None
            overlay = sessions.get(str(session_id)) if isinstance(sessions, dict) else None
            if not isinstance(overlay, dict):
                return False
            chain = overlay.get("emission_chain_id")
            # Only a stdout-emitting hook process (main()) owns the promise to
            # emit; direct handler callers keep the R41 baseline contract.
            if not overlay.get("expect_stdout_emit") or not chain or _chain_emitted(chain):
                return False
            overlay["delivered_frontier"] = None
            overlay["emission_chain_id"] = None
            _log_event({"ts": time.time(), "event": "unconfirmed_frontier_recovered",
                        "thread_id": thread_id, "session_id": session_id,
                        "chain_id": chain})
            return True

        return bool(_rs._mutate_all(store, thread_id, _maybe_clear))
    except Exception as e:
        _log_event({"ts": time.time(), "event": "unconfirmed_frontier_error",
                    "error": str(e)})
        return False


def _snapshot_delivery_state(store: Any, thread_id: str,
                             session_id: Optional[str]) -> Dict[str, Any]:
    """Capture pre-delivery frontier + dedup stamp for emit-failure rollback."""
    from voyager import receiver_state as _rs
    return {
        "thread_id": thread_id,
        "native_session_id": session_id,
        "stamp": _read_stamps().get(session_id) if session_id else None,
        "receiver_record": _rs.get_receiver_record(
            store, thread_id, PROVIDER, native_session_id=session_id),
    }


def _rollback_delivery_state(result: Dict[str, Any]) -> None:
    """Conditionally restore frontier + dedup stamp when stdout emission failed.

    R43.1/C2: only undo *this* invocation's advance.  If another concurrent
    Hook has already committed a newer frontier/dedup stamp, leave it intact.
    Receiver state is checked and restored inside ``receiver_state._mutate_all``
    (``BEGIN IMMEDIATE``), so the version check and write are one atomic step.
    """
    before = result.get("_delivery_state_before")
    after = result.get("_delivery_state_after") or {}
    if not isinstance(before, dict):
        return
    try:
        sid = result.get("_dedup_session_id")
        if sid and "stamp" in before:
            stamps = _read_stamps()
            if stamps.get(sid) == after.get("stamp"):
                if before["stamp"] is None:
                    stamps.pop(sid, None)
                else:
                    stamps[sid] = before["stamp"]
                _write_stamps(stamps)
        rec_before = before.get("receiver_record")
        tid = before.get("thread_id")
        if isinstance(rec_before, dict) and tid:
            from voyager import receiver_state as _rs
            from voyager.store import Store as _Store
            expected = after.get("receiver_record") or {}
            native_sid = before.get("native_session_id")
            st = _Store()
            try:
                def _conditional_rollback(data: Dict[str, Any]) -> bool:
                    prov = data.get(PROVIDER)
                    sessions = (prov.get("sessions") if isinstance(prov, dict)
                                else None)
                    cur = (sessions.get(str(native_sid))
                           if (native_sid and isinstance(sessions, dict))
                           else prov)
                    cur = cur if isinstance(cur, dict) else {}
                    if (cur.get("delivery_count") != expected.get("delivery_count")
                            or cur.get("delivered_frontier") != expected.get("delivered_frontier")
                            or cur.get("delivered_at") != expected.get("delivered_at")):
                        return False  # another Hook committed a newer state
                    # Restore inside THIS transaction's `data` (a nested
                    # _put_receiver_record would re-read the row and be
                    # overwritten by this outer BEGIN IMMEDIATE commit).
                    rec = dict(rec_before)
                    rec["model_consumption"] = "unknown"
                    if native_sid:
                        if not isinstance(prov, dict):
                            prov = {}
                        if not isinstance(sessions, dict):
                            sessions = {}
                        sessions[str(native_sid)] = {
                            k: rec.get(k) for k in _rs.SESSION_OVERLAY_KEYS
                            if k in rec}
                        prov["sessions"] = sessions
                        for k in ("delivery_strategy", "delivery_channel",
                                  "bundle_path", "prepared_frontier"):
                            if k in rec:
                                prov[k] = rec[k]
                        prov["pending_delivery"] = False
                        data[PROVIDER] = prov
                    else:
                        data[PROVIDER] = {k: v for k, v in rec.items()
                                          if k != "sessions"}
                    return True

                _rs._mutate_all(st, tid, _conditional_rollback)
            finally:
                try:
                    st.close()
                except Exception:
                    pass
    except Exception as e:
        _log_event({"ts": time.time(), "event": "delivery_state_error",
                    "error": str(e)})


def main() -> int:
    try:
        result = handle_antigravity_pre_invocation(require_stdout_emit=True)
    except Exception as e:
        _log_event({"ts": time.time(), "event": "handler_crash", "error": str(e)})
        return 0
    return emit(result)


if __name__ == "__main__":
    sys.exit(main())
