"""R44 — Antigravity Full Context recovery after an interrupted delivery.

Simulates a hard process kill AFTER the handler commits an advanced frontier
but BEFORE emit() writes stdout (no Python exception, so R43.1 rollback never
runs).  The next invocation of the same native conversation must recover via
the existing Full Context path rather than permanently omitting the unemitted
delta.
"""
from __future__ import annotations

import contextlib
import io
import json

from voyager.integrations.antigravity_session_start import (
    emit, handle_antigravity_pre_invocation)
from voyager.store import Store
from tests.test_r43_desktop_integration import _seed_session, r43  # noqa: F401

CONV = "ag-conv-r44-hardkill"


def _stdin(workspace: str, invocation: int) -> str:
    return json.dumps({"conversationId": CONV,
                       "workspacePaths": [workspace],
                       "invocationNum": invocation})


def _emit(result):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = emit(result)
    return rc, buf.getvalue()


def test_hard_kill_between_frontier_commit_and_stdout_recovers_full(r43):
    db = r43["db"]
    repo = r43["alpha_repo"]

    # Baseline Full on first turn, emitted successfully.
    r0 = handle_antigravity_pre_invocation(
        store=None, stdin_raw=_stdin(repo, 0), require_stdout_emit=True)
    rc0, out0 = _emit(r0)
    assert rc0 == 0 and "ALPHA_SECRET" in json.loads(out0)["injectSteps"][0]["systemMessage"]["systemMessage"]

    # E1 arrives; main() path commits F1, then process is hard-killed before emit().
    s = Store(db)
    _seed_session(s, r43["root"], "codex", "r44-killed", "R44_KILLED_CONTEXT",
                  repo, start=400, count=2)
    s.thread_attach(r43["t_alpha"], "codex:r44-killed")
    s.close()
    r1 = handle_antigravity_pre_invocation(
        store=None, stdin_raw=_stdin(repo, 1), require_stdout_emit=True)
    assert r1["status"] == "context_ready", r1
    # No emit(), no rollback: simulates SIGKILL / power loss.

    # Next invocation in the SAME native conversation must recover Full
    # Context including E1 instead of silently treating it as delivered.
    r2 = handle_antigravity_pre_invocation(
        store=None, stdin_raw=_stdin(repo, 2), require_stdout_emit=True)
    assert r2["status"] == "context_ready", r2
    rc2, out2 = _emit(r2)
    assert rc2 == 0
    text = json.loads(out2)["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "R44_KILLED_CONTEXT" in text, (
        "unemitted context permanently omitted after hard kill")
