"""Event-driven DSH runtime bridge (automatic reverse continuity, R41.1 Phase E).

The ``dsh-sessionflow`` plugin is a thin Cordis adapter: it subscribes to DSH's
native lifecycle events (``agent/session-start``, ``agent/turn-stopping``,
``session/flush``, ``agent/status``) and forwards two core ops over the stable
JSON-lines bridge (``voyager api``).  All parsing, indexing, WorkThread
resolution, pending attach, context compilation and Grok rules refresh happen
here in Core.  The plugin never parses a DSH artifact or compiles context.

Two ops (both additive, opt-in by the plugin being mounted in a DSH profile):

* ``dsh_session_start``: called once when a DSH native session starts.  Runs
  ``startup_continuity("dsh", ...)`` so the session resolves to its WorkThread
  (or gets an exact-native-id pending slot when its ``.zstd`` log has not been
  indexed yet), then publishes the compiled context to the DSH delivery cache
  that the plugin's ``sessionflow:continuation`` section reads on prompt
  assembly.  No profile edit and no model call.
* ``dsh_sync``: called after a DSH turn / durability flush.  Runs an
  incremental DSH-only scan (``run_scan(providers=["dsh"])``), which skips
  unchanged ``.zstd`` artifacts by fingerprint and resolves the pending attach
  recorded at session start, then refreshes Grok's continuation rule for that
  repo so the next Grok launch sees DSH's new events.

No network, no model call, and no write to DSH's native session logs.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional

from ..store import Store


def dsh_session_start(
    db: Optional[Path] = None,
    cwd: Optional[str] = None,
    native_session_id: Optional[str] = None,
    plugin_loaded: bool = True,
) -> Dict[str, Any]:
    """Resolve a newly started DSH session and publish its continuation cache."""
    from ..adapters.base import git_info
    from ..startup import startup_continuity
    from .dsh_delivery import publish_dsh_delivery
    from ..target_delivery import _dsh_scope_is_unique

    if not native_session_id:
        return {"status": "no_native_session_id", "thread_id": None,
                "attach_status": "no_native_session_id",
                "continuity_available": False, "delivery_id": None,
                "context_chars": 0}

    store = Store(db)
    try:
        res = startup_continuity(
            "dsh", cwd=cwd, native_session_id=native_session_id,
            store=store, compile_context=True)
        data = res.to_dict()
        tid = data.get("thread_id")
        ctx = data.get("context")
        repo_root = (data.get("repo_root")
                     or git_info(cwd or os.getcwd()).get("repo_root")
                     or cwd)
        out: Dict[str, Any] = {
            "status": data.get("attach_status") or "no_auto_attach",
            "attach_status": data.get("attach_status"),
            "auto_attach_reason": data.get("auto_attach_reason"),
            "thread_id": tid,
            "repo_root": repo_root,
            "context_chars": len(ctx or ""),
            "delivery_id": None,
            "directory_scope": None,
            "continuity_available": bool(tid and ctx),
        }
        if tid and ctx and plugin_loaded:
            unique = _dsh_scope_is_unique(store, tid, repo_root)
            pub = publish_dsh_delivery(
                ctx, thread_id=tid, repo_root=repo_root,
                target_session_id=native_session_id,
                allow_directory_scope=unique)
            out["delivery_id"] = pub["delivery_id"]
            out["directory_scope"] = unique
        return out
    finally:
        store.close()


def dsh_sync(
    db: Optional[Path] = None,
    cwd: Optional[str] = None,
    native_session_id: Optional[str] = None,
    refresh_grok_rules: bool = True,
) -> Dict[str, Any]:
    """Incrementally index DSH's native log, resolve pending attaches, refresh Grok."""
    from ..adapters.base import git_info
    from ..scanner import run_scan
    from .grok_native import write_context_rules

    store = Store(db)
    try:
        scan = run_scan(store, providers=["dsh"], force=False, quiet=True)
        attached = scan.get("auto_attached") or []
        repo_root = None
        if cwd:
            repo_root = git_info(cwd).get("repo_root") or cwd
        grok: Dict[str, Any] = {"status": "skipped"}
        if refresh_grok_rules and repo_root and os.path.isdir(str(repo_root)):
            try:
                grok = write_context_rules(cwd=str(repo_root), store=store,
                                           clear=False)
            except Exception as exc:  # a rule refresh must never break a DSH turn
                grok = {"status": "error", "message": str(exc)}
        own_sid = f"dsh:{native_session_id}" if native_session_id else None
        return {
            "new": scan.get("new", 0),
            "events_added": scan.get("events_added", 0),
            "sessions": scan.get("sessions", 0),
            "auto_attached": attached,
            "session_attached": bool(own_sid and any(
                a.get("session") == own_sid for a in attached)),
            "repo_root": repo_root,
            "grok_rules": grok.get("status"),
            "grok_rules_path": grok.get("path"),
        }
    finally:
        store.close()
