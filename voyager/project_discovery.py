"""Shared read-only project discovery across all indexed Agent histories.

This is a *discovery* surface, not a new identity authority.  A directory that
appears in ``sessions`` is reported as a historically discovered project even
when no ``projects`` row exists; persistent identity, continuity authorization
and WorkThread membership are reported as separate facts about that directory.

Design boundaries (R45.1):

* Reads ``sessions`` / ``threads`` / ``thread_sessions`` / ``projects`` /
  ``project_aliases`` / ``meta`` only.  Never reads ``events`` or full history
  text, never writes any table, never creates a Project or WorkThread.
* Path grouping uses :func:`voyager.project_identity.norm_key` (realpath +
  abspath + normcase), so ``E:/code/x`` and ``e:\\code\\x`` agree without
  merging different projects by name, cwd or recency.
* Ambiguous identity (several persisted projects claiming one path) keeps all
  candidates instead of guessing.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import project_identity as pid

DEFAULT_LIMIT = 50
MAX_LIMIT = 200
UNKNOWN_PATH_KEY = "(unknown path)"


def _canonical_path(raw: Optional[str]) -> Tuple[str, str]:
    """Return (canonical lookup key, stable display path)."""
    if not raw or not str(raw).strip():
        return UNKNOWN_PATH_KEY, UNKNOWN_PATH_KEY
    text = str(raw).strip()
    try:
        key = pid.norm_key(text)
    except (OSError, ValueError):
        key = os.path.normcase(os.path.abspath(text)).replace("\\", "/").lower()
    display = text.replace("\\", "/").rstrip("/")
    return key, display


def _display_name(display: str, key: str) -> str:
    if key == UNKNOWN_PATH_KEY:
        return "(unknown path)"
    try:
        name = Path(display).name
    except (OSError, ValueError):
        name = ""
    return name or display or "(unnamed)"


def _clamp_limit(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return DEFAULT_LIMIT
    return max(1, min(MAX_LIMIT, n))


def _clamp_offset(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, n)


def _safe_query(store: Any, sql: str, params: Sequence[Any] = ()) -> List[Any]:
    try:
        return list(store.q(sql, tuple(params)))
    except Exception:
        # An older index without the additive identity tables still supports
        # pure session discovery.
        return []


def _load_rows(store: Any) -> Dict[str, Any]:
    sessions = _safe_query(
        store,
        "SELECT id, provider, title, repo_root, cwd, started_at, updated_at, "
        "source_state FROM sessions")
    threads = _safe_query(
        store,
        "SELECT id, repo_root, title, status, project_id, origin, updated_at "
        "FROM threads")
    thread_sessions = _safe_query(
        store,
        "SELECT thread_id, session_id FROM thread_sessions")
    projects = _safe_query(
        store,
        "SELECT id, display_name, last_known_path, auto_thread FROM projects")
    aliases = _safe_query(
        store,
        "SELECT project_id, path, active, bound_thread_id FROM project_aliases "
        "WHERE active=1")
    return {
        "sessions": sessions,
        "threads": threads,
        "thread_sessions": thread_sessions,
        "projects": projects,
        "aliases": aliases,
    }


def _continuity_state(store: Any, project_ids: Sequence[str]) -> Dict[str, Any]:
    try:
        any_authorized = pid._authorized_anywhere(store)
        global_on = pid.global_auto_thread_enabled(store)
    except Exception:
        any_authorized, global_on = False, False
    settings: Dict[str, Optional[str]] = {}
    for pid_val in project_ids:
        if pid_val:
            settings[pid_val] = pid.project_auto_thread_setting(store, pid_val)
    return {
        "any_authorized": bool(any_authorized),
        "global_on": bool(global_on),
        "settings": settings,
    }


def discover_projects(
    store: Any,
    *,
    repo: str = "",
    provider: str = "",
    name: str = "",
    identity: str = "",
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Return a bounded, stably sorted, strictly read-only project inventory.

    ``identity`` filters by identity status (``persisted``, ``historical``,
    ``ambiguous``, ``path_missing``, ``unknown_path``).  ``repo`` is an exact
    canonical project-path match when it contains a path separator (Windows or
    POSIX, case-insensitive, junctions resolved), otherwise a case-insensitive
    substring filter on display path; ``name`` is always a substring filter.
    """
    rows = _load_rows(store)
    now = time.time() if now is None else now
    limit = _clamp_limit(limit)
    offset = _clamp_offset(offset)
    repo_q = (repo or "").strip().lower()
    provider_q = (provider or "").strip().lower()
    name_q = (name or "").strip().lower()
    identity_q = (identity or "").strip().lower()
    repo_key = None
    if repo_q and ("/" in repo_q or "\\" in repo_q):
        try:
            repo_key = pid.norm_key(repo)
        except (OSError, ValueError):
            repo_key = None

    # canonical key -> indexed path buckets (never merged by name alone)
    buckets: Dict[str, Dict[str, Any]] = {}

    def bucket(raw: Optional[str]) -> Dict[str, Any]:
        key, display = _canonical_path(raw)
        ent = buckets.get(key)
        if ent is None:
            ent = {
                "key": key,
                "display_path": display,
                "name": _display_name(display, key),
                "session_ids": set(),
                "providers": {},
                "sessions_by_provider": {},
                "last_activity": 0.0,
                "retained_sessions": 0,
                "raw_paths": set(),
            }
            buckets[key] = ent
        return ent

    for s in rows["sessions"]:
        raw = s["repo_root"] or s["cwd"]
        b = bucket(raw)
        if raw:
            b["raw_paths"].add(str(raw))
        b["session_ids"].add(str(s["id"]))
        prov = str(s["provider"] or "unknown")
        b["providers"][prov] = b["providers"].get(prov, 0) + 1
        b["sessions_by_provider"].setdefault(prov, set()).add(str(s["id"]))
        ts = float(s["updated_at"] or s["started_at"] or 0.0)
        if ts > b["last_activity"]:
            b["last_activity"] = ts
        if s["source_state"] == "SOURCE_MISSING":
            b["retained_sessions"] += 1

    # Persisted identity: exact canonical alias key only; never guess by name.
    alias_map: Dict[str, List[Dict[str, Any]]] = {}
    for a in rows["aliases"]:
        key, display = _canonical_path(a["path"])
        alias_map.setdefault(key, []).append({
            "project_id": str(a["project_id"]),
            "path": display,
            "bound_thread_id": a["bound_thread_id"],
        })
    project_map = {str(p["id"]): p for p in rows["projects"]}

    thread_by_id = {str(t["id"]): t for t in rows["threads"]}
    members_by_thread: Dict[str, List[str]] = {}
    for ts in rows["thread_sessions"]:
        members_by_thread.setdefault(str(ts["thread_id"]), []).append(
            str(ts["session_id"]))

    # Associate threads to buckets by canonical repo_root, else through their
    # persisted project_id's aliases when the repo_root is absent/moved.
    threads_by_bucket: Dict[str, List[Dict[str, Any]]] = {}
    project_ids_by_bucket: Dict[str, List[str]] = {}
    for t in rows["threads"]:
        key, _ = _canonical_path(t["repo_root"])
        if key not in buckets:
            # A thread with no sessions in its own repo_root is still a real
            # discoverable project when persisted aliases explain it.
            pid_val = str(t["project_id"]) if t["project_id"] else ""
            for ak, entries in alias_map.items():
                if pid_val and any(e["project_id"] == pid_val for e in entries):
                    key = ak
                    break
        if key not in buckets:
            bucket(t["repo_root"])
        active = members_by_thread.get(str(t["id"]), [])
        threads_by_bucket.setdefault(key, []).append({
            "id": str(t["id"]),
            "title": t["title"] or "",
            "status": t["status"] or "active",
            "origin": t["origin"] or "",
            "project_id": str(t["project_id"]) if t["project_id"] else None,
            "members": len(active),
            "updated_at": float(t["updated_at"] or 0.0),
        })
        if t["project_id"]:
            project_ids_by_bucket.setdefault(key, []).append(str(t["project_id"]))

    cont = _continuity_state(store, list(project_map.keys()))
    items: List[Dict[str, Any]] = []
    for key, b in buckets.items():
        cands = alias_map.get(key, [])
        if not cands:
            # A persisted project whose last_known_path or thread points here
            # is a candidate, not an authority, unless an alias confirms it.
            for pid_val in set(project_ids_by_bucket.get(key, [])):
                p = project_map.get(pid_val)
                if p is None:
                    continue
                pk, _ = _canonical_path(p["last_known_path"])
                if pk == key:
                    cands.append({
                        "project_id": pid_val,
                        "path": str(p["last_known_path"] or "").replace("\\", "/"),
                        "bound_thread_id": None,
                    })
        candidate_ids = sorted({c["project_id"] for c in cands})
        if len(candidate_ids) > 1:
            identity_status = "ambiguous"
            persisted_id = None
        elif len(candidate_ids) == 1:
            persisted_id = candidate_ids[0]
            if key == UNKNOWN_PATH_KEY:
                identity_status = "unknown_path"
            else:
                exists = os.path.isdir(b["display_path"])
                identity_status = "persisted" if exists else "path_missing"
        else:
            persisted_id = None
            if key == UNKNOWN_PATH_KEY:
                identity_status = "unknown_path"
            else:
                exists = os.path.isdir(b["display_path"])
                identity_status = "historical" if exists else "path_missing"

        setting = cont["settings"].get(persisted_id) if persisted_id else None
        if setting == "off":
            continuity_status = "project_disabled"
        elif cont["global_on"] and setting != "off":
            continuity_status = "enabled"
        elif cont["any_authorized"]:
            continuity_status = "authorized_for_other_projects"
        else:
            continuity_status = "not_authorized"
        continuity_enabled = bool(
            (setting == "on") or (setting is None and cont["global_on"]))

        tlist = sorted(threads_by_bucket.get(key, []),
                       key=lambda t: (-t["updated_at"], t["id"]))
        active_threads = [t for t in tlist if t["status"] == "active"]
        providers = dict(sorted(b["providers"].items(),
                                key=lambda kv: (-kv[1], kv[0])))
        item = {
            "key": key,
            "name": (project_map[persisted_id]["display_name"]
                     if persisted_id and project_map.get(persisted_id)
                     and project_map[persisted_id]["display_name"]
                     else b["name"]),
            "path": b["display_path"],
            "known_paths": sorted(b["raw_paths"])[:10],
            "providers": providers,
            "session_count": len(b["session_ids"]),
            "retained_session_count": b["retained_sessions"],
            "last_activity": b["last_activity"],
            "identity_status": identity_status,
            "project_id": persisted_id,
            "candidate_project_ids": candidate_ids,
            "path_exists": (None if key == UNKNOWN_PATH_KEY
                            else os.path.isdir(b["display_path"])),
            "continuity_enabled": continuity_enabled,
            "continuity_status": continuity_status,
            "threads": tlist[:20],
            "thread_count": len(tlist),
            "active_thread_count": len(active_threads),
            "ambiguous_threads": len(active_threads) > 1,
            "discovery_only": persisted_id is None,
        }
        items.append(item)

    # Filters
    filtered = []
    for it in items:
        if repo_q:
            if repo_key is not None:
                # A value containing a path separator is an explicit project
                # path: exact canonical match only, so a sibling whose path
                # merely starts with this one (proj vs proj-zero-touch-test)
                # is never pulled in, for either slash style. A case-variant
                # spelling of the same POSIX path is accepted as a query
                # alias (documented "case-insensitive"); the canonical keys
                # themselves stay case-sensitive on POSIX, so distinct
                # case-differing directories are never merged.
                if (it["key"] != repo_key
                        and it["key"].lower() != repo_key.lower()):
                    continue
            elif repo_q not in it["path"].lower() \
                    and repo_q not in it["name"].lower():
                continue
        if name_q and name_q not in it["name"].lower():
            continue
        if provider_q and provider_q not in it["providers"]:
            continue
        if identity_q and it["identity_status"] != identity_q:
            continue
        filtered.append(it)

    filtered.sort(key=lambda it: (-it["last_activity"], it["key"]))
    total = len(filtered)
    page = filtered[offset:offset + limit]
    return {
        "total": total,
        "returned": len(page),
        "limit": limit,
        "offset": offset,
        "truncated": offset + len(page) < total,
        "projects": page,
    }
