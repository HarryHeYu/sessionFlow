"""Kiro hook handler (native Agent Hooks).

Kiro's contract (https://kiro.dev/docs/hooks/) differs from the Claude-compatible
providers in one structural way: a **command action's stdout is added to the
agent's context**, so this handler writes the tiered-v1 document as plain text —
there is no JSON envelope to fill.

  config   ``.kiro/hooks/<id>.json`` (project root), auto-activated:
           ``{"version": "v1", "hooks": [{"name": ..., "trigger": "SessionStart",
              "action": {"type": "command", "command": "<shell string>"}}]}``
           ``SessionStart`` is IDE-only; the CLI's equivalent is ``AgentSpawn``.
  stdin    "session context as JSON" — the documented trigger list does not pin
           the field names, so this handler reads what it recognises and does not
           invent the rest.  Kiro runs command hooks **in the project root**, so
           the process cwd is already the repository.
  stdout   added to the agent's context verbatim.  A non-zero exit sends stderr
           to the agent instead (and blocks for PreToolUse / PromptSubmit), so
           every failure path here still exits 0.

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
from typing import Any, Dict, Optional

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

PROVIDER = "kiro"

#: Kiro documents no size limit for what a hook may add to the context. The
#: shared cap is applied defensively, and it is also what keeps the window built
#: small enough that nothing has to be cut.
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
        log = _log_dir() / "kiro-hooks.jsonl"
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
    """Kiro's session context -> the fields the shared core needs.

    The documented triggers do not pin Kiro's stdin field names, so this reads
    only the keys that appear across Kiro's other surfaces and never guesses a
    value.  The repository is the process cwd, because Kiro runs command hooks
    in the project root.
    """
    try:
        event = json.loads(stdin_raw) if stdin_raw.strip() else {}
        if not isinstance(event, dict):
            event = {}
    except Exception:
        event = {}

    roots = event.get("workspacePaths") or event.get("workspace_roots")
    first_root = None
    if isinstance(roots, list) and roots:
        first_root = next((r for r in roots if isinstance(r, str) and r.strip()), None)
    return {
        # Kiro runs command hooks in the project root, so the process cwd is the
        # authoritative repository; a payload path is only a fallback.
        "cwd": cwd or os.getcwd() or first_root or event.get("cwd"),
        "native_session_id": (event.get("session_id") or event.get("sessionId")
                              or event.get("conversation_id")
                              or event.get("conversationId") or None),
        "trigger": event.get("trigger") or event.get("hook_event_name") or None,
    }


def handle_kiro_session_start(
    cwd: Optional[str] = None,
    store: Optional[Any] = None,
    stdin_raw: Optional[str] = None,
) -> Dict[str, Any]:
    """One Kiro session start -> tiered-v1 text for the agent's context."""
    if stdin_raw is None:
        stdin_raw = _read_stdin()
    stdin_raw = repair_decoding(stdin_raw)
    payload = normalize_event(stdin_raw, cwd=cwd)
    session_id = payload["native_session_id"]

    # Evidence: this code running is proof the provider fired its hook,
    # and the chain id ties the later resolution back to this session.
    result = None
    correlation_id = begin_hook(PROVIDER, cwd=payload["cwd"], native_session_id=session_id)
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
    note_result(PROVIDER, correlation_id, result, native_session_id=session_id)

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
            "_verification_correlation_id": correlation_id}


def emit(result: Dict[str, Any]) -> int:
    """Write the context as plain text; always exit 0 (fail-open).

    Kiro adds a command hook's stdout to the agent's context directly, so the
    document is written verbatim rather than wrapped in an envelope.

    On success, records CONTEXT_EMITTED on the chain ``begin_hook`` opened.
    """
    try:
        if result.get("status") == "context_ready" and result.get("context"):
            context, spilled = cap_tiered_with_note(result["context"], PROVIDER)
            if spilled:
                _log_event({"ts": time.time(), "event": "payload_capped",
                            "original_chars": payload_len(result["context"]),
                            "delivered_chars": payload_len(context),
                            "spilled": str(spilled)})
            nbytes = len(context.encode("utf-8"))
            sys.stdout.write(context)
            sys.stdout.flush()

            # Success path: the protocol was really written. This is the
            # canonical evidence writer; CONTEXT_PREPARED alone never promotes
            # a chain, so no emission means no LIVE_VERIFIED.
            correlation_id = result.get("_verification_correlation_id")
            if correlation_id:
                note_context_emitted(PROVIDER, correlation_id, nbytes)
    except Exception as e:
        _log_event({"ts": time.time(), "event": "emit_error", "error": str(e)})
    return 0


def main() -> int:
    try:
        result = handle_kiro_session_start()
    except Exception as e:
        _log_event({"ts": time.time(), "event": "handler_crash", "error": str(e)})
        return 0
    return emit(result)


if __name__ == "__main__":
    sys.exit(main())
