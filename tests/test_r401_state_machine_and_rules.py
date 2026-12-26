"""R40.1 Phase G/I/J: switch state machine, pending identity, Grok rules scope."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from voyager import cli
from voyager.cli import main
from voyager.store import Store


@pytest.fixture()
def iso(tmp_path, monkeypatch):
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


REPO_A = "E:/proj/r401-sm-a"
REPO_B = "E:/proj/r401-sm-b"


def _put_session(s: Store, root: Path, provider: str, native: str,
                 tag: str, start: int, count: int,
                 base_ts: float | None = None, repo: str = REPO_A) -> str:
    sid = f"{provider}:{native}"
    src = root / f"{provider}-{native}.jsonl"
    if not src.exists():
        src.write_text("{}\n", encoding="utf-8")
    ts = base_ts if base_ts is not None else time.time() - 100
    evs = [{"sid": sid, "ts": ts + i, "seq": i, "kind": "user", "role": "user",
            "content": f"{tag}-ev-{i + 1:03d} payload body"}
           for i in range(start, start + count)]
    s.replace_session(
        {"id": sid, "provider": provider, "native_session_id": native,
         "title": tag, "started_at": ts, "updated_at": ts + start + count,
         "cwd": repo, "repo_root": repo, "message_count": count,
         "tool_count": 0, "can_resume": False, "can_fork": False,
         "resume_cmd": None, "metadata": {}, "raw_metadata": {}},
        evs, provider, src)
    return sid


def _seed(root: Path, repo: str = REPO_A, count: int = 5) -> tuple:
    s = Store(root / "voyager.db")
    sid = _put_session(s, root, "claude", "c1", "claude", 0, count, repo=repo)
    tid = s.thread_create(repo_root=repo, title="state machine task")
    s.thread_attach(tid, sid)
    s.close()
    return tid


def test_a_b_c_a_four_hop_delivery_chain(iso, monkeypatch):
    """A(Claude argv) -> B(Cursor hook) -> C(OpenCode plugin) -> A(Claude hook)."""
    from voyager import receiver_state as rs
    from voyager.startup import startup_continuity
    from voyager.continuity import handoff_thread
    from voyager.integrations.cursor import CursorIntegration
    from voyager.integrations.opencode_plugin import install_opencode_plugin, publish_opencode_delivery
    from voyager import target_delivery as td

    tid = _seed(iso)
    s = Store(iso / "voyager.db")
    startup_continuity(provider="claude", native_session_id="c1", cwd=REPO_A, store=s)
    assert rs.get_receiver_record(s, tid, "claude", native_session_id="c1")["delivered_frontier"] is not None

    # Hop 1: Claude -> Cursor via hook_inject (B receives full 1..5).
    CursorIntegration(home=Path(os.environ["HOME"])).install()
    r1 = handoff_thread(store=s, thread=tid, target="cursor", mode="bundle",
                        requested_action="bundle",
                        bundles_dir=str(iso / "bundles"), will_launch=False)
    assert r1["delivery_strategy"] == "hook_inject"
    rb = startup_continuity(provider="cursor", native_session_id="cur1",
                            cwd=REPO_A, store=s)
    assert rb.context and "claude-ev-005" in rb.context
    # Cursor produces 3 new events.
    _put_session(s, iso, "cursor", "cur1", "cursor", 0, 3, repo=REPO_A)
    s.thread_attach(tid, "cursor:cur1")
    s.pending_mark_open_resolved(tid, "cursor", native_session_id="cur1")

    # Hop 2: Cursor -> OpenCode via plugin_context_inject (C receives full 1..5 + cursor 1..3).
    install_opencode_plugin(config_dir=Path(os.environ["HOME"]) / ".config" / "opencode")
    r2 = handoff_thread(store=s, thread=tid, target="opencode", mode="bundle",
                        requested_action="bundle",
                        bundles_dir=str(iso / "bundles"), will_launch=False)
    assert r2["delivery_strategy"] == "plugin_context_inject", r2
    oc_dir = Path(os.environ["VOYAGER_HOME"]) / "opencode-context"
    pub = json.loads((oc_dir / f"{r2['opencode_delivery_id']}.json").read_text(encoding="utf-8"))
    assert "cursor-ev-003" in pub["text"]
    # OpenCode produces 2 new events.
    _put_session(s, iso, "opencode", "oc1", "opencode", 0, 2, repo=REPO_A)
    s.thread_attach(tid, "opencode:oc1")

    # Hop 3: OpenCode -> Claude via hook_inject (the SAME native session c1
    # receives ONLY cursor + opencode events; R40.2/C1 forbids transferring
    # c1's frontier to a different native session).
    from voyager.integrations.claude import ClaudeIntegration
    ClaudeIntegration(home=Path(os.environ["HOME"])).install()
    monkeypatch.setattr(td, "find_launcher", lambda profile: None)
    monkeypatch.setattr(td.shutil, "which", lambda name: None)
    r3 = handoff_thread(store=s, thread=tid, target="claude", mode="bundle",
                        requested_action="bundle",
                        bundles_dir=str(iso / "bundles"), will_launch=False)
    assert r3["delivery_strategy"] == "hook_inject", r3
    ra = startup_continuity(provider="claude", native_session_id="c1",
                            cwd=REPO_A, store=s)
    assert ra.context and ra.context_source == "receiver_delta", ra.context_source
    assert "cursor-ev-003" in ra.context and "opencode-ev-002" in ra.context
    assert "claude-ev-001 payload" not in ra.context
    assert rs.compute_receiver_delivery(s, tid, "claude", native_session_id="c1")["mode"] == "already_delivered"
    # A different Claude native session gets full history (no silent omission).
    r_new = startup_continuity(provider="claude", native_session_id="c2",
                               cwd=REPO_A, store=s)
    assert "claude-ev-001 payload" in (r_new.context or "")
    # Cursor / OpenCode produced their own new events after their delivery,
    # so their independent frontiers correctly show pending deltas.
    assert rs.compute_receiver_delivery(s, tid, "cursor", native_session_id="cur1")["mode"] == "delta"
    # R40.2/C2: OpenCode plugin cache was published but no host ack arrived,
    # so its frontier must remain unset (safe full repeat, not silent omission).
    assert rs.compute_receiver_delivery(s, tid, "opencode", native_session_id="oc1")["mode"] == "full"
    s.close()


def test_same_provider_two_preallocated_sessions_do_not_clobber(iso):
    from voyager.continuity import handoff_thread
    from voyager.startup import startup_continuity
    tid = _seed(iso)
    s = Store(iso / "voyager.db")
    import voyager.target_delivery as td
    orig = td.find_launcher
    td.find_launcher = lambda profile: "/fake/claude" if profile.get("provider") == "claude" else None
    try:
        r1 = handoff_thread(store=s, thread=tid, target="claude", mode="bundle",
                            requested_action="bundle",
                            bundles_dir=str(iso / "bundles"), will_launch=True)
        # First launch takes the lease; simulate launch by releasing explicitly.
        lease = s.thread_lease_get(tid)
        if lease:
            s.thread_lease_release(tid, lease["lease_token"], reason="test-launched")
        r2 = handoff_thread(store=s, thread=tid, target="claude", mode="bundle",
                            requested_action="bundle",
                            bundles_dir=str(iso / "bundles"), will_launch=True)
        assert r1["native_session_id"] != r2["native_session_id"]
        a1, a2 = r1["native_session_id"], r2["native_session_id"]
    finally:
        td.find_launcher = orig
    # R41/C4: one open pending slot per (thread, provider, native session).
    # Both preallocated launches keep their own slot, and a session that is
    # neither gets its own -- where the single-slot row used to be overwritten
    # by the latest id and an unrelated start could not be recorded at all.
    startup_continuity(provider="claude", native_session_id="unrelated-x",
                       cwd=REPO_A, store=s)
    rows = s.pending_open(thread_id=tid, provider="claude")
    assert sorted(r["native_session_id"] for r in rows) == sorted([a1, a2, "unrelated-x"])
    # Resolving a2 closes its row (and only its row).
    s.pending_mark_open_resolved(tid, "claude", native_session_id=a2)
    assert sorted(r["native_session_id"] for r in
                  s.pending_open(thread_id=tid, provider="claude")) == sorted([a1, "unrelated-x"])
    s.close()


def test_ambiguous_multiple_workthreads_write_exit_2(iso, capsys, monkeypatch):
    repo = iso / "repo-a"
    repo.mkdir(parents=True)
    repo_str = str(repo).replace("\\", "/")
    _seed(iso, repo_str, 3)
    s = Store(iso / "voyager.db")
    _put_session(s, iso, "claude", "c2", "other", 0, 2, repo=repo_str)
    t2 = s.thread_create(repo_root=repo_str, title="second active thread")
    s.thread_attach(t2, "claude:c2")
    s.close()
    monkeypatch.chdir(repo)
    rc = main(["--db", str(iso / "voyager.db"),
               "switch", "cursor", "--no-launch", "--json"])
    out = capsys.readouterr().out
    assert rc == 2, out
    assert "ambig" in out.lower() or "multiple" in out.lower(), out


def test_worktree_distinct_repo_root_is_isolated(iso):
    tid_a = _seed(iso, REPO_A, 3)
    s = Store(iso / "voyager.db")
    sid_b = _put_session(s, iso, "codex", "w1", "worktree", 0, 4, repo=REPO_B)
    tid_b = s.thread_create(repo_root=REPO_B, title="worktree task")
    s.thread_attach(tid_b, sid_b)
    assert tid_a != tid_b
    assert s.thread_member_ids(tid_a) == ["claude:c1"]
    assert s.thread_member_ids(tid_b) == [sid_b]
    s.close()


def test_grok_process_rules_no_global_write_and_user_rules_preserved(iso, monkeypatch):
    from voyager.continuity import handoff_thread
    from voyager import target_delivery as td
    tid = _seed(iso)
    s = Store(iso / "voyager.db")
    # User's own global rules file must remain byte-for-byte untouched.
    rules = Path(os.environ["HOME"]) / ".grok" / "rules" / "voyager-continuation.md"
    rules.parent.mkdir(parents=True, exist_ok=True)
    rules.write_text("USER CUSTOM RULES — DO NOT TOUCH\n", encoding="utf-8")
    before = rules.read_bytes()
    fake_exe = iso / "grok-real.exe"
    fake_exe.write_bytes(b"MZ-fake")
    monkeypatch.setattr(td, "resolve_real_grok_binary", lambda: str(fake_exe))
    monkeypatch.setenv("VOYAGER_GROK_REAL_EXE", str(fake_exe))
    r = handoff_thread(store=s, thread=tid, target="grok", mode="bundle",
                       requested_action="bundle",
                       bundles_dir=str(iso / "bundles"), will_launch=True)
    assert r["delivery_channel"] == "argv"
    assert r["rules_scope"] == "process_system_prompt"
    assert "--rules" in r["argv"] and "--session-id" in r["argv"]
    assert r["launcher_executable"] == str(fake_exe)
    assert "\n" not in " ".join(r["argv"])
    assert rules.read_bytes() == before, "process-scoped --rules must not write global rules"
    # Multi-instance: two independent process launches carry distinct session ids.
    lease = s.thread_lease_get(tid)
    if lease:
        s.thread_lease_release(tid, lease["lease_token"], reason="test-launched")
    r2 = handoff_thread(store=s, thread=tid, target="grok", mode="bundle",
                        requested_action="bundle",
                        bundles_dir=str(iso / "bundles"), will_launch=True)
    assert r["native_session_id"] != r2["native_session_id"]
    assert rules.read_bytes() == before
    s.close()


def test_concurrent_handoff_lease_held_and_launch_failure_releases(iso, monkeypatch):
    from voyager.continuity import handoff_thread
    from voyager import target_delivery as td
    # R40-Final/C: lease semantics tested against a direct .exe launcher,
    # isolated from the host's unsafe claude.CMD batch shim.
    monkeypatch.setattr(td, "find_launcher",
                        lambda profile: str(iso / "claude.exe")
                        if profile.get("argv_style") else None)
    tid = _seed(iso)
    s = Store(iso / "voyager.db")
    r1 = handoff_thread(store=s, thread=tid, target="claude", mode="bundle",
                        requested_action="bundle",
                        bundles_dir=str(iso / "bundles"), will_launch=False)
    assert r1.get("argv"), "launcher path holds the lease"
    r2 = handoff_thread(store=s, thread=tid, target="claude", mode="bundle",
                        requested_action="bundle",
                        bundles_dir=str(iso / "bundles"), will_launch=False)
    assert r2.get("error_code") == "LEASE_HELD", r2
    # Simulate the launcher failing: _handoff_launch must release the lease.
    monkeypatch.setattr(cli, "_launch", lambda argv: (_ for _ in ()).throw(OSError("boom")))
    lines = []
    rc = cli._handoff_launch(s, r1, lines)
    assert rc == 1 and "lease released" in " ".join(lines)
    assert s.thread_lease_get(tid) is None
    s.close()


def test_claude_native_jsonl_migration_not_enabled_by_default(iso, monkeypatch):
    """Phase I: no silent write into ~/.claude/projects; adapter still reads it."""
    from voyager.continuity import handoff_thread
    tid = _seed(iso)
    s = Store(iso / "voyager.db")
    r = handoff_thread(store=s, thread=tid, target="claude", mode="bundle",
                       requested_action="bundle",
                       bundles_dir=str(iso / "bundles"), will_launch=False)
    assert r.get("action") == "bundle"
    assert not r.get("migration_loss") and not r.get("native_import")
    claude_projects = Path(os.environ["HOME"]) / ".claude" / "projects"
    assert not claude_projects.exists(), "must not place synthetic native history by default"
    # Isolated readback of a real-format Claude JSONL via the existing adapter.
    from voyager.adapters import claude as claude_adapter
    monkeypatch.setattr(claude_adapter, "PROJECTS_DIR", claude_projects)
    proj = claude_projects / "proj"
    proj.mkdir(parents=True)
    sample = proj / "sess-sample.jsonl"
    sample.write_text(
        json.dumps({"type": "user", "message": {"role": "user", "content": "readback-001"},
                    "timestamp": "2026-12-25T00:00:00Z", "sessionId": "sess-sample"}) + "\n"
        + json.dumps({"type": "assistant", "message": {"role": "assistant", "content": "readback-002"},
                      "timestamp": "2026-12-25T00:00:01Z", "sessionId": "sess-sample"}) + "\n",
        encoding="utf-8")
    adapter = claude_adapter.ClaudeAdapter()
    found = [p for p in adapter.discover() if p.name == "sess-sample.jsonl"]
    assert found, "real Claude adapter must discover the isolated JSONL"
    parsed = adapter.parse(found[0])
    assert parsed and "readback-001" in json.dumps(parsed, ensure_ascii=False)
    s.close()
