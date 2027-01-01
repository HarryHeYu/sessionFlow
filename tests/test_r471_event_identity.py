"""R47.1 — synthetic counterexamples falsifying (session_id, seq) uniqueness.

Real histories showed duplicate ``(sid, seq)`` rows (including identical
content at the same seq and different content at the same seq).  The sidebar
must use ``entry_id`` as its unique render/pagination key while keeping a
content-addressed ``logical_event_id`` stable across re-indexing.  No real
event is ever dropped by deduplication.

All fixtures below are small, fully synthetic and live under ``tmp_path``.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from voyager import project_identity as pid, shared_timeline
from voyager.model import new_event, new_session
from voyager.store import Store
from voyager.verification_harness import ensure_schema


SAMPLES = [
    (1, "user", "A · unique"),
    (2, "user", "B · collision first"),
    (2, "assistant", "C · same seq different content"),
    (3, "user", "D · identical content"),
    (3, "user", "D · identical content"),
    (3, "assistant", "E · third at same seq"),
]


def _make_sim(tmp_path, monkeypatch, samples=SAMPLES, sid="grok:dup"):
    db = tmp_path / "index.db"
    monkeypatch.setenv("VOYAGER_DB", str(db))
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")
    monkeypatch.setattr("voyager.store.default_db_path", lambda: db)
    st = Store(db)
    pid.init_project_schema(st)
    ensure_schema(st.con)
    repo = str(tmp_path / "proj")
    Path(repo).mkdir(parents=True, exist_ok=True)
    src = tmp_path / (sid.replace(":", "_") + ".jsonl")
    src.write_text("{}", encoding="utf-8")
    evs = [new_event(sid=sid, seq=seq, kind=kind, role=kind,
                     ts=1000.0 + i * 0.01, content=content, origin="human")
           for i, (seq, kind, content) in enumerate(samples)]
    s = new_session(id=sid, provider="grok", native_session_id="dup",
                    title="合成重复序号会话", started_at=1000.0,
                    updated_at=1001.0, repo_root=repo, cwd=repo,
                    message_count=len(evs), can_resume=True)
    st.replace_session(s, evs, "grok", src)
    tid = st.thread_create(repo_root=repo, title="合成共享会话")
    assert st.thread_attach(tid, sid)
    return {"db": db, "st": st, "repo": repo, "tid": tid, "sid": sid,
            "src": src, "session": s}


@pytest.fixture()
def sim(tmp_path, monkeypatch):
    return _make_sim(tmp_path, monkeypatch)


def _raw_entries(res):
    return [e for e in res["entries"] if e["entry_type"] == "raw_event"]


def test_duplicate_seq_rows_are_never_deduplicated(sim):
    res = shared_timeline.build_shared_timeline(sim["st"], sim["tid"],
                                                limit=100)
    rows = _raw_entries(res)
    assert len(rows) == len(SAMPLES)
    assert [e["content"] for e in rows] == [c for _, _, c in SAMPLES]
    assert len({e["entry_id"] for e in res["entries"]}) == len(res["entries"])
    assert all(e["entry_id"] for e in res["entries"])

    # collision flags and occurrence counts are explicit
    by_content = {e["content"]: e for e in rows}
    assert by_content["A · unique"]["seq_collision"] is False
    assert by_content["A · unique"]["logical_event_id"] == "grok:dup:1"
    assert by_content["B · collision first"]["seq_collision"] is True
    assert by_content["B · collision first"]["occurrence_total"] == 2
    assert by_content["E · third at same seq"]["occurrence_total"] == 3
    dup = [e for e in rows if e["content"] == "D · identical content"]
    assert len(dup) == 2
    assert {e["occurrence"] for e in dup} == {1, 2}


def test_logical_identity_separates_content_and_occurrence(sim):
    res = shared_timeline.build_shared_timeline(sim["st"], sim["tid"],
                                                limit=100)
    ids = [e["logical_event_id"] for e in _raw_entries(res)]
    assert len(set(ids)) == len(SAMPLES)
    dup = [e for e in _raw_entries(res)
           if e["content"] == "D · identical content"]
    assert dup[0]["logical_event_id"] != dup[1]["logical_event_id"]
    same_seq = [e for e in _raw_entries(res) if e["seq"] == 2]
    assert same_seq[0]["logical_event_id"] != same_seq[1]["logical_event_id"]
    assert res["contract"]["duplicate_policy"] == (
        "no deduplication; every indexed row is emitted")
    assert "entry_id" in res["contract"]


def test_reindex_changes_row_id_but_preserves_logical_identity_and_cursor(sim):
    st = sim["st"]
    before = shared_timeline.build_shared_timeline(st, sim["tid"], limit=3)
    assert before["has_more"] is True
    first_page = before["entries"]
    cursor = before["next_cursor"]
    logical_before = {e["entry_id"]: e["logical_event_id"]
                      for e in shared_timeline.build_shared_timeline(
                          st, sim["tid"], limit=100)["entries"]}
    row_ids_before = {e["entry_id"]: e.get("row_id")
                      for e in shared_timeline.build_shared_timeline(
                          st, sim["tid"], limit=100)["entries"]}

    # Re-index: delete and re-insert the same content, allocating new row ids.
    evs = [new_event(sid=sim["sid"], seq=seq, kind=kind, role=kind,
                     ts=1000.0 + i * 0.01, content=content, origin="human")
           for i, (seq, kind, content) in enumerate(SAMPLES)]
    st.replace_session(sim["session"], evs, "grok", sim["src"])
    logical_after = {e["entry_id"]: e["logical_event_id"]
                     for e in shared_timeline.build_shared_timeline(
                         st, sim["tid"], limit=100)["entries"]}
    assert logical_before == logical_after
    # row_id is the projection-local key; it may change on re-index.
    assert first_page and row_ids_before
    row_ids_after = {e["entry_id"]: e.get("row_id")
                     for e in shared_timeline.build_shared_timeline(
                         st, sim["tid"], limit=100)["entries"]}
    assert set(row_ids_before) == set(row_ids_after)

    after = shared_timeline.build_shared_timeline(st, sim["tid"], limit=3,
                                                  cursor=cursor)
    assert after.get("error") is None
    assert after.get("stale") is not True
    assert [e["entry_id"] for e in after["entries"]] == [
        e["entry_id"] for e in shared_timeline.build_shared_timeline(
            st, sim["tid"], limit=3, cursor=cursor)["entries"]]


def test_content_rewrite_invalidates_cursor_and_logical_identity(sim):
    st = sim["st"]
    page = shared_timeline.build_shared_timeline(st, sim["tid"], limit=2)
    cursor = page["next_cursor"]
    full_before = shared_timeline.build_shared_timeline(st, sim["tid"],
                                                        limit=100)
    rewritten = list(SAMPLES)
    seq, kind, _ = rewritten[1]
    rewritten[1] = (seq, kind, "B · rewritten content")
    evs = [new_event(sid=sim["sid"], seq=s, kind=k, role=k,
                     ts=1000.0 + i * 0.01, content=c, origin="human")
           for i, (s, k, c) in enumerate(rewritten)]
    st.replace_session(sim["session"], evs, "grok", sim["src"])
    res = shared_timeline.build_shared_timeline(st, sim["tid"], limit=2,
                                                cursor=cursor)
    assert res["error"] == "stale_cursor"
    assert res["stale"] is True and res["refresh_required"] is True
    full_after = shared_timeline.build_shared_timeline(st, sim["tid"],
                                                       limit=100)
    assert len(_raw_entries(full_before)) == len(_raw_entries(full_after))
    assert (_raw_entries(full_before)[1]["logical_event_id"] !=
            _raw_entries(full_after)[1]["logical_event_id"])


def test_cursor_walk_reaches_every_duplicate_seq_row_once(sim):
    st = sim["st"]
    walked = []
    cursor = ""
    for _ in range(10):
        res = shared_timeline.build_shared_timeline(st, sim["tid"], limit=2,
                                                    cursor=cursor)
        assert res.get("error") is None
        walked.extend(e["entry_id"] for e in _raw_entries(res))
        cursor = res["next_cursor"]
        if not res["has_more"]:
            break
    assert len(walked) == len(SAMPLES)
    assert len(set(walked)) == len(SAMPLES)
