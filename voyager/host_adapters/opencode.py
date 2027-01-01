"""R47.2 — minimal OpenCode native-host adapter (non-model, read-only core).

Grounded in documented public contracts:

* GUI plugin ``ctx.AddSlot({ at: "sidebar.section" })`` and
  ``ctx.AddCommand`` (OpenCode Desktop GUI plugin contract 1.22);
* ``Server.RpcAsync("sessionflow", method, input)`` (Plugin RPC contract);
* ``ctx.session.hook("context")`` and ``ctx.event.subscribe`` (Server plugin);
* ``opencode session import <json> --standalone --directory <dir>``
  (official native session import, already wrapped in
  :mod:`voyager.integrations.opencode_import`).

Version lock (R47.3): the GUI ``sidebar.section`` slot exists only in upstream
builds newer than the pinned host and is absent from OpenCode 2.0.29; the
official ``session import`` IS present there and lands the chat in the host's
default native list (see :data:`NATIVE_LIST_ENTRY`).  The import path is the
one pursued; the panel path is kept as optional and is not extended.

This module prepares the deterministic read-side payloads and the exact RPC
schema consumed by ``integrations/opencode-sessionflow``.  It never spawns a
model and never writes a second authoritative session store.  An executed,
host-confirmed import records only the lease + pending-attach binding the one
handoff engine records, so the continuation reflows into the shared thread.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .. import chat_sidebar
from ..integrations import opencode_import as oci

#: How a shared chat enters OpenCode's default native list on the pinned host.
#: Source-level evidence at OpenCode 2.0.29 (anomalyco/opencode @ 042d0832):
#: ``SessionTransfer.import`` publishes ``session.created`` through the same
#: projector as a native session; ``session.list`` (``GET /api/session``) is a
#: plain query on ``session_v2`` by project/directory with ``parent_id IS NULL``,
#: which is exactly what the TUI ``/sessions`` picker and the Desktop/Web home
#: index call.  Observed in the real native list query on the pinned host
#: during the R47.3-A authorised isolated run (S2/S3/S9: imported sessions
#: listed, no duplicate on re-import, project isolation).  The TUI/Desktop
#: rendering of that list was NOT observed, so ``real_host_verified`` stays
#: False (evidence layering, R47.4).
NATIVE_LIST_ENTRY: Dict[str, Any] = {
    "mechanism": "official_session_import",
    "host_version": oci.HOST_CONTRACT["opencode_version"],
    "source_commit": oci.HOST_CONTRACT["source_commit"],
    "extends_default_native_chat_list": True,
    "evidence": "REAL_LIST_QUERY_VERIFIED",
    "real_evidence_run": "docs/r473/acceptance/evidence/run2-acceptance-result.json#S2,S3,S9",
    "real_host_verified": False,
    "unverified_aspects": ["GUI/TUI 实际显示", "点击打开与接续", "模型上下文消费", "自动双向同步"],
    "sidebar_slot_min_upstream": "2.6.x (absent in 2.0.29)",
}

PROVIDER_LABELS_ZH: Dict[str, str] = {
    "workbuddy": "WorkBuddy",
    "codex": "Codex",
    "antigravity": "Antigravity",
    "claude": "Claude Code",
    "dsh": "DSH",
    "zcode": "ZCode",
    "grok": "Grok",
    "cursor": "Cursor",
    "kiro": "Kiro",
    "opencode": "OpenCode",
}

UI_TEXT_ZH: Dict[str, str] = {
    "title": "共享聊天",
    "section": "sessionFlow 跨 Agent 共享聊天",
    "projects": "项目",
    "chats": "历史聊天",
    "provider_all": "全部 Agent",
    "shared": "共享会话",
    "independent": "独立聊天",
    "refresh": "刷新共享聊天",
    "empty": "当前项目暂无共享聊天",
    "loading": "正在读取共享索引…",
    "error": "读取共享索引失败，请重试",
    "open": "在 OpenCode 中继续",
    "raw_history": "原始历史（未导入）",
    "compiled": "接续上下文 ≠ 原始聊天",
    "no_list_injection": "此宿主无原生聊天列表扩展接口",
    "no_model_call": "仅准备原生会话，不调用模型",
    "imported": "已准备官方原生会话：",
    "import_failed": "准备原生会话失败：",
}

UI_TEXT_EN: Dict[str, str] = {
    "title": "Shared chats",
    "section": "sessionFlow cross-agent shared chats",
    "projects": "Projects",
    "chats": "Chat history",
    "provider_all": "All agents",
    "shared": "Shared thread",
    "independent": "Independent chat",
    "refresh": "Refresh shared chats",
    "empty": "No shared chats for this project",
    "loading": "Reading shared index...",
    "error": "Failed to read shared index; retry",
    "open": "Continue in OpenCode",
    "raw_history": "Original history (not imported)",
    "compiled": "Continuation context != raw chat",
    "no_list_injection": "This host has no native chat list extension API",
    "no_model_call": "Prepares a native session only; no model call",
    "imported": "Native session prepared: ",
    "import_failed": "Native session preparation failed: ",
}


def _string_schema() -> Dict[str, Any]:
    return {"type": "string"}


def _object_schema(props: Dict[str, Any],
                   required: Optional[List[str]] = None,
                   additional: bool = False) -> Dict[str, Any]:
    return {
        "type": "object",
        "properties": props,
        "required": required or [],
        "additionalProperties": additional,
    }


def rpc_contract() -> Dict[str, Any]:
    """JSON Schema matching ``Rpc.define`` in the OpenCode plugin RPC contract."""
    return {
        "id": "sessionflow",
        "methods": {
            "sidebar_projects": {
                "input": _object_schema({"q": _string_schema()}),
                "output": _object_schema({"result": {"type": "object"}},
                                         ["result"]),
                "errors": {},
            },
            "sidebar_chats": {
                "input": _object_schema({
                    "project": _string_schema(),
                    "q": _string_schema(),
                    "provider": _string_schema(),
                }),
                "output": _object_schema({"result": {"type": "object"}},
                                         ["result"]),
                "errors": {},
            },
            "sidebar_session": {
                "input": _object_schema({
                    "session_id": _string_schema(),
                    "cursor": _string_schema(),
                    "limit": {"type": "integer"},
                }, ["session_id"]),
                "output": _object_schema({"result": {"type": "object"}},
                                         ["result"]),
                "errors": {},
            },
            "sidebar_shared": {
                "input": _object_schema({
                    "thread_id": _string_schema(),
                    "cursor": _string_schema(),
                    "limit": {"type": "integer"},
                    "include_system": {"type": "boolean"},
                }, ["thread_id"]),
                "output": _object_schema({"result": {"type": "object"}},
                                         ["result"]),
                "errors": {},
            },
            "prepare_native_chat": {
                "input": _object_schema({
                    "thread_id": _string_schema(),
                    "session_id": _string_schema(),
                    "directory": _string_schema(),
                }),
                "output": _object_schema({"result": {"type": "object"}},
                                         ["result"]),
                "errors": {},
            },
            "import_native_chat": {
                "input": _object_schema({
                    "thread_id": _string_schema(),
                    "directory": _string_schema(),
                    "execute": {"type": "boolean"},
                }, ["thread_id"]),
                "output": _object_schema({"result": {"type": "object"}},
                                         ["result"]),
                "errors": {},
            },
            "sidebar_status": {
                "input": _object_schema({}),
                "output": _object_schema({"result": {"type": "object"}},
                                         ["result"]),
                "errors": {},
            },
        },
        "events": {},
    }


def localized_catalogs() -> Dict[str, Dict[str, str]]:
    return {"zh-CN": dict(UI_TEXT_ZH), "en": dict(UI_TEXT_EN)}


def _provider_label(provider: str) -> str:
    return PROVIDER_LABELS_ZH.get(provider or "", provider or "未知 Agent")


def projects(db: Optional[Path] = None, q: str = "") -> Dict[str, Any]:
    """Shared project list localized for the OpenCode native sidebar slot."""
    res = chat_sidebar.projects(db, q=q)
    for p in res.get("projects", []):
        p["label_zh"] = p["name"] or "（未识别路径）"
        p["provider_labels_zh"] = {
            k: _provider_label(k) for k in p.get("providers", {})
        }
    res["ui_text_zh"] = dict(UI_TEXT_ZH)
    return res


def chats(db: Optional[Path] = None, project: str = "", q: str = "",
          provider: str = "") -> Dict[str, Any]:
    """Chats for one isolated project, mapped to shared logical identities."""
    res = chat_sidebar.chats(db, project=project, q=q, provider=provider)
    for c in res.get("chats", []):
        tids = c.get("thread_ids") or []
        c["logical_chat_id"] = tids[0] if tids else c["id"]
        c["provider_label_zh"] = _provider_label(c.get("provider", ""))
        c["kind_label_zh"] = UI_TEXT_ZH["shared"] if tids \
            else UI_TEXT_ZH["independent"]
        c["native_session_id"] = c.get("native_id") or ""
    res["provider_labels_zh"] = {
        k: _provider_label(k) for k in res.get("providers", {})
    }
    return res


def status(db: Optional[Path] = None) -> Dict[str, Any]:
    m = chat_sidebar.meta(db)
    return {
        "provider": "opencode",
        # The plugin sidebar slot (upstream >= 2.6.x only): a separate
        # plugin-rendered section, NOT the default native chat list.
        "native_list_slot": "sidebar.section",
        "native_sidebar_slot_kind": "plugin_contributed_sidebar_section",
        "extends_default_native_chat_list": False,
        "sidebar_slot_available_on_pinned_host": False,
        # The official import path (present on the pinned host): the chat IS a
        # first-class entry in the default native list -- seen in the real list
        # query (R47.3-A); its GUI/TUI rendering is not verified.
        "native_list_entry": dict(NATIVE_LIST_ENTRY),
        "import_extends_default_native_chat_list": True,
        "host_contract": dict(oci.HOST_CONTRACT),
        "contract": "1.22",
        "rpc_id": "sessionflow",
        "read_only": True,
        "execute_writes": "lease + pending attach only (sessionFlow bookkeeping)",
        "db_exists": m.get("db_exists", False),
        "counts": m.get("counts", {}),
        "execution": chat_sidebar.execution_status(),
        "ui_text_zh": dict(UI_TEXT_ZH),
        "real_host_verified": False,
        "model_invoked": False,
    }


def prepare_native_chat(
    db: Optional[Path] = None,
    thread_id: str = "",
    session_id: str = "",
    directory: str = "",
    title: str = "",
) -> Dict[str, Any]:
    """Prepare an official OpenCode native-import payload without executing it.

    When ``thread_id`` is supplied, the payload is derived from the shared
    WorkThread's original text events via the existing deterministic
    ``opencode_import`` helpers.  Its ``info.id`` is content-addressed, so
    retrying an unchanged thread reuses OpenCode's native same-id idempotency.
    Raw original history and the compiled continuation context are reported
    separately; no session is imported and no model is called here.
    """
    if not thread_id and not session_id:
        return {"ok": False, "error": "missing_selector",
                "message_zh": "请选择一条共享聊天或独立聊天"}

    store = chat_sidebar.ReadOnlyStore(db)
    try:
        if thread_id:
            trow = store.thread_get(thread_id)
            if trow is None:
                return {"ok": False, "error": "no_such_thread",
                        "message_zh": "未找到该共享聊天"}
            tid = trow["id"]
            events, member_sids = oci.collect_thread_text_events(store, tid)
            # Second switch into OpenCode (R47.4).  On the pinned host the
            # official import never appends to an existing native session, so
            # a native session that already holds every current turn is the
            # one to continue -- addressing the import at its id gets the
            # host's own 409 + export read-back, and mints no duplicate.
            existing = oci.existing_native_sessions(store, tid, events)
            current = next((e for e in existing if e["up_to_date"]), None)
            native_sid = (current["native_session_id"] if current
                          else oci.deterministic_session_id(tid, events))
            raw = chat_sidebar.shared(store.db_path, thread_id=tid, limit=100)
            disp = (trow["title"] if "title" in trow.keys() else "") or title or tid
            dirpath = directory or (
                trow["repo_root"] if "repo_root" in trow.keys() else "") or ""
            payload = oci.build_import_payload(
                events, session_id=native_sid, title=disp[:80],
                directory=dirpath or ".")
            notes = [
                "原始历史与接续上下文分开：导入仅包含可无损映射的文本消息；工具操作、推理过程与附件不迁移，均在 loss_report 中计数。",
                "导入使用官方 opencode session import，不写宿主私有数据库，不调用任何模型。",
                "用户点击后在 OpenCode 宿主内执行；本轮仅准备契约载荷，未真实导入，尚无宿主确认的原生会话身份。",
            ]
            if current:
                notes.append("OpenCode 中已有包含当前全部历史的原生会话 %s，将直接继续该会话，不重复创建。"
                             % native_sid)
            elif existing:
                notes.append(
                    "OpenCode 中已有该聊天的原生会话 %s，但 %s 的官方导入不能向已有会话追加历史（缺少 %d 轮）。"
                    "继续将创建新的原生会话（完整快照），原会话保留不变。"
                    % (existing[0]["native_session_id"],
                       oci.HOST_CONTRACT["opencode_version"],
                       existing[0]["missing_turns"]))
            return {
                "ok": True,
                "mode": "official_session_import",
                "model_invoked": False,
                "executed": False,
                "thread_id": tid,
                # Content-addressed planned id for official import idempotency,
                # or the id of an existing native session that is already
                # current.  It is NOT a host-confirmed native identity yet.
                "planned_session_id": native_sid,
                "native_session_id": "",
                "host_confirmed": False,
                "identity_trust_reason": "not_imported_yet",
                "resume_display": "",
                "planned_resume_display": "opencode --session %s" % native_sid,
                "member_session_ids": member_sids,
                "import_payload": payload,
                "native_sync": {
                    "host_updates_existing_session": False,
                    "existing_native_sessions": existing,
                    "action": ("resume_existing_native_session" if current else
                               "create_new_native_session" if existing else
                               "no_existing_native_session"),
                },
                "raw_history": {
                    "total": raw.get("total", 0),
                    "contract": raw.get("contract", {}),
                },
                "notes_zh": notes,
            }

        srow = store.q(
            "SELECT id, provider, native_id, title, repo_root, cwd "
            "FROM sessions WHERE id=?", (session_id,))
        if not srow:
            return {"ok": False, "error": "no_such_session",
                    "message_zh": "未找到该独立聊天"}
        s = srow[0]
        raw = chat_sidebar.session(store.db_path, session_id=session_id, limit=100)
        return {
            "ok": True,
            "mode": "existing_native_session",
            "model_invoked": False,
            "executed": False,
            "session_id": s["id"],
            "provider": s["provider"],
            "provider_label_zh": _provider_label(s["provider"]),
            # Provenance only. Never expose this as an OpenCode native session
            # identity: claiming another agent's native_id would forge identity.
            "source_native_id": s["native_id"] or "",
            "native_session_id": "",
            "can_open_native_session": False,
            "title": s["title"] or s["native_id"] or s["id"],
            "directory": s["repo_root"] or s["cwd"] or "",
            "raw_history": {"total": raw.get("total", 0)},
            "notes_zh": [
                "该聊天来自 %s，OpenCode 无法直接恢复其他 Agent 的原生会话。" %
                _provider_label(s["provider"]),
                "如需在 OpenCode 中继续，须先通过 WorkThread 共享会话导入官方原生会话；不得伪造原生会话身份。",
            ],
        }
    finally:
        store.close()


def bind_native_session(db: Optional[Path], thread_id: str, native_sid: str,
                        directory: str, member_session_ids: Optional[List[str]] = None,
                        ) -> Dict[str, Any]:
    """Bind a host-confirmed native session to its shared WorkThread.

    Mirrors the one handoff engine's OpenCode branch
    (:mod:`voyager.continuity`): take the single-writer lease for the host and
    record the pending attach keyed by the EXACT native id, so the next scan
    attaches the continuation by identity
    (:func:`voyager.auto.resolve_pending_attaches`) instead of leaving it as an
    orphan that never reflows.  This is sessionFlow's own bookkeeping; no chat
    history is written.
    """
    from ..store import Store

    store = Store(db)
    try:
        session_id = "opencode:" + native_sid
        if store.q("SELECT 1 AS x FROM thread_sessions WHERE thread_id=? AND session_id=?",
                   (thread_id, session_id)):
            return {"pending_recorded": False, "session_id": session_id,
                    "reason": "native_session_already_member"}
        source_provider = source_session = None
        if member_session_ids:
            row = store.q("SELECT provider, native_id FROM sessions WHERE id=?",
                          (member_session_ids[0],))
            if row:
                source_provider, source_session = row[0]["provider"], row[0]["native_id"]
        lease_token = None
        try:
            granted, lease = store.thread_lease_acquire(
                thread_id, "opencode", native_session_id=native_sid,
                pid=os.getpid(), steal=True)
            if granted and lease:
                lease_token = lease["lease_token"]
        except Exception:
            lease_token = None
        store.pending_record(
            thread_id, "opencode", native_session_id=native_sid,
            note="opencode official session import (%s)" % native_sid,
            repo_root=directory, cwd=directory,
            source_provider=source_provider, source_session=source_session,
            lease_token=lease_token)
        return {"pending_recorded": True, "session_id": session_id,
                "lease_token": lease_token}
    finally:
        store.close()


def import_native_chat(
    db: Optional[Path] = None,
    thread_id: str = "",
    directory: str = "",
    execute: bool = False,
    exe: Optional[str] = None,
    runner: Optional[Callable[..., Any]] = None,
) -> Dict[str, Any]:
    """Official OpenCode ``session import`` bridge, gated by ``execute``.

    With ``execute=False`` (default) returns the deterministic payload only.
    With ``execute=True`` — called only after an explicit user click in a
    real OpenCode host — reuses :func:`opencode_import.import_into_opencode`
    with its offline model guard and export verification.  It never prompts a
    model and never writes sessionFlow's index.  A host-confirmed import then
    records the lease + pending-attach binding (see :func:`bind_native_session`)
    so the user's continuation reflows into the same shared chat.
    """
    prepared = prepare_native_chat(db=db, thread_id=thread_id, directory=directory)
    if not prepared.get("ok") or prepared.get("mode") != "official_session_import":
        return prepared
    if not execute:
        return dict(prepared, executed=False, execution_gate="execute=False",
                    pending_recorded=False)
    payload = prepared["import_payload"]
    requested_dir = str(Path(payload["info"]["location"]["directory"] or directory or ".").resolve())
    result = oci.import_into_opencode(
        payload, directory=requested_dir,
        exe=exe, work_dir=Path(str(db)).parent if db else None, runner=runner)
    # A native session identity is trusted only when the official import
    # succeeded, its export round-trip confirmed the exact planned id, and the
    # exported project directory matches the shared project's ownership.
    sid = result.get("verified_session_id") or result.get("native_session_id") or ""
    exp_dir = result.get("verified_directory") or ""
    reasons = []
    if result.get("ok") is not True:
        reasons.append("official_import_failed")
    if result.get("verified_export") is not True:
        reasons.append("export_roundtrip_not_verified")
    if sid != prepared["planned_session_id"]:
        reasons.append("session_id_mismatch")
    if not exp_dir or Path(exp_dir).resolve() != Path(requested_dir).resolve():
        reasons.append("project_directory_mismatch")
    host_confirmed = not reasons
    binding = (bind_native_session(
        db, prepared["thread_id"], sid, requested_dir,
        prepared.get("member_session_ids")) if host_confirmed
        else {"pending_recorded": False,
              "reason": "native_identity_not_confirmed"})
    return dict(prepared, executed=True, **{
        "import_result": result,
        "host_confirmed": host_confirmed,
        "identity_trust_reason": ("official_import_export_verified" if host_confirmed
                                  else ",".join(reasons)),
        "native_session_id": sid if host_confirmed else "",
        "resume_display": result.get("resume_display", "") if host_confirmed else "",
        "already_existed": bool(result.get("already_existed")),
        "pending_recorded": bool(binding.get("pending_recorded")),
        "reflow_binding": binding,
    })


def context_hook_text(db: Optional[Path] = None, thread_id: str = "") -> str:
    """Chinese factual context for ``ctx.session.hook('context')``.

    This is compiled continuation context, explicitly labelled as NOT the
    original raw chat, and contains no instruction to call any external agent.
    """
    if not thread_id:
        return ""
    store = chat_sidebar.ReadOnlyStore(db)
    try:
        row = store.thread_get(thread_id)
        if row is None:
            return ""
        shares = store.q(
            "SELECT ts.ord, s.provider, s.native_id, s.title "
            "FROM thread_sessions ts JOIN sessions s ON s.id = ts.session_id "
            "WHERE ts.thread_id=? ORDER BY ts.ord, s.started_at", (thread_id,))
        lines = [
            "sessionFlow 共享会话（编译上下文，非原始聊天记录）",
            "共享聊天 ID：%s" % thread_id,
            "标题：%s" % ((row["title"] if "title" in row.keys() else "") or "未命名"),
            "成员原生会话（按投影顺序，不代表真实因果）：",
        ]
        for r in shares:
            lines.append("- %s · %s · %s" % (
                r["ord"], _provider_label(r["provider"]), r["native_id"]))
        lines.append(            "完整原始历史请通过 sessionFlow 只读查询获取，不要把本段编译上下文当成原始聊天。")
        return "\n".join(lines)
    finally:
        store.close()
