"""R35 — thread-scoped search and capability tokens (RED first).

`thread_sessions(thread_id, session_id)` already records which sessions belong
to a WorkThread, and `Store.search` shares one filter builder between the FTS
path and the short-phrase fallback. R35 adds a `thread_id` filter there and
exposes it additively on the CLI, the stdio API, the MCP server and (separately
tested) the DSH plugin, plus param-level capability tokens on
`integration_info`. No schema change, no new op, bridge schema stays 1.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import voyager
from voyager.api import BRIDGE_SCHEMA_VERSION, handle_request, integration_info, search
from voyager.cli import main
from voyager.model import new_event, new_session
from voyager.store import Store

REPO_ROOT = Path(voyager.__file__).resolve().parent.parent
REPO = "E:/proj/r35-search"
SID_A = "codex:r35-a"
SID_B = "claude:r35-b"


def _seed(db: Path):
    store = Store(db)
    src = db.parent / "r35-source.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    for sid, provider, native, marker in (
        (SID_A, "codex", "r35-a", "ALPHA-ONLY-TOKEN"),
        (SID_B, "claude", "r35-b", "BETA-ONLY-TOKEN"),
    ):
        sess = new_session(
            id=sid, provider=provider, native_session_id=native,
            title="fixture " + native, started_at=1000.0, updated_at=2000.0,
            cwd=REPO, repo_root=REPO, message_count=1, can_resume=True,
            resume_cmd=provider + " resume " + native,
            metadata={}, raw_metadata={})
        store.replace_session(sess, [
            new_event(sid=sid, ts=1000.0, seq=1, kind="user",
                      content="needle shared " + marker),
            new_event(sid=sid, ts=1001.0, seq=2, kind="assistant",
                      content="needle result for " + marker),
        ], provider, src)
    tid_a = store.thread_create(repo_root=REPO, title="alpha", goal="alpha goal")
    tid_b = store.thread_create(repo_root=REPO, title="beta", goal="beta goal")
    store.thread_attach(tid_a, SID_A)
    store.thread_attach(tid_b, SID_B)
    store.close()
    return tid_a, tid_b


@pytest.fixture
def world(tmp_path):
    db = tmp_path / "r35.db"
    tid_a, tid_b = _seed(db)
    return db, tid_a, tid_b


def test_integration_info_advertises_r35_capability_tokens():
    info = integration_info()
    assert info["schema_version"] == BRIDGE_SCHEMA_VERSION == 1
    caps = set(info["capabilities"])
    ops = set(info["ops"])
    assert {"continue_context.delta", "current_work.delta", "search.thread_id"} <= caps
    # Existing consumers compare ops; every op must stay advertised as before.
    assert {"search", "current_work", "continue_context", "integration_info",
            "bundle_preview", "evidence_verify"} <= ops
    assert ops <= caps


def test_store_thread_filter_narrows_only(world):
    db, tid_a, tid_b = world
    store = Store(db)
    try:
        plain = store.search("needle", limit=50)
        scoped = store.search("needle", limit=50, filters={"thread_id": tid_a})
        assert len(plain) == 4
        assert scoped and {r["_sid"] for r in scoped} == {SID_A}
        assert {r["_sid"] for r in scoped} <= {r["_sid"] for r in plain}
        other = store.search("needle", limit=50, filters={"thread_id": tid_b})
        assert other and {r["_sid"] for r in other} == {SID_B}
    finally:
        store.close()


def test_api_search_thread_scope(world):
    db, tid_a, tid_b = world
    scoped = search(db=db, query="needle", thread_id=tid_a)
    assert scoped["count"] == 2
    assert {r["id"] for r in scoped["results"]} == {SID_A}
    # A marker that only exists in the other thread is not leaked by the scope.
    assert search(db=db, query="BETA-ONLY-TOKEN", thread_id=tid_a)["count"] == 0
    assert search(db=db, query="BETA-ONLY-TOKEN")["count"] == 2
    # An unknown thread is an empty filter, never a fallback to another thread.
    assert search(db=db, query="needle", thread_id="thr_does_not_exist")["count"] == 0
    # Filters combine as a conjunction.
    combined = search(db=db, query="needle", thread_id=tid_a, provider="claude")
    assert combined["count"] == 0
    combined_ok = search(db=db, query="needle", thread_id=tid_a, provider="codex")
    assert combined_ok["count"] == 2


def test_search_op_accepts_thread_id_via_bridge(world):
    db, tid_a, _ = world
    res = handle_request({"id": 1, "op": "search",
                          "params": {"db": str(db), "query": "needle",
                                     "thread_id": tid_a}})
    assert res.get("error") is None, res
    result = res["result"]
    assert result["count"] == 2
    assert {r["id"] for r in result["results"]} == {SID_A}


def test_cli_search_thread_flag(world, capsys):
    db, tid_a, _ = world
    capsys.readouterr()
    rc = main(["--db", str(db), "search", "needle", "--thread", tid_a, "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload and {row["id"] for row in payload} == {SID_A}

    rc = main(["--db", str(db), "search", "BETA-ONLY-TOKEN",
               "--thread", tid_a, "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out) == []

    rc = main(["--db", str(db), "search", "needle",
               "--thread", "thr_does_not_exist", "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out) == []


def test_state_notes_use_compact_disclaimer_and_keep_provenance_labels():
    """R35 E2: the fixed disclaimer is 102 chars (was 148) and every note keeps
    its explicit `source:`/`UNVERIFIED:` label.

    Removing `source:` from labels was measured to raise the replay
    unsupported-assertion rate from 0 to ~0.17 (provenance no longer readable),
    so the labels stay verbatim while the disclaimer is compacted.
    """
    from voyager.checkpoint_state import render_bundle_section
    state = {
        "goal": "compact disclaimer check",
        "decisions": [], "constraints": [], "todo": [], "blockers": [],
        "notes": [
            {"text": "explicit failure note", "source": "explicit"},
            {"text": "sourced note", "source": "derived",
             "source_session_id": "codex:a", "source_event_seq": 3},
            {"text": "bare note"},
        ],
        "last_verification": {"status": "UNKNOWN"},
    }
    text = render_bundle_section(state, "chk_1")
    assert ("Historical notes; not current decisions or verified facts unless "
            "restated in Current Task State above.") in text
    assert "provenance-bound notes and are not" not in text
    assert "[source: explicit checkpoint note]" in text
    assert "[source: codex:a seq 3]" in text
    assert "[UNVERIFIED: missing provenance]" in text


def test_scan_and_verify_help_list_all_ten_providers():
    providers = ["codex", "claude", "grok", "zcode", "cursor", "kiro",
                 "antigravity", "opencode", "workbuddy", "dsh"]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["VOYAGER_NO_SYNC"] = "1"
    for sub in ("scan", "verify"):
        r = subprocess.run([sys.executable, "-m", "voyager.cli", sub, "--help"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=env)
        assert r.returncode == 0, r.stderr
        # argparse wraps long help text mid-word; compare on collapsed space.
        flat = " ".join(r.stdout.split())
        for provider in providers:
            assert provider in flat, f"{sub} --help omits {provider}"


def test_mcp_voyager_search_thread_filter(world, monkeypatch):
    mcp_server = pytest.importorskip("voyager.mcp_server")
    if not getattr(mcp_server, "MCP_AVAILABLE", False):
        pytest.skip("mcp extra not installed")
    db, tid_a, _ = world
    store = Store(db)

    class StoreProxy:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, item):
            return getattr(self._inner, item)

        def close(self):
            pass

    monkeypatch.setattr(mcp_server, "Store", lambda *a, **kw: StoreProxy(store))
    try:
        scoped = mcp_server.voyager_search("needle", thread_id=tid_a)
        assert "r35-a" in scoped and "r35-b" not in scoped
        assert "r35-a" in mcp_server.voyager_search("needle")
        assert "r35-b" in mcp_server.voyager_search("needle")
        assert mcp_server.voyager_search("BETA-ONLY-TOKEN", thread_id=tid_a) == "no matches"
    finally:
        store.close()
