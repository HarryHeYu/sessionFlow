"""Read-only integration health chain (R40 Phase I).

Answers one question for the user, per provider:
    已安装 -> 已配置 -> 正常运行 -> 已同步 -> 已关联 -> 已准备 -> 已交付 -> 消费状态

Rules:
- Strictly read-only: the index is opened via SQLite ``mode=ro`` only when the
  file already exists; this module never creates a DB, never runs DDL, never
  leases and never writes pending rows.
- "Delivered" and "consumed" are NEVER conflated: an emitted context or a
  resolved pending attach does not prove the model consumed the context.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional

PROVIDER_HOME_DIRS = {
    "codex": ".codex",
    "claude": ".claude",
    "grok": ".grok",
    "zcode": ".zcode",
    "cursor": ".cursor",
    "kiro": ".kiro",
    "antigravity": ".gemini/antigravity",
    "dsh": ".dsh",
    "opencode": ".local/share/opencode",
    "workbuddy": ".workbuddy-ai",
}

PROVIDER_BINS = {
    "antigravity": "agy",
}


def _ro_connect(db_path: Optional[Path]):
    if not db_path:
        return None
    p = Path(db_path)
    if not p.is_file():
        return None
    try:
        return sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
    except sqlite3.Error:
        return None


def _tables(con: sqlite3.Connection) -> set:
    rows = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {r[0] for r in rows}


def _hook_file_registered(provider: str, home: Path) -> Optional[str]:
    """Evidence string when a global hook file under *home* registers Voyager.

    Read-only; returns None for missing/empty/malformed files, non-matching hook
    names, disabled ZCode hooks, and project-scoped providers (kiro).
    """
    try:
        from .capability_matrix import HOOK_CONFIG_PATHS
        cfg_rel = HOOK_CONFIG_PATHS.get(provider)
        if not cfg_rel or cfg_rel.startswith("."):
            return None
        rel = cfg_rel[2:] if cfg_rel.startswith("~/") else cfg_rel
        path = home / rel
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        # File removed mid-read, permission error, OSError or JSON ValueError.
        return None
    if not isinstance(data, dict):
        return None
    if provider == "antigravity":
        # R40.1 current contract: named `voyager` hook with SessionStart flat
        # handlers and persistent systemMessage.  Also recognise the R40
        # baseline `voyager-continuity.PreInvocation` layout so existing user
        # configs are not reported as unconfigured.
        entry = data.get("voyager")
        if (isinstance(entry, dict)
                and entry.get("enabled") is True
                and isinstance(entry.get("SessionStart"), list)
                and entry["SessionStart"]):
            return str(path) + " (voyager.SessionStart)"
        legacy = data.get("voyager-continuity")
        if (isinstance(legacy, dict)
                and isinstance(legacy.get("PreInvocation"), list)
                and legacy["PreInvocation"]):
            return str(path) + " (voyager-continuity.PreInvocation)"
    elif provider == "kiro":
        spawn = (data.get("hooks") or {}).get("agentSpawn") if isinstance(data.get("hooks"), dict) else None
        if isinstance(spawn, list) and any(
                "kiro_session_start.py" in str(h.get("command", ""))
                for h in spawn if isinstance(h, dict)):
            return str(path) + " (hooks.agentSpawn)"
    elif provider == "cursor":
        hooks = data.get("hooks")
        sess = hooks.get("sessionStart") if isinstance(hooks, dict) else None
        if isinstance(sess, list) and any(
                "voyager" in json.dumps(h, ensure_ascii=False).lower() for h in sess):
            return str(path) + " (hooks.sessionStart)"
    elif provider == "zcode":
        hooks = data.get("hooks")
        if isinstance(hooks, dict) and hooks.get("enabled") is True:
            events = hooks.get("events")
            sess = events.get("SessionStart") if isinstance(events, dict) else None
            if isinstance(sess, list) and any(
                    "voyager" in json.dumps(h, ensure_ascii=False).lower() for h in sess):
                return str(path) + " (hooks.events.SessionStart)"
    return None


def _count(con: Optional[sqlite3.Connection], sql: str, args: tuple) -> Optional[int]:
    if con is None:
        return None
    try:
        return int(con.execute(sql, args).fetchone()[0])
    except sqlite3.Error:
        return None


def compute_chain(provider: str, status_row: Dict[str, Any],
                  home: Optional[Path] = None,
                  db_path: Optional[Path] = None) -> Dict[str, Any]:
    """Build the 8-stage chain from a `check_integration_status` row + index."""
    home = Path(home) if home else Path.home()
    if db_path is None:
        import os
        env_db = os.environ.get("VOYAGER_DB")
        if env_db:
            db_path = Path(env_db)
        else:
            from .store import default_db_path
            db_path = Path(default_db_path())

    home_rel = PROVIDER_HOME_DIRS.get(provider, "." + provider)
    data_dir = home / home_rel
    exe = PROVIDER_BINS.get(provider, provider)
    which = shutil.which(exe)
    installed_ok = data_dir.is_dir() or bool(which)
    installed = {
        "ok": installed_ok,
        "evidence": (str(data_dir) if data_dir.is_dir()
                     else (f"executable {which}" if which else f"no {data_dir} and no {exe} on PATH")),
    }

    hook_reg = bool((status_row.get("hook") or {}).get("registered"))
    hook_file_ev = None
    if not hook_reg:
        # `check_integration_status` only inspects hook registration for the
        # four PROVIDER_CONFIG providers; for antigravity/cursor/zcode its
        # status_row defaults to hook.registered=False even when a global hook
        # file is installed. Reuse HOOK_CONFIG_PATHS but resolve strictly under
        # *home* (never expanduser to the real HOME) and check file contents.
        hook_file_ev = _hook_file_registered(provider, home)
        if hook_file_ev:
            hook_reg = True
    mcp_reg = bool((status_row.get("mcp") or {}).get("registered"))
    skill_inst = bool((status_row.get("skill") or {}).get("installed"))
    start = status_row.get("startup_status", "N")
    configured_parts = [
        label for label, flag in (("hook", hook_reg), ("mcp", mcp_reg),
                                  ("skill", skill_inst))
        if flag
    ] + (["startup=" + start] if start in ("Y", "H", "A") else [])
    if hook_file_ev:
        configured_parts.append("hook_file:" + hook_file_ev)
    configured = {
        "ok": bool(configured_parts),
        "evidence": configured_parts or "nothing configured",
    }

    con = _ro_connect(Path(db_path) if db_path else None)
    tables = _tables(con) if con is not None else set()

    hook_fired: Optional[int] = None
    prepared_ev: Optional[int] = None
    emitted_ev: Optional[int] = None
    if con is not None and "verification_events" in tables:
        hook_fired = _count(con, "SELECT COUNT(*) FROM verification_events "
                                 "WHERE provider=? AND event_type='HOOK_TRIGGERED'",
                            (provider,))
        prepared_ev = _count(con, "SELECT COUNT(*) FROM verification_events "
                                  "WHERE provider=? AND event_type='CONTEXT_PREPARED'",
                             (provider,))
        emitted_ev = _count(con, "SELECT COUNT(*) FROM verification_events "
                                 "WHERE provider=? AND event_type='CONTEXT_EMITTED'",
                            (provider,))

    if hook_fired is None:
        running = {"state": "unknown", "note": "index or verification_events unavailable"}
    elif hook_fired > 0:
        running = {"state": "observed", "count": hook_fired,
                   "note": "hook triggered at least once (recorded in verification_events)"}
    else:
        running = {"state": "not_observed", "count": 0,
                   "note": "no HOOK_TRIGGERED event recorded; hook may still be registered"}

    sessions = (_count(con, "SELECT COUNT(*) FROM sessions WHERE provider=?",
                       (provider,))
                if con is not None and "sessions" in tables else None)
    synced = ({"ok": sessions > 0, "sessions": sessions}
              if sessions is not None
              else {"ok": None, "sessions": None, "note": "index unavailable"})

    if con is not None and "thread_sessions" in tables and "sessions" in tables:
        linked_n = _count(con, "SELECT COUNT(DISTINCT ts.thread_id) FROM "
                               "thread_sessions ts JOIN sessions s "
                               "ON s.id = ts.session_id WHERE s.provider=?",
                          (provider,))
    else:
        linked_n = None
    linked = ({"ok": linked_n > 0, "threads": linked_n}
              if linked_n is not None
              else {"ok": None, "threads": None})

    open_pending = (_count(con, "SELECT COUNT(*) FROM thread_pending "
                                "WHERE provider=? AND COALESCE(status,'open')='open'",
                           (provider,))
                    if con is not None and "thread_pending" in tables else None)
    resolved_pending = (_count(con, "SELECT COUNT(*) FROM thread_pending "
                                    "WHERE provider=? AND status='resolved'",
                               (provider,))
                        if con is not None and "thread_pending" in tables else None)

    prepared = {
        "ok": (bool(open_pending or prepared_ev)
               if (open_pending is not None or prepared_ev is not None) else None),
        "open_pending": open_pending,
        "context_prepared_events": prepared_ev,
    }

    if emitted_ev:
        delivered = {"state": "emitted", "context_emitted_events": emitted_ev,
                     "note": "protocol payload written; not proof of model consumption"}
    elif open_pending:
        delivered = {"state": "prepared_pending_launch",
                     "note": "context compiled / pending attach open; target start not confirmed"}
    else:
        delivered = {"state": "none"}

    if resolved_pending:
        consumed = {"state": "session_attached_consumption_unconfirmed",
                    "resolved_pending": resolved_pending,
                    "note": "target session attached to thread; model consumption not proven"}
    else:
        consumed = {"state": "unknown", "note": "no target session observed attached"}

    chain = {
        "installed": installed,
        "configured": configured,
        "running": running,
        "synced": synced,
        "linked": linked,
        "prepared": prepared,
        "delivered": delivered,
        "consumed": consumed,
        "line": _line(installed, configured, running, synced, linked,
                      prepared, delivered, consumed),
    }
    if con is not None:
        con.close()
    return chain


def _mark(flag: Optional[bool]) -> str:
    return "Y" if flag else ("?" if flag is None else "-")


def _line(installed, configured, running, synced, linked, prepared,
          delivered, consumed) -> str:
    run_map = {"observed": "Y", "not_observed": "N", "unknown": "?"}
    del_map = {"emitted": "Y", "prepared_pending_launch": "P"}
    cons_map = {"unknown": "U?", "session_attached_consumption_unconfirmed": "A/C?"}
    return (
        "installed={0} -> configured={1} -> running={2} -> synced={3} -> "
        "linked={4} -> prepared={5} -> delivered={6} -> consumed={7}".format(
            _mark(installed["ok"]), _mark(configured["ok"]),
            run_map.get(running["state"], "?"), _mark(synced["ok"]),
            _mark(linked["ok"]), _mark(prepared["ok"]),
            del_map.get(delivered["state"], "-"),
            cons_map.get(consumed["state"], "U?"))
    )
