"""R40-Final Phase F: receiver bookkeeping failures must never break startup."""
from __future__ import annotations

import sqlite3

import pytest

from voyager import receiver_state as rs
from voyager.startup import startup_continuity
from voyager.store import Store

REPO = "E:/proj/r40-db-resilience"


@pytest.fixture()
def iso(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for sub in ("home", "appdata", "localappdata", "tmp", "voyager-home", "logs"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    for k, v in {
        "HOME": str(home), "USERPROFILE": str(home),
        "APPDATA": str(tmp_path / "appdata"),
        "LOCALAPPDATA": str(tmp_path / "localappdata"),
        "TMP": str(tmp_path / "tmp"), "TEMP": str(tmp_path / "tmp"),
        "VOYAGER_HOME": str(tmp_path / "voyager-home"),
        "VOYAGER_LOG_DIR": str(tmp_path / "logs"), "VOYAGER_NO_SYNC": "1",
    }.items():
        monkeypatch.setenv(k, v)
    return tmp_path


def _seed(s, root):
    src = root / "src.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    s.replace_session(
        {"id": "claude:c1", "provider": "claude", "native_session_id": "c1",
         "title": "c1", "started_at": 1000.0, "updated_at": 1001.0,
         "cwd": REPO, "repo_root": REPO, "message_count": 1, "tool_count": 0,
         "can_resume": False, "can_fork": False, "resume_cmd": None,
         "metadata": {}, "raw_metadata": {}},
        [{"sid": "claude:c1", "ts": 1000.0, "seq": 0, "kind": "user", "role": "user",
          "content": "RESILIENCE_MARKER body"}], "claude", src)
    tid = s.thread_create(repo_root=REPO, title="db-resilience")
    s.thread_attach(tid, "claude:c1")
    return tid


@pytest.mark.parametrize("target_func", [
    "get_receiver_record", "mark_receiver_delivered",
])
def test_sqlite_busy_in_receiver_bookkeeping_still_returns_context(iso, monkeypatch, target_func):
    s = Store(iso / "voyager.db")
    _seed(s, iso)

    def boom(*a, **k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(rs, target_func, boom)
    r = startup_continuity("claude", cwd=REPO, native_session_id="c1", store=s)
    s.close()
    assert r.context and "RESILIENCE_MARKER" in r.context


def test_mutate_all_exception_rolls_back_without_partial_json(iso):
    s = Store(iso / "voyager.db")
    tid = s.thread_create(repo_root=REPO, title="rollback")
    rs.mark_receiver_delivered(s, tid, "claude", native_session_id="c1")
    before = s.meta_get(rs.META_PREFIX + tid, None)

    def bad_mutate(data):
        data["claude"]["corrupted_marker"] = True
        raise RuntimeError("simulated crash mid-mutation")

    with pytest.raises(RuntimeError):
        rs._mutate_all(s, tid, bad_mutate)
    after = s.meta_get(rs.META_PREFIX + tid, None)
    s.close()
    assert after == before
