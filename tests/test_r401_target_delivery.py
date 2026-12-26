"""R40.1 red-first tests: actual cross-agent target delivery & session binding.

Every test runs against isolated HOME / APPDATA / VOYAGER_HOME directories under
pytest tmp_path and never launches a model session or a GUI process.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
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
    return tmp_path


def _seed_thread(root: Path, src_provider: str = "claude") -> tuple:
    db = root / "voyager.db"
    s = Store(db)
    src = root / f"{src_provider}-src.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    sid = f"{src_provider}:src0"
    s.replace_session(
        {
            "id": sid, "provider": src_provider, "native_session_id": "src0",
            "title": "r40.1 task", "started_at": 1000.0, "updated_at": 2000.0,
            "cwd": "E:/proj/demo", "repo_root": "E:/proj/demo",
            "message_count": 2, "tool_count": 0, "can_resume": False,
            "can_fork": False, "resume_cmd": None, "metadata": {},
            "raw_metadata": {},
        },
        [{"sid": sid, "ts": 1000.0, "seq": 0, "kind": "user",
          "content": "implement feature X and keep tests green"}],
        src_provider, src,
    )
    tid = s.thread_create(repo_root="E:/proj/demo", title="r40.1 task")
    s.thread_attach(tid, sid)
    s.close()
    return db, tid, sid


# -- 1. Windows .cmd newline truncation root cause --------------------------

def test_bundle_prompt_argv_has_no_newline_and_keeps_path(tmp_path):
    from voyager.continuity import bundle_command

    bundle = tmp_path / "bundles" / "handoff test.md"
    for target in ("claude", "codex"):
        argv = bundle_command(target, bundle)
        assert argv is not None
        for part in argv:
            assert "\n" not in part and "\r" not in part, (
                "batch shims (.cmd) truncate arguments at the first newline"
            )
        joined = " ".join(argv[1:])
        assert str(bundle.resolve()).replace("\\", "/") in joined or \
            str(bundle.resolve()) in joined


@pytest.mark.skipif(sys.platform != "win32", reason="Windows batch shim behaviour")
def test_cmd_shim_forwards_full_bundle_prompt(tmp_path):
    from voyager.continuity import bundle_command

    script = tmp_path / "dump_argv.py"
    out_file = tmp_path / "argv.json"
    script.write_text(
        "import json, pathlib, sys\n"
        "pathlib.Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:]), encoding='utf-8')\n",
        encoding="utf-8",
    )
    cmd = tmp_path / "fake-claude.cmd"
    cmd.write_text(
        f'@echo off\r\n"{sys.executable}" "{script}" "{out_file}" %*\r\n',
        encoding="utf-8",
    )
    bundle = tmp_path / "bundles" / "handoff-claude-abc.md"
    bundle.parent.mkdir(parents=True, exist_ok=True)
    bundle.write_text("context", encoding="utf-8")

    argv = bundle_command("claude", bundle)
    full = [str(cmd)] + argv[1:]
    proc = subprocess.run(full, capture_output=True, timeout=20)
    assert proc.returncode == 0, proc.stderr
    received = json.loads(out_file.read_text(encoding="utf-8"))
    received_text = " ".join(received)
    assert bundle.name in received_text, (
        f"bundle path was truncated away by cmd.exe shim: {received}"
    )


# -- 2. Real integration installers (no stub lying) --------------------------

def test_antigravity_integration_real_install_verify_remove(isolated_env):
    from voyager.integrations.antigravity import AntigravityIntegration

    home = Path(os.environ["HOME"])
    cfg_path = home / ".gemini" / "config" / "hooks.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps({
        "user-lint": {"SessionStart": [{"type": "command", "command": "echo lint"}]}
    }), encoding="utf-8")

    ant = AntigravityIntegration(home=home)
    res = ant.install()
    assert res["status"] == "installed"
    assert ant.verify()["verified"] is True

    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert "user-lint" in cfg, "user's own hook group must survive"
    voy = cfg.get("voyager")
    assert isinstance(voy, dict) and voy.get("enabled", True) is not False
    handlers = voy.get("SessionStart")
    assert isinstance(handlers, list) and handlers
    # Official SessionStart structure is FLAT handler objects directly.
    assert any("antigravity_session_start.py" in str(h.get("command", ""))
               for h in handlers if isinstance(h, dict))

    # Idempotent re-install must not duplicate or clobber user hooks.
    ant.install()
    cfg2 = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert "user-lint" in cfg2
    assert len([k for k in cfg2 if k == "voyager"]) == 1

    rem = ant.remove()
    assert rem["status"] == "removed"
    cfg3 = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert "voyager" not in cfg3
    assert "user-lint" in cfg3
    assert ant.verify()["verified"] is False


def test_zcode_integration_real_install_verify_remove(isolated_env):
    from voyager.integrations.zcode import ZCodeIntegration

    home = Path(os.environ["HOME"])
    cfg_path = home / ".zcode" / "cli" / "config.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps({
        "theme": "dark",
        "hooks": {"enabled": True, "events": {
            "PostToolUse": [{"command": "echo existing"}]
        }},
    }), encoding="utf-8")

    zc = ZCodeIntegration(home=home)
    res = zc.install()
    assert res["status"] == "installed"
    assert zc.verify()["verified"] is True

    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert cfg["theme"] == "dark"
    assert cfg["hooks"]["enabled"] is True
    assert "PostToolUse" in cfg["hooks"]["events"]
    ss = cfg["hooks"]["events"]["SessionStart"]
    flat = json.dumps(ss)
    assert "zcode_session_start.py" in flat

    zc.install()
    cfg2 = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert json.dumps(cfg2["hooks"]["events"]["SessionStart"]).count(
        "zcode_session_start.py") == 1

    zc.remove()
    cfg3 = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert "zcode_session_start.py" not in json.dumps(
        cfg3.get("hooks", {}).get("events", {}))
    assert "PostToolUse" in cfg3["hooks"]["events"]
    assert zc.verify()["verified"] is False


def test_cursor_integration_roundtrip(isolated_env, monkeypatch):
    from voyager.integrations.cursor import CursorIntegration

    home = Path(os.environ["HOME"])
    monkeypatch.chdir(isolated_env)
    cur = CursorIntegration(home=home)
    assert cur.install()["status"] == "installed"
    assert cur.verify()["verified"] is True, "install -> verify must agree"
    # Must not write a stray project file into cwd as a side effect of verify.
    assert cur.remove()["status"] == "removed"
    assert cur.verify()["verified"] is False
    cfg = json.loads(cur.global_settings.read_text(encoding="utf-8"))
    assert not [h for h in cfg["hooks"]["sessionStart"]
                if "cursor_session_start.py" in str(h)]


# -- 3. Antigravity persistent cross-turn injection --------------------------

def test_antigravity_emit_uses_persistent_system_message(capsys):
    from voyager.integrations import antigravity_session_start as ag

    ag.emit({"status": "context_ready", "context": "format: tiered-v1\npersistent"})
    out = json.loads(capsys.readouterr().out)
    step = out["injectSteps"][0]
    assert "ephemeralMessage" not in step, (
        "ephemeralMessage is dropped after the current turn (agy hooks.md)"
    )
    assert step["systemMessage"]["systemMessage"].startswith("format: tiered-v1")


# -- 4. Exact pending resolution ---------------------------------------------

def test_pending_mark_open_resolved_prefers_exact_native_id(isolated_env):
    db, tid, _ = _seed_thread(isolated_env)
    s = Store(db)
    # Two codex sessions in the same WorkThread; pending names the new one.
    s.con.execute(
        "INSERT INTO thread_sessions(thread_id, session_id) VALUES(?, ?)",
        (tid, "codex:zzz-new"))
    s.con.execute(
        "INSERT INTO thread_sessions(thread_id, session_id) VALUES(?, ?)",
        (tid, "codex:aaa-old"))
    s.con.commit()
    s.pending_record(tid, "codex", native_session_id="zzz-new")
    s.pending_mark_open_resolved(tid, "codex")
    row = s.q("SELECT resolved_sid FROM thread_pending "
              "WHERE thread_id=? AND provider='codex'", (tid,))[0]
    assert row["resolved_sid"] == "codex:zzz-new"
    s.close()


# -- 5. Unified switch/continue across hook/plugin targets --------------------

def test_switch_antigravity_intent_is_not_hard_rejected(isolated_env):
    from voyager.integrations.antigravity import AntigravityIntegration

    AntigravityIntegration(home=Path(os.environ["HOME"])).install()
    db, tid, _ = _seed_thread(isolated_env)
    for argv in (
        ["switch", "antigravity", "--thread", tid, "--no-launch", "--json"],
        ["switch", "--intent", "切换到 Antigravity", "--thread", tid,
         "--no-launch", "--json"],
    ):
        from io import StringIO
        import contextlib
        buf = StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(StringIO()):
            rc = main(["--db", str(db)] + argv)
        payload = json.loads(buf.getvalue())
        assert rc == 0, payload
        assert payload.get("error") is None
        assert payload.get("context_prepared") is True
        assert payload.get("delivery_channel") in ("hook", "argv", "plugin")


def test_continue_cursor_completes_via_hook_without_manual_paste(isolated_env):
    import contextlib
    from io import StringIO

    from voyager.integrations.cursor import CursorIntegration

    # One-time explicit install (equivalent to `voyager integrate install cursor`).
    CursorIntegration(home=Path(os.environ["HOME"])).install()

    db, tid, _ = _seed_thread(isolated_env)
    buf = StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(StringIO()):
        rc = main(["--db", str(db), "continue", "--intent", "切换到 Cursor",
                   "--thread", tid, "--no-launch", "--json"])
    payload = json.loads(buf.getvalue())
    assert rc == 0, payload
    assert payload.get("context_prepared") is True
    assert payload.get("delivery_channel") == "hook"
    assert payload.get("delivery_strategy") == "hook_inject"
    assert payload.get("receiver_ready") is True
    assert payload.get("host_open_required") is True
    # A hook-delivered handoff is NOT "paste the bundle manually".
    assert payload.get("delivery_strategy") != "manual_bundle"


def test_switch_cursor_human_mode_exits_zero_and_explains_hook(isolated_env):
    import contextlib
    from io import StringIO

    from voyager.integrations.cursor import CursorIntegration

    home = Path(os.environ["HOME"])
    CursorIntegration(home=home).install()
    db, tid, _ = _seed_thread(isolated_env)
    out = StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(StringIO()):
        rc = main(["--db", str(db), "switch", "cursor", "--thread", tid,
                   "--no-launch"])
    text = out.getvalue()
    assert rc == 0, text
    assert "hook_inject" in text or "hook" in text.lower()
    assert "paste" not in text.lower()


def test_switch_cursor_without_hook_reports_not_ready_honestly(isolated_env):
    import contextlib
    from io import StringIO

    db, tid, _ = _seed_thread(isolated_env)
    buf = StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(StringIO()):
        rc = main(["--db", str(db), "switch", "cursor", "--thread", tid,
                   "--no-launch", "--json"])
    payload = json.loads(buf.getvalue())
    # Target is known (no BAD_ARGUMENT exit 2), context is prepared, but hook
    # receiver is not installed yet -> never claim automatic delivery succeeded.
    assert payload.get("error_code") != "BAD_ARGUMENT"
    assert payload.get("context_prepared") is True
    assert payload.get("receiver_ready") is False
    assert payload.get("delivery_strategy") != "hook_inject"
    assert rc == 1, payload


# -- 6. Grok process-level isolation & Claude preallocated identity ----------

def test_grok_launch_uses_process_rules_and_session_id(isolated_env):
    from voyager.continuity import handoff_thread

    db, tid, _ = _seed_thread(isolated_env, src_provider="claude")
    home = Path(os.environ["HOME"])
    global_rules = home / ".grok" / "rules" / "voyager-continuation.md"

    s = Store(db)
    res = handoff_thread(store=s, thread=tid, target="grok",
                         bundles_dir=str(isolated_env / "bundles"),
                         will_launch=True)
    s.close()

    assert res.get("argv"), res
    argv = res["argv"]
    assert "--session-id" in argv and "--rules" in argv
    sid = argv[argv.index("--session-id") + 1]
    assert len(sid) == 36  # UUID
    rules_text = argv[argv.index("--rules") + 1]
    assert "\n" not in rules_text and "\r" not in rules_text
    assert not global_rules.exists(), (
        "switch launch must not write global ~/.grok/rules (cross-project pollution)"
    )

    s = Store(db)
    prow = s.q("SELECT native_session_id FROM thread_pending "
               "WHERE thread_id=? AND provider='grok'", (tid,))[0]
    s.close()
    assert prow["native_session_id"] == sid
    assert res.get("native_session_id") == sid


def test_claude_launch_preallocates_session_id(isolated_env, monkeypatch):
    from voyager.continuity import handoff_thread
    from voyager import target_delivery as td

    # R40-Final/C: positive preallocation test uses a direct .exe launcher,
    # isolated from the host's unsafe claude.CMD batch shim.
    monkeypatch.setattr(td, "find_launcher",
                        lambda profile: str(isolated_env / "claude.exe")
                        if profile.get("argv_style") else None)

    db, tid, _ = _seed_thread(isolated_env, src_provider="codex")
    # codex session row for source provider label in thread members
    s = Store(db)
    src = isolated_env / "codex-src.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    s.replace_session(
        {"id": "codex:csrc", "provider": "codex", "native_session_id": "csrc",
         "title": "src", "started_at": 1000.0, "updated_at": 2100.0,
         "cwd": "E:/proj/demo", "repo_root": "E:/proj/demo",
         "message_count": 1, "tool_count": 0, "can_resume": False,
         "can_fork": False, "resume_cmd": None, "metadata": {}, "raw_metadata": {}},
        [{"sid": "codex:csrc", "ts": 1000.0, "seq": 0, "kind": "user",
          "content": "codex task step"}], "codex", src)
    s.thread_attach(tid, "codex:csrc")
    res = handoff_thread(store=s, thread=tid, target="claude",
                         bundles_dir=str(isolated_env / "bundles"),
                         will_launch=True)
    assert res.get("argv"), res
    argv = res["argv"]
    assert "--session-id" in argv
    sid = argv[argv.index("--session-id") + 1]
    assert len(sid) == 36
    assert all("\n" not in p and "\r" not in p for p in argv)
    prow = s.q("SELECT native_session_id FROM thread_pending "
               "WHERE thread_id=? AND provider='claude'", (tid,))[0]
    assert prow["native_session_id"] == sid
    assert res.get("native_session_id") == sid
    s.close()


# -- 7. Target profile registry covers all providers -------------------------

def test_target_profiles_cover_all_capability_providers():
    from voyager.capability_matrix import PROVIDERS
    from voyager.target_delivery import TARGET_PROFILES

    assert set(PROVIDERS) <= set(TARGET_PROFILES)
