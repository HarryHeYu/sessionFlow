"""R34-B Phase D — explicit fallback contract (RED first).

The planner already owns requested/effective context mode, delta fallback,
refusal reasons and read-only side effects. R34-B only fills the missing
``checkpoint_available`` fact and pins that metadata agrees with the actual
compiled bundle, without adding a second fallback state machine.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from voyager.api import continue_context, current_work
from voyager.checkpoint import checkpoint_create, init_checkpoint_schema
from voyager.delta import build_frontier
from voyager.model import new_event, new_session
from voyager.store import Store


REPO = "E:/proj/r34b-fallback"
SID_A = "codex:r34b-a"
SID_B = "codex:r34b-b"


def _seed(db: Path, *, checkpoint_a: bool = True, legacy_a: bool = False,
          with_frontier: bool = True) -> tuple[str, str]:
    store = Store(db)
    src = db.parent / "r34b-source.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    for sid, native in ((SID_A, "r34b-a"), (SID_B, "r34b-b")):
        sess = new_session(
            id=sid, provider="codex", native_session_id=native,
            title="fixture " + native, started_at=1000.0, updated_at=2000.0,
            cwd=REPO, repo_root=REPO, message_count=1, can_resume=True,
            resume_cmd="codex resume " + native, metadata={}, raw_metadata={})
        store.replace_session(
            sess,
            [new_event(sid=sid, ts=1000.0, seq=1, kind="user",
                       content="continue the fixture work")],
            "codex", src)
    tid_a = store.thread_create(repo_root=REPO, title="thread A",
                                goal="fallback contract A")
    tid_b = store.thread_create(repo_root=REPO, title="thread B",
                                goal="fallback contract B")
    store.thread_attach(tid_a, SID_A)
    store.thread_attach(tid_b, SID_B)
    if checkpoint_a:
        init_checkpoint_schema(store)
        state = {
            "goal": "fallback contract A",
            "decisions": [{"text": "D1", "source": "explicit",
                           "source_session_id": None, "source_event_id": None,
                           "source_event_seq": None, "source_digest": None}],
            "constraints": [], "todo": [], "blockers": [], "notes": [],
            "files": {"mentioned": [], "touched": [], "git_changed": []},
            "runtime": {}, "git": {}, "members": [],
            "latest_activity": 2000.0, "through_ts": 2000.0,
        }
        frontier = build_frontier(store, tid_a) if (with_frontier and not legacy_a) else None
        checkpoint_create(
            store, tid_a, state["goal"], state=state, through_ts=2000.0,
            frontier=frontier)
    store.close()
    return tid_a, tid_b


def _fingerprint(db: Path) -> dict:
    out = {}
    for path in sorted(db.parent.glob(db.name + "*")):
        if path.is_file():
            out[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def test_reliable_checkpoint_reports_checkpoint_available_true(tmp_path):
    db = tmp_path / "index.db"
    tid, _ = _seed(db, checkpoint_a=True)
    out = continue_context(db=db, thread_id=tid)
    assert out["plan"]["checkpoint_available"] is True
    assert out["plan"]["requested_context_mode"] == "full"
    assert out["plan"]["effective_context_mode"] == "full"
    assert out["plan"]["fallback_reason"] is None
    assert "## Current Task State" in out["bundle"]


def test_no_checkpoint_reports_false_and_full_bundle_unchanged(tmp_path):
    db = tmp_path / "index.db"
    tid, _ = _seed(db, checkpoint_a=False)
    out = continue_context(db=db, thread_id=tid)
    assert out["plan"]["checkpoint_available"] is False
    assert out["plan"]["requested_context_mode"] == "full"
    assert out["plan"]["effective_context_mode"] == "full"
    assert out["plan"]["fallback_reason"] is None
    assert "## Current Task State" not in out["bundle"]


def test_checkpoint_scope_mismatch_does_not_borrow_other_thread(tmp_path):
    db = tmp_path / "index.db"
    tid_a, tid_b = _seed(db, checkpoint_a=True)
    out_a = continue_context(db=db, thread_id=tid_a)
    out_b = continue_context(db=db, thread_id=tid_b)
    assert out_a["plan"]["checkpoint_available"] is True
    assert out_b["plan"]["checkpoint_available"] is False
    assert "fallback contract A" in out_a["bundle"]
    assert "fallback contract A" not in out_b["bundle"]


def test_legacy_checkpoint_available_and_delta_falls_back_explicitly(tmp_path):
    db = tmp_path / "index.db"
    tid, _ = _seed(db, checkpoint_a=True, legacy_a=True)
    out = continue_context(db=db, thread_id=tid, delta=True)
    assert out["plan"]["checkpoint_available"] is True
    assert out["plan"]["requested_context_mode"] == "delta"
    assert out["plan"]["effective_context_mode"] == "full"
    assert out["plan"]["fallback_reason"] == "legacy_checkpoint_without_frontier"
    assert out["effective_context_mode"] == "full"
    assert out["fallback_reason"] == "legacy_checkpoint_without_frontier"
    assert "Context mode: full" in out["bundle"]
    assert "Delta unavailable: legacy checkpoint without frontier" in out["bundle"]
    assert "Context mode: delta" not in out["bundle"]


def test_full_request_is_not_a_fallback(tmp_path):
    db = tmp_path / "index.db"
    tid, _ = _seed(db, checkpoint_a=True)
    out = continue_context(db=db, thread_id=tid, delta=False)
    assert out["plan"]["requested_context_mode"] == "full"
    assert out["plan"]["effective_context_mode"] == "full"
    assert out["plan"]["fallback_reason"] is None
    assert "Context mode: delta" not in out["bundle"]


def test_delta_request_with_frontier_reports_delta(tmp_path):
    db = tmp_path / "index.db"
    tid, _ = _seed(db, checkpoint_a=True, with_frontier=True)
    out = continue_context(db=db, thread_id=tid, delta=True)
    assert out["plan"]["requested_context_mode"] == "delta"
    assert out["plan"]["effective_context_mode"] == "delta"
    assert out["plan"]["fallback_reason"] is None
    assert out["plan"]["delta_available"] is True
    assert out["effective_context_mode"] == "delta"
    assert out["delta_available"] is True
    assert "Context mode: delta" in out["bundle"]


def test_delta_request_without_checkpoint_falls_back_explicitly(tmp_path):
    db = tmp_path / "index.db"
    tid, _ = _seed(db, checkpoint_a=False)
    out = continue_context(db=db, thread_id=tid, delta=True)
    assert out["plan"]["checkpoint_available"] is False
    assert out["plan"]["requested_context_mode"] == "delta"
    assert out["plan"]["effective_context_mode"] == "full"
    assert out["plan"]["fallback_reason"] == "no_checkpoint"
    assert out["plan"]["delta_available"] is False
    assert out["effective_context_mode"] == "full"
    assert out["fallback_reason"] == "no_checkpoint"
    assert "Context mode: full" in out["bundle"]
    assert "Delta unavailable: no checkpoint" in out["bundle"]
    assert "Context mode: delta" not in out["bundle"]


def test_invalid_thread_is_refusal_not_fallback(tmp_path):
    db = tmp_path / "index.db"
    _seed(db, checkpoint_a=True)
    out = continue_context(db=db, thread_id="thr_does_not_exist")
    assert out["thread_not_found"] is True
    assert "error" in out
    assert "bundle" not in out


def test_ambiguous_thread_is_refusal_not_fallback(tmp_path):
    db = tmp_path / "index.db"
    _seed(db, checkpoint_a=True)
    out = continue_context(db=db, repo=REPO)
    assert out["thread_ambiguous"] is True
    assert out["plan"]["effective_action"] == "refused"
    assert out["plan"]["refusal_reason"] == "thread_ambiguous"
    assert out["plan"]["checkpoint_available"] is None


def test_fallback_metadata_matches_actual_output(tmp_path):
    db = tmp_path / "index.db"
    tid, _ = _seed(db, checkpoint_a=False)
    out = continue_context(db=db, thread_id=tid, delta=True)
    plan = out["plan"]
    assert out["effective_context_mode"] == plan["effective_context_mode"]
    assert out["fallback_reason"] == plan["fallback_reason"]
    assert out["delta_available"] == plan["delta_available"]
    assert "Context mode: full" in out["bundle"]
    assert "Delta unavailable: no checkpoint" in out["bundle"]


def test_current_work_exposes_checkpoint_available_without_writes(tmp_path):
    db = tmp_path / "index.db"
    tid, _ = _seed(db, checkpoint_a=True)
    before = _fingerprint(db)
    out = current_work(db=db, repo=REPO, thread_id=tid)
    assert out["plan"]["checkpoint_available"] is True
    assert out["plan"]["thread_id"] == tid
    assert _fingerprint(db) == before


def test_repeated_requests_are_stable_and_read_only(tmp_path):
    db = tmp_path / "index.db"
    tid, _ = _seed(db, checkpoint_a=True)
    before = _fingerprint(db)
    first = continue_context(db=db, thread_id=tid, delta=True)
    second = continue_context(db=db, thread_id=tid, delta=True)
    assert first["bundle"] == second["bundle"]
    assert first["plan"] == second["plan"]
    assert _fingerprint(db) == before
