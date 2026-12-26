"""v1.8.0 release-level synthetic gates.

These tests exercise the shipped planning surface without provider scans, real
session data, network, GUI or launches. They are release gates, not a second
handoff engine.
"""

from __future__ import annotations

import json

from voyager.cli import main
from voyager.planner import (
    PLAN_VERSION,
    PlanFacts,
    PlanRequest,
    plan_from_facts,
)
from voyager.store import Store


STRATEGIES = ("auto", "native-resume", "transcript", "bundle")


def _facts(**overrides):
    values = dict(
        thread_id="thread-release",
        target_provider="codex",
        session_id="session-1",
        members=({"id": "session-1", "provider": "codex"},),
        resume_candidate=None,
        transcript_writer_available=False,
        delta_available=True,
        delta_fallback_reason=None,
        lease_state={},
        lease_required=False,
        steal_requested=False,
        launch_supported=True,
        launch_argv_preview=("voyager", "switch", "codex"),
        scan_required=True,
        scan_scope="provider=codex",
        budget_valid=True,
        evidence_level="UNIT_VERIFIED",
        delta_event_count=2,
    )
    values.update(overrides)
    return PlanFacts(**values)


def test_plan_version_and_read_only_side_effects_are_shipped():
    plan = plan_from_facts(
        PlanRequest(preview=True, target_provider="codex", thread_id="t"),
        _facts(),
    )
    data = plan.as_dict()
    assert data["plan_version"] == PLAN_VERSION == 1
    assert data["side_effects"] == {
        "scan": False,
        "lease_write": False,
        "pending_attach_write": False,
        "bundle_write": False,
        "transcript_write": False,
        "provider_write": False,
        "launch": False,
    }
    assert data["scan_required"] is True
    assert data["effective_action"] in ("transcript", "bundle")


def test_explicit_actions_never_change_transport():
    no_resume = _facts(resume_candidate=None)
    assert plan_from_facts(
        PlanRequest(requested_action="native-resume"), no_resume
    ).effective_action == "refused"

    no_writer = _facts(transcript_writer_available=False)
    assert plan_from_facts(
        PlanRequest(requested_action="transcript"), no_writer
    ).effective_action == "refused"

    resumable = _facts(resume_candidate={"id": "s1", "can_resume": True})
    bundle = plan_from_facts(
        PlanRequest(requested_action="bundle"), resumable
    )
    assert bundle.effective_action == "bundle"
    assert bundle.reason_code == "explicit_bundle_selected"


def test_delta_context_mode_keeps_effective_modes_and_fallback():
    delta = plan_from_facts(
        PlanRequest(requested_context_mode="delta"), _facts(delta_available=True))
    assert delta.effective_action == "bundle"
    assert delta.effective_context_mode == "delta"
    assert delta.delta_available is True

    fallback = plan_from_facts(
        PlanRequest(requested_context_mode="delta"),
        _facts(delta_available=False,
               delta_fallback_reason="legacy_checkpoint_without_frontier"))
    assert fallback.effective_action == "bundle"
    assert fallback.effective_context_mode == "full"
    assert fallback.fallback_reason == "legacy_checkpoint_without_frontier"


def test_all_strategy_flags_are_read_only_from_cli(tmp_path, capsys):
    db = tmp_path / "v180-release.db"
    store = Store(db)
    tid = store.thread_create(repo_root=str(tmp_path), title="v1.8.0 release")
    store.con.execute(
        "INSERT OR REPLACE INTO sessions"
        "(id, provider, native_id, title, started_at, updated_at, source_state) "
        "VALUES (?,?,?,?,?,?, 'ACTIVE_SOURCE')",
        ("session-1", "codex", "session-1", "session-1", 900.0, 1000.0))
    store.con.commit()
    store.thread_attach(tid, "session-1")
    store.close()

    for strategy in STRATEGIES:
        before = db.read_bytes()
        rc = main([
            "--db", str(db), "switch", "codex",
            "--thread", tid,
            "--strategy", strategy,
            "--plan", "--json",
        ])
        after = db.read_bytes()
        assert before == after, "strategy %s modified the index" % strategy
        assert rc in (0, 1), "strategy %s returned %r" % (strategy, rc)
        data = json.loads(capsys.readouterr().out)
        assert data["plan_version"] == 1
        assert data["requested_action"] == strategy
        assert all(value is False for value in data["side_effects"].values())
        assert "fingerprint" in data
