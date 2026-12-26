"""R32-A runtime delivery contract regressions.

These tests pin the truth boundary discovered by the isolated DSH runtime run:

* an ambiguous ``current_work`` still returns a preview bundle for the
  default thread, so a client must check ``thread_ambiguous`` before treating
  it as the answer;
* maintained docs must not claim that an unqualified ``current_work`` picks
  nothing.

No real provider, credential, GUI or native resume is used.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from voyager import api
from voyager.store import Store


def _add_thread_and_session(db, repo, name, marker):
    s = Store(db)
    try:
        tid = s.thread_create(repo_root=str(repo), title=name, goal=name)
        sid = "codex:" + name
        now = time.time()
        s.con.execute(
            "INSERT OR REPLACE INTO sessions"
            "(id, provider, native_id, title, started_at, updated_at, "
            " source_state, repo_root, cwd) VALUES (?,?,?,?,?,?,?,?,?)",
            (sid, "codex", name, name, now, now, "ACTIVE_SOURCE",
             str(repo), str(repo)))
        s.con.execute(
            "INSERT INTO events(sid, ts, seq, kind, role, content) "
            "VALUES (?,?,?,?,?,?)",
            (sid, now + 1, 1, "assistant", "assistant", marker))
        s.con.commit()
        s.thread_attach(tid, sid)
        return tid, sid
    finally:
        s.close()


def test_ambiguous_current_work_labels_default_but_still_returns_preview(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    t1, s1 = _add_thread_and_session(db, repo, "one", "MARKER-ONE-ONLY")
    t2, s2 = _add_thread_and_session(db, repo, "two", "MARKER-TWO-ONLY")

    out = api.current_work(db=db, repo=str(repo), target="dsh")

    assert out["thread_ambiguous"] is True
    assert len(out["thread_candidates"]) == 2
    assert out["thread_default_reason"]
    # An ambiguous current_work may show the default thread for display, but it
    # must not compile a continuation bundle that a caller could mistake for an
    # authoritative choice. The planner already refuses; the response must not
    # contradict it by returning a bundle.
    assert "continuation" not in out
    assert out["plan"]["effective_action"] == "refused"
    assert out["plan"]["refusal_reason"] == "thread_ambiguous"
    assert out["thread"]["id"] in {t1, t2}
    assert out["scope"] == [s1 if out["thread"]["id"] == t1 else s2]


def test_explicit_thread_current_work_is_not_ambiguous(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    tid, _ = _add_thread_and_session(db, repo, "one", "MARKER-ONE-ONLY")
    _add_thread_and_session(db, repo, "two", "MARKER-TWO-ONLY")

    out = api.current_work(db=db, repo=str(repo), thread_id=tid, target="dsh")

    assert out.get("thread_ambiguous") is None
    assert out["thread_requested"] == tid
    assert out["thread"]["id"] == tid
    assert "continuation" in out


def test_maintained_doc_states_ambiguous_preview_truth():
    doc = (Path(__file__).resolve().parents[1]
           / "docs" / "R31_BIDIRECTIONAL_CONTINUITY.md")
    text = doc.read_text(encoding="utf-8")

    assert "an unqualified `current_work` does not pick one" not in text
    assert "thread_default_reason" in text
    assert "must check `thread_ambiguous`" in text
