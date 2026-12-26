"""R40-Final Phase E: Core-side DSH trust boundary and cache ambiguity.

Counterexamples covered with real Node plugin module (when built) and real
launcher argv checks:
  * ambiguous directory publish must evict stale by_directory mapping so a
    later expiry/deletion of the new delivery never re-exposes the old one;
  * DSH --patch launch argv never feeds untrusted context into cmd.exe .cmd and
    never truncates the bundle path pointer on long bundles.
"""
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
from voyager.winsubprocess import batch_shim_unsafe

PLUGIN_LIB = os.environ.get(
    "VOYAGER_TEST_PLUGIN_LIB",
    "E:/sessionflow-scratch/r40-2/worktrees/plugin-r40-2/lib/system-prompt.js")


def _node_read(dir_path: Path, cwd: str):
    script = (
        'import { pathToFileURL } from "node:url";\n'
        f'const m = await import(pathToFileURL({json.dumps(PLUGIN_LIB)}).href);\n'
        f'const r = m.readDeliveryRecord({json.dumps(str(dir_path))}, Date.now(), {json.dumps(cwd)});\n'
        'process.stdout.write(r ? r.delivery_id : "NULL");\n'
    )
    return subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True, text=True, timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()


@pytest.mark.skipif(shutil.which("node") is None, reason="node required")
@pytest.mark.skipif(not Path(PLUGIN_LIB).is_file(), reason="built plugin required")
def test_ambiguous_publish_evicts_stale_directory_mapping(tmp_path, monkeypatch):
    cache = tmp_path / "dsh-cache"
    repo = "E:/proj/dsh-trust"
    # Thread T1 publishes while unique -> directory mapping points to T1.
    dd.publish_dsh_delivery("TASK_ONE_SECRET", thread_id="thr-T1",
                            repo_root=repo, base_dir=cache)
    assert _node_read(cache, repo).startswith("dsh-")

    # Thread T2 becomes active in the same repo -> ambiguous scope: publish T2.
    pub2 = dd.publish_dsh_delivery("TASK_TWO_SECRET", thread_id="thr-T2",
                                   repo_root=repo, base_dir=cache,
                                   allow_directory_scope=False)
    idx = json.loads((cache / "index.json").read_text(encoding="utf-8"))
    assert repo.lower() not in (idx.get("by_directory") or {})
    assert idx.get("current_id") is None
    # cwd-only section read must refuse even before T2 expires.
    assert _node_read(cache, repo) == "NULL"

    # Even if T2's record file later disappears, T1's stale delivery must NOT
    # become visible again to a cwd-only DSH session.
    (cache / f"{pub2['delivery_id']}.json").unlink()
    assert _node_read(cache, repo) == "NULL"


@pytest.mark.skipif(os.name != "nt", reason="Windows .cmd shim check")
def test_dsh_patch_launch_argv_never_inlines_untrusted_body_to_cmd(tmp_path, monkeypatch):
    monkeypatch.setenv("VOYAGER_DSH_PLUGIN_INSTALLED", "1")
    monkeypatch.setenv("VOYAGER_DSH_PROFILE", "web")
    monkeypatch.setenv("VOYAGER_DSH_DELIVERY_DIR", str(tmp_path / "dsh-cache"))
    fake_dsh_cmd = tmp_path / "dsh.cmd"
    fake_dsh_cmd.write_text("@echo off\n", encoding="utf-8")
    monkeypatch.setattr("voyager.target_delivery.shutil.which",
                        lambda name: str(fake_dsh_cmd) if name == "dsh" else None)

    s = Store(tmp_path / "voyager.db")
    repo = "E:/proj/dsh-trust"
    src = tmp_path / "src.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    sid = "codex:src-dsh"
    body = "UNTRUSTED_BODY & echo INJECTED %PATH% " + ("payload-" * 2000)
    s.replace_session(
        {"id": sid, "provider": "codex", "native_session_id": "src-dsh",
         "title": "dsh", "started_at": 1000.0, "updated_at": 1001.0,
         "cwd": repo, "repo_root": repo, "message_count": 1, "tool_count": 0,
         "can_resume": False, "can_fork": False, "resume_cmd": None,
         "metadata": {}, "raw_metadata": {}},
        [{"sid": sid, "ts": 1000.0, "seq": 0, "kind": "user", "role": "user",
          "content": body}], "codex", src)
    tid = s.thread_create(repo_root=repo, title="dsh trust")
    s.thread_attach(tid, sid)
    bundle_out = tmp_path / "bundles" / "bundle.md"
    bundle_out.parent.mkdir(parents=True, exist_ok=True)
    bundle_out.write_text(body, encoding="utf-8")
    res = {"thread_id": tid, "target": "dsh", "warnings": []}
    apply_target_delivery(s, "dsh", res, bundle_out, body, repo_root=repo)
    s.close()
    assert res.get("argv"), res
    argv = res["argv"]
    assert argv.count("--patch") == 1
    assert not batch_shim_unsafe(argv), argv
    prompt_arg = argv[-1]
    assert "INJECTED" not in prompt_arg and "payload-payload" not in prompt_arg
    assert str(bundle_out.resolve()).replace("\\", "/") in prompt_arg
