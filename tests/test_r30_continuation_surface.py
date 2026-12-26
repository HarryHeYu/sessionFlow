"""R30 — Additive continuation metadata on the Agent-facing JSON surface.

Red-first contract: `current_work` and `continue_context` must expose the
canonical read-only planner projection and a lightweight checkpoint summary
without becoming a second planner, a second handoff engine, or a write path.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from voyager.api import BRIDGE_SCHEMA_VERSION, handle_request, integration_info
from voyager.checkpoint import checkpoint_create, init_checkpoint_schema
from voyager.model import new_event, new_session
from voyager.store import Store


REPO = "E:/proj/demo"
SID = "codex:r30"


def _seed(db: Path, *, with_checkpoint: bool) -> str:
    store = Store(db)
    src = db.parent / "r30-source.jsonl"
    src.write_text("{}", encoding="utf-8")
    session = new_session(
        id=SID, provider="codex", native_session_id="r30",
        title="R30 fixture", started_at=1000.0, updated_at=2000.0,
        cwd=REPO, repo_root=REPO, message_count=2, can_resume=True,
        resume_cmd="codex resume r30", metadata={}, raw_metadata={})
    store.replace_session(
        session,
        [new_event(sid=SID, ts=1000.0, seq=0, kind="user",
                   content="expose the canonical plan projection")],
        "codex", src)
    tid = store.thread_create(repo_root=REPO, title="r30 thread",
                              goal="ship additive continuation metadata")
    store.thread_attach(tid, SID)
    if with_checkpoint:
        init_checkpoint_schema(store)
        state = {
            "goal": "ship additive continuation metadata",
            "decisions": [{"text": "reuse the canonical planner"}],
            "constraints": [{"text": "no second handoff engine"}],
            "todo": [{"text": "expose plan projection"}],
            "blockers": [{"text": "none"}],
            "files": [{"path": "voyager/api.py"}],
            "runtime": {"lease": "free"},
            "git": {"branch": "r30-continuation-ux"},
            "members": [{"id": SID}],
            "notes": [{"text": "internal note"}],
            "latest_activity": 2000.0,
            "through_ts": 2000.0,
        }
        checkpoint_create(store, tid, state["goal"], phase="implementation",
                          state=state, through_ts=2000.0)
    store.close()
    return tid


@pytest.fixture
def db_with_checkpoint(tmp_path):
    path = tmp_path / "r30-checkpoint.db"
    _seed(path, with_checkpoint=True)
    return path


@pytest.fixture
def db_without_checkpoint(tmp_path):
    path = tmp_path / "r30-no-checkpoint.db"
    _seed(path, with_checkpoint=False)
    return path


def _op(db: Path, op: str, **params):
    response = handle_request({
        "id": 1, "op": op,
        "params": {"db": str(db), **params},
    })
    assert response.get("error") is None, response
    return response["result"]


def _fingerprint(db: Path) -> dict:
    out = {}
    for path in sorted(db.parent.glob(db.name + "*")):
        if path.is_file():
            out[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


PLAN_KEYS = {
    "plan_version", "thread_id", "target_provider", "requested_action",
    "effective_action", "requested_context_mode", "effective_context_mode",
    "reason_code", "session_id", "scan_required", "scan_scope",
    "lease_required", "lease_available", "lease_conflict", "steal_requested",
    "launch_supported", "launch_argv_preview", "pending_attach_would_be_written",
    "provider_write", "fallback_reason", "refusal_reason", "delta_available",
    "delta_event_count", "warnings", "side_effects", "fingerprint",
}


# --- T1: current_work exposes checkpoint summary + canonical plan ----------

def test_t1_current_work_exposes_checkpoint_summary_and_plan(db_with_checkpoint):
    result = _op(db_with_checkpoint, "current_work", repo=REPO, target="codex")

    assert set(PLAN_KEYS).issubset(result["plan"])
    summary = result["checkpoint_summary"]
    assert summary["id"].startswith("chk_")
    assert summary["goal"] == "ship additive continuation metadata"
    assert summary["decisions"] == ["reuse the canonical planner"]
    assert summary["todo"] == ["expose plan projection"]


# --- T2: continue_context exposes the same canonical projection ------------

def test_t2_continue_context_exposes_canonical_plan(db_with_checkpoint):
    result = _op(db_with_checkpoint, "continue_context",
                 session_refs=[SID], target="codex")

    assert set(PLAN_KEYS).issubset(result["plan"])
    assert result["plan"]["plan_version"] >= 1
    assert isinstance(result["plan"]["fingerprint"], str)


# --- T3: requested/effective action and context mode stay distinct ---------

def test_t3_plan_keeps_requested_and_effective_fields(db_with_checkpoint):
    plan = _op(db_with_checkpoint, "current_work", repo=REPO,
               target="codex", delta=True)["plan"]

    assert plan["requested_action"] == "auto"
    assert plan["requested_context_mode"] == "delta"
    assert plan["effective_context_mode"] in {"full", "delta"}
    assert plan["effective_action"] in {"native-resume", "bundle", "refused"}
    assert plan["reason_code"] or plan["refusal_reason"]


# --- T4: fallback reason and warnings survive the additive projection ------

def test_t4_fallback_and_warnings_are_visible(db_without_checkpoint):
    # No target => no native-resume shortcut, and an explicit thread keeps the
    # planner on the bundle path where delta fallback is meaningful.
    tid = _op(db_without_checkpoint, "current_work", repo=REPO)["thread"]["id"]
    plan = _op(db_without_checkpoint, "continue_context",
               thread_id=tid, delta=True)["plan"]

    assert plan["fallback_reason"], "delta fallback must not be swallowed"
    assert plan["warnings"], "preview warnings must not be swallowed"
    assert {w["code"] for w in plan["warnings"]} >= {"INDEX_MAY_BE_STALE"}


# --- T5: computing the projection is strictly read-only --------------------

def test_t5_plan_projection_is_preview_and_writes_nothing(
    db_with_checkpoint, monkeypatch,
):
    before = _fingerprint(db_with_checkpoint)

    def boom(*args, **kwargs):
        raise AssertionError("current_work plan projection attempted a write")

    for name in ("thread_lease_acquire", "thread_lease_release", "pending_record",
                 "replace_session", "thread_create", "thread_attach"):
        monkeypatch.setattr(Store, name, boom)
    monkeypatch.setattr("voyager.cli._ensure_fresh", boom)
    monkeypatch.setattr("voyager.cli._launch", boom)

    result = _op(db_with_checkpoint, "current_work", repo=REPO, target="codex")
    side_effects = result["plan"]["side_effects"]

    assert side_effects == {
        "scan": False, "lease_write": False, "pending_attach_write": False,
        "bundle_write": False, "transcript_write": False,
        "provider_write": False, "launch": False,
    }
    assert _fingerprint(db_with_checkpoint) == before


# --- T6: checkpoint_summary is a summary, not a full state dump ------------

def test_t6_checkpoint_summary_does_not_copy_full_state(db_with_checkpoint):
    summary = _op(db_with_checkpoint, "current_work", repo=REPO)["checkpoint_summary"]

    assert set(summary).issubset({
        "id", "created_at", "through", "phase", "goal",
        "decisions", "constraints", "todo", "blockers",
    })
    for forbidden in ("files", "runtime", "git", "members", "notes",
                      "latest_activity", "through_ts"):
        assert forbidden not in summary


# --- T7: bridge contract stays backward compatible --------------------------

def test_t7_bridge_schema_and_old_fields_are_unchanged(db_with_checkpoint):
    result = _op(db_with_checkpoint, "current_work", repo=REPO)

    assert BRIDGE_SCHEMA_VERSION == 1
    assert integration_info()["schema_version"] == 1
    assert result["has_thread"] is True
    assert result["thread"]["title"] == "r30 thread"
    assert result["scope"] == [SID]
    assert "bundle" in result["continuation"]
