"""R47.2 — native host capability matrix and OpenCode adapter tests.

All data is small synthetic SQLite; no real host, model, or private DB is
touched.  Deterministic import verification uses a fake subprocess runner.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from voyager import api
from voyager.host_adapters import base as native_base
from voyager.host_adapters import opencode as native_opencode
from voyager.model import new_event, new_session
from voyager.store import Store
from voyager.verification_harness import ensure_schema

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def synthetic_db(tmp_path):
    """Small isolated index with 2 projects, 3 providers, 1 shared thread."""
    from voyager import project_identity as pid

    db = tmp_path / "synthetic.db"
    st = Store(db)
    pid.init_project_schema(st)
    ensure_schema(st.con)
    alpha = tmp_path / "proj-alpha"
    beta = tmp_path / "proj-beta"
    alpha.mkdir()
    beta.mkdir()

    def seed(sid, provider, native, repo, events, title=""):
        src = tmp_path / (sid.replace(":", "_") + ".jsonl")
        src.write_text("{}", encoding="utf-8")
        evs = [
            new_event(sid=sid, seq=seq, kind=kind, role=kind,
                      ts=1767000000.0 + i, content=content, origin=origin)
            for i, (seq, kind, content, origin) in enumerate(events)
        ]
        s = new_session(
            id=sid, provider=provider, native_session_id=native,
            title=title or ("%s %s" % (provider, native)),
            started_at=1767000000.0, updated_at=1767000000.0 + len(evs),
            repo_root=str(repo), cwd=str(repo),
            message_count=len(evs), can_resume=True,
        )
        st.replace_session(s, evs, provider, src)

    seed("codex:a1", "codex", "a1", alpha,
         [(1, "user", "Alpha 需求一", "human"),
          (2, "assistant", "Alpha 答复一", "human"),
          (3, "user", "Alpha 需求二", "human"),
          (4, "assistant", "Alpha 答复二", "human")],
         title="Alpha 主开发")
    seed("claude:a2", "claude", "a2", alpha,
         [(1, "user", "Alpha 接续需求", "human"),
          (2, "assistant", "Alpha 接续答复", "human")],
         title="Alpha 接续设计")
    seed("workbuddy:b1", "workbuddy", "b1", beta,
         [(1, "user", "Beta 独立需求", "human"),
          (2, "assistant", "Beta 独立答复", "human")],
         title="Beta 独立聊天")
    tid = st.thread_create(repo_root=str(alpha), title="Alpha 跨 Agent 共享会话")
    assert st.thread_attach(tid, "codex:a1")
    assert st.thread_attach(tid, "claude:a2")
    st.close()
    return {"db": db, "thread_id": tid, "alpha": str(alpha), "beta": str(beta)}


def test_matrix_covers_all_ten_hosts_and_capabilities_with_graded_evidence():
    assert len(native_base.HOSTS) == 10
    assert len(native_base.CAPABILITIES) == 10
    for host in native_base.HOSTS:
        row = native_base.HOST_MATRIX[host]
        assert set(row) == set(native_base.CAPABILITIES)
        for cap in native_base.CAPABILITIES:
            cell = row[cap]
            assert cell["evidence"] in native_base.EVIDENCE_CLASSES
            assert cell["note"]
            assert cell["source"]
            assert cell["evidence"] != native_base.REAL_HOST_VERIFIED
    assert native_base.NATIVE_LIST_SUPPORTED == ("opencode",)
    matrix = native_base.host_matrix_json()
    assert matrix["real_host_verified"] is False
    assert matrix["adapters"]["opencode"]["native_list_supported"] is True


def test_opencode_adapter_plan_is_explicit_and_non_executing():
    plan = native_base.OPENCODE_ADAPTER.plan()
    assert plan["provider"] == "opencode"
    assert plan["native_list_supported"] is True
    assert "sidebar.section" in plan["native_slot_or_entry"]
    assert plan["real_host_verified"] is False
    assert plan["model_invoked"] is False
    assert plan["host_private_db_modified"] is False


def test_opencode_rpc_contract_and_localization_catalogs():
    c = native_opencode.rpc_contract()
    assert c["id"] == "sessionflow"
    methods = set(c["methods"])
    assert methods == {
        "sidebar_projects", "sidebar_chats", "sidebar_session",
        "sidebar_shared", "prepare_native_chat", "import_native_chat",
        "sidebar_status",
    }
    assert c["events"] == {}
    catalogs = native_opencode.localized_catalogs()
    assert set(catalogs) == {"zh-CN", "en"}
    assert set(catalogs["zh-CN"]) == set(catalogs["en"])
    assert catalogs["zh-CN"]["section"] == "sessionFlow 跨 Agent 共享聊天"
    assert catalogs["zh-CN"]["compiled"] == "接续上下文 ≠ 原始聊天"


def test_native_projects_and_chats_are_project_isolated_and_chinese(synthetic_db):
    db = synthetic_db["db"]
    projects = native_opencode.projects(db)
    assert projects["total"] == 2
    labels = {p["name"]: p for p in projects["projects"]}
    alpha = labels["proj-alpha"]
    beta = labels["proj-beta"]
    assert alpha["provider_labels_zh"] == {"codex": "Codex", "claude": "Claude Code"}
    assert beta["provider_labels_zh"] == {"workbuddy": "WorkBuddy"}
    assert alpha["label_zh"] == "proj-alpha"

    alpha_chats = native_opencode.chats(db, project=alpha["key"])
    assert alpha_chats["total"] == 2
    assert {c["provider_label_zh"] for c in alpha_chats["chats"]} == \
        {"Codex", "Claude Code"}
    assert all(c["logical_chat_id"] == synthetic_db["thread_id"]
               for c in alpha_chats["chats"])
    assert all(c["kind_label_zh"] == "共享会话" for c in alpha_chats["chats"])

    beta_chats = native_opencode.chats(db, project=beta["key"])
    assert beta_chats["total"] == 1
    assert beta_chats["chats"][0]["provider_label_zh"] == "WorkBuddy"
    assert beta_chats["chats"][0]["kind_label_zh"] == "独立聊天"
    assert beta_chats["chats"][0]["logical_chat_id"] == "workbuddy:b1"


def test_prepare_native_chat_is_deterministic_and_never_executes(synthetic_db):
    db = synthetic_db["db"]
    tid = synthetic_db["thread_id"]
    a = native_opencode.prepare_native_chat(db, thread_id=tid,
                                            directory=synthetic_db["alpha"])
    b = native_opencode.prepare_native_chat(db, thread_id=tid,
                                            directory=synthetic_db["alpha"])
    assert a["ok"] is True
    assert a["executed"] is False
    assert a["model_invoked"] is False
    assert a["mode"] == "official_session_import"
    # Planned id is deterministic for import idempotency, but is NOT a
    # host-confirmed native identity before official import succeeds.
    assert a["planned_session_id"] == b["planned_session_id"]
    assert a["planned_session_id"].startswith("ses_")
    assert a["native_session_id"] == ""
    assert a["host_confirmed"] is False
    assert a["identity_trust_reason"] == "not_imported_yet"
    assert a["import_payload"]["info"]["id"] == a["planned_session_id"]
    assert a["import_payload"]["info"]["location"]["directory"] == \
        synthetic_db["alpha"]
    assert len(a["import_payload"]["messages"]) == 6
    assert "原始历史与接续上下文分开" in a["notes_zh"][0]
    assert a["raw_history"]["total"] > 0

    gate = native_opencode.import_native_chat(db, thread_id=tid)
    assert gate["executed"] is False
    assert gate["execution_gate"] == "execute=False"

    independent = native_opencode.prepare_native_chat(
        db, session_id="workbuddy:b1")
    assert independent["ok"] is True
    assert independent["mode"] == "existing_native_session"
    # Anti-identity-forgery regression: a foreign agent's native_id is
    # provenance only and must never be claimed as an OpenCode session id.
    assert independent["native_session_id"] == ""
    assert independent["can_open_native_session"] is False
    assert independent["source_native_id"] == "b1"
    assert "不得伪造原生会话身份" in independent["notes_zh"][1]


def test_official_import_execution_reuses_roundtrip_verification(synthetic_db, monkeypatch):
    calls = []

    def fake_import(payload, *, directory, exe=None, env=None, work_dir=None,
                    timeout_s=60.0, runner=None):
        calls.append((payload["info"]["id"], directory))
        return {
            "ok": True,
            "native_session_id": payload["info"]["id"],
            "verified_session_id": payload["info"]["id"],
            "verified_directory": payload["info"]["location"]["directory"],
            "resume_display": "opencode --session %s" % payload["info"]["id"],
            "verified_export": True,
            "roundtrip_message_count": len(payload["messages"]),
            "loss_report": payload.get("loss_report", {}),
        }

    monkeypatch.setattr(native_opencode.oci, "import_into_opencode", fake_import)
    res = native_opencode.import_native_chat(
        synthetic_db["db"], thread_id=synthetic_db["thread_id"],
        directory=synthetic_db["alpha"], execute=True)
    assert res["ok"] is True
    assert res["executed"] is True
    assert len(calls) == 1
    assert calls[0][1] == synthetic_db["alpha"]
    assert res["import_result"]["verified_export"] is True
    assert res["host_confirmed"] is True
    assert res["identity_trust_reason"] == "official_import_export_verified"
    assert res["native_session_id"] == res["planned_session_id"]
    assert res["resume_display"].startswith("opencode --session ses_")


@pytest.mark.parametrize("override,expected_reason", [
    ({"ok": False, "error": "import failed"}, "official_import_failed"),
    ({"verified_export": False}, "export_roundtrip_not_verified"),
    ({"verified_session_id": "ses_forged"}, "session_id_mismatch"),
    ({"verified_directory": "E:/somewhere/else"}, "project_directory_mismatch"),
    ({"verified_directory": ""}, "project_directory_mismatch"),
])
def test_native_identity_rejected_without_host_confirmation_and_ownership(
        synthetic_db, monkeypatch, override, expected_reason):
    """A ses_ prefix alone must never become a trusted native identity."""
    def fake_import(payload, *, directory, exe=None, env=None, work_dir=None,
                    timeout_s=60.0, runner=None):
        return dict({
            "ok": True,
            "native_session_id": payload["info"]["id"],
            "verified_session_id": payload["info"]["id"],
            "verified_directory": payload["info"]["location"]["directory"],
            "resume_display": "opencode --session %s" % payload["info"]["id"],
            "verified_export": True,
        }, **override)

    monkeypatch.setattr(native_opencode.oci, "import_into_opencode", fake_import)
    res = native_opencode.import_native_chat(
        synthetic_db["db"], thread_id=synthetic_db["thread_id"],
        directory=synthetic_db["alpha"], execute=True)
    assert res["host_confirmed"] is False
    assert res["native_session_id"] == ""
    assert res["resume_display"] == ""
    assert expected_reason in res["identity_trust_reason"]


def test_context_hook_text_distinguishes_compiled_context_from_raw_chat(synthetic_db):
    txt = native_opencode.context_hook_text(
        synthetic_db["db"], synthetic_db["thread_id"])
    assert "编译上下文，非原始聊天记录" in txt
    assert "Codex" in txt and "Claude Code" in txt
    assert "完整原始历史请通过 sessionFlow 只读查询获取" in txt


def test_bridge_additive_ops_and_no_schema_bump(synthetic_db):
    assert api.BRIDGE_SCHEMA_VERSION == 1
    info = api.integration_info()
    for op in ("native_host_matrix", "native_host_projects",
               "native_host_chats", "native_host_prepare", "native_host_import"):
        assert op in info["ops"]
    assert "native_host.opencode.sidebar_slot" in info["capabilities"]
    db = synthetic_db["db"]
    r = api.handle_request({"id": 1, "op": "native_host_matrix", "params": {}}, db=db)
    assert r["result"]["native_list_supported_hosts"] == ["opencode"]
    r = api.handle_request({"id": 2, "op": "native_host_projects",
                            "params": {"q": "alpha"}}, db=db)
    assert r["result"]["total"] == 1
    r = api.handle_request({"id": 3, "op": "native_host_chats",
                            "params": {"project": r["result"]["projects"][0]["key"]}}, db=db)
    assert r["result"]["total"] == 2
    r = api.handle_request({"id": 4, "op": "native_host_prepare",
                            "params": {"thread_id": synthetic_db["thread_id"]}}, db=db)
    assert r["result"]["ok"] is True
    assert r["result"]["executed"] is False


def test_generated_capability_matrix_detail_matches_canonical_source():
    """Guard against documentation drift from HOST_MATRIX."""
    sys.path.insert(0, str(ROOT / "docs" / "r472" / "acceptance-harness"))
    import render_matrix  # noqa: E402

    detail = ROOT / "docs" / "r472" / "capability-matrix-detail.md"
    assert detail.read_text(encoding="utf-8") == render_matrix.render()


def test_status_declares_read_only_and_unverified_real_host(synthetic_db):
    st = native_opencode.status(synthetic_db["db"])
    assert st["read_only"] is True
    assert st["native_list_slot"] == "sidebar.section"
    assert st["native_sidebar_slot_kind"] == "plugin_contributed_sidebar_section"
    assert st["extends_default_native_chat_list"] is False
    assert st["real_host_verified"] is False
    assert st["model_invoked"] is False
    assert st["execution"]["connected"] is False
