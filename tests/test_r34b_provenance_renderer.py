"""R34-B Phase C — provenance-bound checkpoint notes renderer (RED first).

The production renderer historically rendered Goal/Decisions/Constraints/TODO/
Blockers/Verification but silently omitted ``state["notes"]``. R34-A showed a
small provenance-bound notes renderer captures the failure-knowledge benefit,
while Render-All-Notes is rejected. These tests pin the production contract:
notes are preserved with provenance, but they are never promoted into the
authoritative Current Task State.
"""

from __future__ import annotations

import sqlite3

from voyager.checkpoint import checkpoint_create, init_checkpoint_schema
from voyager.checkpoint_state import render_bundle_section
from voyager.continuity import build_continuation_bundle, build_delta_bundle
from voyager.delta import build_frontier
from voyager.model import new_event, new_session
from voyager.store import Store


def _thread(db, tmp_path, title="r34b notes thread"):
    store = Store(db)
    tid = store.thread_create(repo_root=str(tmp_path), title=title,
                              goal="Keep the public API stable")
    store.close()
    return tid


def _state(notes=None, *, decisions=None, constraints=None, blockers=None,
           todo=None):
    return {
        "goal": "Keep the public API stable",
        "decisions": decisions or [],
        "constraints": constraints or [],
        "todo": todo or [],
        "blockers": blockers or [],
        "notes": notes or [],
        "last_verification": {
            "status": "UNKNOWN", "command": None, "exit_code": None,
            "timestamp": None, "session_id": None, "event_id": None,
            "source": "derived",
        },
        "files": {"mentioned": [], "touched": [], "git_changed": []},
        "runtime": {}, "git": {}, "members": [], "latest_activity": None,
        "through_ts": 10.0,
    }


def _note(text, *, sid=None, event_id=None, seq=None, source="derived"):
    return {
        "text": text,
        "source": source,
        "source_session_id": sid,
        "source_event_id": event_id,
        "source_event_seq": seq,
        "source_digest": None,
    }


def _create_checkpoint(store, tid, state, *, frontier=None, through_ts=10.0):
    init_checkpoint_schema(store)
    return checkpoint_create(
        store, tid, state.get("goal") or "", state=state,
        through_ts=through_ts, frontier=frontier,
    )


def _section(bundle: str, title: str) -> str:
    start = bundle.index(title)
    rest = bundle[start + len(title):]
    next_heading = rest.find("\n## ")
    return rest if next_heading == -1 else rest[:next_heading]


# C4-1: a key note with explicit provenance is retained
def test_note_with_source_is_retained_in_state_notes(tmp_path):
    db = tmp_path / "index.db"
    tid = _thread(db, tmp_path)
    store = Store(db)
    state = _state([
        _note("KEY-REQUIREMENT: preserve the public API",
              sid="codex:src-a", event_id=42, seq=7),
    ])
    _create_checkpoint(store, tid, state)
    bundle = build_continuation_bundle(store, [], thread=tid)
    store.close()

    assert "## State Notes" in bundle
    notes = _section(bundle, "## State Notes")
    assert "KEY-REQUIREMENT: preserve the public API" in notes
    assert "codex:src-a" in notes
    assert "7" in notes
    assert "## Current Task State" in bundle


# C4-2: failure knowledge has parseable provenance
def test_failure_note_has_parseable_provenance(tmp_path):
    db = tmp_path / "index.db"
    tid = _thread(db, tmp_path)
    store = Store(db)
    state = _state([
        _note("FAILURE: tokenizer boundary test failed at offset 17",
              sid="claude:fail-src", event_id=91, seq=9),
    ])
    _create_checkpoint(store, tid, state)
    bundle = build_continuation_bundle(store, [], thread=tid)
    store.close()

    notes = _section(bundle, "## State Notes")
    assert "FAILURE: tokenizer boundary test failed at offset 17" in notes
    assert "claude:fail-src" in notes
    assert "seq 9" in notes or "event 91" in notes


# C4-3: unrelated notes do not enter the authoritative current state
def test_unrelated_note_not_in_current_task_state(tmp_path):
    db = tmp_path / "index.db"
    tid = _thread(db, tmp_path)
    store = Store(db)
    state = _state(
        [_note("UNRELATED-NOTE: do not treat this as a decision",
               sid="codex:noise", seq=2)],
        decisions=[{"text": "D1: keep the compiler", "source": "explicit",
                    "source_session_id": None, "source_event_id": None,
                    "source_event_seq": None, "source_digest": None}],
    )
    _create_checkpoint(store, tid, state)
    bundle = build_continuation_bundle(store, [], thread=tid)
    store.close()

    current = _section(bundle, "## Current Task State")
    assert "D1: keep the compiler" in current
    assert "UNRELATED-NOTE" not in current
    assert "UNRELATED-NOTE" in _section(bundle, "## State Notes")


# C4-4: obsolete notes are not labelled as current decisions
def test_obsolete_note_not_marked_as_current_decision(tmp_path):
    db = tmp_path / "index.db"
    tid = _thread(db, tmp_path)
    store = Store(db)
    state = _state([
        _note("OLD-DECISION: use XML for configuration",
              sid="codex:old", seq=3),
    ])
    _create_checkpoint(store, tid, state)
    bundle = build_continuation_bundle(store, [], thread=tid)
    store.close()

    current = _section(bundle, "## Current Task State")
    notes = _section(bundle, "## State Notes")
    assert "OLD-DECISION" not in current
    assert "OLD-DECISION" in notes
    assert "not current decisions" in notes.lower()


# C4-5: a resolved failure does not become a blocker
def test_resolved_failure_note_not_rendered_as_blocker(tmp_path):
    db = tmp_path / "index.db"
    tid = _thread(db, tmp_path)
    store = Store(db)
    state = _state(
        [_note("RESOLVED: earlier tokenizer failure is no longer blocking",
               sid="codex:resolved", seq=11)],
        blockers=[{"text": "B1: real open blocker", "source": "explicit",
                   "source_session_id": None, "source_event_id": None,
                   "source_event_seq": None, "source_digest": None}],
    )
    _create_checkpoint(store, tid, state)
    bundle = build_continuation_bundle(store, [], thread=tid)
    store.close()

    current = _section(bundle, "## Current Task State")
    blockers = current[current.index("Blockers:"):current.index("Last Verification:")]
    assert "B1: real open blocker" in blockers
    assert "earlier tokenizer failure" not in blockers
    assert "earlier tokenizer failure" in _section(bundle, "## State Notes")


# C4-6: missing provenance is never marked as verified
def test_note_without_provenance_is_not_marked_verified(tmp_path):
    db = tmp_path / "index.db"
    tid = _thread(db, tmp_path)
    store = Store(db)
    state = _state([{"text": "NO-PROVENANCE-NOTE", "source": "derived"}])
    _create_checkpoint(store, tid, state)
    bundle = build_continuation_bundle(store, [], thread=tid)
    store.close()

    notes = _section(bundle, "## State Notes")
    line = next(ln for ln in notes.splitlines() if "NO-PROVENANCE-NOTE" in ln)
    assert "UNVERIFIED" in line.upper()
    assert "missing provenance" in line.lower()
    assert "[source:" not in line.lower()


# C4-7: an Agent self-report note cannot override a user constraint
def test_agent_note_does_not_override_user_constraint(tmp_path):
    db = tmp_path / "index.db"
    tid = _thread(db, tmp_path)
    store = Store(db)
    state = _state(
        [_note("AGENT-CLAIM: breaking the public API is fine",
               sid="codex:agent", seq=5)],
        constraints=[{"text": "USER-CONSTRAINT: do not break the public API",
                      "source": "explicit", "source_session_id": None,
                      "source_event_id": None, "source_event_seq": None,
                      "source_digest": None}],
    )
    _create_checkpoint(store, tid, state)
    bundle = build_continuation_bundle(store, [], thread=tid)
    store.close()

    current = _section(bundle, "## Current Task State")
    constraints = current[current.index("Constraints:"):current.index("Open TODO:")]
    assert "USER-CONSTRAINT: do not break the public API" in constraints
    assert "AGENT-CLAIM" not in current
    assert "AGENT-CLAIM" in _section(bundle, "## State Notes")


# C4-8: notes from another thread are never selected
def test_notes_from_other_thread_are_not_selected(tmp_path):
    db = tmp_path / "index.db"
    tid_a = _thread(db, tmp_path, title="thread A")
    tid_b = _thread(db, tmp_path, title="thread B")
    store = Store(db)
    _create_checkpoint(store, tid_a, _state([
        _note("A-ONLY-NOTE", sid="codex:a", seq=1),
    ]))
    _create_checkpoint(store, tid_b, _state([
        _note("B-ONLY-NOTE", sid="codex:b", seq=2),
    ]))
    bundle_a = build_continuation_bundle(store, [], thread=tid_a)
    bundle_b = build_continuation_bundle(store, [], thread=tid_b)
    store.close()

    assert "A-ONLY-NOTE" in bundle_a and "B-ONLY-NOTE" not in bundle_a
    assert "B-ONLY-NOTE" in bundle_b and "A-ONLY-NOTE" not in bundle_b


# C4-9: long notes stay bounded and budget reports trimming
def test_long_notes_do_not_break_budget(tmp_path):
    from voyager.budget import apply_budget, estimate_tokens

    db = tmp_path / "index.db"
    tid = _thread(db, tmp_path)
    store = Store(db)
    long_text = "LONG-NOTE-" + ("x" * 1900)
    many_notes = [
        _note(long_text, sid="codex:long", seq=1),
        _note("SECOND-NOTE-" + ("y" * 500), sid="codex:long", seq=2),
    ]
    for i in range(20):
        many_notes.append(_note(
            "NOTE-{0:02d}-".format(i) + ("z" * 280),
            sid="codex:long", seq=10 + i))
    state = _state(many_notes)
    _create_checkpoint(store, tid, state)
    bundle = build_continuation_bundle(store, [], thread=tid)
    store.close()

    notes = _section(bundle, "## State Notes")
    note_lines = [ln for ln in notes.splitlines() if ln.startswith("- ")]
    assert note_lines
    assert max(len(ln) for ln in note_lines) < 1000
    assert "truncated" in notes.lower()
    packed, info = apply_budget(bundle, 1000)
    assert info["estimated_tokens"] <= 1000
    assert info["dropped"] or info["trimmed"]
    assert "## Budget notes" in packed


# C4-10: legacy checkpoint rows remain readable
def test_legacy_checkpoint_remains_readable(tmp_path):
    db = tmp_path / "index.db"
    tid = _thread(db, tmp_path)
    store = Store(db)
    init_checkpoint_schema(store)
    # Simulate a pre-R26 row without state_json.
    store.con.execute(
        "INSERT INTO checkpoints(id,thread_id,goal,phase,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?)",
        ("chk_legacy_r34b", tid, "legacy goal", "analysis", 1.0, 1.0),
    )
    store.con.commit()
    bundle = build_continuation_bundle(store, [], thread=tid)
    store.close()

    assert "## Current Task State" in bundle
    assert "legacy goal" in bundle
    assert "## State Notes" not in bundle


# C4-11: no notes means no meaningless output change
def test_no_notes_output_has_no_state_notes_section(tmp_path):
    db = tmp_path / "index.db"
    tid = _thread(db, tmp_path)
    store = Store(db)
    _create_checkpoint(store, tid, _state([]))
    bundle = build_continuation_bundle(store, [], thread=tid)
    store.close()

    assert "## Current Task State" in bundle
    assert "## State Notes" not in bundle


# C4-12: Full and Delta paths use the same provenance-bound notes renderer
def test_full_and_delta_paths_render_notes_consistently(tmp_path):
    db = tmp_path / "index.db"
    tid = _thread(db, tmp_path)
    sid = "codex:r34b-delta"
    source = tmp_path / "rollout.jsonl"
    source.write_text("{}\n", encoding="utf-8")
    store = Store(db)
    sess = new_session(id=sid, provider="codex", native_session_id="r34b-delta",
                       title="delta notes", started_at=1.0, updated_at=5.0,
                       cwd=str(tmp_path), repo_root=str(tmp_path))
    store.replace_session(sess, [
        new_event(sid=sid, ts=2.0, seq=1, kind="user", content="keep the API"),
    ], "codex", source)
    store.thread_attach(tid, sid)
    frontier = build_frontier(store, tid)
    state = _state([_note("DELTA-VISIBLE-NOTE", sid=sid, event_id=1, seq=1)])
    cid = _create_checkpoint(store, tid, state, frontier=frontier,
                             through_ts=5.0)
    full = build_continuation_bundle(store, [store.session(sid)[0]], thread=tid)
    delta = build_delta_bundle(
        store, [store.session(sid)[0]], tid, checkpoint_id=cid,
        state=state, delta_events=[], goal=state["goal"])
    store.close()

    for text in (full, delta):
        assert "## State Notes" in text
        assert "DELTA-VISIBLE-NOTE" in text
        assert "codex:r34b-delta" in text
        assert "seq 1" in text
    assert render_bundle_section(state, cid).count("## State Notes") == 1
