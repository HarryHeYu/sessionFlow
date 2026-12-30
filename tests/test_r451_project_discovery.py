"""R45.1 — deterministic project discovery & MCP configuration reliability."""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

from voyager import dashboard, mcp_server, project_discovery, project_identity
from voyager.integrations.workbuddy import (
    MANAGED_BEGIN, MANAGED_END, SKILL_BODY, WorkBuddyIntegration,
)
from voyager.model import new_event, new_session
from voyager.store import Store


def _seed(store: Store, sid: str, provider: str, native: str, repo: str,
          title: str, content: str, *, ts: float = 1000.0) -> None:
    src = Path(str(store.db_path)).parent / (sid.replace(":", "_") + ".jsonl")
    src.write_text("{}", encoding="utf-8")
    s = new_session(id=sid, provider=provider, native_session_id=native,
                    title=title, started_at=ts, updated_at=ts + 100,
                    repo_root=repo, cwd=repo, message_count=2)
    evs = [new_event(sid=sid, seq=1, kind="user", ts=ts, content=content),
           new_event(sid=sid, seq=2, kind="assistant", ts=ts + 100,
                     content="Marker:%s" % native)]
    store.replace_session(s, evs, provider, src)


@pytest.fixture()
def sim(tmp_path):
    db = tmp_path / "index.db"
    st = Store(db)
    a = str(tmp_path / "proj-a")
    b = str(tmp_path / "proj-b")
    c = str(tmp_path / "proj-c")
    d = str(tmp_path / "proj-d")
    same1 = str(tmp_path / "same" / "app")
    same2 = str(tmp_path / "other" / "app")
    _seed(st, "codex:a1", "codex", "a1", a, "A auth", "A_MARKER", ts=1000)
    _seed(st, "codex:a2", "codex", "a2", a, "A auth 2", "A_MARKER", ts=1100)
    _seed(st, "antigravity:b1", "antigravity", "b1", b, "B index", "B_MARKER", ts=1200)
    _seed(st, "workbuddy:c1", "workbuddy", "c1", c, "C search", "C1_MARKER", ts=1300)
    _seed(st, "zcode:c2", "zcode", "c2", c, "C export", "C2_MARKER", ts=1400)
    _seed(st, "grok:c3", "grok", "c3", c, "C search 2", "C1_MARKER", ts=1500)
    _seed(st, "kiro:d1", "kiro", "d1", d, "D orphan", "D_MARKER", ts=1600)
    _seed(st, "cursor:s1", "cursor", "s1", same1, "Same name 1", "SAME1", ts=1700)
    _seed(st, "claude:s2", "claude", "s2", same2, "Same name 2", "SAME2", ts=1750)
    ta = st.thread_create(repo_root=a, title="A: OAuth", goal="A_MARKER")
    tc1 = st.thread_create(repo_root=c, title="C: Search UI", goal="C1_MARKER")
    tc2 = st.thread_create(repo_root=c, title="C: Export", goal="C2_MARKER")
    for tid, sids in ((ta, ["codex:a1", "codex:a2"]),
                      (tc1, ["workbuddy:c1", "grok:c3"]),
                      (tc2, ["zcode:c2"])):
        for sid in sids:
            st.thread_attach(tid, sid)
    st.close()
    return {"db": db, "a": a, "b": b, "c": c, "d": d,
            "same1": same1, "same2": same2,
            "ta": ta, "tc1": tc1, "tc2": tc2}


def _snapshot(store: Store) -> tuple:
    con = store.con
    return tuple(
        con.execute("SELECT COUNT(*) FROM " + t).fetchone()[0]
        for t in ("projects", "project_aliases", "threads", "thread_sessions",
                  "sessions", "events"))


def test_discovery_reports_all_historical_projects_without_writes(sim, monkeypatch):
    Path(sim["b"]).mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("VOYAGER_DB", str(sim["db"]))
    st = Store(sim["db"])
    before = _snapshot(st)
    res = project_discovery.discover_projects(st)
    assert _snapshot(st) == before
    st.close()
    paths = {p["path"].replace("\\", "/").rstrip("/").lower(): p
             for p in res["projects"]}
    assert res["total"] == 6
    assert len(paths) == 6
    assert sim["d"].replace("\\", "/").lower() in paths
    assert paths[sim["d"].replace("\\", "/").lower()]["thread_count"] == 0
    assert paths[sim["a"].replace("\\", "/").lower()]["providers"] == {"codex": 2}
    b = paths[sim["b"].replace("\\", "/").lower()]
    assert b["identity_status"] == "historical" and b["discovery_only"] is True
    assert res["projects"] == sorted(
        res["projects"], key=lambda p: (-p["last_activity"], p["key"]))


def test_discovery_filters_and_bounded_pagination(sim):
    st = Store(sim["db"])
    p1 = project_discovery.discover_projects(st, provider="antigravity")
    assert p1["total"] == 1 and p1["projects"][0]["name"] == "proj-b"
    p2 = project_discovery.discover_projects(st, name="app")
    assert p2["total"] == 2  # same name, different paths, never merged
    p3 = project_discovery.discover_projects(st, limit=2, offset=0)
    assert p3["returned"] == 2 and p3["truncated"] is True
    p4 = project_discovery.discover_projects(st, limit=2, offset=2)
    assert p4["returned"] == 2
    assert p4["projects"][0]["key"] != p3["projects"][0]["key"]
    st.close()


def test_discovery_persisted_identity_ambiguity_and_missing_path(sim):
    Path(sim["a"]).mkdir(parents=True, exist_ok=True)
    Path(sim["b"]).mkdir(parents=True, exist_ok=True)
    st = Store(sim["db"])
    st.q("INSERT INTO projects(id,display_name,last_known_path,auto_thread) "
         "VALUES ('prj_a','A Persisted',?,NULL)", (sim["a"],))
    st.q("INSERT INTO project_aliases(project_id,path,path_key,active) "
         "VALUES ('prj_a',?,?,1)",
         (sim["a"], project_identity.norm_key(sim["a"])))
    st.con.commit()
    res = project_discovery.discover_projects(st)
    a = next(p for p in res["projects"] if p["path"].replace("\\", "/").lower()
             == sim["a"].replace("\\", "/").lower())
    assert a["identity_status"] == "persisted" and a["project_id"] == "prj_a"
    # Two persisted projects claim the same canonical alias -> ambiguous, no guess
    st.q("INSERT INTO projects(id,display_name,last_known_path,auto_thread) "
         "VALUES ('prj_b','B Persisted',?,NULL)", (sim["b"],))
    st.q("INSERT INTO project_aliases(project_id,path,path_key,active) "
         "VALUES ('prj_a',?,?,1),('prj_b',?,?,1)",
         (sim["b"], project_identity.norm_key(sim["b"]), sim["b"], project_identity.norm_key(sim["b"])))
    st.con.commit()
    res2 = project_discovery.discover_projects(st)
    b = next(p for p in res2["projects"] if p["path"].replace("\\", "/").lower()
             == sim["b"].replace("\\", "/").lower())
    assert b["identity_status"] == "ambiguous" and b["project_id"] is None
    assert b["candidate_project_ids"] == ["prj_a", "prj_b"]
    # Deleted path keeps history but reports path_missing
    missing = str(Path(sim["d"]).parent / "deleted-proj")
    _seed(st, "kiro:gone", "kiro", "gone", missing, "Gone", "GONE_MARKER")
    res3 = project_discovery.discover_projects(st)
    g = next(p for p in res3["projects"] if p["name"] == "deleted-proj")
    assert g["identity_status"] == "path_missing" and g["path_exists"] is False
    st.close()


def test_mcp_projects_tool_and_unscoped_refusal(sim, monkeypatch):
    monkeypatch.setattr("voyager.store.default_db_path", lambda: sim["db"])
    out = json.loads(mcp_server.voyager_projects())
    assert out["total"] == 6 and out["returned"] == 6
    assert len(out["projects"]) == 6
    # Explicit thread_id still works; empty cwd + empty thread_id is refused
    assert "C1_MARKER" in mcp_server.voyager_context(thread_id=sim["tc1"])
    refused = mcp_server.voyager_context(cwd="")
    assert "no cwd or thread_id" in refused
    assert "C2_MARKER" not in refused
    # Old tools remain registered
    for name in ("voyager_list", "voyager_thread_list", "voyager_context",
                 "voyager_projects"):
        assert hasattr(mcp_server, name)


def test_dashboard_includes_no_thread_projects(sim, monkeypatch):
    monkeypatch.setenv("VOYAGER_DB", str(sim["db"]))
    st = Store(sim["db"])
    bd = dashboard.build(st)
    st.close()
    roots = {p["repo_root"].replace("\\", "/").lower() for p in bd["projects"]}
    assert sim["d"].replace("\\", "/").lower() in roots
    assert len(bd["projects"]) == 6


def test_e1_mcp_db_path_pinned_and_reported(sim, tmp_path, monkeypatch):
    cfg_dir = tmp_path / "wb-e1"
    cfg_dir.mkdir()
    monkeypatch.setenv("VOYAGER_DB", str(sim["db"]))
    wb = WorkBuddyIntegration(home=tmp_path / "home-e1", config_dir=cfg_dir)
    wb.install()
    entry = json.loads(wb.mcp_config.read_text(encoding="utf-8"))["mcpServers"]["voyager"]
    assert entry.get("env", {}).get("VOYAGER_DB") == str(sim["db"])
    vr = wb.verify()
    assert vr["checks"]["db_config_consistent"] is True
    assert vr["expected_db"] == str(sim["db"])


def test_e2_verify_reports_real_command_and_runtime_validity(tmp_path):
    cfg_dir = tmp_path / "wb-e2"
    cfg_dir.mkdir()
    wb = WorkBuddyIntegration(home=tmp_path / "home-e2", config_dir=cfg_dir)
    wb.install(interpreter=r"C:\nonexistent-interpreter\python.exe")
    vr = wb.verify()
    assert vr["command"].startswith("C:/nonexistent-interpreter/python.exe")
    assert vr["checks"]["interpreter_exists"] is False
    assert vr["checks"]["runtime_env_valid"] is False
    assert vr["verified"] is False
    assert "real_model_consumption" in vr["layers"]


def test_e3_install_refreshes_stale_managed_skill(tmp_path):
    cfg_dir = tmp_path / "wb-e3"
    cfg_dir.mkdir()
    wb = WorkBuddyIntegration(home=tmp_path / "home-e3", config_dir=cfg_dir)
    wb.install()
    text = wb.skill_file.read_text(encoding="utf-8")
    stale = text.replace("voyager_context(cwd=<当前工作目录>)", "STALE_OLD_BODY")
    assert stale != text
    wb.skill_file.write_text(stale + "\n\n# user notes\n", encoding="utf-8")
    r = wb.install()
    assert r["status"] == "installed" and r["skill_backup"]
    fresh = wb.skill_file.read_text(encoding="utf-8")
    assert "STALE_OLD_BODY" not in fresh
    assert "voyager_context(cwd=<当前工作目录>)" in fresh
    assert "# user notes" in fresh
    assert wb.install()["status"] == "already_installed"
