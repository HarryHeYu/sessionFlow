"""R41.1 Phase B: verification harness isolation invariants.

Two fully synthetic Stores live under pytest's tmp_path on E:.
  * iso_store    -- explicitly passed to the code under test
  * decoy_store  -- pointed to by VOYAGER_DB (the "default" the buggy code
                    silently falls back to)

Every test asserts BOTH sides:
  1. the evidence/diagnostic that belongs to iso_store lands in iso_store;
  2. the decoy default database is byte- and row-identical afterwards.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from voyager import auto, capability_matrix as cm, doctor
from voyager import verification_harness as vh
from voyager.adapters import base as ad_base
from voyager.integrations import (
    antigravity_session_start as ag_ss,
    claude_session_start as claude_ss,
    codex_session_start as codex_ss,
    cursor_session_start as cursor_ss,
    grok_native,
    kiro_session_start as kiro_ss,
    zcode_session_start as zcode_ss,
)
from voyager.store import Store


@pytest.fixture()
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for sub in (home, tmp_path / "appdata", tmp_path / "localappdata",
                tmp_path / "tmp", tmp_path / "voyager-home",
                tmp_path / "logs", tmp_path / "context"):
        Path(sub).mkdir(parents=True, exist_ok=True)
    decoy_path = tmp_path / "decoy-default.db"
    iso_path = tmp_path / "iso-explicit.db"
    iso_store = Store(iso_path)
    decoy_store = Store(decoy_path)
    vh.ensure_schema(iso_store.con)
    vh.ensure_schema(decoy_store.con)
    iso_store.con.commit()
    decoy_store.con.commit()

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOMEDRIVE", str(home)[:2])
    monkeypatch.setenv("HOMEPATH", str(home)[2:])
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv("TMP", str(tmp_path / "tmp"))
    monkeypatch.setenv("TEMP", str(tmp_path / "tmp"))
    monkeypatch.setenv("VOYAGER_HOME", str(tmp_path / "voyager-home"))
    monkeypatch.setenv("VOYAGER_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("VOYAGER_CONTEXT_DIR", str(tmp_path / "context"))
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")
    monkeypatch.setenv("VOYAGER_DB", str(decoy_path))
    monkeypatch.delenv("VOYAGER_PYTHON", raising=False)
    ad_base._git_cache.clear()
    for attr in ("_CHAIN_BIND", "_CHAIN_DB"):
        d = getattr(vh, attr, None)
        if d is not None:
            d.clear()

    repo = str(tmp_path / "proj")
    Path(repo).mkdir(parents=True, exist_ok=True)
    yield SimpleNamespace(root=tmp_path, repo=repo, iso=iso_store,
                          decoy=decoy_store, iso_path=iso_path,
                          decoy_path=decoy_path)
    for attr in ("_CHAIN_BIND", "_CHAIN_DB"):
        d = getattr(vh, attr, None)
        if d is not None:
            d.clear()
    ad_base._git_cache.clear()
    iso_store.close()
    decoy_store.close()


def _digest_files(path: Path) -> dict:
    out = {}
    for p in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        out[p.name] = hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
    return out


def _ev_rows(store: Store) -> list:
    return [tuple(r) for r in store.con.execute(
        f"SELECT event_type, correlation_id, native_session_id FROM {vh.TABLE} "
        "ORDER BY observed_at, event_id").fetchall()]


def _snapshot(store: Store, path: Path) -> tuple:
    store.con.commit()
    return (tuple(_ev_rows(store)), _digest_files(path))


def _put_session(s: Store, root: Path, provider: str, native: str, tag: str,
                 repo: str, start: int = 0, count: int = 3) -> str:
    sid = f"{provider}:{native}"
    src = root / f"{provider}-{native}-{start}.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    t0 = time.time() - 100
    evs = [{"sid": sid, "ts": t0 + i, "seq": start + i, "kind": "user",
            "role": "user", "content": f"{tag}-turn-{i + 1} payload body"}
           for i in range(start, start + count)]
    s.replace_session(
        {"id": sid, "provider": provider, "native_session_id": native,
         "title": tag, "started_at": t0, "updated_at": t0 + count,
         "cwd": repo, "repo_root": repo, "message_count": count,
         "tool_count": 0, "can_resume": False, "can_fork": False,
         "resume_cmd": None, "metadata": {}, "raw_metadata": {}},
        evs, provider, src)
    return sid


def _seed_thread(s: Store, root: Path, repo: str, provider: str = "codex",
                 tag: str = "iso-thread") -> tuple:
    native = f"{tag}-member-native"
    tid = s.thread_create(repo_root=repo, title=tag, goal=f"goal-{tag}")
    sid = _put_session(s, root, provider, native, tag, repo)
    s.thread_attach(tid, sid)
    return tid, sid, native


def _insert_chain_event(con: sqlite3.Connection, provider: str, etype: str,
                        cid: str, native: str | None = None,
                        ts: float | None = None) -> None:
    ts = time.time() if ts is None else ts
    eid = vh.event_id(provider, etype, cid, native, None, ts)
    con.execute(
        f"INSERT OR IGNORE INTO {vh.TABLE} (event_id, provider, event_type, "
        "correlation_id, native_session_id, thread_id, source_session_id, "
        "observed_at, payload_json) VALUES (?,?,?,?,?,?,?,?,?)",
        (eid, provider, etype, cid, native, None, None, ts, "{}"))


# --- 1. low-level entry points accept store= / db_path= --------------------

def test_record_event_and_begin_hook_explicit_store_beat_voyager_db(env):
    cid = vh.begin_hook("codex", cwd=env.repo, native_session_id="n-1",
                        store=env.iso)
    assert cid and cid.startswith("vc_")
    assert vh.record_event("codex", vh.CONTEXT_EMITTED, cid, store=env.iso)
    vh.note_result("codex", cid, SimpleNamespace(
        context="doc", attach_status="auto_attached", current_session="n-1",
        thread_id="t-1"), store=env.iso)
    assert env.decoy.con.execute(
        f"SELECT COUNT(*) FROM {vh.TABLE}").fetchone()[0] == 0
    types = {r[0] for r in _ev_rows(env.iso)}
    assert {vh.HOOK_TRIGGERED, vh.CONTEXT_EMITTED, vh.CONTEXT_PREPARED,
            vh.NATIVE_SESSION_ID_OBSERVED, vh.ATTACH_RESOLVED} <= types


def test_begin_hook_refuses_invalid_explicit_db_path_without_fallback(env):
    missing = env.root / "does-not-exist" / "never-create.db"
    cid = vh.begin_hook("codex", cwd=env.repo, native_session_id="n-x",
                        db_path=missing)
    assert cid is None
    assert not missing.exists()
    assert _ev_rows(env.decoy) == []


def test_begin_hook_refuses_closed_explicit_store_without_fallback(env):
    other = Store(env.root / "to-close.db")
    other.close()
    cid = vh.begin_hook("codex", cwd=env.repo, native_session_id="n-c",
                        store=other)
    assert cid is None
    assert _ev_rows(env.decoy) == []


def test_begin_hook_returns_none_when_record_event_fails(env, monkeypatch):
    monkeypatch.setattr(vh, "record_event", lambda *a, **kw: None)
    assert vh.begin_hook("codex", cwd=env.repo, store=env.iso) is None


def test_bound_chain_survives_mid_chain_voyager_db_switch(env, monkeypatch):
    cid = vh.begin_hook("codex", cwd=env.repo, native_session_id="switch-1",
                        store=env.iso)
    assert cid
    elsewhere = env.root / "elsewhere.db"
    Store(elsewhere).close()
    monkeypatch.setenv("VOYAGER_DB", str(elsewhere))
    monkeypatch.setattr(vh, "_db_path", lambda explicit=None: elsewhere)
    vh.note_context_emitted("codex", cid, 77)
    assert any(r[0] == vh.CONTEXT_EMITTED and r[1] == cid
               for r in _ev_rows(env.iso))
    assert _ev_rows(env.decoy) == []
    ro = sqlite3.connect(elsewhere.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        assert ro.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (vh.TABLE,)).fetchone() is None
    finally:
        ro.close()


def test_interleaved_chains_on_two_stores_never_cross_contaminate(env):
    c_iso = vh.begin_hook("codex", cwd=env.repo, native_session_id="multi-iso",
                          store=env.iso)
    c_dec = vh.begin_hook("codex", cwd=env.repo, native_session_id="multi-dec",
                          store=env.decoy)
    assert c_iso and c_dec and c_iso != c_dec
    res = SimpleNamespace(context="ctx", attach_status="auto_attached",
                          current_session="multi", thread_id="t-m")
    vh.note_result("codex", c_iso, res)
    vh.note_result("codex", c_dec, res)
    vh.note_context_emitted("codex", c_iso, 11)
    vh.note_context_emitted("codex", c_dec, 22)
    iso_cids = {r[1] for r in _ev_rows(env.iso)}
    dec_cids = {r[1] for r in _ev_rows(env.decoy)}
    assert iso_cids == {c_iso}
    assert dec_cids == {c_dec}


def test_begin_hook_supports_in_memory_store(env):
    mem = Store(":memory:")
    vh.ensure_schema(mem.con)
    try:
        cid = vh.begin_hook("codex", cwd=env.repo, store=mem)
        assert cid
        vh.note_context_emitted("codex", cid, 42)
        types = [r[0] for r in mem.con.execute(
            f"SELECT event_type FROM {vh.TABLE}").fetchall()]
        assert vh.HOOK_TRIGGERED in types and vh.CONTEXT_EMITTED in types
        assert _ev_rows(env.decoy) == []
    finally:
        mem.close()


# --- 2. cross-function chain binding (emit has no store kwarg) --------------

def test_chain_correlation_id_binds_all_followup_facts_to_same_db(env):
    cid = vh.begin_hook("codex", cwd=env.repo, native_session_id="bind-1",
                        store=env.iso)
    assert cid
    res = SimpleNamespace(context="prepared text", attach_status="pending_resolve",
                          current_session="bind-1", thread_id="t-bind")
    vh.note_result("codex", cid, res)
    vh.note_context_prepared("codex", cid)
    vh.note_context_emitted("codex", cid, 100)
    vh.note_attach_resolved("codex", cid, native_session_id="bind-1",
                            thread_id="t-bind")
    types = {r[0] for r in _ev_rows(env.iso) if r[1] == cid}
    assert {vh.HOOK_TRIGGERED, vh.CONTEXT_PREPARED, vh.CONTEXT_EMITTED,
            vh.ATTACH_PENDING, vh.ATTACH_RESOLVED} <= types
    assert _ev_rows(env.decoy) == []


# --- 3. every provider handler honours its explicit store= -----------------

@pytest.mark.parametrize("provider", ["codex", "cursor", "kiro", "zcode",
                                      "antigravity", "grok"])
def test_handlers_evidence_lands_in_explicit_store_not_decoy(env, monkeypatch,
                                                             provider):
    _seed_thread(env.iso, env.root, env.repo, provider=provider, tag=f"h-{provider}")
    decoy_before = _snapshot(env.decoy, env.decoy_path)
    sid_in = f"hook-native-{provider}-unique"
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)

    if provider == "codex":
        r = codex_ss.handle_codex_session_start(
            cwd=env.repo, store=env.iso,
            stdin_raw=json.dumps({"cwd": env.repo, "session_id": sid_in}))
        codex_ss.emit(r)
    elif provider == "cursor":
        r = cursor_ss.handle_cursor_session_start(
            cwd=env.repo, store=env.iso,
            stdin_raw=json.dumps({"session_id": sid_in, "workspace_roots": [env.repo]}))
        cursor_ss.emit(r)
    elif provider == "kiro":
        r = kiro_ss.handle_kiro_session_start(
            cwd=env.repo, store=env.iso,
            stdin_raw=json.dumps({"session_id": sid_in}))
        kiro_ss.emit(r)
    elif provider == "zcode":
        r = zcode_ss.handle_zcode_session_start(
            cwd=env.repo, store=env.iso,
            stdin_raw=json.dumps({"cwd": env.repo, "session_id": sid_in}))
        zcode_ss.emit(r)
    elif provider == "antigravity":
        r = ag_ss.handle_antigravity_pre_invocation(
            cwd=env.repo, store=env.iso,
            stdin_raw=json.dumps({"invocationNum": 0, "workspacePaths": [env.repo],
                                  "conversationId": sid_in, "sessionId": sid_in,
                                  "session_id": sid_in}))
        ag_ss.emit(r)
    elif provider == "grok":
        r = grok_native.session_start(session_id=sid_in, cwd=env.repo,
                                      store=env.iso, env={})
        assert r["status"] == "ok"

    types = {row[0] for row in _ev_rows(env.iso)}
    assert vh.HOOK_TRIGGERED in types, (provider, r)
    assert _snapshot(env.decoy, env.decoy_path) == decoy_before


def test_grok_rules_writer_explicit_store_isolation(env):
    _seed_thread(env.iso, env.root, env.repo, provider="grok", tag="grok-rules")
    decoy_before = _snapshot(env.decoy, env.decoy_path)
    r = grok_native.write_context_rules(
        cwd=env.repo, home=env.root / "grok-home", store=env.iso)
    assert r["status"] == "written", r
    types = {row[0] for row in _ev_rows(env.iso)}
    assert vh.HOOK_TRIGGERED in types and vh.CONTEXT_EMITTED in types
    assert _snapshot(env.decoy, env.decoy_path) == decoy_before


def test_claude_handler_accepts_store_and_isolates_evidence(env, monkeypatch):
    _seed_thread(env.iso, env.root, env.repo, provider="claude", tag="claude-h")
    decoy_before = _snapshot(env.decoy, env.decoy_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO(
        json.dumps({"session_id": "claude-iso-native-1", "cwd": env.repo})))
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    out = claude_ss.handle_claude_session_start(cwd=env.repo, store=env.iso)
    assert out.get("_verification_correlation_id"), out
    claude_ss.emit_claude_hook_output(out)
    rows = [r for r in _ev_rows(env.iso)
            if r[1] == out["_verification_correlation_id"]]
    types = {r[0] for r in rows}
    assert vh.HOOK_TRIGGERED in types and vh.CONTEXT_PREPARED in types
    if out.get("status") == "context_ready":
        assert vh.CONTEXT_EMITTED in types
    assert _snapshot(env.decoy, env.decoy_path) == decoy_before


# --- 4. pending resolution & attach resolved single-DB invariants ----------

def test_resolve_pending_attaches_records_in_explicit_store_only(env):
    tid, sid, native = _seed_thread(env.iso, env.root, env.repo,
                                    provider="codex", tag="pend-iso")
    # fresh native session that is NOT already attached
    _put_session(env.iso, env.root, "codex", "pend-target-native", "pend-target",
                 env.repo, start=10, count=3)
    env.iso.pending_record(tid, "codex", native_session_id="pend-target-native",
                           repo_root=env.repo, cwd=env.repo)
    env.iso.con.commit()
    # decoy holds a chain for the SAME native session id; must not be resolved
    t0 = time.time() - 50
    _insert_chain_event(env.iso.con, "codex", vh.HOOK_TRIGGERED,
                        "iso-chain-pend", "pend-target-native", ts=t0)
    env.iso.con.commit()
    _insert_chain_event(env.decoy.con, "codex", vh.HOOK_TRIGGERED,
                        "decoy-chain-pend", "pend-target-native", ts=t0)
    env.decoy.con.commit()
    decoy_before = _snapshot(env.decoy, env.decoy_path)

    stats = auto.resolve_pending_attaches(env.iso)
    assert any(a["session"] == "codex:pend-target-native" for a in stats["attached"]), stats
    resolved_cids = {r[1] for r in _ev_rows(env.iso) if r[0] == vh.ATTACH_RESOLVED}
    assert resolved_cids == {"iso-chain-pend"}, resolved_cids
    assert _snapshot(env.decoy, env.decoy_path) == decoy_before


def test_note_attach_resolved_for_session_uses_single_explicit_store(env):
    _insert_chain_event(env.iso.con, "codex", vh.HOOK_TRIGGERED,
                        "iso-chain-only", "native-att-1")
    env.iso.con.commit()
    _insert_chain_event(env.decoy.con, "codex", vh.HOOK_TRIGGERED,
                        "decoy-chain-other", "native-att-1")
    env.decoy.con.commit()
    decoy_before = _snapshot(env.decoy, env.decoy_path)

    ok = vh.note_attach_resolved_for_session(
        "codex", "native-att-1", thread_id="t-att", store=env.iso)
    assert ok is True
    assert any(r[0] == vh.ATTACH_RESOLVED and r[1] == "iso-chain-only"
               for r in _ev_rows(env.iso))
    assert _snapshot(env.decoy, env.decoy_path) == decoy_before

    # ambiguity inside explicit store refuses and touches nothing
    _insert_chain_event(env.iso.con, "codex", vh.HOOK_TRIGGERED,
                        "iso-chain-second", "native-att-1", ts=time.time() - 1)
    env.iso.con.commit()
    iso_before = _snapshot(env.iso, env.iso_path)
    assert vh.note_attach_resolved_for_session(
        "codex", "native-att-1", thread_id="t-att", store=env.iso) is False
    assert _snapshot(env.iso, env.iso_path) == iso_before


# --- 5. read-only never falls back to read-write, no mutation ---------------

def test_connect_readonly_failure_never_opens_readwrite(env, monkeypatch):
    real_connect = sqlite3.connect
    calls = []

    def spy_connect(*args, **kwargs):
        calls.append((args, kwargs))
        if kwargs.get("uri"):
            raise sqlite3.OperationalError("simulated mode=ro open failure")
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(vh.sqlite3, "connect", spy_connect)
    con = vh._connect(create=False, db_path=env.iso_path)
    if con is not None:
        con.close()
    assert con is None, "read-only open failure must return None, never an RW handle"
    assert calls, "expected at least one connect attempt"
    assert all(kw.get("uri") for _a, kw in calls), calls


def test_query_status_and_cmd_verify_are_byte_identical(env, capsys):
    # iso DB without verification_events table. SQLite WAL mode=ro opens may
    # materialize empty -wal/-shm shared-memory sidecars on a closed WAL DB, so
    # the strict guarantee asserted here is main-DB byte identity plus no
    # schema/table creation (enforced by SQLite mode=ro, no RW fallback).
    plain_path = env.root / "plain-index.db"
    s = Store(plain_path)
    s.thread_create(repo_root=env.repo, title="x", goal="g")
    s.close()
    main_bytes_before = plain_path.read_bytes()
    st = vh.query_status("codex", db_path=plain_path)
    assert st["providers"]["codex"]["evidence_count"] == 0
    assert vh.cmd_verify("codex", json_output=True, db_path=plain_path, matrix=True) == 0
    capsys.readouterr()
    assert plain_path.read_bytes() == main_bytes_before
    ro = sqlite3.connect(plain_path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        assert ro.execute(
            "SELECT 1 FROM sqlite_master WHERE name=?",
            (vh.TABLE,)).fetchone() is None
    finally:
        ro.close()


# --- 6. capability matrix and doctor honour explicit db_path ---------------

def test_capability_and_doctor_db_path_not_overridden_by_default(env):
    # Give codex a complete LIVE_VERIFIED chain in iso ONLY
    t0 = time.time() - 100
    _insert_chain_event(env.iso.con, "codex", vh.HOOK_TRIGGERED, "cap-cid", "n-cap", ts=t0)
    _insert_chain_event(env.iso.con, "codex", vh.CONTEXT_EMITTED, "cap-cid", None, ts=t0 + 1)
    env.iso.con.commit()

    ev_iso = cm.collect_evidence("codex", db_path=env.iso_path)
    assert ev_iso.hook_fired is True
    ev_decoy = cm.collect_evidence("codex", db_path=env.decoy_path)
    assert ev_decoy.hook_fired is False

    chk = doctor.check_verification(db_path=env.iso_path)["providers"]["codex"]
    assert chk["hook_fired"] is True and chk["observed"] == vh.LIVE_VERIFIED

    m = cm.matrix(providers=["codex"], db_path=env.iso_path)
    assert m["codex"]["startup_hook"]["state"] == vh.LIVE_VERIFIED

    # matrix mode of `voyager verify --matrix` must also honour db_path
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert vh.cmd_verify(db_path=env.iso_path, matrix=True, json_output=True) == 0
    parsed = json.loads(buf.getvalue())
    assert parsed["codex"]["startup_hook"]["state"] == vh.LIVE_VERIFIED


def test_doctor_collect_issues_compatible_with_one_arg_collect_evidence_stub(env, monkeypatch):
    seen = []
    def one_arg(p):
        seen.append(p)
        return cm.Evidence(installed=True, hook_registered=True,
                           hook_fired=False, last_trigger=None)
    monkeypatch.setattr(doctor, "collect_evidence", one_arg)
    issues = doctor.collect_issues(db_path=env.iso_path)
    assert isinstance(issues, list)
    assert len(seen) > 0


# --- 7. subprocess isolation (child Store explicit, VOYAGER_DB = decoy) -----

def test_subprocess_handler_with_explicit_store_never_writes_decoy(env):
    core_root = str(Path(vh.__file__).resolve().parents[1])
    code = (
        "import os, sys, json, io, contextlib\n"
        f"sys.path.insert(0, {core_root!r})\n"
        "from voyager.store import Store\n"
        "from voyager.integrations import codex_session_start as cs\n"
        "s = Store(os.environ['ISO_EXPLICIT_DB'])\n"
        "try:\n"
        "    r = cs.handle_codex_session_start(cwd=os.environ['ISO_REPO'], store=s,\n"
        "        stdin_raw=json.dumps({'cwd': os.environ['ISO_REPO'], 'session_id': 'child-proc-sess'}))\n"
        "    cid = r.get('_verification_correlation_id')\n"
        "    assert cid\n"
        "    buf = io.StringIO()\n"
        "    with contextlib.redirect_stdout(buf):\n"
        "        cs.emit({'status': 'context_ready', 'context': 'synthetic context body',\n"
        "                 '_verification_correlation_id': cid})\n"
        "    assert 'hookSpecificOutput' in buf.getvalue()\n"
        "finally:\n"
        "    s.close()\n"
    )
    child_env = dict(os.environ)
    for k in ("PYTHONPATH", "NODE_OPTIONS"):
        child_env.pop(k, None)
    child_env["PYTHONDONTWRITEBYTECODE"] = "1"
    child_env["PYTHONNOUSERSITE"] = "1"
    child_env["ISO_EXPLICIT_DB"] = str(env.iso_path)
    child_env["ISO_REPO"] = env.repo
    # VOYAGER_DB stays pointed at the decoy default DB on purpose

    decoy_before = _snapshot(env.decoy, env.decoy_path)
    proc = subprocess.run([sys.executable, "-B", "-c", code],
                          env=child_env, cwd=env.repo,
                          capture_output=True, text=True, timeout=90,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert proc.returncode == 0, (proc.stdout[-500:], proc.stderr[-1500:])
    assert _snapshot(env.decoy, env.decoy_path) == decoy_before
    assert any(r[0] == vh.HOOK_TRIGGERED and r[2] == "child-proc-sess"
               for r in _ev_rows(env.iso))
    assert any(r[0] == vh.CONTEXT_EMITTED for r in _ev_rows(env.iso))
