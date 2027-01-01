"""R46.1 Phase F — deterministic shared conversation user journey (14 scenarios)."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from voyager import api, auto, continuity, dashboard, mcp_server, project_discovery
from voyager import project_identity as pid
from voyager import shared_timeline, timeline
from voyager.mcp_server import mcp
from voyager.model import new_event, new_session
from voyager.store import Store
from voyager.verification_harness import ensure_schema

pytestmark = pytest.mark.skipif(
    not mcp_server.MCP_AVAILABLE, reason="mcp extra not installed"
)


def _call_tool(name: str, **kwargs) -> str:
    """Non-model in-process MCP protocol client: call_tool -> CallToolResult."""
    res = asyncio.run(mcp.call_tool(name, kwargs))
    text = "\n".join(
        c.text for c in res.content if getattr(c, "type", "") == "text")
    return text


def _seed(store: Store, sid: str, provider: str, native: str, repo: str,
          turns, *, t0: float = 1000.0):
    src = Path(str(store.db_path)).parent / (sid.replace(":", "_") + ".jsonl")
    src.write_text("{}", encoding="utf-8")
    evs = []
    seq = 1
    for i, (marker, content) in enumerate(turns):
        ts = t0 + i * 10
        evs.append(new_event(sid=sid, seq=seq, kind="user", ts=ts,
                             role="user", content=content, origin="human"))
        seq += 1
        evs.append(new_event(sid=sid, seq=seq, kind="assistant", ts=ts + 1,
                             role="assistant", content=marker,
                             origin="provider_system"))
        seq += 1
    s = new_session(id=sid, provider=provider, native_session_id=native,
                    title="%s %s" % (provider, native),
                    started_at=t0, updated_at=t0 + len(turns) * 10,
                    repo_root=repo, cwd=repo, message_count=len(evs),
                    can_resume=True)
    store.replace_session(s, evs, provider, src)
    return s


def _snapshot(store: Store) -> tuple:
    return tuple(store.con.execute("SELECT COUNT(*) FROM " + t).fetchone()[0]
                 for t in ("projects", "project_aliases", "threads",
                           "thread_sessions", "thread_pending",
                           "thread_pending_sessions", "sessions", "events",
                           "thread_events"))


@pytest.fixture()
def journey(tmp_path, monkeypatch):
    db = tmp_path / "index.db"
    monkeypatch.setenv("VOYAGER_DB", str(db))
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")
    monkeypatch.setattr("voyager.store.default_db_path", lambda: db)
    st = Store(db)
    pid.init_project_schema(st)
    ensure_schema(st.con)
    repo = str(tmp_path / "sessionFlow")
    other = str(tmp_path / "other-project")
    Path(repo).mkdir(parents=True, exist_ok=True)
    Path(other).mkdir(parents=True, exist_ok=True)
    t0 = time.time() - 600
    _seed(st, "codex:a1", "codex", "a1", repo,
          [("A1", "A starts design"), ("A2", "A finishes design")], t0=t0)
    _seed(st, "antigravity:b1", "antigravity", "b1", repo,
          [("B1", "B implements A design")], t0=t0 + 100)
    _seed(st, "workbuddy:c1", "workbuddy", "c1", repo,
          [("C1", "C reviews B implementation")], t0=t0 + 200)
    _seed(st, "workbuddy:d1", "workbuddy", "d1", repo,
          [("D_MARKER", "unrelated independent chat")], t0=t0 + 250)
    _seed(st, "codex:e1", "codex", "e1", other,
          [("E_MARKER", "other project")], t0=t0 + 300)
    st.close()
    return {"db": db, "repo": repo, "other": other, "tmp": tmp_path}


def test_s1_s2_s3_discovery_and_browse_are_read_only(journey):
    st = Store(journey["db"])
    before = _snapshot(st)
    st.close()
    out = json.loads(_call_tool("voyager_projects", repo=journey["repo"]))
    assert out["total"] == 1
    p = out["projects"][0]
    assert p["providers"] == {"codex": 1, "antigravity": 1, "workbuddy": 2}
    assert p["session_count"] == 4
    a_hist = _call_tool("voyager_show", session_id="codex:a1")
    b_hist = _call_tool("voyager_show", session_id="antigravity:b1")
    assert "A1" in a_hist and "A2" in a_hist
    assert "B1" in b_hist
    st = Store(journey["db"])
    assert _snapshot(st) == before
    st.close()


def test_s4_s5_s6_s7_explicit_selection_and_roundtrip(journey):
    st = Store(journey["db"])
    pid.init_project_schema(st)
    T = st.thread_create(repo_root=journey["repo"], title="T shared", goal="A1")
    assert st.thread_attach(T, "codex:a1")
    st.close()

    # S5: continuation only contains explicitly chosen history A
    ctx = _call_tool("voyager_context", thread_id=T)
    assert "A starts design" in ctx and "A finishes design" in ctx
    assert "B implements" not in ctx and "C reviews" not in ctx
    assert "D_MARKER" not in ctx and "E_MARKER" not in ctx

    # S6: WorkBuddy native session C confirmed and reflowed
    st = Store(journey["db"])
    st.pending_record(T, "workbuddy", native_session_id="c1",
                      repo_root=journey["repo"], cwd=journey["repo"],
                      source_provider="codex", source_session="codex:a1")
    r = auto.resolve_pending_attaches(st)
    assert r["attached"] and r["attached"][0]["session"] == "workbuddy:c1"
    st.close()
    tl = json.loads(_call_tool("voyager_shared_timeline", thread_id=T))
    assert "C1" in [e.get("content") for e in tl["entries"]]
    assert len(tl["switches"]) == 1
    assert tl["switches"][0]["target_session"] == "workbuddy:c1"

    # S7: switch to synthetic Codex session A2; context includes C stage
    st = Store(journey["db"])
    h = continuity.handoff_thread(
        st, thread=T, target="codex", goal="C review done; A finalize",
        bundles_dir=str(journey["tmp"] / "bundles"), will_launch=False)
    assert h["action"] == "bundle" and h["pending_recorded"]
    bundle = Path(h["context_path"]).read_text(encoding="utf-8")
    assert "C reviews B implementation" in bundle and "E_MARKER" not in bundle
    assert "D_MARKER" not in bundle
    _seed(st, "codex:a2", "codex", "a2", journey["repo"],
          [("A3", "A finalizes after C review")], t0=time.time() - 20)
    st.pending_record(T, "codex", native_session_id="a2",
                      repo_root=journey["repo"], cwd=journey["repo"],
                      source_provider="workbuddy", source_session="workbuddy:c1")
    r2 = auto.resolve_pending_attaches(st)
    assert r2["attached"] and r2["attached"][0]["session"] == "codex:a2"
    tl2 = json.loads(_call_tool("voyager_shared_timeline", thread_id=T))
    raw = [e["content"] for e in tl2["entries"] if e["entry_type"] == "raw_event"]
    assert "A1" in raw and "A2" in raw and "C1" in raw and "A3" in raw
    assert len(tl2["switches"]) == 2
    st.close()


def test_s8_s9_s10_repeat_roundtrip_idempotency_and_isolation(journey):
    st = Store(journey["db"])
    T = st.thread_create(repo_root=journey["repo"], title="T4")
    assert st.thread_attach(T, "codex:a1")
    now = time.time()
    for i, (provider, native, src) in enumerate([
        ("antigravity", "b1", "codex"),
        ("codex", "a2", "antigravity"),
        ("antigravity", "b2", "codex"),
    ]):
        sid = "%s:%s" % (provider, native)
        if sid not in ("antigravity:b1",):
            _seed(st, sid, provider, native, journey["repo"],
                  [("M%s" % native, "turn %s" % native)], t0=now - 200 + i * 10)
        st.pending_record(T, provider, native_session_id=native,
                          source_provider=src, source_session="seed",
                          created_at=now - 200 + i * 10)
        rid = st.q("SELECT rowid rid FROM thread_pending_sessions "
                   "WHERE thread_id=? AND provider=? AND native_session_id=?",
                   (T, provider, native))[0]["rid"]
        assert st.thread_attach_resolve_pending(T, sid, rid)
    tl = timeline.build_thread_timeline(st, T)
    assert len([e for e in tl["events"]
                if e["event_type"] == "SWITCH_CONFIRMED"]) == 3
    st.close()
    before = _snapshot(Store(journey["db"]))
    # S9: duplicate indexing / attach / request
    st = Store(journey["db"])
    _seed(st, "codex:a1", "codex", "a1", journey["repo"],
          [("A1", "A starts design"), ("A2", "A finishes design")],
          t0=time.time() - 600)
    assert st.thread_attach(T, "codex:a1") is False
    st.close()
    for _ in range(2):
        res = json.loads(_call_tool("voyager_shared_timeline", thread_id=T))
    assert res["total"] > 0
    assert _snapshot(Store(journey["db"])) == before
    # S10: D and E never appear
    contents = [str(e.get("content") or "") for e in res["entries"]]
    assert not any("D_MARKER" in c or "E_MARKER" in c for c in contents)
    assert "workbuddy:d1" not in [s["session_id"] for s in res["sessions"]]


def test_s11_s12_unconfirmed_failure_rewrite_compaction_restart(journey):
    st = Store(journey["db"])
    T = st.thread_create(repo_root=journey["repo"], title="T")
    assert st.thread_attach(T, "codex:a1")
    st.pending_record(T, "antigravity", native_session_id="unknown-native",
                      repo_root=journey["repo"])
    r = auto.resolve_pending_attaches(st)
    assert not r["attached"]
    assert st.thread_attach(T, "antigravity:not-indexed") is False
    # failure / stale switch is visible as SWITCH_FAILED, never confirmed
    rid = st.q("SELECT rowid rid FROM thread_pending WHERE thread_id=?", (T,))[0]["rid"]
    st.pending_mark(rid, "stale")
    tl = timeline.build_thread_timeline(st, T)
    assert any(e["event_type"] == "SWITCH_FAILED" for e in tl["events"])
    assert not any(e["event_type"] == "SWITCH_CONFIRMED" for e in tl["events"])
    # rewrite same seq with different content -> same logical id, new version
    before = shared_timeline.build_shared_timeline(st, T)
    a1 = next(e for e in before["entries"]
              if e["entry_type"] == "raw_event" and e["content"] == "A1")
    rid_before = a1["row_id"]
    _seed(st, "codex:a1", "codex", "a1", journey["repo"],
          [("A1_REWRITTEN", "A starts design (revised)"),
           ("A2", "A finishes design")], t0=time.time() - 600)
    after = shared_timeline.build_shared_timeline(st, T)
    a1_new = next(e for e in after["entries"]
                  if e["logical_event_id"] == a1["logical_event_id"])
    assert a1_new["row_id"] != rid_before
    assert a1_new["content_version"] != a1["content_version"]
    assert sum(1 for e in after["entries"]
               if e["logical_event_id"] == a1["logical_event_id"]) == 1
    # compaction / missing events are marked, never fabricated
    st.q("DELETE FROM events WHERE sid='codex:a1' AND seq=2")
    st.con.commit()
    gap_tl = shared_timeline.build_shared_timeline(st, T)
    assert any(e["entry_type"] == "history_gap"
               and e["status"] == "history_compacted_or_missing"
               for e in gap_tl["entries"])
    db = st.db_path
    st.close()
    reopened = Store(db)
    tl1 = shared_timeline.build_shared_timeline(reopened, T)
    tl2 = shared_timeline.build_shared_timeline(reopened, T)
    assert [e["logical_event_id"] for e in tl1["entries"]] == \
        [e["logical_event_id"] for e in tl2["entries"]]
    reopened.close()


def test_s13_dashboard_mcp_store_consistency(journey):
    st = Store(journey["db"])
    T = st.thread_create(repo_root=journey["repo"], title="T")
    assert st.thread_attach(T, "codex:a1")
    st.close()
    mcp_res = json.loads(_call_tool("voyager_shared_timeline", thread_id=T))
    st = Store(journey["db"])
    store_res = shared_timeline.build_shared_timeline(st, T, limit=100)
    dash = dashboard.build(st)
    html = dashboard.render_html(dash)
    st.close()
    assert [e["logical_event_id"] for e in mcp_res["entries"]] == \
        [e["logical_event_id"] for e in store_res["entries"]]
    assert T in dash["shared_timelines"]
    assert "Shared conversation history" in html
    assert "Continuation preview below is compiled context" in html
    assert "voyager context --thread" in html
    proj = next(p for p in dash["projects"]
                if p["repo_root"].replace("\\", "/").lower() ==
                journey["repo"].replace("\\", "/").lower())
    assert "workbuddy:d1" in str(proj["native_chats"])


def test_s14_mcp_bridge_and_tool_compatibility():
    tools = set(mcp._tool_manager._tools)
    assert {"voyager_projects", "voyager_shared_timeline", "voyager_context",
            "voyager_thread_attach", "voyager_list", "voyager_show"}.issubset(tools)
    assert len(tools) == 17
    assert api.BRIDGE_SCHEMA_VERSION == 1
    assert "integration_info" in api._OPS
    assert "no such workthread" in _call_tool("voyager_shared_timeline",
                                              thread_id="does-not-exist").lower()
