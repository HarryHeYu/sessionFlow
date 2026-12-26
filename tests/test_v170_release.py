"""v1.7.0 release-level synthetic gates.

These tests exercise the shipped checkpoint + delta product path from a
synthetic WorkThread: no provider scan, no real session data, no network and
no GUI. They are release gates, not a second handoff engine.
"""

from __future__ import annotations

import json
import sqlite3
import time

from voyager.cli import main
from voyager.store import Store


GOAL = "Ship structured work state"
CONSTRAINT = "Keep Bridge schema 1"


def _make_thread(db, tmp_path):
    store = Store(db)
    tid = store.thread_create(repo_root=str(tmp_path), title="v1.7.0 release",
                              goal=GOAL)
    store.close()
    return tid


def _add_events(db, tid, sid, events, *, provider="codex"):
    store = Store(db)
    store.con.execute(
        "INSERT OR REPLACE INTO sessions"
        "(id, provider, native_id, title, started_at, updated_at, source_state) "
        "VALUES (?,?,?,?,?,?, 'ACTIVE_SOURCE')",
        (sid, provider, sid.split(":", 1)[-1], sid, 900.0, 1000.0))
    for ev in events:
        store.con.execute(
            "INSERT INTO events(sid, ts, seq, kind, content) "
            "VALUES (?,?,?,?,?)",
            (sid, ev["ts"], ev["seq"], ev.get("kind", "assistant"),
             ev["content"]))
    store.con.commit()
    store.thread_attach(tid, sid)
    store.close()


def _events(start, count, *, ts=1000.0, prefix="event"):
    return [{"ts": ts, "seq": seq, "content": "{0}-{1}".format(prefix, seq)}
            for seq in range(start, start + count)]


def _event_ref(db, sid, seq):
    from voyager.util import event_ref
    con = sqlite3.connect(str(db))
    con.row_factory = sqlite3.Row
    try:
        row = con.execute("SELECT * FROM events WHERE sid=? AND seq=?",
                          (sid, seq)).fetchone()
        assert row is not None
        return event_ref(dict(row))
    finally:
        con.close()


def _create_checkpoint(db, tid, capsys):
    time.sleep(0.02)
    rc = main([
        "--db", str(db), "thread", "checkpoint", tid,
        "--goal", GOAL,
        "--constraint", CONSTRAINT,
        "--todo", "Run Windows regression",
        "--json",
    ])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["checkpoint_id"].startswith("chk_")
    return payload


def test_v170_combined_checkpoint_delta_scenario(tmp_path, capsys):
    from voyager.continuity import handoff_thread

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid = "codex:v170-combined"

    _add_events(db, tid, sid, _events(1, 3, prefix="old-event"))
    cp = _create_checkpoint(db, tid, capsys)
    frontier = cp["frontier"]
    assert sid in frontier["sessions"]

    _add_events(db, tid, sid, _events(4, 2, ts=1000.0, prefix="new-event"))

    out = tmp_path / "delta-bundle.md"
    store = Store(db)
    res = handoff_thread(store, thread=tid, context_mode="delta", output=out)
    store.close()
    text = out.read_text(encoding="utf-8")

    assert res["requested_context_mode"] == "delta"
    assert res["effective_context_mode"] == "delta"
    assert res["delta_available"] is True
    assert res["checkpoint_id"] == cp["checkpoint_id"]
    assert res["delta_event_count"] == 2

    assert "Context mode: delta" in text
    assert "Base checkpoint: {0}".format(cp["checkpoint_id"]) in text
    assert "## Goal" in text
    assert GOAL in text
    assert "## Current Task State" in text
    assert CONSTRAINT in text
    assert "## Changes Since Checkpoint" in text
    assert "lease:" in text
    assert "latest session:" in text

    assert "old-event-1" not in text
    assert "old-event-2" not in text
    assert "old-event-3" not in text
    assert "new-event-4" in text
    assert "new-event-5" in text
    assert _event_ref(db, sid, 4) in text


def test_v170_no_checkpoint_full_continuation_regression(tmp_path):
    from voyager.continuity import handoff_thread

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid = "codex:v170-no-checkpoint"
    _add_events(db, tid, sid, _events(1, 4, prefix="plain-event"))

    out = tmp_path / "full-bundle.md"
    store = Store(db)
    res = handoff_thread(store, thread=tid, output=out)
    store.close()
    text = out.read_text(encoding="utf-8")

    assert res["requested_context_mode"] == "full"
    assert res["effective_context_mode"] == "full"
    assert res["fallback_reason"] is None
    assert "Context mode: delta" not in text
    assert "Compiled from 1 session" in text


def test_v170_delta_fallback_fields_are_visible(tmp_path):
    from voyager.continuity import handoff_thread

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid = "codex:v170-fallback"
    _add_events(db, tid, sid, _events(1, 4, prefix="legacy-event"))

    con = sqlite3.connect(str(db))
    try:
        con.execute("CREATE TABLE checkpoints(id TEXT PRIMARY KEY, "
                    "thread_id TEXT NOT NULL, goal TEXT NOT NULL, phase TEXT, "
                    "milestones_json TEXT, blockers_json TEXT, decisions_json TEXT, "
                    "changed_files TEXT, commands_json TEXT, tests_json TEXT, "
                    "branches_json TEXT, head_commit TEXT, next_actions TEXT, "
                    "created_at REAL NOT NULL, updated_at REAL NOT NULL)")
        now = time.time()
        con.execute(
            "INSERT INTO checkpoints(id, thread_id, goal, phase, created_at, "
            "updated_at) VALUES (?,?,?,?,?,?)",
            ("chk_legacy", tid, GOAL, "analysis", now, now))
        con.commit()
    finally:
        con.close()

    out = tmp_path / "fallback-bundle.md"
    store = Store(db)
    res = handoff_thread(store, thread=tid, context_mode="delta", output=out)
    store.close()
    text = out.read_text(encoding="utf-8")

    assert res["requested_context_mode"] == "delta"
    assert res["effective_context_mode"] == "full"
    assert res["fallback_reason"] == "legacy_checkpoint_without_frontier"
    assert "Context mode: full" in text
    assert "Delta unavailable:" in text
    assert "legacy checkpoint without frontier" in text
