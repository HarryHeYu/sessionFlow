"""ZCode SessionStart hook handler (native hooks, zcode 3.14+).

ZCode's hook contract is documented at https://zcode.z.ai/cn/docs/hooks and is
Claude-compatible in **both** directions:

  stdin  ``{"session_id": ..., "cwd": ..., "hook_event_name": "SessionStart",
            "source": "startup", "transcript_path": ..., ...}``
         (ZCode writes camelCase fields with snake_case aliases alongside)
  stdout ``{"hookSpecificOutput": {"hookEventName": "SessionStart",
                                   "additionalContext": "..."}}``

Config source that actually executes is the **user** one,
``~/.zcode/cli/config.json``, with ``hooks.enabled: true`` and events under
``hooks.events.<EventName>``.  Project-level hook config is ignored by the
provider for security (logged as ``config_project_hooks_ignored``), and plugin
hooks (``hooks/hooks.json``) require installing and enabling a plugin through
the UI — so the user config is the zero-touch path.

Thin by design: WorkThread resolution, tiered context generation, the cache,
pending attach and ambiguity rules all live in
:func:`voyager.startup.startup_continuity` — one shared core for every provider.
Only payload normalisation and the response envelope live here.

Fail-open contract: never break a ZCode session.  Every failure path exits 0;
diagnostics go to ``~/.voyager/logs/zcode-hooks.jsonl``.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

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
    from voyager.verification_harness import begin_hook, note_result, note_context_prepared, note_context_emitted
    from voyager.startup import startup_continuity
except ImportError:  # running as a standalone script from the hooks config
    sys.path.insert(0, str(Path(__file__).parent.parent.parent))
    from voyager.continuity import CONTEXT_FORMAT_TIERED
    from voyager.integrations.hook_payload import (
        cap_tiered_with_note, payload_len, repair_decoding)
    from voyager.integrations.hook_result import build_result, classify
    from voyager.verification_harness import begin_hook, note_result, note_context_prepared, note_context_emitted
    from voyager.startup import startup_continuity

PROVIDER = "zcode"
#: The providers cap the injected string at 10,000 characters; leave room for
#: the preamble (L0 + Runtime State + retrieval hint) and the truncation note.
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
    """Best-effort structured trace: "the hook ran" must always be visible."""
    try:
        log = _log_dir() / "zcode-hooks.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        if log.exists() and log.stat().st_size > LOG_MAX_BYTES:
            tail = log.read_bytes()[-LOG_KEEP_BYTES:]
            log.write_bytes(tail)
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


def normalize_event(stdin_raw: str) -> Dict[str, Any]:
    """ZCode's SessionStart payload -> the two fields the core needs.

    ZCode sends ``session_id``/``cwd`` and their camelCase aliases; both are
    accepted, and a missing session id stays ``None`` so the shared core can
    record a pending attach rather than inventing an identity.
    """
    try:
        event = json.loads(stdin_raw) if stdin_raw.strip() else {}
        if not isinstance(event, dict):
            event = {}
    except Exception:
        event = {}
    return {
        "cwd": event.get("cwd") or os.getcwd(),
        "native_session_id": (event.get("session_id")
                              or event.get("sessionId") or None),
        "source": event.get("source") or event.get("hook_event_name") or None,
    }


def handle_zcode_session_start(
    cwd: Optional[str] = None,
    store: Optional[Any] = None,
    stdin_raw: Optional[str] = None,
) -> Dict[str, Any]:
    """One SessionStart event -> tiered-v1 context in the ZCode envelope.

    Returns the internal result dict; :func:`emit` turns it into protocol
    stdout.  ``store`` exists for tests; production resolves the real index.
    """
    if stdin_raw is None:
        stdin_raw = _read_stdin()
    stdin_raw = repair_decoding(stdin_raw)
    payload = normalize_event(stdin_raw)
    cwd = cwd or payload["cwd"]
    session_id = payload["native_session_id"]

    # Evidence: this code running is proof the provider fired its hook,
    # and the chain id ties the later resolution back to this session.
    result = None
    correlation_id = begin_hook(PROVIDER, cwd=cwd, native_session_id=session_id)
    try:
        # Anything the core prints would splice into our protocol stdout, so the
        # call is buffered; the envelope is written afterwards, on purpose.
        with contextlib.redirect_stdout(io.StringIO()):
            result = startup_continuity(
                provider=PROVIDER,
                cwd=cwd,
                native_session_id=session_id,
                auto_attach=True,
                store=store,
                context_format=CONTEXT_FORMAT_TIERED,
                # Build the L1 inside this provider's cap instead of letting the
                # provider cut the document afterwards: a cut drops whole sessions.
                l1_hard_max=PROVIDER_L1_BUDGET,
            )
    except Exception as e:
        _log_event({"ts": time.time(), "event": "startup_continuity_error",
                    "error": str(e), "cwd": cwd, "session_id": session_id})
        return {"status": "error", "message": str(e)}

    # Evidence for the lifecycle that actually happened.  This has to sit
    # after the call returns: it used to live inside the except branch, so a
    # successful run recorded nothing and a failed one raised
    # UnboundLocalError on `result`.
    note_result(PROVIDER, correlation_id, result, native_session_id=session_id)
    
    # Store correlation_id in internal metadata (for emit() to read via dict.get())
    if isinstance(result, dict):
        result["_verification_correlation_id"] = correlation_id
    
    if not result.continuity_available or not result.context:
        attach_status = getattr(result, "attach_status", None) or ""
        # One shared classification: `no_thread` means the core confirmed there is
        # nothing here, `ambiguous` means several threads matched and none may be
        # chosen, and any other failure is an `error`.  They are not the same claim,
        # and folding them together is what used to hide both.
        classification = classify(result)
        _log_event({"ts": time.time(), "event": classification,
                    "cwd": cwd, "session_id": session_id,
                    "attach_status": attach_status})
        out = build_result(result, classification, cwd)
        out["_verification_correlation_id"] = correlation_id  # Internal metadata for emit()
        return out

    out = {
        "status": "context_ready",
        "context": result.context,
        "thread": {"id": result.thread_id, "goal": result.goal,
                   "repo": result.repo_root},
        "attach_status": getattr(result, "attach_status", None),
        "native_session_id": session_id,
        "continuity_info": {
            "context_source": getattr(result, "context_source", None),
            "context_stale_cached": getattr(result, "context_stale", None),
            "recommended_action": getattr(result, "recommended_action", None),
        },
    }
    
    # Store correlation_id in internal metadata for emit() to use  
    out["_verification_correlation_id"] = correlation_id
    
    _log_event({"ts": time.time(), "event": "context_ready",
                "cwd": cwd, "session_id": session_id,
                "thread_id": result.thread_id,
                "context_chars": len(result.context),
                "attach_status": out["attach_status"]})
    return out


def emit(result: Dict[str, Any]) -> int:
    """Write the protocol envelope; always exit 0 (fail-open).

    ZCode documents ``maxOutputBytes`` (32 KB by default) for hook stdout, but a
    capped payload is still the better trade: the shared cap keeps the tiered
    document coherent and spills the full bundle instead of letting the provider
    cut it wherever it likes.
    
    On success, records CONTEXT_EMITTED on the same chain as HOOK_TRIGGERED+CONTEXT_PREPARED,
    completing the hook -> prepared -> emitted lifecycle.
    """
    try:
        if result.get("status") == "context_ready" and result.get("context"):
            context, spilled = cap_tiered_with_note(result["context"], "zcode")
            nbytes = len(context.encode("utf-8"))
            # Get correlation_id from handler's internal metadata field
            correlation_id = result.get("_verification_correlation_id")
            
            if spilled:
                _log_event({"ts": time.time(), "event": "payload_capped",
                            "original_chars": payload_len(result["context"]),
                            "delivered_chars": payload_len(context),
                            "spilled": str(spilled)})
            payload = {"hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": context,
            }}
            # ensure_ascii: a GBK console must never corrupt the context, and
            # escaped JSON decodes back to the exact same string.
            sys.stdout.write(json.dumps(payload, ensure_ascii=True))
            sys.stdout.flush()
            
            # Success path: record that the protocol was actually written
            if correlation_id:
                note_context_emitted("zcode", correlation_id, nbytes)
    except Exception as e:
        _log_event({"ts": time.time(), "event": "emit_error", "error": str(e)})
    return 0


def main() -> int:
    try:
        result = handle_zcode_session_start()
    except Exception as e:
        _log_event({"ts": time.time(), "event": "handler_crash", "error": str(e)})
        return 0
    return emit(result)


if __name__ == "__main__":
    sys.exit(main())
