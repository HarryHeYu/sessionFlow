"""R40-Final Phase C: Windows .cmd/.bat launcher security boundary.

Untrusted historical text must never reach a cmd.exe batch shim.  The safe
fallback is to refuse the automatic launch and direct the user to --no-launch
plus the bundle/hook channel, or to configure a direct .exe launcher.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from voyager import cli
from voyager.winsubprocess import batch_shim_unsafe


@pytest.mark.skipif(os.name != "nt", reason="Windows .cmd shims only")
def test_batch_shim_guard_rejects_shell_metacharacters():
    cmd = r"C:\Tools\node\claude.cmd"
    for hostile in (
        "historical %PATH% note",
        "!BANG! delayed expansion",
        "evil & echo INJECTED",
        "pipe | findstr x",
        "call (sub) ^caret",
        'quote " and <redir>',
    ):
        assert batch_shim_unsafe([cmd, "--append-system-prompt", hostile]), hostile


@pytest.mark.skipif(os.name != "nt", reason="Windows .cmd shims only")
def test_batch_shim_guard_allows_direct_exe_and_clean_args():
    exe = r"C:\Tools\bin\claude.exe"
    assert not batch_shim_unsafe([exe, "--append-system-prompt", "historical %PATH% & echo INJECTED"])
    assert not batch_shim_unsafe([r"C:\Tools\node\claude.cmd", "--version"])
    assert not batch_shim_unsafe([])


@pytest.mark.skipif(os.name != "nt", reason="Windows .cmd shims only")
def test_launch_refuses_unsafe_batch_shim(monkeypatch, capsys):
    called = []
    monkeypatch.setattr(cli, "_spawn_argv",
                        lambda argv: [r"C:\Tools\node\claude.cmd",
                                      "--append-system-prompt", "history %PATH% & echo INJECTED"])
    monkeypatch.setattr(subprocess, "call", lambda a: called.append(a) or 0)
    assert cli._launch(["claude", "--append-system-prompt", "history"]) == 2
    assert called == [], "subprocess.call must not run with untrusted text in a batch shim"
    assert "refusing automatic launch" in capsys.readouterr().err


@pytest.mark.skipif(os.name != "nt", reason="Windows .cmd shims only")
def test_target_delivery_refuses_unsafe_batch_argv(tmp_path, monkeypatch):
    from voyager import receiver_state as rs
    from voyager import target_delivery as td
    from voyager.continuity import handoff_thread
    from voyager.store import Store

    home = tmp_path / "home"
    for sub in ("home", "appdata", "localappdata", "tmp", "voyager-home", "logs", "bundles"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    for k, v in {
        "HOME": str(home), "USERPROFILE": str(home), "APPDATA": str(tmp_path / "appdata"),
        "LOCALAPPDATA": str(tmp_path / "localappdata"), "TMP": str(tmp_path / "tmp"),
        "TEMP": str(tmp_path / "tmp"), "VOYAGER_HOME": str(tmp_path / "voyager-home"),
        "VOYAGER_LOG_DIR": str(tmp_path / "logs"), "VOYAGER_NO_SYNC": "1",
        "VOYAGER_DB": str(tmp_path / "voyager.db"),
    }.items():
        monkeypatch.setenv(k, v)
    fake_cmd = str(tmp_path / "claude.cmd")
    monkeypatch.setattr(td, "find_launcher", lambda profile: fake_cmd if profile.get("argv_style") else None)
    monkeypatch.setattr(td.shutil, "which", lambda name, *a, **k: None)
    s = Store(tmp_path / "voyager.db")
    repo = "E:/proj/win-security"
    src = tmp_path / "src.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    sid = "claude:c1"
    s.replace_session(
        {"id": sid, "provider": "claude", "native_session_id": "c1", "title": "hostile",
         "started_at": 1000.0, "updated_at": 1001.0, "cwd": repo, "repo_root": repo,
         "message_count": 1, "tool_count": 0, "can_resume": False, "can_fork": False,
         "resume_cmd": None, "metadata": {}, "raw_metadata": {}},
        [{"sid": sid, "ts": 1000.0, "seq": 0, "kind": "user", "role": "user",
          "content": "history %PATH% & echo INJECTED !BANG!"}], "claude", src)
    tid = s.thread_create(repo_root=repo, title="hostile")
    s.thread_attach(tid, sid)
    bundle_out = tmp_path / "bundles" / "b.md"
    bundle_out.parent.mkdir(parents=True, exist_ok=True)
    bundle_out.write_text("bundle body\n", encoding="utf-8")
    res = {"thread_id": tid, "target": "claude", "warnings": []}
    hostile_body = "history %PATH% & echo INJECTED !BANG!"
    td.apply_target_delivery(
        s, "claude", res, bundle_out,
        hostile_body, repo_root=repo,
        preallocate_session=True)
    rec = rs.get_receiver_record(s, tid, "claude", native_session_id=res.get("native_session_id"))
    assert res.get("argv"), res
    joined = " ".join(res["argv"])
    assert "INJECTED" not in joined and "%PATH%" not in joined and "!BANG!" not in joined
    assert not batch_shim_unsafe(res["argv"]), res["argv"]
    assert any("cmd/.bat" in w for w in res["warnings"]), res["warnings"]
    assert not rec.get("inline_delivered")
    assert rec.get("delivered_frontier") is None

    # If even the bundle path itself carries cmd.exe metacharacters, automatic
    # argv launch must be refused outright and no UUID preallocated.
    bad_dir = tmp_path / "a&b"
    bad_dir.mkdir()
    bad_bundle = bad_dir / "b.md"
    bad_bundle.write_text("body\n", encoding="utf-8")
    res2 = {"thread_id": tid, "target": "claude", "warnings": []}
    td.apply_target_delivery(
        s, "claude", res2, bad_bundle, hostile_body, repo_root=repo,
        preallocate_session=True)
    s.close()
    assert res2.get("argv") is None
    assert res2.get("native_session_id") is None
    assert any("cmd/.bat" in w for w in res2["warnings"]), res2["warnings"]


@pytest.mark.skipif(os.name != "nt", reason="Windows .cmd shims only")
def test_launch_allows_safe_batch_shim(monkeypatch):
    called = []
    monkeypatch.setattr(cli, "_spawn_argv",
                        lambda argv: [r"C:\Tools\node\claude.cmd", "--version"])
    monkeypatch.setattr(subprocess, "call", lambda a: called.append(a) or 0)
    assert cli._launch(["claude", "--version"]) == 0
    assert len(called) == 1
