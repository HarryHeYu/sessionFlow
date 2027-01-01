"""R47.3-A — regressions found while running the isolated real-host acceptance.

The first acceptance run could not delete its scratch directory: a read-only
SQLite handle on the synthetic index was still open after every function had
returned.  ``chat_sidebar.shared()`` was the only projection that did not close
its ``ReadOnlyStore``; the handle lingered until garbage collection.
"""
from __future__ import annotations

import sqlite3

import pytest

from voyager import chat_sidebar
from voyager import project_identity as pid
from voyager.model import new_event, new_session
from voyager.store import Store
from voyager.verification_harness import ensure_schema

REPO = "E:/proj/r473a-close"


def _seed(tmp_path):
    db = tmp_path / "synthetic.db"
    st = Store(db)
    pid.init_project_schema(st)
    ensure_schema(st.con)
    src = tmp_path / "src.jsonl"
    src.write_text("{}", encoding="utf-8")
    sid = "claude:c1"
    evs = [new_event(sid=sid, seq=i, kind=k, role=k, ts=1767000000.0 + i,
                     content="t%d" % i, origin="human")
           for i, k in enumerate(["user", "assistant"])]
    s = new_session(id=sid, provider="claude", native_session_id="c1", title="t",
                    started_at=1767000000.0, updated_at=1767000002.0,
                    repo_root=REPO, cwd=REPO, message_count=2, can_resume=True)
    st.replace_session(s, evs, "claude", src)
    tid = st.thread_create(repo_root=REPO, title="t")
    assert st.thread_attach(tid, sid)
    st.close()
    return db, tid


@pytest.fixture()
def track_stores(monkeypatch):
    """Every ReadOnlyStore the sidebar module opens during the test."""
    opened = []
    real = chat_sidebar._store

    def recording(db=None):
        store = real(db)
        opened.append(store)
        return store

    monkeypatch.setattr(chat_sidebar, "_store", recording)
    return opened


def _assert_all_closed(opened):
    assert opened, "no store was opened"
    for store in opened:
        with pytest.raises(sqlite3.ProgrammingError):
            store.con.execute("SELECT 1")


def test_shared_timeline_projection_closes_its_readonly_store(tmp_path, track_stores):
    db, tid = _seed(tmp_path)
    res = chat_sidebar.shared(db, thread_id=tid)
    assert res["total"] == 2
    _assert_all_closed(track_stores)


def test_every_sidebar_projection_closes_its_store(tmp_path, track_stores):
    db, tid = _seed(tmp_path)
    chat_sidebar.meta(db)
    chat_sidebar.projects(db)
    key = chat_sidebar.projects(db)["projects"][0]["key"]
    chat_sidebar.chats(db, project=key)
    chat_sidebar.session(db, session_id="claude:c1")
    chat_sidebar.shared(db, thread_id=tid)
    _assert_all_closed(track_stores)


def test_prepare_native_chat_leaves_no_open_handle(tmp_path, track_stores):
    from voyager.host_adapters import opencode as native_opencode

    db, tid = _seed(tmp_path)
    res = native_opencode.prepare_native_chat(db, thread_id=tid, directory=tmp_path)
    assert res["ok"] is True
    _assert_all_closed(track_stores)
