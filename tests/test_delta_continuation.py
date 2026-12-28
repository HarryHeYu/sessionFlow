"""R27 red-first contract tests for checkpoint-based Delta Continuation.

The tests in this file were written before the implementation. They pin the
product contract in docs/DELTA_CONTINUATION.md: a canonical immutable frontier,
not a wall-clock cutoff, decides what is new. Full mode and legacy checkpoints
must degrade safely and observably.
"""

from __future__ import annotations

import json
import sqlite3
import time

import pytest

from voyager.store import Store


DEFAULT_CONSTRAINT = "DO NOT DROP THIS CONSTRAINT"


def _state(*, constraint=DEFAULT_CONSTRAINT):
    return {
        "goal": "R27 goal",
        "decisions": [],
        "constraints": [{"text": constraint, "source": "explicit",
                         "source_session_id": None, "source_event_id": None,
                         "source_event_seq": None, "source_digest": None}],
        "todo": [],
        "blockers": [],
        "last_verification": {"status": "UNKNOWN", "command": None,
                              "exit_code": None, "timestamp": None,
                              "session_id": None, "event_id": None,
                              "source": "derived", "source_digest": None},
        "files": {"mentioned": [], "touched": [], "git_changed": []},
        "notes": [],
        "runtime": {},
        "git": {},
        "members": [],
        "latest_activity": None,
        "through_ts": 1000.0,
    }


def _make_thread(db, tmp_path, *, goal="R27 thread", status=None):
    store = Store(db)
    tid = store.thread_create(repo_root=str(tmp_path), title="delta thread",
                              goal=goal)
    if status:
        store.thread_set_status(tid, status)
    store.close()
    return tid


def _add_events(db, tid, sid, events, *, provider="codex"):
    """Insert synthetic canonical events directly; no provider scan or real data."""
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


def _prepare_checkpoint_schema(db):
    from voyager.checkpoint import init_checkpoint_schema
    store = Store(db)
    init_checkpoint_schema(store)
    store.close()


def _columns(db, table):
    con = sqlite3.connect(str(db))
    try:
        return [r[1] for r in con.execute("PRAGMA table_info(%s)" % table)]
    finally:
        con.close()


def _insert_checkpoint(db, tid, *, frontier=None, state=None,
                       created_at=None, through_ts=1000.0):
    _prepare_checkpoint_schema(db)
    cols = _columns(db, "checkpoints")
    assert "frontier_json" in cols, "R27 requires an additive frontier column"
    now = created_at if created_at is not None else time.time()
    cid = "chk_{0}:{1}".format(tid, now)
    con = sqlite3.connect(str(db))
    try:
        con.execute(
            "INSERT INTO checkpoints(id, thread_id, goal, phase, created_at, "
            "updated_at, state_json, through_ts, frontier_json) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (cid, tid, "R27 goal", "analysis", now, now,
             json.dumps(state or _state(), ensure_ascii=False),
             through_ts,
             json.dumps(frontier, ensure_ascii=False) if frontier is not None
             else None))
        con.commit()
    finally:
        con.close()
    return cid


def _frontier(sid, max_seq, max_event_id, *, thread_max_id=None):
    return {
        "version": 1,
        "sessions": {sid: {"max_seq": max_seq,
                           "max_event_id": max_event_id}},
        "thread_events": {"max_id": thread_max_id or 0},
    }


def _checkpoint_row(db, cid):
    con = sqlite3.connect(str(db))
    con.row_factory = sqlite3.Row
    try:
        row = con.execute("SELECT * FROM checkpoints WHERE id=?", (cid,)).fetchone()
        return dict(row) if row else None
    finally:
        con.close()


# --- D1 / D47: canonical frontier exclusion --------------------------------

def test_d1_delta_contains_only_events_after_frontier(tmp_path):
    from voyager.delta import collect_delta_events

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid = "codex:abc"
    _add_events(db, tid, sid, _events(1, 20))
    con = sqlite3.connect(str(db))
    max_id = con.execute("SELECT MAX(id) FROM events WHERE sid=?", (sid,)).fetchone()[0]
    con.close()
    _insert_checkpoint(db, tid, frontier=_frontier(sid, 20, max_id))
    _add_events(db, tid, sid, _events(21, 5))

    rows = collect_delta_events(Store(db), tid)
    contents = [r["content"] for r in rows]
    assert contents == ["event-21", "event-22", "event-23", "event-24", "event-25"]
    assert all("event-{0}".format(i) not in contents for i in range(1, 21))


def test_d47_full_vs_delta_regression_with_long_history(tmp_path):
    from voyager.continuity import build_continuation_bundle, build_delta_bundle
    from voyager.delta import collect_delta_events

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid = "codex:long"
    _add_events(db, tid, sid, _events(1, 100))
    con = sqlite3.connect(str(db))
    max_id = con.execute("SELECT MAX(id) FROM events WHERE sid=?", (sid,)).fetchone()[0]
    con.close()
    cid = _insert_checkpoint(db, tid, frontier=_frontier(sid, 100, max_id))
    _add_events(db, tid, sid, _events(101, 5))

    store = Store(db)
    full = build_continuation_bundle(store, store.thread_member_sessions(tid),
                                     thread=tid)
    rows = collect_delta_events(store, tid)
    delta = build_delta_bundle(store, store.thread_member_sessions(tid), tid,
                               checkpoint_id=cid, state=_state(),
                               delta_events=rows)
    store.close()

    assert "event-1" in full and "event-105" in full
    assert "event-1\n" not in delta and "event-100\n" not in delta
    for seq in range(101, 106):
        assert "event-{0}".format(seq) in delta
    assert "R27 goal" in delta


# --- D2 / D10: observable fallback -----------------------------------------

def test_d2_no_checkpoint_requests_delta_and_gets_full_fallback(tmp_path):
    from voyager.continuity import handoff_thread

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid = "codex:nocp"
    _add_events(db, tid, sid, _events(1, 3))
    out = tmp_path / "bundle.md"

    store = Store(db)
    res = handoff_thread(store, thread=tid, context_mode="delta", output=out)
    store.close()

    assert res["requested_context_mode"] == "delta"
    assert res["effective_context_mode"] == "full"
    assert res["fallback_reason"] == "no_checkpoint"
    assert res["delta_available"] is False
    text = out.read_text(encoding="utf-8")
    assert "Compiled from 1 session" in text
    assert "Context mode: full" in text
    assert "Context mode: delta" not in text


def test_d10_legacy_checkpoint_without_frontier_falls_back_to_full(tmp_path):
    from voyager.continuity import handoff_thread

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid = "codex:legacy"
    _add_events(db, tid, sid, _events(1, 4))
    _insert_checkpoint(db, tid, frontier=None, through_ts=1000.0)
    out = tmp_path / "bundle.md"

    store = Store(db)
    res = handoff_thread(store, thread=tid, context_mode="delta", output=out)
    store.close()

    assert res["effective_context_mode"] == "full"
    assert res["fallback_reason"] == "legacy_checkpoint_without_frontier"
    assert res["delta_available"] is False
    text = out.read_text(encoding="utf-8")
    assert "Compiled from 1 session" in text
    assert "Context mode: full" in text
    assert "Context mode: delta" not in text


# --- D3 / D11: sessions ----------------------------------------------------

def test_d3_new_session_after_checkpoint_contributes_all_events(tmp_path):
    from voyager.delta import collect_delta_events

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid_a = "codex:a"
    _add_events(db, tid, sid_a, _events(1, 10))
    con = sqlite3.connect(str(db))
    max_id = con.execute("SELECT MAX(id) FROM events WHERE sid=?", (sid_a,)).fetchone()[0]
    con.close()
    _insert_checkpoint(db, tid, frontier=_frontier(sid_a, 10, max_id))

    sid_c = "claude:c"
    _add_events(db, tid, sid_c, _events(1, 4, prefix="new-session"),
                provider="claude")

    rows = collect_delta_events(Store(db), tid)
    contents = [r["content"] for r in rows]
    assert "new-session-1" in contents
    assert "new-session-4" in contents
    assert len([c for c in contents if c.startswith("new-session-")]) == 4


def test_d11_zero_new_events_stays_delta_and_reports_empty_delta(tmp_path):
    from voyager.continuity import handoff_thread

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid = "codex:zero"
    _add_events(db, tid, sid, _events(1, 3))
    con = sqlite3.connect(str(db))
    max_id = con.execute("SELECT MAX(id) FROM events WHERE sid=?", (sid,)).fetchone()[0]
    con.close()
    _insert_checkpoint(db, tid, frontier=_frontier(sid, 3, max_id))
    out = tmp_path / "bundle.md"

    store = Store(db)
    res = handoff_thread(store, thread=tid, context_mode="delta", output=out)
    store.close()

    assert res["effective_context_mode"] == "delta"
    assert res["delta_available"] is True
    assert res["delta_event_count"] == 0
    assert res["fallback_reason"] is None
    text = out.read_text(encoding="utf-8")
    assert "No indexed events since checkpoint" in text
    assert "## Current Task State" in text
    assert "Runtime State" in text or "RUNTIME" in text


# --- D4 / D5: timestamp counterexamples ------------------------------------

def test_d4_same_timestamp_boundary_is_not_lost(tmp_path):
    from voyager.delta import collect_delta_events

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid = "codex:same-ts"
    _add_events(db, tid, sid, _events(1, 20, ts=1000.0))
    con = sqlite3.connect(str(db))
    max_id = con.execute("SELECT MAX(id) FROM events WHERE sid=?", (sid,)).fetchone()[0]
    con.close()
    _insert_checkpoint(db, tid, frontier=_frontier(sid, 20, max_id),
                       through_ts=1000.0)
    _add_events(db, tid, sid, _events(21, 1, ts=1000.0))

    contents = [r["content"] for r in collect_delta_events(Store(db), tid)]
    assert "event-21" in contents
    assert "event-20" not in contents


def test_d5_out_of_order_timestamp_after_frontier_is_not_lost(tmp_path):
    from voyager.delta import collect_delta_events

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid = "codex:clock"
    _add_events(db, tid, sid, _events(1, 20, ts=1000.0))
    con = sqlite3.connect(str(db))
    max_id = con.execute("SELECT MAX(id) FROM events WHERE sid=?", (sid,)).fetchone()[0]
    con.close()
    _insert_checkpoint(db, tid, frontier=_frontier(sid, 20, max_id),
                       through_ts=1000.0)
    _add_events(db, tid, sid, _events(21, 1, ts=500.0))

    contents = [r["content"] for r in collect_delta_events(Store(db), tid)]
    assert "event-21" in contents
    assert "event-20" not in contents


# --- D6 / D8 / D9: budget, provenance, result count ------------------------

def test_d6_compact_delta_keeps_explicit_constraint(tmp_path):
    from voyager.budget import apply_budget
    from voyager.continuity import build_delta_bundle
    from voyager.delta import collect_delta_events

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid = "codex:compact"
    _add_events(db, tid, sid, _events(1, 2))
    con = sqlite3.connect(str(db))
    max_id = con.execute("SELECT MAX(id) FROM events WHERE sid=?", (sid,)).fetchone()[0]
    con.close()
    cid = _insert_checkpoint(db, tid, frontier=_frontier(sid, 2, max_id))
    _add_events(db, tid, sid, _events(100, 40, prefix="padding"))

    # Put the safety-critical constraint after many lower-value state items.
    # In normal mode the whole Current Task State band is top priority; when
    # that band is demoted, compact trimming must drop the trailing constraint.
    state = _state()
    state["decisions"] = [
        {"text": "padding decision {0}".format(i) + " x" * 60,
         "source": "explicit", "source_session_id": None,
         "source_event_id": None, "source_event_seq": None,
         "source_digest": None}
        for i in range(40)]
    store = Store(db)
    rows = collect_delta_events(store, tid)
    bundle = build_delta_bundle(store, store.thread_member_sessions(tid), tid,
                                checkpoint_id=cid, state=state,
                                delta_events=rows)
    store.close()
    packed, info = apply_budget(bundle, 2200, target="claude")

    assert DEFAULT_CONSTRAINT in packed
    assert info["budget"] == 2200


def test_d8_delta_events_keep_provenance(tmp_path):
    from voyager.continuity import build_delta_bundle
    from voyager.delta import collect_delta_events

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid = "codex:prov"
    _add_events(db, tid, sid, _events(1, 2))
    con = sqlite3.connect(str(db))
    max_id = con.execute("SELECT MAX(id) FROM events WHERE sid=?", (sid,)).fetchone()[0]
    con.close()
    cid = _insert_checkpoint(db, tid, frontier=_frontier(sid, 2, max_id))
    _add_events(db, tid, sid, _events(3, 1))

    store = Store(db)
    rows = collect_delta_events(store, tid)
    bundle = build_delta_bundle(store, store.thread_member_sessions(tid), tid,
                                checkpoint_id=cid, state=_state(),
                                delta_events=rows)
    store.close()
    from voyager.util import event_ref
    assert sid in bundle
    assert event_ref(rows[0]) in bundle
    assert "seq 3" in event_ref(rows[0])


def test_d9_delta_event_count_is_reported(tmp_path):
    from voyager.continuity import handoff_thread

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid = "codex:count"
    _add_events(db, tid, sid, _events(1, 3))
    con = sqlite3.connect(str(db))
    max_id = con.execute("SELECT MAX(id) FROM events WHERE sid=?", (sid,)).fetchone()[0]
    con.close()
    _insert_checkpoint(db, tid, frontier=_frontier(sid, 3, max_id))
    _add_events(db, tid, sid, _events(4, 6))
    out = tmp_path / "bundle.md"

    store = Store(db)
    res = handoff_thread(store, thread=tid, context_mode="delta", output=out)
    store.close()
    assert res["delta_event_count"] == 6
    assert res["checkpoint_id"]


# --- D12–D15: selector, immutability, lifecycle, ambiguity -----------------

def test_d12_delta_uses_latest_checkpoint_not_oldest(tmp_path):
    from voyager.delta import collect_delta_events

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid = "codex:two-cp"
    _add_events(db, tid, sid, _events(1, 10))
    con = sqlite3.connect(str(db))
    ids = [r[0] for r in con.execute(
        "SELECT id FROM events WHERE sid=? ORDER BY seq", (sid,))]
    con.close()
    _insert_checkpoint(db, tid, frontier=_frontier(sid, 5, ids[4]),
                       created_at=1000.0)
    time.sleep(0.01)
    _insert_checkpoint(db, tid, frontier=_frontier(sid, 10, ids[9]),
                       created_at=1001.0)
    _add_events(db, tid, sid, _events(11, 2))

    contents = [r["content"] for r in collect_delta_events(Store(db), tid)]
    assert contents == ["event-11", "event-12"]


def test_d13_older_checkpoint_row_is_immutable(tmp_path):
    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid = "codex:immutable"
    _add_events(db, tid, sid, _events(1, 2))
    con = sqlite3.connect(str(db))
    max_id = con.execute("SELECT MAX(id) FROM events WHERE sid=?", (sid,)).fetchone()[0]
    con.close()
    first = _insert_checkpoint(db, tid, frontier=_frontier(sid, 2, max_id),
                               created_at=2000.0)
    before = _checkpoint_row(db, first)
    time.sleep(0.01)
    _insert_checkpoint(db, tid, frontier=_frontier(sid, 2, max_id),
                       created_at=2001.0)
    after = _checkpoint_row(db, first)
    assert before == after


def test_d14_closed_thread_delta_compiles(tmp_path):
    from voyager.continuity import handoff_thread

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path, status="closed")
    sid = "codex:closed"
    _add_events(db, tid, sid, _events(1, 2))
    con = sqlite3.connect(str(db))
    max_id = con.execute("SELECT MAX(id) FROM events WHERE sid=?", (sid,)).fetchone()[0]
    con.close()
    _insert_checkpoint(db, tid, frontier=_frontier(sid, 2, max_id))
    _add_events(db, tid, sid, _events(3, 1))
    out = tmp_path / "bundle.md"

    store = Store(db)
    res = handoff_thread(store, thread=tid, context_mode="delta", output=out)
    store.close()
    assert res["effective_context_mode"] == "delta"
    assert "event-3" in out.read_text(encoding="utf-8")


def test_d15_ambiguous_thread_prefix_fails_loudly(tmp_path, capsys):
    from voyager.cli import main

    db = tmp_path / "index.db"
    Store(db).close()
    store = Store(db)
    store.thread_create(repo_root=str(tmp_path), title="shared-a", goal="a")
    store.thread_create(repo_root=str(tmp_path), title="shared-b", goal="b")
    store.close()

    rc = main(["--db", str(db), "continue", "--thread", "thr", "--delta",
               "--json"])
    out = capsys.readouterr().out
    assert rc != 0
    assert "AMBIGUOUS" in out or "not found" in out


# --- F1–F5: additive frontier migration ------------------------------------

def test_f1_fresh_db_has_frontier_column_after_checkpoint_write(tmp_path):
    from voyager.cli import main

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    rc = main(["--db", str(db), "thread", "checkpoint", tid, "--json"])
    capsys = None
    assert rc == 0
    assert "frontier_json" in _columns(db, "checkpoints")


def test_f2_r26_era_db_gains_frontier_additively(tmp_path):
    from voyager.checkpoint import init_checkpoint_schema

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    _prepare_checkpoint_schema(db)
    con = sqlite3.connect(str(db))
    con.execute("ALTER TABLE checkpoints DROP COLUMN frontier_json")
    con.commit()
    con.close()
    assert "frontier_json" not in _columns(db, "checkpoints")

    store = Store(db)
    init_checkpoint_schema(store)
    store.close()
    cols = _columns(db, "checkpoints")
    assert "frontier_json" in cols
    assert "state_json" in cols and "through_ts" in cols


def test_f3_old_checkpoint_without_frontier_remains_readable(tmp_path):
    from voyager.checkpoint_state import latest_checkpoint_state

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    _insert_checkpoint(db, tid, frontier=None)
    store = Store(db)
    cid, state, meta = latest_checkpoint_state(store, tid)
    store.close()
    assert cid and state
    assert meta["frontier"] is None


def test_f4_new_checkpoint_records_frontier(tmp_path, capsys):
    from voyager.cli import main

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    sid = "codex:f4"
    _add_events(db, tid, sid, _events(1, 3))
    rc = main(["--db", str(db), "thread", "checkpoint", tid, "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    row = _checkpoint_row(db, payload["checkpoint_id"])
    frontier = json.loads(row["frontier_json"])
    assert frontier["version"] == 1
    assert sid in frontier["sessions"]
    assert frontier["sessions"][sid]["max_seq"] == 3


def test_f5_read_path_does_not_add_frontier_column(tmp_path):
    from voyager.checkpoint_state import latest_checkpoint_state

    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    _prepare_checkpoint_schema(db)
    con = sqlite3.connect(str(db))
    con.execute("ALTER TABLE checkpoints DROP COLUMN frontier_json")
    con.commit()
    con.close()
    before = _columns(db, "checkpoints")

    store = Store(db)
    latest_checkpoint_state(store, tid)
    store.close()
    assert _columns(db, "checkpoints") == before


def test_r27_docs_and_contract_are_consistent(tmp_path):
    from pathlib import Path
    from voyager.budget import SECTION_PRIORITY

    root = Path(__file__).resolve().parents[1]
    contract = (root / "docs" / "DELTA_CONTINUATION.md").read_text(encoding="utf-8")
    index = (root / "docs" / "INDEX.md").read_text(encoding="utf-8")
    api = (root / "docs" / "API.md").read_text(encoding="utf-8")
    roadmap = (root / "docs" / "archive" / "roadmap-legacy-continuity-engine.md").read_text(encoding="utf-8")
    readme = (root / "README.md").read_text(encoding="utf-8")

    assert "summary diff" in contract and "transcript truncation" in contract
    assert "frontier_json" in contract
    assert "DELTA_CONTINUATION.md" in index
    assert "--delta" in api and "delta_since_checkpoint" in api
    assert "R27 — Delta Continuation" in roadmap
    assert "v1.9.0" in readme and "--delta" in readme
    assert SECTION_PRIORITY[:2] == ["## Goal", "## Current Task State"]
