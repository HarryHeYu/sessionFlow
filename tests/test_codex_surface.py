"""R23C — additive Codex surface metadata contract.

Every assertion here observes a synthetic producer shape. Nothing in this file
uses real message text, real session ids or a real Codex index.
"""

from __future__ import annotations

import json

from voyager import api
from voyager.adapters import codex as cx
from voyager.model import new_session
from voyager.store import Store


def _rollout(path, native, source=None, originator=None, text="rollout content"):
    payload = {
        "session_id": native,
        "id": native,
        "cwd": "E:/repo",
    }
    if source is not None:
        payload["source"] = source
    if originator is not None:
        payload["originator"] = originator
    rows = [
        {"type": "session_meta", "payload": payload},
        {"type": "response_item", "payload": {
            "type": "message", "role": "user",
            "content": [{"type": "input_text", "text": text}],
        }},
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def _surface(bundle):
    return bundle["session"]["raw_metadata"].get("surface")


def _evidence(bundle):
    return bundle["session"]["raw_metadata"].get("surface_evidence")


def test_t1_rollout_with_explicit_cli_source_is_cli(tmp_path):
    native = "11111111-2222-3333-4444-555555555555"
    p = _rollout(tmp_path / "sessions" / ("rollout-2026-01-01T00-00-00-%s_w1.jsonl" % native),
                 native, source="cli")
    bundle = cx.CodexAdapter().parse(p)
    assert bundle["session"]["id"] == "codex:" + native
    assert bundle["session"]["native_session_id"] == native
    assert _surface(bundle) == "cli"
    assert _evidence(bundle) == "session_meta.source"


def test_t1b_rollout_without_producer_label_is_rollout_not_cli(tmp_path):
    native = "22222222-2222-3333-4444-555555555555"
    # Deliberately outside ~/.codex/sessions; extension alone must not say CLI.
    p = _rollout(tmp_path / "elsewhere" / ("rollout-%s.jsonl" % native), native)
    bundle = cx.CodexAdapter().parse(p)
    assert _surface(bundle) == "rollout"
    assert _evidence(bundle) == "rollout_artifact"


def test_t1c_rollout_vscode_originator_disproves_rollout_equals_cli(tmp_path):
    native = "33333333-3333-3333-4444-555555555555"
    p = _rollout(tmp_path / "sessions" / ("rollout-%s.jsonl" % native),
                 native, originator="codex_vscode")
    bundle = cx.CodexAdapter().parse(p)
    assert _surface(bundle) == "vscode"
    assert _evidence(bundle) == "session_meta.originator"


def test_t4_unrecognised_rollout_source_is_unknown(tmp_path):
    native = "44444444-4444-4444-4444-555555555555"
    p = _rollout(tmp_path / "sessions" / ("rollout-%s.jsonl" % native),
                 native, source="new_future_surface")
    bundle = cx.CodexAdapter().parse(p)
    assert _surface(bundle) == "unknown"
    assert _evidence(bundle) == "session_meta.source"


def test_public_id_never_gets_a_surface_prefix(tmp_path):
    native = "55555555-5555-5555-5555-555555555555"
    p = _rollout(tmp_path / "sessions" / ("rollout-%s.jsonl" % native),
                 native, source="vscode")
    bundle = cx.CodexAdapter().parse(p)
    assert bundle["session"]["id"] == "codex:" + native
    assert not bundle["session"]["id"].startswith("codex:vscode:")


def test_t6_old_row_without_surface_reads_as_unknown(tmp_path):
    store = Store(tmp_path / "old.db")
    try:
        session = new_session(
            id="codex:old-row", provider="codex", native_session_id="old-row",
            raw_metadata={"source": "codex_app"},
        )
        source = tmp_path / "old.jsonl"
        source.write_text("{}\n", encoding="utf-8")
        store.replace_session(session, [], "codex", source)
        rows = store.sessions()
        assert [r["id"] for r in rows] == ["codex:old-row"]
        row = api._row(rows[0])
        assert "surface" not in row["raw_metadata"]
        assert row["provider"] == "codex"
    finally:
        store.close()


def test_store_schema_has_no_surface_or_agent_column(tmp_path):
    store = Store(tmp_path / "schema.db")
    try:
        cols = [r[1] for r in store.con.execute("PRAGMA table_info(sessions)")]
        assert "surface" not in cols
        assert "agent" not in cols
        assert "raw_metadata_json" in cols
    finally:
        store.close()
