"""R41.1 Phase E: DSH automatic reverse continuity (real zstd artifacts).

Proves the event-driven DSH runtime bridge (`dsh_session_start` / `dsh_sync`
core ops called by the mounted `dsh-sessionflow` plugin from native Cordis
events) closes the "can receive, cannot automatically return" gap:

  * a natively started DSH session records an exact-native-id pending attach
    and receives the WorkThread context via the DSH delivery cache;
  * an incremental DSH-only scan indexes its new native zstd events and
    resolves that pending attach, so the DSH session becomes a WorkThread
    member and its new events flow back to Codex / Grok / ZCode;
  * Grok's rules file is refreshed for the repo by the same sync;
  * ambiguity and cross-DB isolation are never violated.

All fixtures are synthetic and isolated to E: scratch; no real Codex/DSH state
is read, no model call, no network, no GUI.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import pytest

from voyager import api, api as api_mod
from voyager.adapters import dsh as dsh_adapter
from voyager.integrations import dsh_delivery, grok_native
from voyager.store import Store
from tests.test_r41_lifecycle_acceptance import (  # noqa: F401
    default_thread, scan, start, text_of, tid_of, work, world)
from tests.test_r41_persistent_continuity import _make_git_repo, _put, iso  # noqa: F401

zstd = pytest.importorskip("zstandard", reason="dsh extra not installed")


def _rows(native_id: str, cwd: Path, marker: str, seq0: int, ts0: float) -> bytes:
    rows = []
    if seq0 == 0:
        rows.append({"type": "session", "version": 0, "id": native_id,
                     "createdAt": int(ts0 * 1000), "cwd": str(cwd),
                     "delegationDepth": 0, "agentPreset": "standard"})
    rows += [
        {"type": "user/message", "time": int((ts0 + 0.1) * 1000),
         "seq": seq0 + 1, "data": {"content": [{"type": "text", "text": marker}]}},
        {"type": "assistant/message", "time": int((ts0 + 0.2) * 1000),
         "seq": seq0 + 2, "data": {"message": {"content": [
             {"type": "text", "text": f"ack-{marker}"}]}}},
        {"type": "request/context", "time": int((ts0 + 0.3) * 1000),
         "seq": seq0 + 3, "data": {"provider": "deepseek-official",
                                   "model": "deepseek-v4-pro",
                                   "contextWindow": 1000000}},
    ]
    return ("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n").encode("utf-8")


def _dsh_log_path(sessions_root: Path, cwd: Path, native_id: str) -> Path:
    d = sessions_root / f"--{cwd.name}--" / f"session-{native_id}"
    d.mkdir(parents=True, exist_ok=True)
    return d / "session.v4.jsonl.zstd"


def _write_dsh_turn(sessions_root: Path, cwd: Path, native_id: str,
                    marker: str, *, seq0: int = 0, ts0: float | None = None) -> Path:
    p = _dsh_log_path(sessions_root, cwd, native_id)
    now = ts0 if ts0 is not None else time.time()
    frame = zstd.ZstdCompressor().compress(_rows(native_id, cwd, marker, seq0, now))
    with open(p, "ab") as fh:
        fh.write(frame)
    return p


def _patch_dsh(monkeypatch, sessions_root: Path) -> None:
    monkeypatch.setattr(dsh_adapter, "SESSIONS_DIR", sessions_root)


def _op(name: str, db: Path, **params):
    """Call the real stdio-bridge op dispatcher with an explicit isolated DB."""
    resp = api_mod.handle_request({"id": 1, "op": name,
                                   "params": dict(params, db=str(db))})
    assert "result" in resp, resp
    return resp["result"]


def _delivery_text(delivery_id: str) -> str:
    rec = json.loads((dsh_delivery.delivery_dir() / f"{delivery_id}.json")
                     .read_text(encoding="utf-8"))
    return rec["text"]


def _make_explicit_thread(w, repo: Path, provider: str, native: str, tag: str) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    s = Store(w["db"])
    try:
        tid = s.thread_create(repo_root=str(repo), title=tag, goal=f"goal-{tag}")
        _put(s, w["iso"], provider, native, tag, 0, 4, repo=str(repo),
             cwd_override=str(repo))
        s.thread_attach(tid, f"{provider}:{native}")
    finally:
        s.close()
    work(w, provider, native, tag, repo)
    return tid


def test_capabilities_advertise_runtime_ops():
    info = api.integration_info()
    assert "dsh_runtime.session_start" in info["capabilities"]
    assert "dsh_runtime.sync" in info["capabilities"]
    assert "dsh_session_start" in info["ops"] and "dsh_sync" in info["ops"]


def test_native_dsh_without_runtime_bridge_stays_unattached(world, monkeypatch):
    """The original defect: indexing a DSH log alone never joins a WorkThread."""
    w = world
    repo = w["proj"]
    tid = _make_explicit_thread(w, repo, "codex", "cx-before", "codexBeforeMarker")
    sessions_root = w["iso"] / "dsh-sessions"
    _patch_dsh(monkeypatch, sessions_root)
    _write_dsh_turn(sessions_root, repo, "dsh-orphan", "dshOrphanMarker")

    s = Store(w["db"])
    try:
        from voyager.scanner import run_scan
        run_scan(s, providers=["dsh"], force=False, quiet=True)
        assert s.attached_to_thread(tid, "dsh:dsh-orphan") is False
    finally:
        s.close()


def test_codex_to_dsh_to_codex_real_zstd_automatic(world, monkeypatch):
    w = world
    repo = w["proj"]
    tid = _make_explicit_thread(w, repo, "codex", "cx-src", "codexAlphaMarker")
    sessions_root = w["iso"] / "dsh-sessions"
    _patch_dsh(monkeypatch, sessions_root)

    # 1. DSH native session starts (agent/session-start -> dsh_session_start):
    #    context is published to the plugin delivery cache and an exact-native-id
    #    pending slot is opened even though the .zstd log does not exist yet.
    r_start = _op("dsh_session_start", w["db"], cwd=str(repo),
                  native_session_id="dsh-native-A", plugin_loaded=True)
    assert r_start["thread_id"] == tid, r_start
    assert r_start["attach_status"] == "pending_resolve", r_start
    assert r_start["delivery_id"] and r_start["context_chars"] > 0, r_start
    assert "codexAlphaMarker" in _delivery_text(r_start["delivery_id"])

    # 2. DSH writes its first native turn (one complete zstd frame).
    _write_dsh_turn(sessions_root, repo, "dsh-native-A", "dshBravoMarker")

    # 3. session/flush + agent/turn-stopping -> debounced dsh_sync: incremental
    #    DSH-only scan + pending resolution; no MCP call, no user command.
    r_sync = _op("dsh_sync", w["db"], cwd=str(repo), native_session_id="dsh-native-A")
    assert r_sync["new"] >= 1 and r_sync["events_added"] >= 1, r_sync
    assert r_sync["session_attached"] is True, r_sync
    assert any(a.get("session") == "dsh:dsh-native-A" and a.get("thread") == tid
               for a in r_sync["auto_attached"]), r_sync

    # 4. Codex next session receives DSH's new events + Codex's old events.
    r_cx = start("codex", "cx-after-dsh", repo, w=w)
    assert tid_of(r_cx) == tid, r_cx
    assert "codexAlphaMarker" in text_of(r_cx)
    assert "dshBravoMarker" in text_of(r_cx), text_of(r_cx)[:500]

    # 5. Second DSH turn appends a new zstd frame; another dsh_sync flows it too.
    _write_dsh_turn(sessions_root, repo, "dsh-native-A", "dshCharlieMarker",
                    seq0=3, ts0=time.time() + 1)
    r_sync2 = _op("dsh_sync", w["db"], cwd=str(repo), native_session_id="dsh-native-A")
    assert r_sync2["events_added"] >= 1, r_sync2
    r_cx2 = start("codex", "cx-after-dsh-2", repo, w=w)
    assert "dshCharlieMarker" in text_of(r_cx2), text_of(r_cx2)[:500]


def test_antigravity_to_dsh_to_grok_rules_refresh(world, monkeypatch):
    w = world
    repo = w["proj"]
    _make_explicit_thread(w, repo, "antigravity", "ag-src", "agDeltaMarker")
    sessions_root = w["iso"] / "dsh-sessions"
    _patch_dsh(monkeypatch, sessions_root)

    r_start = _op("dsh_session_start", w["db"], cwd=str(repo),
                  native_session_id="dsh-native-G")
    assert "agDeltaMarker" in _delivery_text(r_start["delivery_id"])

    _write_dsh_turn(sessions_root, repo, "dsh-native-G", "dshEchoDeltaMarker")
    r_sync = _op("dsh_sync", w["db"], cwd=str(repo), native_session_id="dsh-native-G")
    assert r_sync["session_attached"] is True, r_sync
    assert r_sync["grok_rules"] == "written", r_sync
    rules = Path(r_sync["grok_rules_path"]).read_text(encoding="utf-8")
    assert "dshEchoDeltaMarker" in rules, rules[:600]

    r_grok = start("grok", "grok-after-dsh", repo, w=w)
    assert "dshEchoDeltaMarker" in text_of(r_grok), text_of(r_grok)[:600]


def test_dsh_to_zcode_to_dsh_with_default_project_thread(world, monkeypatch):
    w = world
    repo = w["proj"]
    sessions_root = w["iso"] / "dsh-sessions"
    _patch_dsh(monkeypatch, sessions_root)
    s = Store(w["db"])
    try:
        from voyager import project_identity as pid
        pid.set_global_auto_thread(s, True)
    finally:
        s.close()

    # DSH is the FIRST session in a fresh project: default project thread is
    # created by dsh_session_start, and its pending slot still resolves exactly.
    r_start = _op("dsh_session_start", w["db"], cwd=str(repo),
                  native_session_id="dsh-origin-1")
    tid = r_start["thread_id"]
    assert tid and r_start["attach_status"] == "pending_resolve", r_start
    assert tid == default_thread(w), (tid, default_thread(w))

    _write_dsh_turn(sessions_root, repo, "dsh-origin-1", "dshOriginMarker")
    r_sync = _op("dsh_sync", w["db"], cwd=str(repo), native_session_id="dsh-origin-1")
    assert r_sync["session_attached"] is True, r_sync

    r_zc = start("zcode", "zc-mid", repo, w=w)
    assert tid_of(r_zc) == tid and "dshOriginMarker" in text_of(r_zc), r_zc
    work(w, "zcode", "zc-mid", "zcodeZuluMarker", repo)
    scan(w)  # resolve ZCode's pending attach so its events join the thread

    # A new DSH session receives ZCode's work through the delivery cache.
    r_start2 = _op("dsh_session_start", w["db"], cwd=str(repo),
                   native_session_id="dsh-origin-2")
    assert r_start2["thread_id"] == tid
    body = _delivery_text(r_start2["delivery_id"])
    assert "dshOriginMarker" in body and "zcodeZuluMarker" in body, body[:600]

    _write_dsh_turn(sessions_root, repo, "dsh-origin-2", "dshSecondMarker",
                    ts0=time.time() + 2)
    assert _op("dsh_sync", w["db"], cwd=str(repo),
               native_session_id="dsh-origin-2")["session_attached"] is True
    r_zc2 = start("zcode", "zc-after-dsh-2", repo, w=w)
    assert tid_of(r_zc2) == tid and "dshSecondMarker" in text_of(r_zc2), r_zc2


def test_ambiguous_threads_refuse_dsh_delivery(world, monkeypatch):
    w = world
    repo = w["proj"]
    _make_explicit_thread(w, repo, "codex", "cx-t1", "taskOneMarker")
    _make_explicit_thread(w, repo, "zcode", "zc-t2", "taskTwoMarker")
    sessions_root = w["iso"] / "dsh-sessions"
    _patch_dsh(monkeypatch, sessions_root)
    _write_dsh_turn(sessions_root, repo, "dsh-ambig", "dshAmbigMarker")

    r_start = _op("dsh_session_start", w["db"], cwd=str(repo),
                  native_session_id="dsh-ambig")
    assert r_start["attach_status"] == "ERROR_AMBIGUOUS_WORKTHREAD", r_start
    assert r_start["delivery_id"] is None and r_start["context_chars"] == 0, r_start
    r_sync = _op("dsh_sync", w["db"], cwd=str(repo), native_session_id="dsh-ambig")
    assert r_sync["auto_attached"] == [], r_sync


def test_dsh_runtime_ops_respect_explicit_db_isolation(world, monkeypatch, tmp_path):
    w = world
    repo = w["proj"]
    _make_explicit_thread(w, repo, "codex", "cx-iso", "isoThreadMarker")
    sessions_root = w["iso"] / "dsh-sessions"
    _patch_dsh(monkeypatch, sessions_root)
    _write_dsh_turn(sessions_root, repo, "dsh-iso", "isoDshMarker")

    decoy = Store(tmp_path / "decoy.db")
    try:
        decoy.thread_create(repo_root=str(repo), title="decoy")
    finally:
        decoy.close()
    before = hashlib.sha256((tmp_path / "decoy.db").read_bytes()).hexdigest()

    monkeypatch.setenv("VOYAGER_DB", str(tmp_path / "decoy.db"))
    s = Store(w["db"])
    from voyager.integrations.dsh_runtime import dsh_session_start, dsh_sync
    r_start = dsh_session_start(db=w["db"], cwd=str(repo),
                                native_session_id="dsh-iso")
    assert r_start["thread_id"] and "isoThreadMarker" in _delivery_text(
        r_start["delivery_id"])
    r_sync = dsh_sync(db=w["db"], cwd=str(repo), native_session_id="dsh-iso")
    assert r_sync["session_attached"] is True, r_sync
    s.close()
    after = hashlib.sha256((tmp_path / "decoy.db").read_bytes()).hexdigest()
    assert before == after
