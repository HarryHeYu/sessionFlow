"""R39-Implementation Phase E — temporal delta source marker (CE4 / P5).

Invariant: events from a session absent from the checkpoint frontier are
"newly attached history", not "events that happened after the checkpoint".
They must be retained (no silent drop), keep their event_ref provenance and
order, but be explicitly labelled so they are not misread as recent new work.
"""

from __future__ import annotations

from voyager.delta import render_delta_section


def _ev(sid, seq, content, ts=50.0):
    return {"id": seq, "sid": sid, "ts": ts, "seq": seq, "kind": "assistant",
            "content": content, "command": None, "file_path": None,
            "tool_output": None, "tool_call_id": None, "exit_code": None}


def _frontier(*known_sids):
    return {"version": 1, "sessions": {s: {"max_seq": 4, "max_event_id": 8}
                                      for s in known_sids},
            "thread_events": {"max_id": 0, "max_ts": None}}


def test_newly_attached_history_is_labelled():
    frontier = _frontier("codex:known")
    events = [_ev("codex:known", 9, "new event after checkpoint", ts=2000.0),
              _ev("codex:late", 1, "OLD pre-checkpoint evidence 0", ts=50.0),
              _ev("codex:late", 2, "OLD pre-checkpoint evidence 1", ts=51.0)]
    out = render_delta_section(events, "chk1", frontier=frontier)
    assert "new event after checkpoint" in out
    assert "OLD pre-checkpoint evidence 0" in out
    assert "OLD pre-checkpoint evidence 1" in out
    assert "newly attached" in out.lower(), "must label newly attached history"
    # provenance preserved
    assert "codex:late" in out and "event 1" in out


def test_no_frontier_preserves_existing_output():
    events = [_ev("codex:known", 9, "new event", ts=2000.0)]
    out = render_delta_section(events, "chk1")
    assert "## Changes Since Checkpoint" in out
    assert "newly attached" not in out.lower()


def test_all_known_sessions_no_label():
    frontier = _frontier("codex:known")
    events = [_ev("codex:known", 9, "new event", ts=2000.0)]
    out = render_delta_section(events, "chk1", frontier=frontier)
    assert "newly attached" not in out.lower()
    assert "new event" in out
