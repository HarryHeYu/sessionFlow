"""R40 Phase H — Grok rules atomic write (multi-instance partial-read safety).

The Grok rules file is a single global file read by every starting Grok CLI.
Before R40 it was written with `Path.write_text` (truncate-then-write), so a
concurrent Grok launch could read a truncated rules file. `write_context_rules`
must stage + `os.replace` via `_write_atomic`, and a failed replace must leave
the previous file intact and must NOT record CONTEXT_EMITTED.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from voyager.continuity import CONTEXT_FORMAT_TIERED
from voyager.integrations import grok_native
from voyager.startup import StartupContinuityResult
from voyager import verification_harness as vh


def _fake_startup_result(thread_id="thr_rules", context="context body"):
    return StartupContinuityResult({
        "continuity_available": True, "thread_id": thread_id, "context": context,
        "attach_status": "ok", "repo_root": "E:/proj", "context_source": "cache"})


def test_write_context_rules_uses_atomic_replace(monkeypatch, tmp_path):
    seen = {}
    real_atomic = grok_native._write_atomic  # type: ignore[attr-defined]

    def spy(path, text):
        seen["path"] = Path(path)
        seen["text"] = text
        real_atomic(path, text)

    monkeypatch.setattr(grok_native, "_write_atomic", spy, raising=False)
    monkeypatch.setattr(grok_native, "startup_continuity",
                        lambda **kw: _fake_startup_result())
    monkeypatch.setattr(grok_native, "begin_hook", lambda *a, **kw: "corr-rules")
    monkeypatch.setattr(grok_native, "note_result", lambda *a, **kw: None)
    emitted = []
    monkeypatch.setattr(grok_native, "note_context_emitted",
                        lambda *a, **kw: emitted.append(a))
    monkeypatch.setattr(grok_native, "note_context_prepared", lambda *a, **kw: None)

    home = tmp_path / "home"
    res = grok_native.write_context_rules("E:/proj", home=home)
    assert res["status"] == "written"
    assert seen.get("path") == grok_native.context_rules_path(home), (
        "write_context_rules must stage via _write_atomic, not write_text")
    assert seen["text"] == Path(res["path"]).read_text(encoding="utf-8")
    assert emitted  # successful write still records CONTEXT_EMITTED


def test_failed_atomic_write_preserves_old_file_and_no_emitted(monkeypatch, tmp_path):
    home = tmp_path / "home"
    path = grok_native.context_rules_path(home)
    path.parent.mkdir(parents=True)
    path.write_text("previous complete rules", encoding="utf-8")

    def boom(p, text):
        raise PermissionError("simulated replace failure")

    monkeypatch.setattr(grok_native, "_write_atomic", boom, raising=False)
    monkeypatch.setattr(grok_native, "startup_continuity",
                        lambda **kw: _fake_startup_result())
    monkeypatch.setattr(grok_native, "begin_hook", lambda *a, **kw: "corr-rules-fail")
    monkeypatch.setattr(grok_native, "note_result", lambda *a, **kw: None)
    monkeypatch.setattr(grok_native, "note_context_prepared", lambda *a, **kw: None)
    emitted = []
    monkeypatch.setattr(grok_native, "note_context_emitted",
                        lambda *a, **kw: emitted.append(a))

    res = grok_native.write_context_rules("E:/proj", home=home)
    assert res["status"] == "error"
    assert path.read_text(encoding="utf-8") == "previous complete rules"
    assert emitted == []
