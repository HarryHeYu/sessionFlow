"""R38/K0.4 — real transaction rollback boundary for replace_session."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from voyager.model import new_event, new_session
from voyager.store import Store


class FailingCon:
    """Delegate to the real connection, fail once on a chosen SQL fragment."""

    def __init__(self, real, fail_on):
        self._real = real
        self._fail_on = fail_on
        self.failed = False

    def execute(self, sql, *a, **kw):
        if not self.failed and self._fail_on in sql:
            self.failed = True
            raise sqlite3.OperationalError("database or disk is full")
        return self._real.execute(sql, *a, **kw)

    def __getattr__(self, name):
        return getattr(self._real, name)


def _session(sid):
    return new_session(
        id=sid, provider="codex", native_session_id="tx1",
        title="tx boundary", started_at=1000.0, updated_at=2000.0,
        cwd="E:/proj/demo", repo_root="E:/proj/demo", message_count=1,
        can_resume=True, resume_cmd="codex resume tx1",
        metadata={}, raw_metadata={})


def _events(sid, n):
    return [new_event(sid=sid, ts=1000.0 + i, seq=i, kind="user",
                      content=f"event-{i}") for i in range(n)]


@pytest.mark.parametrize("fail_on", ["INSERT INTO event_fts", "COMMIT"])
def test_failure_after_delete_rolls_back_events_fts_and_fingerprint(
        tmp_path, fail_on):
    db = tmp_path / "index.db"
    src = tmp_path / "source.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    store = Store(db)
    try:
        sid = "codex:tx1"
        store.replace_session(_session(sid), _events(sid, 5), "codex", src)
        old_events = store.con.execute(
            "SELECT COUNT(*) FROM events WHERE sid=?", (sid,)).fetchone()[0]
        old_fts = store.con.execute(
            "SELECT COUNT(*) FROM event_fts WHERE sid=?", (sid,)).fetchone()[0]
        old_fp = tuple(store.con.execute(
            "SELECT mtime, size FROM sources WHERE sid=?", (sid,)).fetchone())

        real = store.con
        failing = FailingCon(real, fail_on)
        store.con = failing
        try:
            with pytest.raises(sqlite3.OperationalError):
                store.replace_session(_session(sid), _events(sid, 7),
                                      "codex", src)
        finally:
            store.con = real

        assert failing.failed is True
        assert store.con.execute(
            "SELECT COUNT(*) FROM events WHERE sid=?", (sid,)).fetchone()[0] == old_events
        assert store.con.execute(
            "SELECT COUNT(*) FROM event_fts WHERE sid=?", (sid,)).fetchone()[0] == old_fts
        assert tuple(store.con.execute(
            "SELECT mtime, size FROM sources WHERE sid=?", (sid,)).fetchone()) == old_fp

        # Recovery: the same write succeeds once the fault is gone.
        store.replace_session(_session(sid), _events(sid, 7), "codex", src)
        assert store.con.execute(
            "SELECT COUNT(*) FROM events WHERE sid=?", (sid,)).fetchone()[0] == 7
        assert store.con.execute(
            "SELECT COUNT(*) FROM event_fts WHERE sid=?", (sid,)).fetchone()[0] == 7
    finally:
        store.close()
