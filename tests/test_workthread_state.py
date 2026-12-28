"""R26 red-first contract tests for WorkThread checkpoints.

These tests were written before the implementation. They pin the product
contract in docs/WORKTHREAD_STATE.md: explicit current state, immutable
append-only checkpoints, a watermark, compact-budget retention and additive
migration.
"""

from __future__ import annotations

import json
import sqlite3
import time

import pytest

from voyager.cli import main
from voyager.model import new_event, new_session
from voyager.store import Store


OLD_CHECKPOINT_COLUMNS = (
    "id TEXT PRIMARY KEY", "thread_id TEXT NOT NULL", "goal TEXT NOT NULL",
    "phase TEXT", "milestones_json TEXT", "blockers_json TEXT",
    "decisions_json TEXT", "changed_files TEXT", "commands_json TEXT",
    "tests_json TEXT", "branches_json TEXT", "head_commit TEXT",
    "next_actions TEXT", "created_at REAL NOT NULL", "updated_at REAL NOT NULL",
)


def _make_thread(db, tmp_path, *, goal="R26 goal", status=None):
    store = Store(db)
    tid = store.thread_create(repo_root=str(tmp_path), title="state thread",
                              goal=goal)
    if status:
        store.thread_set_status(tid, status)
    store.close()
    return tid


def _columns(db, table):
    con = sqlite3.connect(str(db))
    try:
        return [r[1] for r in con.execute("PRAGMA table_info(%s)" % table)]
    finally:
        con.close()


def _checkpoint_rows(db):
    con = sqlite3.connect(str(db))
    try:
        con.row_factory = sqlite3.Row
        return [dict(r) for r in con.execute(
            "SELECT * FROM checkpoints ORDER BY created_at, id")]
    finally:
        con.close()


# --- T1–T4: create / append-only / explicit round-trip / no checkpoint ------

def test_t1_create_checkpoint_from_thread_with_explicit_state(tmp_path, capsys):
    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    rc = main([
        "--db", str(db), "thread", "checkpoint", tid,
        "--goal", "Finish refresh-token hardening",
        "--decision", "Keep token rotation",
        "--constraint", "Do not change public API",
        "--todo", "Add replay regression",
        "--blocker", "Need stable DSH snapshot",
        "--note", "Release only after full suite",
        "--json",
    ])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["thread_id"] == tid
    assert payload["checkpoint_id"].startswith("chk_")
    state = payload["state"]
    assert state["goal"] == "Finish refresh-token hardening"
    for key, text in (
        ("decisions", "Keep token rotation"),
        ("constraints", "Do not change public API"),
        ("todo", "Add replay regression"),
        ("blockers", "Need stable DSH snapshot"),
        ("notes", "Release only after full suite"),
    ):
        assert [item["text"] for item in state[key]] == [text]
        assert state[key][0]["source"] == "explicit"
    assert payload["through"] >= 0


def test_t2_multiple_checkpoints_are_append_only_and_latest_wins(tmp_path, capsys):
    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    rc = main(["--db", str(db), "thread", "checkpoint", tid,
               "--decision", "first", "--json"])
    assert rc == 0
    first = json.loads(capsys.readouterr().out)["checkpoint_id"]
    time.sleep(0.02)
    rc = main(["--db", str(db), "thread", "checkpoint", tid,
               "--decision", "second", "--json"])
    assert rc == 0
    second = json.loads(capsys.readouterr().out)["checkpoint_id"]

    from voyager.checkpoint import checkpoint_list
    store = Store(db)
    rows = checkpoint_list(store, thread_id=tid, limit=10)
    store.close()
    ids = [cid for cid, _ in rows]
    assert first != second, "an append-only checkpoint must get a new id"
    assert len(ids) == 2, "both checkpoint rows must survive"
    assert first in ids and second in ids
    assert ids[0] == second


def test_t3_explicit_state_round_trips_in_state_json(tmp_path, capsys):
    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    main(["--db", str(db), "thread", "checkpoint", tid,
          "--decision", "D", "--constraint", "C", "--todo", "T",
          "--blocker", "B", "--note", "N", "--json"])
    capsys.readouterr()
    rows = _checkpoint_rows(db)
    assert rows and "state_json" in rows[0]
    state = json.loads(rows[0]["state_json"])
    assert state["decisions"][0]["text"] == "D"
    assert state["constraints"][0]["text"] == "C"
    assert state["todo"][0]["text"] == "T"
    assert state["blockers"][0]["text"] == "B"
    assert state["notes"][0]["text"] == "N"
    assert rows[0]["through_ts"] is not None


def test_t4_status_without_checkpoint_is_not_an_error(tmp_path, capsys):
    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    rc = main(["--db", str(db), "thread", "status", tid])
    out = capsys.readouterr().out
    assert rc == 0
    assert "No checkpoint yet." in out
    assert "voyager thread checkpoint " + tid in out or "Run:" in out


# --- T5–T7: timeline / bundle / compact budget ------------------------------

def test_t5_timeline_shows_checkpoint_created_with_counts(tmp_path, capsys):
    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    main(["--db", str(db), "thread", "checkpoint", tid,
          "--decision", "D1", "--decision", "D2",
          "--todo", "T1", "--todo", "T2", "--todo", "T3",
          "--blocker", "B1", "--json"])
    capsys.readouterr()
    from voyager.timeline import build_thread_timeline
    store = Store(db)
    tl = build_thread_timeline(store, tid, kinds=["CHECKPOINT_CREATED"])
    store.close()
    events = [e for e in tl["events"]
              if e["event_type"] == "CHECKPOINT_CREATED"]
    assert len(events) == 1
    assert "2 decisions" in events[0]["summary"]
    assert "3 TODO" in events[0]["summary"]
    assert "1 blocker" in events[0]["summary"]


def test_t6_bundle_starts_with_current_task_state(tmp_path, capsys):
    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    main(["--db", str(db), "thread", "checkpoint", tid,
          "--decision", "Keep Bridge schema at 1", "--json"])
    capsys.readouterr()
    from voyager.continuity import build_continuation_bundle
    store = Store(db)
    bundle = build_continuation_bundle(store, [], thread=tid)
    store.close()
    assert "## Current Task State" in bundle
    assert "Keep Bridge schema at 1" in bundle
    assert bundle.index("## Current Task State") < bundle.index("## Evidence")


def test_t7_compact_budget_keeps_explicit_constraint(tmp_path, capsys):
    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    explicit = []
    for i in range(40):
        explicit.extend(["--decision", "decision-{0:02d} ".format(i) + "x" * 80])
    explicit.extend(["--constraint", "DO NOT DROP THIS CONSTRAINT"])
    rc = main(["--db", str(db), "thread", "checkpoint", tid] + explicit
              + ["--json"])
    capsys.readouterr()
    assert rc == 0
    from voyager.budget import apply_budget, parse_budget
    from voyager.continuity import build_continuation_bundle
    store = Store(db)
    bundle = build_continuation_bundle(store, [], thread=tid)
    store.close()
    # Force real compact-budget pressure, and place the constraint after the
    # decisions inside the checkpoint section. A tiny bundle or a constraint
    # near the section heading would keep it even when the whole checkpoint
    # band has been deprioritized, making this regression blind to M3.
    padding = "\n## Goal-ranked evidence\n\n" + "\n".join(
        "padding " + ("x" * 200) for _ in range(120)) + "\n"
    packed, info = apply_budget(bundle + padding, parse_budget("compact"))
    assert "DO NOT DROP THIS CONSTRAINT" in packed
    assert info["dropped"] or info["trimmed"]


# --- T8–T10: migration / closed thread / invalid prefix ---------------------

def test_t8_additive_migration_preserves_old_rows(tmp_path):
    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path)
    con = sqlite3.connect(str(db))
    cols = ", ".join(OLD_CHECKPOINT_COLUMNS)
    con.execute("CREATE TABLE checkpoints (%s, FOREIGN KEY(thread_id) "
                "REFERENCES threads(id))" % cols)
    con.execute(
        "INSERT INTO checkpoints(id,thread_id,goal,phase,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?)",
        ("chk_old", tid, "old goal", "analysis", 1.0, 1.0))
    con.commit()
    con.close()

    from voyager.checkpoint import init_checkpoint_schema
    store = Store(db)
    init_checkpoint_schema(store)
    store.close()

    cols_now = _columns(db, "checkpoints")
    assert "state_json" in cols_now and "through_ts" in cols_now
    rows = _checkpoint_rows(db)
    assert [r["id"] for r in rows] == ["chk_old"]
    assert rows[0]["goal"] == "old goal"
    store = Store(db)
    try:
        assert store.thread_get(tid)["goal"] == "R26 goal"
    finally:
        store.close()


def test_t9_closed_thread_allows_checkpoint_and_status(tmp_path, capsys):
    db = tmp_path / "index.db"
    tid = _make_thread(db, tmp_path, status="closed")
    rc = main(["--db", str(db), "thread", "checkpoint", tid,
               "--goal", "closed state", "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    rc = main(["--db", str(db), "thread", "status", tid, "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["state"]["goal"] == "closed state"


def test_t10_invalid_or_ambiguous_thread_prefix_fails_safely(tmp_path, capsys):
    db = tmp_path / "index.db"
    store = Store(db)
    store.thread_create(repo_root=str(tmp_path), title="alpha-a")
    store.thread_create(repo_root=str(tmp_path), title="alpha-b")
    store.close()
    rc = main(["--db", str(db), "thread", "status", "alpha", "--json"])
    assert rc == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["error_code"] == "THREAD_NOT_FOUND"


# --- V1–V4: deterministic last verification --------------------------------

def _seed_verification(db, tmp_path, tid, results):
    store = Store(db)
    sid = "codex:verify"
    source = tmp_path / "rollout.jsonl"
    source.write_text("{}\n", encoding="utf-8")
    sess = new_session(id=sid, provider="codex", native_session_id="verify",
                       title="verify", started_at=1.0, updated_at=99.0,
                       cwd=str(tmp_path), repo_root=str(tmp_path))
    evs = []
    for i, (command, exit_code, ts) in enumerate(results, 1):
        evs.append(new_event(kind="tool_call", ts=ts, seq=i,
                             command=command, exit_code=exit_code,
                             tool_name="shell"))
    store.replace_session(sess, evs, "codex", source)
    store.thread_attach(tid, sid)
    store.close()


def test_v1_recognized_pass_is_pass(tmp_path):
    from voyager.checkpoint_state import find_last_verification
    db = tmp_path / "v1.db"
    tid = _make_thread(db, tmp_path)
    _seed_verification(db, tmp_path, tid, [("pytest tests/test_x.py -q", 0, 10.0)])
    store = Store(db)
    result = find_last_verification(store, tid)
    store.close()
    assert result["status"] == "PASS"
    assert result["command"] == "pytest tests/test_x.py -q"
    assert result["exit_code"] == 0


def test_v2_recognized_fail_is_fail(tmp_path):
    from voyager.checkpoint_state import find_last_verification
    db = tmp_path / "v2.db"
    tid = _make_thread(db, tmp_path)
    _seed_verification(db, tmp_path, tid, [("npm test", 2, 11.0)])
    store = Store(db)
    assert find_last_verification(store, tid)["status"] == "FAIL"
    store.close()


def test_v3_no_recognizable_command_is_unknown(tmp_path):
    from voyager.checkpoint_state import find_last_verification
    db = tmp_path / "v3.db"
    tid = _make_thread(db, tmp_path)
    _seed_verification(db, tmp_path, tid, [("echo hello", 0, 12.0)])
    store = Store(db)
    result = find_last_verification(store, tid)
    store.close()
    assert result["status"] == "UNKNOWN"
    assert result["command"] is None


def test_v4_newest_fail_beats_older_pass(tmp_path):
    from voyager.checkpoint_state import find_last_verification
    db = tmp_path / "v4.db"
    tid = _make_thread(db, tmp_path)
    _seed_verification(db, tmp_path, tid, [
        ("pytest tests/old.py -q", 0, 20.0),
        ("pytest tests/new.py -q", 1, 21.0),
    ])
    store = Store(db)
    result = find_last_verification(store, tid)
    store.close()
    assert result["status"] == "FAIL"
    assert result["command"] == "pytest tests/new.py -q"


# --- API / doctor / limits --------------------------------------------------

def test_api_thread_status_is_additive_and_discoverable(tmp_path):
    from voyager import api
    db = tmp_path / "api.db"
    tid = _make_thread(db, tmp_path)
    response = api.thread_status(db=db, thread_id=tid)
    assert response["thread"]["id"] == tid
    assert response["checkpoint"] is None
    info = api.integration_info()
    assert "thread_status" in info["ops"]
    assert info["schema_version"] == 1


def test_doctor_understands_checkpoint_columns_when_table_exists(tmp_path):
    from voyager.checkpoint import init_checkpoint_schema
    from voyager.doctor import check_schema_integrity
    db = tmp_path / "doctor.db"
    _make_thread(db, tmp_path)
    store = Store(db)
    init_checkpoint_schema(store)
    store.close()
    con = sqlite3.connect(str(db))
    con.execute("ALTER TABLE checkpoints DROP COLUMN through_ts")
    con.commit()
    con.close()
    schema = check_schema_integrity(db)
    assert "checkpoint_columns" in schema
    assert not schema["checkpoint_columns"]["ok"]


def test_explicit_field_size_limit_fails_with_clear_message(tmp_path, capsys):
    db = tmp_path / "limit.db"
    tid = _make_thread(db, tmp_path)
    rc = main(["--db", str(db), "thread", "checkpoint", tid,
               "--note", "x" * 2001])
    captured = capsys.readouterr()
    assert rc == 1
    assert "too long" in captured.err.lower()


def test_status_does_not_scan_providers(tmp_path, monkeypatch, capsys):
    db = tmp_path / "scan.db"
    tid = _make_thread(db, tmp_path)

    import voyager.cli as cli

    def refuse(*args, **kwargs):
        raise AssertionError("status must not scan providers")

    monkeypatch.setattr(cli, "run_scan", refuse)
    rc = main(["--db", str(db), "thread", "status", tid])
    assert rc == 0
    capsys.readouterr()


# --- R26R: stable regressions behind the mutation gate --------------------

def test_t11_goal_precedes_current_state_and_survives_budget_modes(
        tmp_path, capsys):
    db = tmp_path / "order.db"
    tid = _make_thread(db, tmp_path)
    main(["--db", str(db), "thread", "checkpoint", tid,
          "--constraint", "DO NOT DROP THIS CONSTRAINT", "--json"])
    capsys.readouterr()
    from voyager.budget import apply_budget, parse_budget
    from voyager.continuity import build_continuation_bundle

    store = Store(db)
    bundle = build_continuation_bundle(store, [], thread=tid)
    store.close()
    assert bundle.index("## Goal") < bundle.index("## Current Task State")
    assert bundle.index("## Current Task State") < bundle.index(
        "## Evidence & Provenance")

    for mode in ("compact", "balanced"):
        packed, _ = apply_budget(bundle, parse_budget(mode))
        assert "DO NOT DROP THIS CONSTRAINT" in packed
        assert packed.index("## Goal") < packed.index("## Current Task State")


def test_t12_derived_files_are_thread_scoped(tmp_path):
    db = tmp_path / "files.db"
    tid = _make_thread(db, tmp_path)
    store = Store(db)
    sid = "codex:files"
    source = tmp_path / "files.jsonl"
    source.write_text("{}\n", encoding="utf-8")
    sess = new_session(id=sid, provider="codex", native_session_id="files",
                       title="files", started_at=1.0, updated_at=5.0,
                       cwd=str(tmp_path), repo_root=str(tmp_path))
    sess["_files"] = [{"path": "docs/WORKTHREAD_STATE.md", "backup": None,
                       "versions": 1, "versions_json": []}]
    evs = [new_event(kind="file", ts=2.0, seq=1,
                     file_path="voyager/checkpoint_state.py", content="x")]
    store.replace_session(sess, evs, "codex", source)
    store.thread_attach(tid, sid)
    store.close()

    from voyager.checkpoint_state import build_current_state
    store = Store(db)
    try:
        state = build_current_state(store, tid)
    finally:
        store.close()
    assert "docs/WORKTHREAD_STATE.md" in state["files"]["mentioned"]
    assert "voyager/checkpoint_state.py" in state["files"]["touched"]


def test_t13_checkpoint_update_appends_new_latest_and_keeps_old(tmp_path, capsys):
    db = tmp_path / "append.db"
    tid = _make_thread(db, tmp_path)
    rc = main(["--db", str(db), "thread", "checkpoint", tid,
               "--decision", "first", "--json"])
    assert rc == 0
    first = json.loads(capsys.readouterr().out)["checkpoint_id"]

    from voyager.checkpoint import checkpoint_get, checkpoint_list, checkpoint_update
    store = Store(db)
    try:
        second = checkpoint_update(store, first, add_next_action="do this")
        ids = [cid for cid, _ in checkpoint_list(store, thread_id=tid, limit=10)]
        old = checkpoint_get(store, first)
    finally:
        store.close()
    assert first in ids and second in ids
    assert ids[0] == second
    assert [i["text"] for i in json.loads(old.state_json)["decisions"]] == ["first"]


def test_checkpoint_list_uses_insertion_order_when_timestamps_tie(tmp_path):
    """A same-tick append must stay newest-first, not depend on a random id."""
    from voyager.checkpoint import add_checkpoint_schema, checkpoint_list

    db = tmp_path / "tie.db"
    tid = _make_thread(db, tmp_path)
    store = Store(db)
    try:
        add_checkpoint_schema(store.con)
        for cid in ("chk_tie:zzzzzzzz", "chk_tie:aaaaaaaa"):
            store.con.execute(
                "INSERT INTO checkpoints(id, thread_id, goal, phase, "
                "created_at, updated_at, state_json) VALUES(?,?,?,?,?,?,?)",
                (cid, tid, "tie", "analysis", 100.0, 100.0, "{}"))
        store.con.commit()
        ids = [cid for cid, _ in checkpoint_list(store, thread_id=tid, limit=10)]
    finally:
        store.close()
    assert ids == ["chk_tie:aaaaaaaa", "chk_tie:zzzzzzzz"]


def test_t14_checkpoint_watermark_does_not_drift(tmp_path, capsys):
    db = tmp_path / "watermark.db"
    tid = _make_thread(db, tmp_path)
    rc = main(["--db", str(db), "thread", "checkpoint", tid, "--json"])
    assert rc == 0
    through = json.loads(capsys.readouterr().out)["through"]

    _seed_verification(db, tmp_path, tid, [("pytest -q", 0, 99.0)])
    from voyager.checkpoint_state import derive_through_ts, latest_checkpoint_state
    store = Store(db)
    try:
        live = derive_through_ts(store, tid)
        _, _, meta = latest_checkpoint_state(store, tid)
    finally:
        store.close()
    assert live > through
    assert meta["through"] == through


def test_t15_doctor_reports_orphan_checkpoint(tmp_path, capsys):
    db = tmp_path / "orphan.db"
    tid = _make_thread(db, tmp_path)
    main(["--db", str(db), "thread", "checkpoint", tid, "--json"])
    capsys.readouterr()
    con = sqlite3.connect(str(db))
    try:
        con.execute(
            "INSERT INTO checkpoints(id,thread_id,goal,phase,created_at,updated_at,"
            "state_json,through_ts) VALUES (?,?,?,?,?,?,?,?)",
            ("chk_orphan", "thread:missing", "orphan", "analysis", 1.0, 1.0,
             "{}", 1.0))
        con.commit()
    finally:
        con.close()

    from voyager.doctor import check_schema_integrity
    schema = check_schema_integrity(db)
    assert schema["checkpoint_orphans"] == 1
    assert not schema["ok"]


def test_r26_docs_and_budget_contract_are_consistent():
    from pathlib import Path
    repo = Path(__file__).resolve().parents[1]
    doc = (repo / "docs" / "WORKTHREAD_STATE.md").read_text(encoding="utf-8")
    index = (repo / "docs" / "INDEX.md").read_text(encoding="utf-8")
    roadmap = (repo / "docs" / "archive" / "roadmap-legacy-continuity-engine.md").read_text(encoding="utf-8")
    budget = (repo / "voyager" / "budget.py").read_text(encoding="utf-8")

    assert "WORKTHREAD_STATE.md" in index
    assert "Core `v1.8.0` / Plugin `v1.4.1`" in roadmap
    for token in ("state_json", "through_ts", "voyager thread status",
                  "voyager thread checkpoint", "append-only",
                  "Bridge schema remains `1`"):
        assert token in doc
    start = budget.index("SECTION_PRIORITY")
    assert budget.index('"## Goal"', start) < budget.index(
        '"## Current Task State"', start)
