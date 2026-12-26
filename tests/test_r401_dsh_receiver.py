"""R40.1: DSH systemPrompt delivery cache + one-shot --patch overlay."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from voyager.integrations import dsh_delivery as dd
from voyager.store import Store
from voyager.target_delivery import apply_target_delivery

PLUGIN_LIB = Path(os.environ.get(
    "VOYAGER_TEST_PLUGIN_LIB",
    r"E:/sessionflow-scratch/r40-1/worktrees/plugin-r40-1/lib/system-prompt.js"))


def test_dsh_plugin_available_reads_profile_patch_only(tmp_path, monkeypatch):
    monkeypatch.delenv("VOYAGER_DSH_PLUGIN_INSTALLED", raising=False)
    home = tmp_path / "dsh-home"
    patch = home / "profiles" / "web" / "cordis.patch.yml"
    patch.parent.mkdir(parents=True)
    patch.write_text("- insert:\n    - id: other\n", encoding="utf-8")
    assert dd.dsh_plugin_available(dsh_home=home) is False
    patch.write_text(dd.PATCH_CONTENT, encoding="utf-8")
    assert dd.dsh_plugin_available("web", dsh_home=home) is True
    assert dd.dsh_plugin_available("other", dsh_home=home) is False
    monkeypatch.setenv("VOYAGER_DSH_PLUGIN_INSTALLED", "1")
    assert dd.dsh_plugin_available("other", dsh_home=home) is True


def test_patch_overlay_and_resume_argv_do_not_touch_user_profile(tmp_path):
    overlay = dd.build_patch_overlay(tmp_path / "overlay.yml")
    text = overlay.read_text(encoding="utf-8")
    assert "- insert:" in text and "id: dsh-sessionflow" in text
    argv = dd.build_dsh_launch_argv(
        "dsh", "web", overlay, "Continue the task", resume_session="ses_123")
    assert argv[:5] == ["dsh", "--profile", "web", "--patch", str(overlay)]
    assert argv[5:7] == ["--resume", "ses_123"]
    assert argv[7] == "Continue the task"


def test_apply_target_delivery_dsh_publishes_cache_and_receiver_frontier(
        tmp_path, monkeypatch):
    from voyager.continuity import handoff_thread
    db = tmp_path / "voyager.db"
    s = Store(db)
    sid = "codex:src1"
    src = tmp_path / "src.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    s.replace_session(
        {"id": sid, "provider": "codex", "native_session_id": "src1",
         "title": "dsh task", "started_at": 1000.0, "updated_at": 1001.0,
         "cwd": "E:/proj/dsh", "repo_root": "E:/proj/dsh", "message_count": 1,
         "tool_count": 0, "can_resume": False, "can_fork": False,
         "resume_cmd": None, "metadata": {}, "raw_metadata": {}},
        [{"sid": sid, "ts": 1000.0, "seq": 0, "kind": "user", "role": "user",
          "content": "dsh-source-ev-001"}], "codex", src)
    tid = s.thread_create(repo_root="E:/proj/dsh", title="dsh task")
    s.thread_attach(tid, sid)

    monkeypatch.setenv("VOYAGER_DSH_PLUGIN_INSTALLED", "1")
    monkeypatch.setenv("VOYAGER_DSH_DELIVERY_DIR", str(tmp_path / "dsh-cache"))
    monkeypatch.delenv("VOYAGER_DSH_PROFILE", raising=False)
    res = handoff_thread(store=s, thread=tid, target="dsh", mode="bundle",
                         requested_action="bundle",
                         bundles_dir=str(tmp_path / "bundles"), will_launch=False)
    assert res["delivery_strategy"] == "dsh_plugin_context_inject", res
    assert res["receiver_ready"] is True
    assert res["delivery_channel"] == "plugin"
    assert res["argv"] is None
    cache = tmp_path / "dsh-cache"
    idx = json.loads((cache / "index.json").read_text(encoding="utf-8"))
    did = res["dsh_delivery_id"]
    assert idx["current_id"] == did
    rec = json.loads((cache / f"{did}.json").read_text(encoding="utf-8"))
    assert "dsh-source-ev-001" in rec["text"]
    assert rec["thread_id"] == tid

    from voyager import receiver_state as rs
    # R40.2/C2: publishing a cache is preparation, not a runtime receipt.
    rec = rs.get_receiver_record(s, tid, "dsh")
    assert rec["prepared_frontier"] is not None
    assert rec["delivered_frontier"] is None
    assert rec["pending_delivery"] is True
    assert rs.compute_receiver_delivery(s, tid, "dsh")["mode"] == "full"
    assert s.pending_open(thread_id=tid, provider="dsh")
    s.close()


def test_apply_target_delivery_dsh_opt_in_patch_argv(tmp_path, monkeypatch):
    from voyager.continuity import handoff_thread
    db = tmp_path / "voyager.db"
    s = Store(db)
    sid = "codex:src2"
    src = tmp_path / "src2.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    s.replace_session(
        {"id": sid, "provider": "codex", "native_session_id": "src2",
         "title": "dsh task", "started_at": 1000.0, "updated_at": 1001.0,
         "cwd": "E:/proj/dsh", "repo_root": "E:/proj/dsh", "message_count": 1,
         "tool_count": 0, "can_resume": False, "can_fork": False,
         "resume_cmd": None, "metadata": {}, "raw_metadata": {}},
        [{"sid": sid, "ts": 1000.0, "seq": 0, "kind": "user", "role": "user",
          "content": "dsh-source-ev-002"}], "codex", src)
    tid = s.thread_create(repo_root="E:/proj/dsh", title="dsh task")
    s.thread_attach(tid, sid)
    monkeypatch.setenv("VOYAGER_DSH_PLUGIN_INSTALLED", "1")
    monkeypatch.setenv("VOYAGER_DSH_DELIVERY_DIR", str(tmp_path / "dsh-cache"))
    monkeypatch.setenv("VOYAGER_DSH_PROFILE", "web")
    res = handoff_thread(store=s, thread=tid, target="dsh", mode="bundle",
                         requested_action="bundle",
                         bundles_dir=str(tmp_path / "bundles"), will_launch=False)
    assert res.get("argv"), "opt-in DSH_PROFILE should build single-run --patch argv"
    assert "--patch" in res["argv"] and "dsh-sessionflow-overlay.yml" in " ".join(res["argv"])
    assert "\n" not in " ".join(res["argv"]), "cmd shims truncate after the first newline"
    assert Path(res["patch_overlay"]).is_file()
    s.close()


def test_core_to_plugin_cache_interop_real_node(tmp_path, monkeypatch):
    """Core publishes; the real built DSH plugin module reads the same cache."""
    if not PLUGIN_LIB.is_file() or not shutil.which("node"):
        pytest.skip("built plugin module / node not available")
    cache = tmp_path / "interop-cache"
    monkeypatch.setenv("VOYAGER_DSH_DELIVERY_DIR", str(cache))
    rec = dd.publish_dsh_delivery("Goal: finish cross-agent handoff",
                                  thread_id="thr-interop",
                                  repo_root="E:/proj/dsh")
    assert rec["delivery_id"].startswith("dsh-")
    script = (
        'import { pathToFileURL } from "node:url";\n'
        f'const m = await import(pathToFileURL({json.dumps(str(PLUGIN_LIB))}).href);\n'
        'const t = m.sessionflowSectionText(process.env.VOYAGER_DSH_DELIVERY_DIR, '
        'undefined, Date.now(), "E:/proj/dsh", "thr-interop");\n'
        'process.stdout.write(t);\n'
    )
    env = dict(os.environ)
    env["VOYAGER_DSH_DELIVERY_DIR"] = str(cache)
    r = subprocess.run(["node", "--input-type=module", "-e", script],
                       capture_output=True, text=True, timeout=30,
                       creationflags=0x08000000, env=env)
    assert r.returncode == 0, r.stderr
    assert "Goal: finish cross-agent handoff" in r.stdout
    assert "<!-- sessionflow-dsh-delivery:" in r.stdout
