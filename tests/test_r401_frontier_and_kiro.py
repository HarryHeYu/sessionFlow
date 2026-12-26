"""R40.1 batch-3 red-first tests: Kiro receiver, per-receiver frontier, pending identity."""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
from io import StringIO
from pathlib import Path

import pytest

from voyager.cli import main
from voyager.store import Store


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for sub in ("home", "appdata", "localappdata", "tmp", "voyager-home", "logs"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOMEDRIVE", str(home)[:2])
    monkeypatch.setenv("HOMEPATH", str(home)[2:])
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv("TMP", str(tmp_path / "tmp"))
    monkeypatch.setenv("TEMP", str(tmp_path / "tmp"))
    monkeypatch.setenv("VOYAGER_HOME", str(tmp_path / "voyager-home"))
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")
    monkeypatch.setenv("VOYAGER_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("VOYAGER_DB", str(tmp_path / "voyager.db"))
    return tmp_path


REPO = "E:/proj/r401-frontier"


def _put_session(s: Store, root: Path, provider: str, native: str,
                 tag: str, start: int, count: int, base_ts: float = 1000.0,
                 repo: str = REPO) -> str:
    sid = f"{provider}:{native}"
    src = root / f"{provider}-{native}.jsonl"
    if not src.exists():
        src.write_text("{}\n", encoding="utf-8")
    evs = [{"sid": sid, "ts": base_ts + i, "seq": i, "kind": "user",
            "role": "user", "content": f"{tag}-ev-{i + 1:03d} payload body"}
           for i in range(start, start + count)]
    s.replace_session(
        {"id": sid, "provider": provider, "native_session_id": native,
         "title": tag, "started_at": base_ts, "updated_at": base_ts + start + count,
         "cwd": repo, "repo_root": repo, "message_count": count,
         "tool_count": 0, "can_resume": False, "can_fork": False,
         "resume_cmd": None, "metadata": {}, "raw_metadata": {}},
        evs, provider, src)
    return sid


def _seed_claude_thread(root: Path, upto: int = 70) -> tuple:
    db = root / "voyager.db"
    s = Store(db)
    _put_session(s, root, "claude", "c1", "claude", 0, upto)
    tid = s.thread_create(repo_root=REPO, title="frontier task")
    s.thread_attach(tid, "claude:c1")
    s.close()
    return db, tid


def _grow_claude(root: Path, from_idx: int, upto: int) -> None:
    s = Store(root / "voyager.db")
    n = upto - from_idx
    sid = "claude:c1"
    for i in range(from_idx, upto):
        s.con.execute(
            "INSERT INTO events(sid, ts, seq, kind, role, content) VALUES(?,?,?,?,?,?)",
            (sid, 1000.0 + i, i, "user", "user", f"claude-ev-{i + 1:03d} payload body"))
    s.con.execute("UPDATE sessions SET updated_at=?, message_count=? WHERE id=?",
                  (1000.0 + upto, upto, sid))
    s.con.commit()
    s.close()


# -- 1. Kiro real global agent profile receiver -------------------------------


def test_kiro_integrate_install_status_uninstall_and_health(isolated_env):
    home = Path(os.environ["HOME"])
    out = StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(StringIO()):
        rc = main(["integrate", "install", "kiro", "--home", str(home), "--json"])
    assert rc == 0, out.getvalue()
    payload = json.loads(out.getvalue())
    assert payload.get("status") == "installed", payload

    agent_file = home / ".kiro" / "agents" / "voyager.json"
    assert agent_file.is_file(), "expected global Kiro CLI v2 agent profile"
    cfg = json.loads(agent_file.read_text(encoding="utf-8"))
    spawn = cfg["hooks"]["agentSpawn"]
    assert isinstance(spawn, list) and spawn
    assert all(isinstance(h, dict) and "kiro_session_start.py" in h.get("command", "")
               for h in spawn)
    # No bash .sh dependency for the CLI agentSpawn hook.
    assert ".sh" not in spawn[0]["command"]

    st_out = StringIO()
    with contextlib.redirect_stdout(st_out), contextlib.redirect_stderr(StringIO()):
        rc_s = main(["integrate", "status", "kiro", "--home", str(home), "--json"])
    assert rc_s == 0
    st = json.loads(st_out.getvalue())[0]
    assert st["hook"]["registered"] is True, st
    assert st["startup_status"] == "H"

    from voyager.health_chain import compute_chain
    ch = compute_chain("kiro", st, home=home, db_path=isolated_env / "voyager.db")
    assert ch["configured"]["ok"] is True, ch

    with contextlib.redirect_stdout(StringIO()), contextlib.redirect_stderr(StringIO()):
        rc_u = main(["integrate", "uninstall", "kiro", "--home", str(home), "--json"])
    assert rc_u == 0
    st_out2 = StringIO()
    with contextlib.redirect_stdout(st_out2), contextlib.redirect_stderr(StringIO()):
        main(["integrate", "status", "kiro", "--home", str(home), "--json"])
    st2 = json.loads(st_out2.getvalue())[0]
    assert not st2["hook"]["registered"], st2
    assert st2["startup_status"] != "H"


def test_kiro_agent_profile_passes_official_cli_validate(isolated_env):
    if not shutil.which("kiro-cli"):
        pytest.skip("kiro-cli not installed on this machine")
    from voyager.integrations.kiro import KiroIntegration
    home = Path(os.environ["HOME"])
    k = KiroIntegration(home=home)
    r = k.install_receivers()
    assert r["status"] == "installed", r
    vf = k.cli_agent_file
    # kiro-cli resolves its home dir before reading --path and rejects an
    # isolated HOME on this host ("home directory not found").  `--path` is a
    # read-only validation of our generated E:-drive file; run with the normal
    # user env to get the official schema verdict without touching real config.
    env = dict(os.environ)
    for key in ("HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
                "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
        env.pop(key, None)
    v = subprocess.run(["kiro-cli", "agent", "validate", "--path", str(vf)],
                       capture_output=True, text=True, timeout=30,
                       creationflags=0x08000000, env=env)
    combined = (v.stdout or "") + (v.stderr or "")
    assert v.returncode == 0 and "Error:" not in combined, combined


# -- 2. Receiver-independent frontier (Claude 100 / Codex 70 / Grok 30 / AGY 0) --


def test_receiver_independent_frontiers_counterexample(isolated_env):
    from voyager import receiver_state as rs

    root = isolated_env
    db, tid = _seed_claude_thread(root, upto=30)
    s = Store(db)
    # Stage 1: Grok receives 1..30 (hook emits context -> frontier advances).
    r_grok0 = s and __import__("voyager.startup", fromlist=["startup_continuity"]).startup_continuity(
        provider="grok", native_session_id="g1", cwd=REPO, store=s)
    assert r_grok0.context and "claude-ev-030" in r_grok0.context
    assert "claude-ev-031" not in r_grok0.context

    # Stage 2: grow to 70, Codex receives 1..70.
    s.close()
    _grow_claude(root, 30, 70)
    s = Store(db)
    r_cod0 = __import__("voyager.startup", fromlist=["startup_continuity"]).startup_continuity(
        provider="codex", native_session_id="codex1", cwd=REPO, store=s)
    assert r_cod0.context and "claude-ev-070" in r_cod0.context

    # Stage 3: grow to 100, Claude receives 1..100.
    s.close()
    _grow_claude(root, 70, 100)
    s = Store(db)
    r_cl0 = __import__("voyager.startup", fromlist=["startup_continuity"]).startup_continuity(
        provider="claude", native_session_id="c1", cwd=REPO, store=s)
    assert r_cl0.context and "claude-ev-001" in r_cl0.context and "claude-ev-100" in r_cl0.context

    # R40.2/C1: frontier is scoped to each native session, not just provider.
    d_cl = rs.compute_receiver_delivery(s, tid, "claude", native_session_id="c1")
    d_cod = rs.compute_receiver_delivery(s, tid, "codex", native_session_id="codex1")
    d_gk = rs.compute_receiver_delivery(s, tid, "grok", native_session_id="g1")
    d_agy = rs.compute_receiver_delivery(s, tid, "antigravity")
    # A different native session of the same provider must not inherit c1's frontier.
    assert rs.compute_receiver_delivery(s, tid, "claude", native_session_id="c9")["mode"] == "full"

    assert d_cl["mode"] == "already_delivered", d_cl["mode"]
    assert d_cl["context"] is None or "claude-ev-001" not in d_cl["context"]

    assert d_cod["mode"] == "delta", d_cod
    assert "claude-ev-071" in d_cod["context"] and "claude-ev-100" in d_cod["context"]
    assert "claude-ev-070 " not in d_cod["context"] and "claude-ev-070\n" not in d_cod["context"]
    assert "claude-ev-070 payload" not in d_cod["context"]

    assert d_gk["mode"] == "delta", d_gk
    assert "claude-ev-031" in d_gk["context"] and "claude-ev-100" in d_gk["context"]
    assert "claude-ev-030 payload" not in d_gk["context"]

    assert d_agy["mode"] == "full", d_agy
    assert "claude-ev-001" in d_agy["context"] and "claude-ev-100" in d_agy["context"]

    # Independent delivery marking: Grok receiving delta advances ONLY Grok's frontier.
    rs.mark_receiver_delivered(s, tid, "grok", channel="hook", native_session_id="g1")
    assert rs.get_receiver_record(s, tid, "grok", native_session_id="g1")["delivered_frontier"] is not None
    d_cod_after = rs.compute_receiver_delivery(s, tid, "codex", native_session_id="codex1")
    assert d_cod_after["mode"] == "delta" and "claude-ev-071" in d_cod_after["context"]
    d_agy_after = rs.compute_receiver_delivery(s, tid, "antigravity")
    assert d_agy_after["mode"] == "full"

    # Explicit delivery state separation fields.
    rec = rs.get_receiver_record(s, tid, "grok", native_session_id="g1")
    assert rec["model_consumption"] == "unknown"
    assert rec.get("delivered_frontier") is not None
    s.close()


def test_switch_a_b_a_hook_receiver_gets_only_delta_not_redump(isolated_env, monkeypatch):
    root = isolated_env
    db, tid = _seed_claude_thread(root, upto=50)
    s = Store(db)
    # Claude worked 1..50 and received context at session start.
    from voyager.startup import startup_continuity
    r0 = startup_continuity(provider="claude", native_session_id="c1", cwd=REPO, store=s)
    assert r0.context and "claude-ev-001" in r0.context

    # Prepare a switch to Cursor via hook (pretend cursor hook is installed in isolated home).
    from voyager.integrations.cursor import CursorIntegration
    CursorIntegration(home=Path(os.environ["HOME"])).install()
    from voyager.continuity import handoff_thread
    r1 = handoff_thread(store=s, thread=tid, target="cursor", mode="bundle",
                        requested_action="bundle",
                        bundles_dir=str(root / "bundles"), will_launch=False)
    assert r1.get("delivery_strategy") == "hook_inject", r1
    # Hook prepared but NOT yet emitted -> delivered frontier for cursor not advanced by prepare alone.
    from voyager import receiver_state as rs
    assert rs.get_receiver_record(s, tid, "cursor").get("pending_delivery") is True

    # Cursor hook fires -> gets full context, then Cursor works 1..8 (new events).
    r_cur = startup_continuity(provider="cursor", native_session_id="cur1", cwd=REPO, store=s)
    assert r_cur.context and "claude-ev-050" in r_cur.context
    cur_sid = _put_session(s, root, "cursor", "cur1", "cursor", 0, 8,
                           base_ts=__import__("time").time() - 10.0)
    from voyager.auto import resolve_pending_attaches
    resolve_pending_attaches(s)
    assert cur_sid in s.thread_member_ids(tid), "cursor session should auto-attach via pending identity"
    s.pending_mark_open_resolved(tid, "cursor", native_session_id="cur1")

    # Switch back to Claude (A -> B -> A reverse continuation). Claude already
    # received 1..50, so hook delivery must emit ONLY Cursor's new events.
    # Force the hook path by monkeypatching find_launcher to None for claude.
    from voyager.integrations.claude import ClaudeIntegration
    ClaudeIntegration(home=Path(os.environ["HOME"])).install()
    import voyager.target_delivery as td
    monkeypatch.setattr(td, "find_launcher", lambda profile: None)
    monkeypatch.setattr(td.shutil, "which", lambda name: None)
    r_back = handoff_thread(store=s, thread=tid, target="claude", mode="bundle",
                            requested_action="bundle",
                            bundles_dir=str(root / "bundles"), will_launch=False)
    assert r_back.get("delivery_channel") == "hook", r_back
    assert r_back.get("delivery_strategy") == "hook_inject", r_back
    r_cl_hook = startup_continuity(provider="claude", native_session_id="c3", cwd=REPO, store=s)
    assert r_cl_hook.context, "a NEW Claude native session must receive full history"
    assert "cursor-ev-008" in r_cl_hook.context, "must contain Cursor's new events"
    # R40.2/C1: c3 is a different native session from c1; inheriting c1's
    # frontier would silently omit 1..50.  Safe repeat is required.
    assert "claude-ev-010 payload" in r_cl_hook.context
    assert r_cl_hook.context_source == "fresh_compile", r_cl_hook.context_source
    # R40-Final/D: repeating the same native session re-serves context (no
    # proof prior context survived compaction/restart); pure delta computation
    # below still reports already_delivered for the data frontier.
    r_cl_again = startup_continuity(provider="claude", native_session_id="c3", cwd=REPO, store=s)
    assert r_cl_again.context and "claude-ev-001" in r_cl_again.context

    # This native session's independent frontier now covers everything in the thread.
    from voyager import receiver_state as rs
    assert rs.compute_receiver_delivery(s, tid, "claude", native_session_id="c3")["mode"] == "already_delivered"
    s.close()


def test_inline_argv_launch_then_hook_does_not_double_inject(isolated_env, monkeypatch):
    root = isolated_env
    db, tid = _seed_claude_thread(root, upto=20)
    s = Store(db)
    import voyager.target_delivery as td
    monkeypatch.setattr(td, "find_launcher", lambda profile: "/fake/bin/claude")
    from voyager.continuity import handoff_thread
    res = handoff_thread(store=s, thread=tid, target="claude", mode="bundle",
                         requested_action="bundle",
                         bundles_dir=str(root / "bundles"), will_launch=True)
    assert res.get("delivery_channel") == "argv", res
    prealloc = res.get("native_session_id")
    assert prealloc and "--session-id" in res["argv"]
    assert "--append-system-prompt" in res["argv"]

    # The preallocated session's own SessionStart hook fires (and session is now indexed).
    _put_session(s, root, "claude", prealloc, "claude-target", 0, 1, base_ts=9000.0)
    s.thread_attach(tid, f"claude:{prealloc}")
    from voyager.startup import startup_continuity
    hr = startup_continuity(provider="claude", native_session_id=prealloc, cwd=REPO, store=s)
    assert hr.context is None, "inline argv already delivered context to this session"
    assert hr.context_source == "already_delivered_argv"
    s.close()


def test_unrelated_session_does_not_clobber_or_wipe_handoff_pending(isolated_env):
    root = isolated_env
    db, tid = _seed_claude_thread(root, upto=5)
    s = Store(db)
    s.pending_record(tid, "claude", native_session_id="uuid-A2",
                     source_provider="codex", source_session="codex:srcB",
                     goal="keep-goal", note="handoff continuation: bundle.md")
    # Unrelated new claude session A3 starts in the same repo and is not indexed yet.
    from voyager.startup import startup_continuity
    startup_continuity(provider="claude", native_session_id="uuid-A3", cwd=REPO, store=s)
    # R41/C4 changed one thing here and must change nothing else: A3 now gets a
    # pending slot of its own, because a single (thread_id, provider) row let a
    # second window of the same provider silently drop out of the WorkThread.
    # A2's handoff must be exactly as intact as it was when A3 was not recorded.
    rows = {r["native_session_id"]: dict(r) for r in
            s.pending_open(thread_id=tid, provider="claude")}
    assert set(rows) == {"uuid-A2", "uuid-A3"}, rows
    row = rows["uuid-A2"]
    assert row["source_provider"] == "codex" and row["source_session"] == "codex:srcB"
    assert row["goal"] == "keep-goal"
    assert row["note"] == "handoff continuation: bundle.md"
    a2_rid = row["rid"]
    # A3 is NOT the handoff target: nothing of A2's may bleed into its slot.
    a3 = rows["uuid-A3"]
    assert a3["source_provider"] is None and a3["source_session"] is None, a3
    assert a3["note"] != "handoff continuation: bundle.md", a3

    # A2's own session starts: attaching A2 resolves ONLY A2's matching pending,
    # and explicit native_session_id keeps source metadata intact until resolution.
    _put_session(s, root, "claude", "uuid-A2", "targetA2", 0, 2, base_ts=7000.0)
    s.thread_attach(tid, "claude:uuid-A2")
    s.pending_mark_open_resolved(tid, "claude", native_session_id="uuid-A2")
    left = s.pending_open(thread_id=tid, provider="claude")
    assert [r["native_session_id"] for r in left] == ["uuid-A3"], [dict(r) for r in left]
    done = dict(s.pending_get_by_rowid(a2_rid))
    assert done["status"] == "resolved"
    assert done["resolved_sid"] == "claude:uuid-A2"
    assert done["source_provider"] == "codex"
    # The legacy single-row view still reports A2's group faithfully.
    legacy = s.q("SELECT * FROM thread_pending WHERE thread_id=? AND provider='claude'", (tid,))
    assert len(legacy) == 1
    assert legacy[0]["native_session_id"] == "uuid-A3" and legacy[0]["status"] == "open"

    # A3's own session attaches once indexed -- the reason its slot exists.
    _put_session(s, root, "claude", "uuid-A3", "targetA3", 0, 1, base_ts=8000.0)
    from voyager.auto import resolve_pending_attaches
    resolve_pending_attaches(s)
    assert s.attached_to_thread(tid, "claude:uuid-A3")
    assert not s.pending_open(thread_id=tid, provider="claude")
    s.close()
