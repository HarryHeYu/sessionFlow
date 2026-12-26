"""R28 — Capability-aware Switch Planner contract tests.

Red-first: these tests are written before `voyager/planner.py` exists.
They pin the boundary that matters most in R28: the Planner only decides, and
an explicit action is never silently replaced by another transport.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from voyager.cli import main
from voyager.planner import (
    PLAN_VERSION,
    PlanFacts,
    PlanRequest,
    plan_continuation,
    plan_from_facts,
)
from voyager.store import Store


def _req(**kw):
    defaults = dict(
        target_provider="codex",
        requested_action="auto",
        requested_context_mode="full",
        preview=False,
        launch=True,
        steal=False,
        scan_scope="codex",
    )
    defaults.update(kw)
    return PlanRequest(**defaults)


def _member(sid="codex:m1", provider="codex", can_resume=True, resume_cmd="codex resume m1"):
    return {
        "id": sid,
        "provider": provider,
        "can_resume": can_resume,
        "resume_cmd": resume_cmd,
        "source_state": "ACTIVE_SOURCE",
        "updated_at": 2000.0,
        "raw_metadata": "{}",
    }


def _facts(**kw):
    member = _member()
    defaults = dict(
        thread_id="thr_1",
        target_provider="codex",
        session_id=member["id"],
        members=(member,),
        resume_candidate=member if member["can_resume"] else None,
        transcript_writer_available=False,
        delta_available=False,
        delta_fallback_reason=None,
        lease_state={"held": False, "expired": False, "why": "free", "holder": None},
        lease_required=True,
        steal_requested=False,
        launch_supported=True,
        launch_argv_preview=("codex",),
        scan_required=True,
        scan_scope="codex",
        budget_valid=True,
        evidence_level="LIVE_VERIFIED",
    )
    defaults.update(kw)
    return PlanFacts(**defaults)


#: The labels of a Codex session `codex resume` applies to: a terminal-UI
#: rollout started in VS Code's terminal. The resume answer is re-derived from
#: them at read time (`continuity.concrete_resume`), so a fixture that is meant
#: to be resumable has to carry them.
CODEX_TUI = {"originator": "codex-tui", "source": "vscode", "surface": "cli",
             "surface_evidence": "session_meta.originator"}
#: ... and the labels of one produced by the VS Code extension itself, which
#: `codex resume` does not apply to.
CODEX_VSCODE = {"originator": "codex_vscode", "source": "vscode",
                "surface": "vscode",
                "surface_evidence": "session_meta.originator"}


def _seed(store, tmp_path, *, sid="codex:m1", provider="codex", can_resume=True,
          resume_cmd="codex resume m1"):
    src = tmp_path / "s.jsonl"
    src.write_text("{}", encoding="utf-8")
    producer = CODEX_TUI if can_resume else CODEX_VSCODE
    s = {
        "id": sid, "provider": provider, "native_session_id": sid.split(":")[-1],
        "title": "work", "started_at": 1000.0, "updated_at": 2000.0,
        "cwd": "E:/proj/demo", "repo_root": "E:/proj/demo",
        "message_count": 2, "tool_count": 1, "can_resume": can_resume,
        "can_fork": False, "resume_cmd": resume_cmd,
        "metadata": {},
        "raw_metadata": dict(producer) if provider == "codex" else {},
    }
    store.replace_session(
        s,
        [{"sid": sid, "ts": 2000.0, "seq": 0, "kind": "user", "content": "work"}],
        provider, src)
    return sid


# --- P1–P6: action strategy ------------------------------------------------

def test_p1_auto_resumable_live_candidate_selects_native_resume():
    plan = plan_from_facts(_req(), _facts())
    assert plan.effective_action == "native-resume"
    assert plan.requested_action == "auto"
    assert plan.reason_code == "native_resume_available"
    assert plan.launch_argv_preview == ("codex",)


def test_p2_auto_no_resume_with_writer_still_bundles():
    # R30.1: a transcript transplant is opt-in (D11). Automatic mode used to
    # select `transcript` here while the engine wrote a bundle, so `--plan`
    # promised a provider write that never happened.
    plan = plan_from_facts(
        _req(), _facts(resume_candidate=None, transcript_writer_available=True))
    assert plan.effective_action == "bundle"
    assert plan.reason_code == "bundle_fallback"
    assert plan.side_effects.provider_write is False
    assert "PROVIDER_WRITE_REQUIRED" not in [w.code for w in plan.warnings]


def test_p3_auto_no_resume_no_writer_selects_bundle():
    plan = plan_from_facts(_req(), _facts(resume_candidate=None))
    assert plan.effective_action == "bundle"
    assert plan.reason_code == "bundle_fallback"


def test_p4_explicit_resume_unavailable_refuses_not_bundle():
    plan = plan_from_facts(
        _req(requested_action="native-resume"), _facts(resume_candidate=None))
    assert plan.requested_action == "native-resume"
    assert plan.effective_action == "refused"
    assert plan.refusal_reason == "native_resume_unavailable"
    assert plan.effective_action != "bundle"


def test_p5_explicit_transcript_unavailable_refuses():
    plan = plan_from_facts(_req(requested_action="transcript"), _facts())
    assert plan.effective_action == "refused"
    assert plan.refusal_reason == "transcript_unavailable"


def test_p6_explicit_bundle_suppresses_native_resume():
    plan = plan_from_facts(_req(requested_action="bundle"), _facts())
    assert plan.effective_action == "bundle"
    assert plan.reason_code == "explicit_bundle_selected"
    assert plan.side_effects.bundle_write is True


# --- P7–P9: delta is context mode only ------------------------------------

def test_p7_delta_with_frontier_stays_bundle_action():
    plan = plan_from_facts(
        _req(requested_action="bundle", requested_context_mode="delta"),
        _facts(delta_available=True))
    assert plan.effective_action == "bundle"
    assert plan.requested_context_mode == "delta"
    assert plan.effective_context_mode == "delta"
    assert plan.reason_code == "delta_frontier_available"


def test_p8_delta_no_checkpoint_falls_back_to_full_context():
    plan = plan_from_facts(
        _req(requested_context_mode="delta"),
        _facts(resume_candidate=None, delta_fallback_reason="no_checkpoint"))
    assert plan.effective_action == "bundle"
    assert plan.effective_context_mode == "full"
    assert plan.fallback_reason == "no_checkpoint"


def test_p9_delta_fallback_does_not_change_action():
    plan = plan_from_facts(
        _req(requested_action="bundle", requested_context_mode="delta"),
        _facts(delta_fallback_reason="legacy_checkpoint_without_frontier"))
    assert plan.effective_action == "bundle"
    assert plan.effective_context_mode == "full"


# --- P10–P16: read-only preview -------------------------------------------

def _planner_read_only_fixture(tmp_path, monkeypatch):
    db = tmp_path / "planner.db"
    store = Store(db)
    sid = _seed(store, tmp_path)
    tid = store.thread_create(repo_root="E:/proj/demo", title="planner")
    store.thread_attach(tid, sid)

    def boom(*a, **kw):
        raise AssertionError("read-only --plan performed a write")

    monkeypatch.setattr(Store, "thread_lease_acquire", boom)
    monkeypatch.setattr(Store, "thread_lease_release", boom)
    monkeypatch.setattr(Store, "pending_record", boom)
    monkeypatch.setattr(Store, "replace_session", boom)
    monkeypatch.setattr(Store, "thread_create", boom)
    monkeypatch.setattr(Store, "thread_attach", boom)
    monkeypatch.setattr("voyager.cli._ensure_fresh", boom)
    monkeypatch.setattr("voyager.cli._launch", boom)
    return str(db), tid, tmp_path / "plan-bundle.md"


def test_p10_p16_plan_mode_has_no_side_effects(tmp_path, monkeypatch, capsys):
    db, tid, out = _planner_read_only_fixture(tmp_path, monkeypatch)
    rc = main(["--db", db, "switch", "codex", "--thread", tid,
               "--plan", "-o", str(out)])
    text = capsys.readouterr().out
    assert rc == 0
    assert not out.exists()
    assert "Plan" in text


def test_p10_p16_plan_json_is_normalized(tmp_path, monkeypatch, capsys):
    db, tid, out = _planner_read_only_fixture(tmp_path, monkeypatch)
    rc = main(["--db", db, "switch", "codex", "--thread", tid,
               "--plan", "--json", "-o", str(out)])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["plan_version"] == PLAN_VERSION
    assert payload["effective_action"] == "native-resume"
    assert payload["side_effects"] == {
        "scan": False, "lease_write": False, "pending_attach_write": False,
        "bundle_write": False, "transcript_write": False,
        "provider_write": False, "launch": False,
    }
    assert not out.exists()


# --- P17–P19: hard capability vs soft evidence ----------------------------

def test_p17_low_evidence_keeps_action_and_emits_warning():
    plan = plan_from_facts(
        _req(), _facts(evidence_level="UNIT_VERIFIED"))
    assert plan.effective_action == "native-resume"
    assert "NOT_LIVE_VERIFIED" in [w.code for w in plan.warnings]


def test_p18_optimistic_evidence_cannot_enable_missing_capability():
    plan = plan_from_facts(
        _req(), _facts(resume_candidate=None, evidence_level="ZERO_TOUCH_LIVE_VERIFIED"))
    assert plan.effective_action == "bundle"
    assert "NOT_LIVE_VERIFIED" not in [w.code for w in plan.warnings]


def test_p19_provider_declaration_does_not_override_session_false():
    # A provider may declare resume while this concrete session cannot resume.
    facts = _facts(resume_candidate=None, evidence_level="LIVE_VERIFIED")
    plan = plan_from_facts(_req(), facts)
    assert plan.effective_action != "native-resume"


# --- P20–P21: lease --------------------------------------------------------

def test_p20_lease_conflict_blocks_default_plan():
    facts = _facts(lease_state={"held": True, "expired": False,
                                "why": "live", "holder": "grok"})
    plan = plan_from_facts(_req(), facts)
    assert plan.effective_action == "refused"
    assert plan.refusal_reason == "lease_conflict"


def test_p21_explicit_steal_is_reflected_without_writing():
    facts = _facts(lease_state={"held": True, "expired": False,
                                "why": "live", "holder": "grok"})
    plan = plan_from_facts(_req(steal=True), facts)
    assert plan.effective_action == "native-resume"
    assert plan.steal_requested is True
    assert plan.side_effects.lease_write is True


# --- P22–P24: fingerprint determinism -------------------------------------

def test_p22_same_inputs_same_plan_and_fingerprint():
    r, f = _req(), _facts()
    a, b = plan_from_facts(r, f), plan_from_facts(r, f)
    assert a.effective_action == b.effective_action
    assert a.fingerprint == b.fingerprint


def test_p23_warning_prose_does_not_change_fingerprint():
    a = plan_from_facts(_req(), _facts(evidence_level="LIVE_VERIFIED"))
    b = plan_from_facts(_req(), _facts(evidence_level="UNIT_VERIFIED"))
    # The capability state itself is decision-relevant only when it changes the
    # action. A warning-only change must not move the fingerprint.
    assert a.fingerprint == b.fingerprint


def test_p24_resume_eligibility_change_changes_fingerprint():
    a = plan_from_facts(_req(), _facts())
    b = plan_from_facts(_req(), _facts(resume_candidate=None))
    assert a.fingerprint != b.fingerprint


# --- P25–P26: staleness policy is advisory preview + execute recompute -----

def test_p25_preview_is_advisory_and_execution_recomputes(tmp_path, monkeypatch):
    monkeypatch.setattr("voyager.writers.writer_supported", lambda target: False)
    db = tmp_path / "stale.db"
    store = Store(db)
    sid = _seed(store, tmp_path, can_resume=False, resume_cmd=None)
    tid = store.thread_create(repo_root="E:/proj/demo", title="stale")
    store.thread_attach(tid, sid)
    before = plan_continuation(store, _req(target_provider="codex", thread_id=tid))
    assert before.effective_action == "bundle"

    row = dict(store.session(sid)[0])
    row["native_session_id"] = row.get("native_id")
    row["can_resume"] = 1
    row["resume_cmd"] = "codex resume m1"
    # a rescan that found the terminal-UI producer writes these labels too
    row["raw_metadata"] = dict(CODEX_TUI)
    store.replace_session(row, [], "codex", tmp_path / "s.jsonl")
    after = plan_continuation(store, _req(target_provider="codex", thread_id=tid))
    assert after.effective_action == "native-resume"
    assert after.fingerprint != before.fingerprint
    store.close()


def test_p26_no_persisted_plan_table(tmp_path):
    db = tmp_path / "no-plan-table.db"
    store = Store(db)
    names = {r[0] for r in store.q("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "plans" not in names
    store.close()


# --- P27–P28: scan prediction and side-effect projection ------------------

def test_p27_plan_predicts_scan_but_preview_does_not_scan():
    preview = plan_from_facts(_req(preview=True), _facts())
    execute = plan_from_facts(_req(preview=False), _facts())
    assert preview.scan_required is True
    assert preview.side_effects.scan is False
    assert execute.side_effects.scan is True


def test_p28_side_effects_differ_by_action():
    native = plan_from_facts(_req(), _facts())
    # Transcript is reached only by an explicit request (D11 opt-in).
    transcript = plan_from_facts(
        _req(requested_action="transcript"),
        _facts(resume_candidate=None, transcript_writer_available=True))
    bundle = plan_from_facts(_req(), _facts(resume_candidate=None))
    assert native.side_effects.bundle_write is False
    assert transcript.side_effects.transcript_write is True
    assert bundle.side_effects.bundle_write is True


# --- F1–F4: forbidden fallbacks -------------------------------------------

def test_f1_explicit_resume_never_bundles():
    plan = plan_from_facts(
        _req(requested_action="native-resume"), _facts(resume_candidate=None))
    assert plan.effective_action != "bundle"


def test_f2_explicit_transcript_never_bundles():
    plan = plan_from_facts(_req(requested_action="transcript"), _facts())
    assert plan.effective_action != "bundle"


def test_f3_explicit_bundle_never_native_resumes():
    plan = plan_from_facts(_req(requested_action="bundle"), _facts())
    assert plan.effective_action != "native-resume"


def test_f4_lease_conflict_never_launches():
    facts = _facts(lease_state={"held": True, "expired": False,
                                "why": "live", "holder": "grok"})
    plan = plan_from_facts(_req(), facts)
    assert plan.side_effects.launch is False


def test_delta_request_suppresses_auto_native_resume():
    plan = plan_from_facts(
        _req(requested_context_mode="delta"), _facts(delta_available=True))
    assert plan.effective_action == "bundle"
    assert plan.effective_context_mode == "delta"
    assert plan.reason_code == "delta_frontier_available"


def test_plan_version_is_one():
    assert PLAN_VERSION == 1


def test_m10_execution_matches_planner_for_explicit_bundle(tmp_path, capsys):
    db = tmp_path / "consistency.db"
    store = Store(db)
    sid = _seed(store, tmp_path, can_resume=True, resume_cmd="codex resume m1")
    tid = store.thread_create(repo_root="E:/proj/demo", title="consistency")
    store.thread_attach(tid, sid)
    out = tmp_path / "bundle.md"
    rc = main(["--db", str(db), "switch", "codex", "--thread", tid,
               "--strategy", "bundle", "--no-launch", "--json", "-o", str(out)])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["action"] == "bundle"
    assert payload["requested_action"] == "bundle"
    assert payload["effective_action"] == "bundle"
    assert out.is_file()
    store.close()
