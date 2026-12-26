"""R24 — Codex native resume must follow observed surface.

Synthetic fixtures only. No real Codex message text, session ids or index.
"""

from __future__ import annotations

import json

from voyager import api
from voyager.adapters import codex as cx
from voyager.model import new_session
from voyager.store import Store


def _rollout(path, native, source=None, originator=None):
    payload = {"session_id": native, "id": native, "cwd": "E:/repo"}
    if source is not None:
        payload["source"] = source
    if originator is not None:
        payload["originator"] = originator
    rows = [
        {"type": "session_meta", "payload": payload},
        {"type": "response_item", "payload": {
            "type": "message", "role": "user",
            "content": [{"type": "input_text", "text": "rollout content"}],
        }},
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def _parse(source=None, originator=None, native="11111111-2222-3333-4444-555555555555"):
    p = _rollout(
        __import__("pathlib").Path(__file__).parent / "fixtures" / "codex" /
        ("rollout-resume-%s.jsonl" % native),
        native, source=source, originator=originator)
    try:
        return cx.CodexAdapter().parse(p)
    finally:
        p.unlink(missing_ok=True)


def test_t1_explicit_cli_is_resumable():
    b = _parse(source="cli")
    s = b["session"]
    assert s["raw_metadata"]["surface"] == "cli"
    assert s["can_resume"] is True
    assert s["resume_cmd"] == "codex resume 11111111-2222-3333-4444-555555555555"


def test_t2_vscode_rollout_is_not_resumable():
    b = _parse(originator="codex_vscode")
    s = b["session"]
    assert s["raw_metadata"]["surface"] == "vscode"
    assert s["can_resume"] is False
    assert s["resume_cmd"] is None


def test_t3_unlabeled_rollout_is_not_resumable():
    b = _parse()
    s = b["session"]
    assert s["raw_metadata"]["surface"] == "rollout"
    assert s["can_resume"] is False
    assert s["resume_cmd"] is None


def test_t4_unknown_producer_is_not_resumable():
    b = _parse(source="future_surface")
    s = b["session"]
    assert s["raw_metadata"]["surface"] == "unknown"
    assert s["can_resume"] is False
    assert s["resume_cmd"] is None


def test_t4b_exec_is_not_resumable():
    b = _parse(source="exec")
    s = b["session"]
    assert s["raw_metadata"]["surface"] == "cli_or_exec"
    assert s["can_resume"] is False
    assert s["resume_cmd"] is None


def test_t5_app_store_thread_is_not_resumable():
    # app-store sessions are created via new_session without resume fields.
    s = new_session(id="codex:app", provider="codex", native_session_id="app",
                    raw_metadata={"source": "codex_app", "surface": "app"})
    assert s["can_resume"] is False
    assert s["resume_cmd"] is None


def test_t6_surface_conflict_is_not_resumable():
    # Conflict is attached during scan grouping; the resume contract must
    # forbid an actionable claim even when the content surface is cli.
    s = new_session(id="codex:conflict", provider="codex",
                    native_session_id="conflict", can_resume=True,
                    resume_cmd="codex resume conflict",
                    raw_metadata={"surface": "cli", "surface_conflict": {
                        "rollout_surface": "cli", "catalog_surface": "vscode"}})
    can_resume, cmd = cx._resume_contract(
        s["raw_metadata"].get("surface"), s["native_session_id"],
        conflict=bool(s["raw_metadata"].get("surface_conflict")))
    assert can_resume is False
    assert cmd is None


def test_existing_row_rescan_clears_stale_resume(tmp_path):
    store = Store(tmp_path / "resume.db")
    try:
        old = new_session(
            id="codex:vscode-stale", provider="codex",
            native_session_id="vscode-stale", can_resume=True,
            resume_cmd="codex resume vscode-stale",
            raw_metadata={"surface": "vscode",
                          "surface_evidence": "session_meta.originator"})
        source = tmp_path / "old.jsonl"
        source.write_text("{}\n", encoding="utf-8")
        store.replace_session(old, [], "codex", source)
        assert store.q("SELECT resume_cmd FROM sessions WHERE id='codex:vscode-stale'")[0]["resume_cmd"] == "codex resume vscode-stale"

        can_resume, cmd = cx._resume_contract("vscode", "vscode-stale")
        fresh = new_session(
            id="codex:vscode-stale", provider="codex",
            native_session_id="vscode-stale", can_resume=can_resume,
            resume_cmd=cmd,
            raw_metadata={"surface": "vscode",
                          "surface_evidence": "session_meta.originator"})
        store.replace_session(fresh, [], "codex", source)
        row = store.q("SELECT can_resume, resume_cmd FROM sessions WHERE id='codex:vscode-stale'")[0]
        assert row["can_resume"] == 0
        assert row["resume_cmd"] is None
    finally:
        store.close()


def test_api_and_show_see_cleared_resume(tmp_path):
    store = Store(tmp_path / "api-resume.db")
    try:
        s = new_session(
            id="codex:vscode-api", provider="codex", native_session_id="vscode-api",
            can_resume=False, resume_cmd=None,
            raw_metadata={"surface": "vscode"})
        source = tmp_path / "old.jsonl"
        source.write_text("{}\n", encoding="utf-8")
        store.replace_session(s, [], "codex", source)
        row = api._row(store.sessions()[0])
        assert row["can_resume"] is False
        assert row.get("resume_cmd") is None
    finally:
        store.close()
