"""R46.1 — shared logical conversation foundation (red-first regression)."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from voyager import continuity, timeline
from voyager import project_identity as pid
from voyager.model import new_event, new_session
from voyager.store import Store
from voyager.verification_harness import ensure_schema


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


@pytest.fixture()
def sim(tmp_path, monkeypatch):
    db = tmp_path / "index.db"
    monkeypatch.setenv("VOYAGER_DB", str(db))
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")
    monkeypatch.setattr("voyager.store.default_db_path", lambda: db)
    st = Store(db)
    pid.init_project_schema(st)
    ensure_schema(st.con)
    repo = str(tmp_path / "proj")
    Path(repo).mkdir(parents=True, exist_ok=True)
    other = str(tmp_path / "other")
    Path(other).mkdir(parents=True, exist_ok=True)
    return {"db": db, "st": st, "repo": repo, "other": other, "tmp": tmp_path}


def test_red_repeated_provider_roundtrip_keeps_every_switch_boundary(sim):
    """A1 -> B1 -> A2 -> B2 -> A3 must keep 4 confirmed switch boundaries."""
    st = sim["st"]
    repo = sim["repo"]
    T = st.thread_create(repo_root=repo, title="T")
    _seed(st, "codex:a1", "codex", "a1", repo,
          [("A1", "start"), ("A2", "design")], t0=time.time() - 200)
    assert st.thread_attach(T, "codex:a1")
    now = time.time()
    for i, (provider, native, src) in enumerate([
        ("antigravity", "b1", "codex"),
        ("codex", "a2", "antigravity"),
        ("antigravity", "b2", "codex"),
        ("codex", "a3", "antigravity"),
    ]):
        _seed(st, "%s:%s" % (provider, native), provider, native, repo,
              [("%s%s" % (provider[0].upper(), native), "turn %s" % native)],
              t0=now - 100 + i * 10)
        st.pending_record(T, provider, native_session_id=native,
                          source_provider=src, source_session="seed",
                          created_at=now - 100 + i * 10)
        assert st.thread_attach_resolve_pending(
            T, "%s:%s" % (provider, native),
            st.q("SELECT rowid rid FROM thread_pending_sessions "
                 "WHERE thread_id=? AND provider=? AND native_session_id=?",
                 (T, provider, native))[0]["rid"])
    tl = timeline.build_thread_timeline(st, T)
    switches = [e for e in tl["events"]
                if e["event_type"] == "PROVIDER_SWITCHED"]
    confirmed = [e for e in tl["events"]
                 if e["event_type"] == "SWITCH_CONFIRMED"]
    assert len(switches) == 4, [e["summary"] for e in switches]
    assert len(confirmed) == 4, [e["summary"] for e in confirmed]
    st.close()


def test_event_identity_survives_reindex_and_tracks_content_version(sim):
    from voyager import shared_timeline
    st = sim["st"]
    repo = sim["repo"]
    T = st.thread_create(repo_root=repo, title="T")
    _seed(st, "codex:a1", "codex", "a1", repo,
          [("A1", "start"), ("A2", "design")], t0=1000)
    assert st.thread_attach(T, "codex:a1")
    first = shared_timeline.build_shared_timeline(st, T)
    a1 = next(e for e in first["entries"]
              if e["entry_type"] == "raw_event" and e["content"] == "A1")
    # identical reindex: SQLite rowid is NOT an identity (reuse or reassignment
    # are both legal); logical id + content version stay stable.
    _seed(st, "codex:a1", "codex", "a1", repo,
          [("A1", "start"), ("A2", "design")], t0=1000)
    again = shared_timeline.build_shared_timeline(st, T)
    a1b = next(e for e in again["entries"]
               if e["logical_event_id"] == a1["logical_event_id"])
    assert a1b["logical_event_id"] == a1["logical_event_id"]
    assert a1b["content_version"] == a1["content_version"]
    # Demonstrate rowid reassignment with a leading extra event
    evs = [new_event(sid="codex:a1", seq=0, kind="meta", ts=999,
                     content="leading meta", origin="provider_system")]
    src = Path(str(st.db_path)).parent / "codex_a1.jsonl"
    s = new_session(id="codex:a1", provider="codex", native_session_id="a1",
                    title="codex a1", started_at=1000, updated_at=1100,
                    repo_root=repo, cwd=repo, message_count=5, can_resume=True)
    st.replace_session(s, evs + [dict(r) for r in st.q(
        "SELECT * FROM events WHERE sid='codex:a1' ORDER BY seq, id")],
        "codex", src)
    shifted = shared_timeline.build_shared_timeline(st, T)
    a1c = next(e for e in shifted["entries"]
               if e["logical_event_id"] == a1["logical_event_id"])
    assert a1c["row_id"] != a1["row_id"]
    assert a1c["content_version"] == a1["content_version"]
    # same position content update: same logical id, new content version
    _seed(st, "codex:a1", "codex", "a1", repo,
          [("A1_V2", "start revised"), ("A2", "design")], t0=1000)
    v2 = shared_timeline.build_shared_timeline(st, T)
    matches = [e for e in v2["entries"]
               if e["logical_event_id"] == a1["logical_event_id"]]
    assert len(matches) == 1
    assert matches[0]["content_version"] != a1["content_version"]
    st.close()


def test_parallel_merge_marked_not_causal_and_pagination_stable(sim):
    from voyager import shared_timeline
    st = sim["st"]
    repo = sim["repo"]
    T = st.thread_create(repo_root=repo, title="T")
    _seed(st, "codex:a1", "codex", "a1", repo,
          [("A1", "start")], t0=1000)
    _seed(st, "antigravity:b1", "antigravity", "b1", repo,
          [("B1", "parallel work")], t0=1000)
    assert st.thread_attach(T, "codex:a1")
    assert st.thread_attach(T, "antigravity:b1")
    tl = shared_timeline.build_shared_timeline(st, T, limit=2, offset=0)
    assert tl["session_count"] == 2
    assert tl["sessions"][0]["branch"] == "independent"
    assert tl["sessions"][1]["branch"] == "parallel"
    assert tl["sessions"][1]["causal_order_claimed"] is False
    assert tl["returned"] == 2 and tl["truncated"] is True
    page2 = shared_timeline.build_shared_timeline(st, T, limit=2, offset=2)
    assert not set(e["logical_event_id"] for e in tl["entries"]) & \
        set(e["logical_event_id"] for e in page2["entries"])
    st.close()
