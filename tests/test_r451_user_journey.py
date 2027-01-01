"""R45.1 Phase F — deterministic end-to-end user journey acceptance.

All histories are synthetic and live in ``tmp_path``.  No external Agent,
model, launcher or real HOME store is touched.  These tests verify the same
read-only project inventory through three surfaces (shared discovery, MCP and
Dashboard), plus the explicit query / automatic delivery boundary.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from voyager import api, dashboard, mcp_server, project_discovery
from voyager import project_identity as pid
from voyager.mcp_server import mcp
from voyager.model import new_event, new_session
from voyager.store import Store

pytestmark = pytest.mark.skipif(
    not mcp_server.MCP_AVAILABLE, reason="mcp extra not installed"
)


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
def sim(tmp_path, monkeypatch):
    db = tmp_path / "index.db"
    monkeypatch.setenv("VOYAGER_DB", str(db))
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")
    monkeypatch.setattr("voyager.store.default_db_path", lambda: db)
    st = Store(db)
    pid.init_project_schema(st)
    a = str(tmp_path / "proj-a")
    b = str(tmp_path / "proj-b")
    c = str(tmp_path / "proj-c")
    d = str(tmp_path / "proj-d")
    same1 = str(tmp_path / "same" / "app")
    same2 = str(tmp_path / "other" / "app")
    for p in (a, b, c, d, same1, same2):
        Path(p).mkdir(parents=True, exist_ok=True)
    _seed(st, "codex:a1", "codex", "a1", a, "A auth", "A_MARKER", ts=1000)
    _seed(st, "antigravity:b1", "antigravity", "b1", b, "B index", "B_MARKER", ts=1100)
    _seed(st, "workbuddy:c1", "workbuddy", "c1", c, "C search", "C1_MARKER", ts=1200)
    _seed(st, "grok:c2", "grok", "c2", c, "C export", "C2_MARKER", ts=1300)
    _seed(st, "cursor:c3", "cursor", "c3", c, "C review", "C3_MARKER", ts=1400)
    _seed(st, "kiro:d1", "kiro", "d1", d, "D orphan", "D_MARKER", ts=1500)
    _seed(st, "kiro:d2", "kiro", "d2", d, "D orphan 2", "D2_MARKER", ts=1550)
    _seed(st, "kiro:d3", "kiro", "d3", d, "D orphan 3", "D3_MARKER", ts=1580)
    _seed(st, "kiro:d4", "kiro", "d4", d, "D orphan 4", "D4_MARKER", ts=1590)
    _seed(st, "kiro:d5", "kiro", "d5", d, "D orphan 5", "D5_MARKER", ts=1600)
    _seed(st, "kiro:d6", "kiro", "d6", d, "D orphan 6", "D6_MARKER", ts=1610)
    _seed(st, "cursor:s1", "cursor", "s1", same1, "Same name 1", "SAME1_MARKER", ts=1600)
    _seed(st, "claude:s2", "claude", "s2", same2, "Same name 2", "SAME2_MARKER", ts=1700)
    ta = st.thread_create(repo_root=a, title="A: OAuth", goal="A_MARKER")
    tb = st.thread_create(repo_root=b, title="B: Index", goal="B_MARKER")
    tc1 = st.thread_create(repo_root=c, title="C: Search UI", goal="C1_MARKER")
    tc2 = st.thread_create(repo_root=c, title="C: Export", goal="C2_MARKER")
    for tid, sids in ((ta, ["codex:a1"]), (tb, ["antigravity:b1"]),
                      (tc1, ["workbuddy:c1"]), (tc2, ["cursor:c3", "grok:c2"])):
        for sid in sids:
            st.thread_attach(tid, sid)
    st.close()
    return {"db": db, "a": a, "b": b, "c": c, "d": d,
            "same1": same1, "same2": same2,
            "ta": ta, "tb": tb, "tc1": tc1, "tc2": tc2,
            "tmp_path": tmp_path}


def _snapshot(db: Path) -> tuple:
    st = Store(db)
    try:
        return tuple(
            st.con.execute("SELECT COUNT(*) FROM " + t).fetchone()[0]
            for t in ("projects", "project_aliases", "threads",
                      "thread_sessions", "sessions", "events"))
    finally:
        st.close()


def _by_path(res: dict) -> dict:
    return {p["path"].replace("\\", "/").rstrip("/").lower(): p
            for p in res["projects"]}


def test_journey_single_provider_codex_and_antigravity(sim):
    """A/B — discovery, browsing and continuation when only one Agent exists."""
    before = _snapshot(sim["db"])
    codex = json.loads(mcp_server.voyager_projects(provider="codex"))
    assert codex["total"] == 1
    a = codex["projects"][0]
    assert a["providers"] == {"codex": 1}
    assert a["active_thread_count"] == 1
    assert a["threads"][0]["id"] == sim["ta"]
    assert "A_MARKER" in mcp_server.voyager_context(cwd=sim["a"])
    assert "C1_MARKER" not in mcp_server.voyager_context(cwd=sim["a"])

    ag = json.loads(mcp_server.voyager_projects(provider="antigravity"))
    assert ag["total"] == 1
    assert ag["projects"][0]["path"].replace("\\", "/").lower() == \
        sim["b"].replace("\\", "/").lower()
    assert "B_MARKER" in mcp_server.voyager_context(cwd=sim["b"])
    assert _snapshot(sim["db"]) == before


def test_journey_multi_provider_multi_thread_requires_explicit_choice(sim):
    """C — multiple providers and multiple active WorkThreads never guess."""
    out = json.loads(mcp_server.voyager_projects(repo="proj-c"))
    assert out["total"] == 1
    c = out["projects"][0]
    assert set(c["providers"]) == {"workbuddy", "grok", "cursor"}
    assert c["active_thread_count"] == 2 and c["ambiguous_threads"] is True
    ambiguous = mcp_server.voyager_context(cwd=sim["c"])
    assert "2 active WorkThreads" in ambiguous
    assert "C1_MARKER" not in ambiguous and "C2_MARKER" not in ambiguous
    assert sim["tc1"] in ambiguous and sim["tc2"] in ambiguous
    assert "C1_MARKER" in mcp_server.voyager_context(thread_id=sim["tc1"])
    assert "C2_MARKER" not in mcp_server.voyager_context(thread_id=sim["tc1"])
    assert "C2_MARKER" in mcp_server.voyager_context(thread_id=sim["tc2"])
    assert "no such WorkThread" in mcp_server.voyager_context(thread_id="missing")


def test_journey_no_workthread_and_explicit_history_compatibility(sim):
    """D — history-only projects are visible, and explicit queries still work."""
    d = json.loads(mcp_server.voyager_projects(identity="historical"))
    by = _by_path(d)
    key = sim["d"].replace("\\", "/").lower()
    assert key in by
    assert by[key]["thread_count"] == 0 and by[key]["session_count"] == 6
    before = _snapshot(sim["db"])
    out = mcp_server.voyager_context(cwd=sim["d"])
    head = out.split("\n\n")[0]
    assert "selection:" in head
    assert "scope_ambiguous" in head
    assert "compiled: kiro:d6, kiro:d5, kiro:d4, kiro:d3, kiro:d2" in head
    assert "kiro:d1" not in head
    assert _snapshot(sim["db"]) == before  # fallback never creates a WorkThread
    assert "[workbuddy] c1" in mcp_server.voyager_list(repo="proj-c")
    assert "C1_MARKER" in mcp_server.voyager_search("C1_MARKER")
    assert "C1_MARKER" in mcp_server.voyager_show("workbuddy:c1")


def test_journey_same_name_different_paths_never_merged(sim):
    """Same basename stays distinct; cwd-scoped delivery cannot cross over."""
    apps = json.loads(mcp_server.voyager_projects(name="app"))
    assert apps["total"] == 2
    paths = {p["path"].replace("\\", "/").lower() for p in apps["projects"]}
    assert sim["same1"].replace("\\", "/").lower() in paths
    assert sim["same2"].replace("\\", "/").lower() in paths
    out = mcp_server.voyager_context(cwd=sim["same1"])
    assert "SAME1_MARKER" in out
    assert "SAME2_MARKER" not in out


def test_journey_path_alias_move_delete_and_ambiguity(sim):
    """Canonical path aliases resolve; moved/deleted/ambiguous paths are honest."""
    st = Store(sim["db"])
    a = sim["a"]
    a_variant = a.replace("\\", "/") if "\\" in a else a + "/."
    # Canonical path alias: an alternative separator spelling of the same path
    # resolves to the same persisted identity, not a second project.
    assert pid.norm_key(a) == pid.norm_key(a_variant)
    owner = st.q("SELECT project_id FROM project_aliases WHERE path_key=?",
                 (pid.norm_key(a),))[0][0]
    st.q("UPDATE projects SET last_known_path=? WHERE id=?", (a_variant, owner))
    st.con.commit()
    res = project_discovery.discover_projects(st)
    a_item = _by_path(res)[a.replace("\\", "/").lower()]
    assert a_item["identity_status"] == "persisted"
    assert a_item["project_id"] == owner
    assert a_item["session_count"] == 1

    # Moved path: alias points to the new existing directory; history is joined
    # without rewriting sessions.  Deleted path reports path_missing.
    moved = str(sim["tmp_path"] / "moved-a")
    Path(moved).mkdir(parents=True, exist_ok=True)
    st.q("UPDATE projects SET last_known_path=? WHERE id=?", (moved, owner))
    st.q("INSERT INTO project_aliases(project_id,path,path_key,active) "
         "VALUES (?,?,?,1)", (owner, moved, pid.norm_key(moved)))
    st.con.commit()
    _seed(st, "codex:a_moved", "codex", "a_moved", moved,
          "A moved", "A_MOVED_MARKER")
    res2 = project_discovery.discover_projects(st)
    moved_item = _by_path(res2)[moved.replace("\\", "/").lower()]
    assert moved_item["identity_status"] == "persisted"
    assert moved_item["project_id"] == owner
    assert moved_item["session_count"] == 1

    gone = str(sim["tmp_path"] / "deleted-proj")
    _seed(st, "kiro:gone", "kiro", "gone", gone, "Gone", "GONE_MARKER")
    st.con.commit()
    gone_item = _by_path(project_discovery.discover_projects(st))[
        gone.replace("\\", "/").lower()]
    assert gone_item["identity_status"] == "path_missing"
    assert gone_item["path_exists"] is False

    # Two persisted projects claiming one canonical path -> ambiguous candidates
    b = sim["b"]
    b_owner = st.q("SELECT project_id FROM project_aliases WHERE path_key=?",
                   (pid.norm_key(b),))[0][0]
    st.q("INSERT INTO projects(id,display_name,last_known_path,auto_thread) "
         "VALUES ('prj_b2','B2',?,NULL)", (b,))
    st.q("INSERT INTO project_aliases(project_id,path,path_key,active) "
         "VALUES ('prj_b2',?,?,1)", (b, pid.norm_key(b)))
    st.con.commit()
    b_item = _by_path(project_discovery.discover_projects(st))[
        b.replace("\\", "/").lower()]
    assert b_item["identity_status"] == "ambiguous"
    assert b_item["project_id"] is None
    assert b_item["candidate_project_ids"] == sorted([b_owner, "prj_b2"])
    st.close()


def test_journey_unauthorized_continuity_does_not_auto_deliver(sim):
    """Unauthorized continuity is reported honestly; no cross-project context."""
    st = Store(sim["db"])
    owner = st.q("SELECT project_id FROM project_aliases WHERE path_key=?",
                 (pid.norm_key(sim["a"]),))[0][0]
    st.q("UPDATE projects SET auto_thread=0 WHERE id=?", (owner,))
    st.con.commit()
    st.close()
    out = json.loads(mcp_server.voyager_projects())
    a = _by_path(out)[sim["a"].replace("\\", "/").lower()]
    assert a["continuity_status"] == "project_disabled"
    assert a["continuity_enabled"] is False
    assert "C1_MARKER" not in mcp_server.voyager_context(cwd="")
    refused = mcp_server.voyager_context(cwd="")
    assert "voyager_projects" in refused


def test_journey_three_surfaces_agree_and_discovery_never_reads_events(sim):
    """Shared discovery, MCP tool and Dashboard report the same project set."""
    before = _snapshot(sim["db"])
    st = Store(sim["db"])
    seen_sql = []
    orig_q = st.q

    def spy(sql, args=()):
        seen_sql.append(sql.lower())
        return orig_q(sql, args)

    st.q = spy
    shared = project_discovery.discover_projects(st, limit=200)
    discovery_sql = list(seen_sql)
    seen_sql.clear()
    dashboard_data = dashboard.build(st)
    dash_html = dashboard.render_html(dashboard_data)
    st.close()
    mcp_out = json.loads(mcp_server.voyager_projects(limit=200))

    def paths(items):
        return {p["path"].replace("\\", "/").rstrip("/").lower()
                for p in items}

    expected = paths(shared["projects"])
    assert expected == paths(mcp_out["projects"])
    assert expected == {p["repo_root"].replace("\\", "/").rstrip("/").lower()
                        for p in dashboard_data["projects"]}
    assert "no projects indexed yet" not in dash_html
    assert all("events" not in sql for sql in discovery_sql)
    assert not any(sql.lstrip().startswith(("insert", "update", "delete"))
                   for sql in discovery_sql)
    assert _snapshot(sim["db"]) == before


def test_journey_old_mcp_clients_and_bridge_schema_preserved():
    """Old MCP tools and DSH Plugin bridge schema 1 remain compatible."""
    expected = {
        "voyager_brief", "voyager_list", "voyager_show", "voyager_search",
        "voyager_current", "voyager_startup", "voyager_thread_close",
        "voyager_thread_list", "voyager_thread_show",
        "voyager_context", "voyager_continue", "voyager_switch",
        "voyager_handoff", "voyager_thread_attach", "voyager_merge",
        "voyager_projects",
    }
    assert expected.issubset(set(mcp._tool_manager._tools))
    assert api.BRIDGE_SCHEMA_VERSION == 1
