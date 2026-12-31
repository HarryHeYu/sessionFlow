"""R47.1 — VS Code extension contract, localization and safety boundaries.

Static contract checks plus compatibility with the existing extension tests.
No VS Code host is launched here; host-level verification is reported
separately with its exact boundary.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

EXT = Path(__file__).resolve().parents[1] / "vscode-extension"


def _pkg():
    return json.loads((EXT / "package.json").read_text(encoding="utf-8"))


def test_package_contributes_chinese_sidebar_views():
    pkg = _pkg()
    views = {v["id"]: v["name"] for v in pkg["contributes"]["views"]["voyager"]}
    assert "voyager.projects" in views and "voyager.chats" in views
    assert "voyager.threads" in views  # backward compatible
    assert views["voyager.projects"] == "%view.projects%"
    assert views["voyager.chats"] == "%view.chats%"
    cmds = {c["command"] for c in pkg["contributes"]["commands"]}
    for cmd in ("voyager.openChatView", "voyager.refreshSidebar",
                "voyager.searchProjects", "voyager.filterProviders",
                "voyager.selectProvider"):
        assert cmd in cmds
        assert "onCommand:" + cmd in pkg["activationEvents"]
    assert "voyager.dbPath" in pkg["contributes"]["configuration"]["properties"]
    assert pkg["contributes"]["configuration"]["properties"]["voyager.dbPath"]["default"] == ""


def test_localization_keys_complete_and_chinese():
    pkg_text = (EXT / "package.json").read_text(encoding="utf-8")
    placeholders = set(re.findall(r"%([a-zA-Z0-9._-]+)%", pkg_text))
    assert placeholders
    for name in ("package.nls.json", "package.nls.zh-cn.json"):
        nls = json.loads((EXT / name).read_text(encoding="utf-8"))
        assert placeholders <= set(nls), (name, placeholders - set(nls))
        assert "项目" in nls["view.projects"]
        assert "聊天记录" in nls["view.chats"]
        assert "真实执行" not in nls["view.projects"]  # no internal jargon in view names
        assert "WorkThread" not in nls["extension.displayName"]


def test_chat_sidebar_uses_only_readonly_ops_and_simulated_send():
    js = (EXT / "chatSidebar.js").read_text(encoding="utf-8")
    ops = set(re.findall(r'this\._op\("([a-z_]+)"', js))
    assert ops and all(op.startswith("sidebar_") for op in ops)
    assert "sidebar_execution_simulate" in ops
    assert "sidebar_execution_status" in ops
    # no HTTP server, no direct sqlite, no external agent spawn in controller
    assert "http.createServer" not in js and "sqlite3" not in js
    assert "child_process" not in js
    # stale generation guard for concurrent refresh
    assert "msg.generation < this.generation" in js


def test_chat_view_is_chinese_and_uses_entry_id_render_keys():
    html = (EXT / "chatView.js").read_text(encoding="utf-8")
    assert "acquireVsCodeApi()" in html
    assert "Content-Security-Policy" in html
    assert "entry_id" in html and "wrap.dataset.entryId = entry.entry_id" in html
    assert "seq_collision" in html and "未去重" in html
    assert "真实执行未接入" in html and "模拟发送" in html
    assert "模拟演示 · 非真实模型回复" in html
    assert "fetch(" not in html and "createServer" not in html
    # No internal jargon in the user-facing copy: check HTML body portion only
    body = html.split("<body>", 1)[1].split("<script", 1)[0]
    for jargon in ("WorkThread", "Continuation", "frontier", "checkpoint"):
        assert jargon.lower() not in body.lower()
    for expected in ("项目", "聊天记录", "原始聊天", "共享会话全部历史", "执行 Agent", "加载更多历史"):
        assert expected in body


def test_extension_bridges_db_path_without_touching_default():
    js = (EXT / "extension.js").read_text(encoding="utf-8")
    assert 'getConfiguration("voyager").dbPath' in js
    assert "VOYAGER_DB: dbPath" in js
    assert "activateChatSidebar(context, { getBridge, repoPath })" in js


def test_generated_webview_inline_script_is_syntactically_valid():
    """A plain JS template literal eats \\n / \\s escapes and breaks the
    generated Webview script; String.raw keeps them intact."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    js = r"""
      const view = require(process.argv[1]);
      const html = view.html("nonce123", "vscode-webview:");
      const m = html.match(/<script nonce="nonce123">([\s\S]*?)<\/script>/);
      if (!m) throw new Error("inline script not found");
      new Function(m[1]);
      if (!m[1].includes("replace(/\\s+/g")) throw new Error("regex escape lost");
      if (!m[1].includes('parts.push("命令：\\n"')) throw new Error("newline escape lost");
    """
    r = subprocess.run([node, "-e", js, str(EXT / "chatView.js")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
