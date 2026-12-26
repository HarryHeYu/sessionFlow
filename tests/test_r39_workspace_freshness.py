"""R39-Implementation Phase D — workspace freshness contract (CE2 / P1).

Live HEAD/branch/dirty are already delivered by [Runtime State] and the live
snapshot section. The incremental value is an explicit, compact distinction
between the checkpoint's HISTORICAL HEAD and the OBSERVED CURRENT HEAD when a
caller supplies live_head, with UNKNOWN (never fabricated) for legacy
checkpoints that did not record a HEAD.
"""

from __future__ import annotations

from voyager.checkpoint_state import render_bundle_section


def _state(head=None, verification=None):
    st = {
        "goal": "retry budget",
        "constraints": [],
        "decisions": [],
        "todo": [],
        "blockers": [],
        "notes": [],
        "git": {"head": head} if head else {},
    }
    if verification:
        st["last_verification"] = verification
    return st


def test_drift_marker_reports_same():
    out = render_bundle_section(
        _state(head="abcdef1234567890"), "chk1",
        live_head="abcdef1999999999")
    assert "Workspace Freshness: same" in out
    assert "abcdef1" in out


def test_drift_marker_reports_drifted():
    out = render_bundle_section(
        _state(head="abcdef1234567890"), "chk1",
        live_head="9999999999999999")
    assert "Workspace Freshness: drifted" in out


def test_drift_marker_unknown_for_legacy_checkpoint():
    out = render_bundle_section(_state(head=None), "chk1",
                                live_head="abcdef1999999999")
    assert "Workspace Freshness: unknown" in out


def test_no_live_head_preserves_existing_output():
    st = _state(head="abcdef1234567890")
    out = render_bundle_section(st, "chk1")
    assert "Workspace Freshness" not in out
    assert "## Current Task State" in out
