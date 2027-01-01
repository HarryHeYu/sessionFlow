"""R47.1 — formal read-only query layer and execution boundary for the
Chinese shared-chat sidebar.

This is the single Core-side contract used by the VS Code extension's
``voyager-sidebar`` views and by the lightweight local Web entry.  It is
additive: no existing CLI / MCP / API shape is changed.

Boundaries (deliberate):

* All queries open SQLite with ``mode=ro`` through :class:`ReadOnlyStore` and
  never create, migrate or write an index.  ``events`` are read only.
* ``entry_id`` is the unique render key within one projection;
  ``logical_event_id`` is the content-addressed identity that stays stable
  across re-indexing.  Duplicate ``(sid, seq)`` rows are never deduplicated.
* Real execution is NOT connected.  :func:`simulate_turn` is a clearly marked
  deterministic test adapter; its output is never presented as raw chat or a
  real model reply.  :func:`ExecutionAdapter` is the minimal R47.2 seam.
"""
from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import paths, project_identity as pid
from .shared_timeline import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    INJECTION_ORIGINS,
    RAW_CHAT_KINDS,
    build_shared_timeline,
)
from .util import event_digest

UNKNOWN_KEY = "__unknown__"

EXECUTION_STATUS: Dict[str, Any] = {
    "connected": False,
    "mode": "unconnected",
    "simulation_available": True,
    "message": (
        "真实执行未接入：当前界面仅用于浏览历史；发送为确定性模拟演示，"
        "不调用任何 Agent 或模型，不写入历史。"
    ),
}

SIDEBAR_CONTRACT: Dict[str, Any] = {
    "read_only": True,
    "entry_id": "unique render key within one projection (includes row_id)",
    "logical_event_id": "content-addressed logical identity, stable across re-index",
    "duplicate_policy": "no deduplication; every indexed row is emitted",
    "continuation_included": False,
    "execution": "unconnected; deterministic simulated adapter only",
}


def _clamp(value: Any, default: int, maximum: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, min(maximum, n))


def display_path(path: Any) -> str:
    p = str(path or "").replace("\\", "/")
    while "//" in p:
        p = p.replace("//", "/")
    return p.rstrip("/")


class ReadOnlyStore:
    """Minimal read-only Store surface required by ``shared_timeline``."""

    def __init__(self, db: Optional[Path] = None):
        resolved = paths.resolve_db_path(db) if db is not None else \
            paths.resolve_db_path()
        self.db_path = resolved
        if not Path(resolved).exists():
            self.con = sqlite3.connect(":memory:")
            self.empty = True
        else:
            uri = "file:%s?mode=ro" % Path(resolved).as_posix()
            self.con = sqlite3.connect(uri, uri=True, timeout=30)
            self.empty = False
        self.con.row_factory = sqlite3.Row

    def q(self, sql: str, args: tuple = ()) -> List[sqlite3.Row]:
        if self.empty:
            return []
        return self.con.execute(sql, args).fetchall()

    def thread_member_ids(self, tid: str) -> List[str]:
        """Read-only member order, matching ``Store.thread_member_ids``."""
        return [r["session_id"] for r in self.q(
            "SELECT session_id FROM thread_sessions WHERE thread_id=? ORDER BY ord",
            (tid,))]

    def thread_get(self, tid: str):
        rows = self.q("SELECT * FROM threads WHERE id=?", (tid,))
        if rows:
            return rows[0]
        esc = tid.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = self.q(
            "SELECT * FROM threads WHERE id LIKE ? ESCAPE '\\' ORDER BY id",
            (esc,))
        return rows[0] if len(rows) == 1 else None

    def close(self) -> None:
        self.con.close()


def _store(db: Optional[Path] = None) -> ReadOnlyStore:
    return ReadOnlyStore(db)


def _project_key(raw: Any) -> str:
    return pid.norm_key(raw) if raw else UNKNOWN_KEY


def _thread_map(store: ReadOnlyStore):
    rows = list(store.q("SELECT thread_id, session_id FROM thread_sessions"))
    by_sid: Dict[str, List[str]] = defaultdict(list)
    members: Counter = Counter()
    for r in rows:
        by_sid[r["session_id"]].append(r["thread_id"])
        members[r["thread_id"]] += 1
    return by_sid, members


def meta(db: Optional[Path] = None) -> Dict[str, Any]:
    store = _store(db)
    try:
        counts = {}
        for table in ("sessions", "events", "threads", "thread_sessions"):
            try:
                rows = store.q("SELECT COUNT(*) FROM %s" % table)
                counts[table] = rows[0][0] if rows else 0
            except sqlite3.Error:
                counts[table] = 0
        return {
            "db_path": display_path(store.db_path),
            "db_exists": not store.empty,
            "mode": "read-only",
            "counts": counts,
            "execution": dict(EXECUTION_STATUS),
            "contract": dict(SIDEBAR_CONTRACT),
            "generated_at": time.time(),
        }
    finally:
        store.close()


def projects(db: Optional[Path] = None, q: str = "") -> Dict[str, Any]:
    """Discover projects from indexed sessions and threads, strictly isolated."""
    store = _store(db)
    try:
        sessions = list(store.q(
            "SELECT id, provider, native_id, title, started_at, updated_at, "
            "cwd, repo_root, message_count, source_state FROM sessions"))
        threads = list(store.q(
            "SELECT id, repo_root, title, status, updated_at FROM threads"))
        by_sid, members = _thread_map(store)
    finally:
        store.close()

    groups: Dict[str, Dict[str, Any]] = {}
    for s in sessions:
        raw = s["repo_root"] or s["cwd"] or ""
        key = _project_key(raw)
        disp = "（未识别路径）" if key == UNKNOWN_KEY else display_path(raw)
        g = groups.setdefault(key, {
            "key": key, "path": disp, "name": Path(disp).name or disp,
            "unknown": key == UNKNOWN_KEY,
            "providers": Counter(), "session_count": 0,
            "last_updated": 0.0, "threads": [], "shared_sessions": 0,
        })
        g["providers"][s["provider"]] += 1
        g["session_count"] += 1
        g["last_updated"] = max(g["last_updated"], s["updated_at"] or 0.0)
        if by_sid.get(s["id"]):
            g["shared_sessions"] += 1
    for t in threads:
        if not t["repo_root"]:
            continue
        key = _project_key(t["repo_root"])
        if key in groups:
            groups[key]["threads"].append({
                "id": t["id"], "title": t["title"] or "",
                "status": t["status"] or "active",
                "members": members.get(t["id"], 0),
            })
    ql = (q or "").strip().lower()
    out = []
    for g in groups.values():
        if ql and ql not in g["name"].lower() and ql not in g["path"].lower():
            continue
        g["providers"] = dict(sorted(g["providers"].items(),
                                     key=lambda kv: (-kv[1], kv[0])))
        g["thread_count"] = len(g["threads"])
        g["active_thread_count"] = sum(
            1 for t in g["threads"] if t["status"] == "active")
        out.append(g)
    out.sort(key=lambda g: (g["unknown"], -(g["last_updated"] or 0.0)))
    return {"total": len(out), "projects": out, "contract": dict(SIDEBAR_CONTRACT)}


def chats(db: Optional[Path] = None, project: str = "", q: str = "",
          provider: str = "") -> Dict[str, Any]:
    """Chats belonging to exactly one normalized project key."""
    store = _store(db)
    try:
        rows = list(store.q(
            "SELECT id, provider, native_id, title, started_at, updated_at, "
            "cwd, repo_root, message_count, tool_count, source_state "
            "FROM sessions"))
        by_sid, _ = _thread_map(store)
    finally:
        store.close()

    sess = [s for s in rows if _project_key(s["repo_root"] or s["cwd"] or "")
            == (project or "")]
    ql = (q or "").strip().lower()
    out = []
    for s in sess:
        if provider and s["provider"] != provider:
            continue
        tids = by_sid.get(s["id"], [])
        title = s["title"] or s["native_id"] or s["id"]
        if ql and ql not in title.lower() and ql not in s["id"].lower() \
                and ql not in (s["provider"] or "").lower():
            continue
        out.append({
            "id": s["id"], "provider": s["provider"],
            "native_id": s["native_id"], "title": title,
            "started_at": s["started_at"], "updated_at": s["updated_at"],
            "message_count": s["message_count"], "tool_count": s["tool_count"],
            "source_state": s["source_state"] or "ACTIVE_SOURCE",
            "thread_ids": tids, "shared": bool(tids),
        })
    out.sort(key=lambda x: -(x["updated_at"] or 0.0))
    providers = dict(sorted(Counter(s["provider"] for s in sess).items()))
    return {"project": project or "", "total": len(out), "chats": out,
            "providers": providers, "contract": dict(SIDEBAR_CONTRACT)}


# ---------------------------------------------------------------------------
# raw session history: full bounded cursor pagination with collision handling
# ---------------------------------------------------------------------------

def _cursor_pack(key: tuple, prefix_hash: str) -> str:
    raw = json.dumps({"v": 1, "k": list(key), "h": prefix_hash},
                     separators=(",", ":"), ensure_ascii=True)
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def _cursor_unpack(token: str):
    if not isinstance(token, str) or not token.strip():
        return None
    try:
        pad = "=" * (-len(token) % 4)
        obj = json.loads(base64.urlsafe_b64decode(token + pad).decode("utf-8"))
        if not isinstance(obj, dict) or obj.get("v") != 1:
            return None
        k, h = obj.get("k"), obj.get("h")
        if not isinstance(k, list) or len(k) != 4 or not isinstance(h, str) \
                or len(h) != 64:
            return None
        return (float(k[0]), int(k[1]), int(k[2]), str(k[3])), h
    except (TypeError, ValueError, KeyError):
        return None


def _raw_sort_key(e: Dict[str, Any]) -> tuple:
    ts, seq = e.get("ts"), e.get("seq")
    return (float(ts) if ts is not None else -1.0,
            int(seq) if seq is not None else -1,
            int(e.get("row_id") or 0), str(e["entry_id"]))


def _raw_fingerprint(e: Dict[str, Any]) -> str:
    # Stable across row_id re-index; detects content/order/occurrence changes.
    payload = [e["logical_event_id"], e.get("seq"), e.get("ts"),
               e.get("kind"), e.get("content_version"),
               e.get("seq_collision"), e.get("occurrence"),
               e.get("occurrence_total")]
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


def _raw_prefix_hash(entries: List[Dict[str, Any]], upto: tuple) -> str:
    h = hashlib.sha256()
    for e in entries:
        if _raw_sort_key(e) > upto:
            break
        h.update(_raw_fingerprint(e).encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def _raw_entries(store: ReadOnlyStore, sid: str) -> List[Dict[str, Any]]:
    rows = list(store.q(
        "SELECT id, sid, ts, seq, kind, role, content, tool_name, tool_call_id, "
        "tool_input, tool_output, command, exit_code, file_path, origin "
        "FROM events WHERE sid=? "
        "ORDER BY (seq IS NULL) ASC, seq ASC, id ASC", (sid,)))
    counts: Counter = Counter(r["seq"] for r in rows if r["seq"] is not None)
    seen: Counter = Counter()
    out: List[Dict[str, Any]] = []
    for r in rows:
        version = event_digest(r["kind"], r["content"], r["command"],
                               r["tool_output"], r["tool_call_id"],
                               r["exit_code"])
        seq = r["seq"]
        origin = r["origin"]
        is_injection = (origin in INJECTION_ORIGINS
                        or r["kind"] in ("meta", "snapshot"))
        total = counts.get(seq, 1) if seq is not None else 1
        occ = 1
        if seq is not None:
            seen[seq] += 1
            occ = seen[seq]
        logical = ("%s:%s" % (sid, seq)) if seq is not None else \
            ("%s:row:%s" % (sid, r["id"]))
        if seq is not None and total > 1:
            logical = "%s:%s#%s:%s" % (sid, seq, occ, version[:8])
        entry_id = "%s:row:%s" % (logical, r["id"])
        out.append({
            "entry_id": entry_id,
            "logical_event_id": logical,
            "row_id": r["id"], "session_id": sid, "seq": seq, "ts": r["ts"],
            "kind": r["kind"], "role": r["role"], "origin": origin,
            "content_version": version, "event_digest": version[:8],
            "is_injection": is_injection,
            "is_raw_chat": bool(r["kind"] in RAW_CHAT_KINDS and not is_injection),
            "seq_collision": seq is not None and total > 1,
            "occurrence": occ, "occurrence_total": total,
            "content": r["content"] or "", "tool_name": r["tool_name"],
            "tool_call_id": r["tool_call_id"],
            "tool_input": r["tool_input"] or "",
            "tool_output": r["tool_output"] or "",
            "command": r["command"] or "", "exit_code": r["exit_code"],
            "file_path": r["file_path"],
        })
    out.sort(key=_raw_sort_key)
    return out


def session(db: Optional[Path] = None, session_id: str = "", cursor: str = "",
            limit: int = DEFAULT_LIMIT) -> Dict[str, Any]:
    """Full original chat history with stable cursor pagination."""
    store = _store(db)
    try:
        s = store.q(
            "SELECT id, provider, native_id, title, started_at, updated_at, "
            "cwd, repo_root, message_count, tool_count, source_state, model "
            "FROM sessions WHERE id=?", (session_id,))
        if not s:
            return {"error": "no such session: %s" % session_id}
        s = s[0]
        by_sid, _ = _thread_map(store)
        entries = _raw_entries(store, session_id)
    finally:
        store.close()

    limit = _clamp(limit, DEFAULT_LIMIT, MAX_LIMIT) or DEFAULT_LIMIT
    cursor = cursor.strip() if isinstance(cursor, str) else ""
    total = len(entries)
    if cursor:
        parsed = _cursor_unpack(cursor)
        if parsed is None:
            return {"error": "invalid_cursor", "stale": False,
                    "message": "游标无效，请从头刷新历史"}
        after, want = parsed
        if _raw_prefix_hash(entries, after) != want:
            return {"error": "stale_cursor", "stale": True,
                    "refresh_required": True, "total": total,
                    "message": "历史已更新，请刷新"}
        remaining = [e for e in entries if _raw_sort_key(e) > after]
        page = remaining[:limit]
        has_more = len(remaining) > limit
    else:
        page = entries[:limit]
        has_more = total > limit
    next_cursor = None
    if has_more and page:
        last = _raw_sort_key(page[-1])
        next_cursor = _cursor_pack(last, _raw_prefix_hash(entries, last))
    raw_path = s["repo_root"] or s["cwd"] or ""
    return {
        "session": {
            "id": s["id"], "provider": s["provider"],
            "native_id": s["native_id"], "title": s["title"] or s["native_id"],
            "started_at": s["started_at"], "updated_at": s["updated_at"],
            "repo": display_path(raw_path),
            "message_count": s["message_count"], "tool_count": s["tool_count"],
            "source_state": s["source_state"] or "ACTIVE_SOURCE",
            "model": s["model"], "thread_ids": by_sid.get(s["id"], []),
        },
        "total": total, "returned": len(page), "limit": limit,
        "cursor": cursor or None, "next_cursor": next_cursor,
        "has_more": has_more, "entries": page,
        "contract": dict(SIDEBAR_CONTRACT),
    }


def shared(db: Optional[Path] = None, thread_id: str = "", cursor: str = "",
           limit: int = DEFAULT_LIMIT, include_system: bool = False,
           include_tools: bool = True) -> Dict[str, Any]:
    """Shared-chat projection over one WorkThread (never a continuation)."""
    # Close the read-only handle on every exit like the other projections do:
    # a lingering connection held the index file open until garbage collection
    # and blocked deleting a scratch index on Windows (R47.3-A).
    store = _store(db)
    try:
        res = build_shared_timeline(
            store, thread_id, limit=limit, cursor=cursor,
            include_system=include_system, include_tools=include_tools)
    finally:
        store.close()
    if res.get("error") == "stale_cursor":
        res["stale"] = True
    res["contract"] = dict(res.get("contract") or {}, **SIDEBAR_CONTRACT)
    return res


def execution_status() -> Dict[str, Any]:
    return dict(EXECUTION_STATUS)


class ExecutionAdapter:
    """Minimal R47.2 execution seam.  No real agent is invoked here.

    A future adapter must implement ``send`` / ``cancel`` / ``status`` and
    return an explicit native session identity plus streaming events; until
    then the default adapter refuses real execution and marks all simulated
    output clearly.
    """

    def status(self) -> Dict[str, Any]:
        return execution_status()

    def send(self, **kwargs) -> Dict[str, Any]:
        raise NotImplementedError(
            "真实执行未接入；R47.2 需提供官方 CLI/SDK/ACP 执行适配器")

    def cancel(self, **kwargs) -> Dict[str, Any]:
        return {"simulated": True, "status": "cancelled",
                "connected": False, "message": "真实执行未接入，无运行中的请求可取消"}


def simulate_turn(agent: str = "", thread_id: str = "", session_id: str = "",
                  text: str = "", outcome: str = "ok",
                  db: Optional[Path] = None) -> Dict[str, Any]:
    """Deterministic test adapter — explicitly simulated, never writes to DB.

    ``outcome`` supports ``ok`` / ``failed`` / ``cancelled`` so the UI can be
    verified for streaming, failure and cancellation without any model call.
    """
    del db  # intentionally read-only: simulation never touches the index
    body = (text or "").strip()
    if not body:
        return {"error": "empty_message", "simulated": True,
                "message": "请输入消息内容"}
    if outcome not in ("ok", "failed", "cancelled"):
        return {"error": "invalid_outcome", "simulated": True}
    ident = hashlib.sha256(
        ("%s|%s|%s|%s|%s" % (agent, thread_id, session_id, body, outcome))
        .encode("utf-8")).hexdigest()[:12]
    base = {
        "simulated": True, "connected": False,
        "mode": "deterministic_test_adapter",
        "agent": agent or "未指定", "thread_id": thread_id or "",
        "session_id": session_id or "", "turn_id": "sim:%s" % ident,
        "notice": "模拟演示 · 未调用模型 · 未写入历史",
        "logical_chat_identity_preserved": True,
        "is_raw_chat": False,
    }
    if outcome == "failed":
        return dict(base, status="failed",
                    error="模拟执行失败（确定性测试适配器，未调用真实 Agent）",
                    events=[], stream=[])
    if outcome == "cancelled":
        return dict(base, status="cancelled",
                    message="模拟执行已取消（确定性测试适配器）",
                    events=[], stream=[])
    reply = "【模拟回复 · 非真实模型输出】已收到：%s" % body[:120]
    chunks = [reply[:i] for i in range(0, len(reply), 16)] or [reply]
    events = [
        {"entry_id": "sim:%s:user" % ident, "logical_event_id": "sim:%s:user" % ident,
         "kind": "user", "role": "user", "content": body,
         "simulated": True, "is_raw_chat": False,
         "seq_collision": False, "occurrence": 1, "occurrence_total": 1},
        {"entry_id": "sim:%s:assistant" % ident,
         "logical_event_id": "sim:%s:assistant" % ident,
         "kind": "assistant", "role": "assistant", "content": reply,
         "simulated": True, "is_raw_chat": False,
         "seq_collision": False, "occurrence": 1, "occurrence_total": 1},
    ]
    stream = [{"index": i, "delta": chunks[i] if i else chunks[0],
               "simulated": True, "done": i == len(chunks) - 1}
              for i in range(len(chunks))]
    return dict(base, status="ok", events=events, stream=stream)
