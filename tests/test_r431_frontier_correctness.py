"""R43.1 — Antigravity frontier concurrency counterexample (red-first).

A saves F0 and advances to F1; B advances to F2 and emits successfully;
A's stdout emission fails and attempts rollback.  A must NOT overwrite B's
committed frontier or dedup stamp.  ``receiver_state._mutate_all`` already
serialises writers with ``BEGIN IMMEDIATE``; the rollback must participate in
that conditional atomic update rather than blindly restoring a snapshot.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path

import pytest

from voyager import receiver_state as rs
from voyager.integrations.antigravity_session_start import (
    _read_stamps, emit, handle_antigravity_pre_invocation)
from voyager.store import Store
from tests.test_r43_desktop_integration import _seed_session, r43  # noqa: F401

CONV = "ag-conv-r431-ab"


def _stdin(workspace: str, invocation: int) -> str:
    return json.dumps({"conversationId": CONV,
                       "workspacePaths": [workspace],
                       "invocationNum": invocation})


def _emit_capture(result):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = emit(result)
    return rc, buf.getvalue()


def test_ab_concurrent_rollback_does_not_clobber_committed_frontier(r43, monkeypatch):
    db = r43["db"]
    repo = r43["alpha_repo"]
    tid = r43["t_alpha"]

    # Baseline F0 for this native session.
    r0 = handle_antigravity_pre_invocation(store=None, stdin_raw=_stdin(repo, 0))
    rc0, out0 = _emit_capture(r0)
    assert rc0 == 0 and out0
    s = Store(db)
    f0 = rs.get_receiver_record(s, tid, "antigravity", native_session_id=CONV)
    s.close()

    # E1 arrives; A compiles + advances to F1 but has NOT emitted yet.
    s = Store(db)
    _seed_session(s, r43["root"], "codex", "r431-e1", "R431_E1",
                  repo, start=200, count=1)
    s.thread_attach(tid, "codex:r431-e1")
    s.close()
    ra = handle_antigravity_pre_invocation(store=None, stdin_raw=_stdin(repo, 1))
    assert ra["status"] == "context_ready", ra
    s = Store(db)
    f1 = rs.get_receiver_record(s, tid, "antigravity", native_session_id=CONV)
    s.close()
    assert f1["delivery_count"] == f0["delivery_count"] + 1

    # E2 arrives; B compiles + advances to F2 and emits successfully.
    s = Store(db)
    _seed_session(s, r43["root"], "codex", "r431-e2", "R431_E2",
                  repo, start=210, count=1)
    s.thread_attach(tid, "codex:r431-e2")
    s.close()
    rb = handle_antigravity_pre_invocation(store=None, stdin_raw=_stdin(repo, 2))
    assert rb["status"] == "context_ready", rb
    rc_b, out_b = _emit_capture(rb)
    assert rc_b == 0 and "R431_E2" in json.loads(out_b)["injectSteps"][0]["systemMessage"]["systemMessage"]
    stamp_b = _read_stamps().get(CONV)
    s = Store(db)
    f2 = rs.get_receiver_record(s, tid, "antigravity", native_session_id=CONV)
    s.close()
    assert f2["delivery_count"] == f1["delivery_count"] + 1

    # A's stdout write fails -> rollback must be conditional and leave F2 intact.
    with monkeypatch.context() as m:
        m.setattr("sys.stdout.write", lambda _: (_ for _ in ()).throw(OSError("mock host down")))
        assert emit(ra) == 0

    s = Store(db)
    after = rs.get_receiver_record(s, tid, "antigravity", native_session_id=CONV)
    s.close()
    assert after["delivered_frontier"] == f2["delivered_frontier"], (
        "A's rollback clobbered B's committed frontier")
    assert after["delivery_count"] == f2["delivery_count"]
    assert after["delivered_at"] == f2["delivered_at"]
    assert _read_stamps().get(CONV) == stamp_b, (
        "A's rollback clobbered B's committed dedup stamp")
