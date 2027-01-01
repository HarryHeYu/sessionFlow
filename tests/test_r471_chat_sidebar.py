"""R47.1 — formal Chinese sidebar data contract, cursor pagination and
deterministic simulated execution adapter.

Every fixture is a small synthetic SQLite index under ``tmp_path``; no real
history, real HOME or external agent is touched.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from voyager import api, chat_sidebar, project_identity as pid
from voyager.model import new_event, new_session
from voyager.store import Store
from voyager.verification_harness import ensure_schema


def _seed_session(st, sid, provider, native, repo, events, *,
                  t0=1000.0, title=""):
    src = Path(str(st.db_path)).parent / (sid.replace(":", "_") + ".jsonl")
    src.write_text("{}", encoding="utf-8")
    evs = [new_event(sid=sid, seq=seq, kind=kind, role=kind,
                     ts=t0 + i * 0.01, content=content, origin="human")
           for i, (seq, kind, content) in enumerate(events)]
    s = new_session(id=sid, provider=provider, native_session_id=native,
                    title=title or ("%s %s" % (provider, native)),
                    started_at=t0, updated_at=t0 + len(evs) * 0.01,
                    repo_root=repo, cwd=repo, message_count=len(evs),
                    can_resume=True)
    st.replace_session(s, evs, provider, src)
    return s


@pytest.fixture()
def sim(tmp_path, monkeypatch):
    db = tmp_path / "index.db"
    monkeypatch.setenv("VOYAGER_DB", str(db))
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")
    monkeypatch.setattr("voyager.store.default_db_path", lambda: db)
    st = Store(db)
    pid.init_project_schema(st)
    ensure_schema(st.con)
    a = tmp_path / "proj-alpha"
    b = tmp_path / "proj-beta"
    a.mkdir(); b.mkdir()
    _seed_session(st, "codex:a1", "codex", "a1", str(a),
                  [(i, "user" if i % 2 else "assistant", "alpha m%d" % i)
                   for i in range(1, 13)], title="Alpha 主开发")
    _seed_session(st, "claude:a2", "claude", "a2", str(a),
                  [(1, "user", "claude 接续"), (2, "assistant", "已接续")],
                  title="Alpha 接续")
    _seed_session(st, "grok:dup", "grok", "dup", str(a),
                  [(1, "user", "A"), (2, "user", "B"),
                   (2, "assistant", "C"), (3, "user", "D"),
                   (3, "user", "D"), (3, "assistant", "E")],
                  title="Alpha 重复序号")
    _seed_session(st, "codex:b1", "codex", "b1", str(b),
                  [(1, "user", "beta only")], title="Beta 独立")
    tid = st.thread_create(repo_root=str(a), title="Alpha 共享会话")
    assert st.thread_attach(tid, "codex:a1")
    assert st.thread_attach(tid, "claude:a2")
    assert st.thread_attach(tid, "grok:dup")
    return {"db": db, "st": st, "a": str(a), "b": str(b), "tid": tid}


def test_projects_and_chats_are_strictly_isolated(sim):
    projects = chat_sidebar.projects(sim["db"])
    assert projects["total"] == 2
    pa = next(p for p in projects["projects"] if p["path"].endswith("proj-alpha"))
    pb = next(p for p in projects["projects"] if p["path"].endswith("proj-beta"))
    assert pa["session_count"] == 3 and pa["shared_sessions"] == 3
    assert pa["thread_count"] == 1
    assert set(pa["providers"]) == {"codex", "claude", "grok"}
    assert pb["session_count"] == 1 and pb["shared_sessions"] == 0
    assert chat_sidebar.projects(sim["db"], q="beta")["total"] == 1

    ca = chat_sidebar.chats(sim["db"], project=pa["key"])
    assert ca["total"] == 3
    assert len([c for c in ca["chats"] if c["shared"]]) == 3
    cb = chat_sidebar.chats(sim["db"], project=pb["key"])
    assert cb["total"] == 1 and cb["chats"][0]["shared"] is False
    assert chat_sidebar.chats(sim["db"], project=pa["key"],
                              provider="claude")["total"] == 1
    assert chat_sidebar.chats(sim["db"], project=pa["key"],
                              q="重复序号")["total"] == 1
    # a sibling path must not leak into another project
    assert chat_sidebar.chats(sim["db"], project=pa["key"] + "-x")["total"] == 0


def test_raw_history_full_pagination_and_duplicate_seq_no_loss(sim):
    first = chat_sidebar.session(sim["db"], session_id="codex:a1", limit=5)
    assert first["total"] == 12 and first["returned"] == 5
    assert first["has_more"] is True
    seen, cursor = [e["entry_id"] for e in first["entries"]], first["next_cursor"]
    while cursor:
        page = chat_sidebar.session(sim["db"], session_id="codex:a1",
                                    limit=5, cursor=cursor)
        assert page.get("error") is None
        seen.extend(e["entry_id"] for e in page["entries"])
        cursor = page["next_cursor"]
    assert len(seen) == 12 and len(set(seen)) == 12

    dup = chat_sidebar.session(sim["db"], session_id="grok:dup", limit=100)
    assert dup["total"] == 6
    assert len({e["entry_id"] for e in dup["entries"]}) == 6
    assert len({e["logical_event_id"] for e in dup["entries"]}) == 6
    assert sum(1 for e in dup["entries"] if e["seq_collision"]) == 5


def test_shared_history_pagination_with_entry_ids(sim):
    first = chat_sidebar.shared(sim["db"], thread_id=sim["tid"], limit=4)
    assert first["has_more"] is True
    seen, cursor = list(first["entries"]), first["next_cursor"]
    while cursor:
        page = chat_sidebar.shared(sim["db"], thread_id=sim["tid"],
                                   limit=4, cursor=cursor)
        assert page.get("error") is None
        seen.extend(page["entries"])
        cursor = page["next_cursor"]
    assert len(seen) == first["total"]
    assert len({e["entry_id"] for e in seen}) == len(seen)
    dup_rows = [e for e in seen if e.get("session_id") == "grok:dup"
                and e["entry_type"] == "raw_event" and e["seq"] == 3]
    assert len(dup_rows) == 3
    assert all(e["seq_collision"] for e in dup_rows)
    assert first["contract"]["continuation_included"] is False


def test_concurrent_history_change_requires_refresh(sim):
    cursor = chat_sidebar.session(sim["db"], session_id="codex:a1",
                                  limit=3)["next_cursor"]
    st = sim["st"]
    s = st.q("SELECT * FROM sessions WHERE id='codex:a1'")[0]
    evs = [new_event(sid="codex:a1", seq=i, kind="user", role="user",
                     ts=1000.0 + i * 0.01, content="alpha m%d" % i,
                     origin="human") for i in range(1, 13)]
    evs.insert(2, new_event(sid="codex:a1", seq=2, kind="user", role="user",
                            ts=1000.025, content="inserted before cursor",
                            origin="human"))
    session_row = dict(s)
    session_row["native_session_id"] = s["native_id"]
    st.replace_session(session_row, evs, "codex",
                       Path(str(sim["db"])).parent / "codex_a1.jsonl")
    stale = chat_sidebar.session(sim["db"], session_id="codex:a1",
                                 limit=3, cursor=cursor)
    assert stale["error"] == "stale_cursor"
    assert stale["stale"] is True and stale["refresh_required"] is True


def test_execution_boundary_and_deterministic_simulator(sim):
    status = chat_sidebar.execution_status()
    assert status["connected"] is False
    assert status["simulation_available"] is True
    with pytest.raises(NotImplementedError):
        chat_sidebar.ExecutionAdapter().send(agent="codex", text="hello")

    before = chat_sidebar.meta(sim["db"])["counts"]
    sim_res = chat_sidebar.simulate_turn(
        agent="claude", thread_id=sim["tid"], session_id="codex:a1",
        text="继续开发中文侧栏")
    assert sim_res["simulated"] is True and sim_res["connected"] is False
    assert sim_res["logical_chat_identity_preserved"] is True
    assert sim_res["thread_id"] == sim["tid"]
    assert sim_res["session_id"] == "codex:a1"
    assert all(not e["is_raw_chat"] and e["simulated"]
               for e in sim_res["events"])
    assert sim_res["stream"] and all(c["simulated"] for c in sim_res["stream"])
    assert "模拟" in sim_res["events"][1]["content"]
    assert chat_sidebar.meta(sim["db"])["counts"] == before

    assert chat_sidebar.simulate_turn(text="x", outcome="failed")["status"] == "failed"
    assert chat_sidebar.simulate_turn(text="x", outcome="cancelled")["status"] == "cancelled"
    assert chat_sidebar.ExecutionAdapter().cancel()["status"] == "cancelled"


def test_bridge_ops_and_readonly_missing_db(tmp_path):
    missing = tmp_path / "does-not-exist.db"
    m = chat_sidebar.meta(missing)
    assert m["db_exists"] is False and m["mode"] == "read-only"
    assert m["counts"]["sessions"] == 0
    assert not missing.exists()

    req = lambda op, params=None: api.handle_request(
        {"id": 1, "op": op, "params": params or {}}, db=missing)
    for op in ("sidebar_meta", "sidebar_projects", "sidebar_chats",
               "sidebar_session", "sidebar_shared",
               "sidebar_execution_status", "sidebar_execution_simulate"):
        assert "error" not in req(op, {"text": "hello"} if "simulate" in op else {})
    info = req("integration_info")["result"]
    assert "sidebar_projects" in info["ops"]
    assert "sidebar.execution.unconnected" in info["capabilities"]
    # An actual SQLite write through ReadOnlyStore on an existing DB must fail.
    real = tmp_path / "existing.db"
    con = sqlite3.connect(real)
    con.execute("CREATE TABLE t(x INT)")
    con.commit()
    con.close()
    ro = chat_sidebar.ReadOnlyStore(real)
    try:
        with pytest.raises(sqlite3.OperationalError):
            ro.q("INSERT INTO t VALUES (1)")
        assert ro.q("SELECT COUNT(*) FROM t")[0][0] == 0
    finally:
        ro.close()
