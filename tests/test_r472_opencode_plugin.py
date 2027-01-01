"""R47.2 — OpenCode native plugin contract and GUI syntax tests.

Static contract checks against the documented OpenCode GUI/RPC APIs plus
real Node syntax validation of the generated/handwritten GUI entrypoint.
No real OpenCode host is started.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from voyager.host_adapters import opencode as native_opencode

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "integrations" / "opencode-sessionflow"


def test_package_exports_documented_parts():
    pkg = json.loads((PLUGIN / "package.json").read_text(encoding="utf-8"))
    exports = pkg["exports"]
    assert exports["."] == "./src/index.ts"
    assert exports["./rpc"] == "./src/rpc.ts"
    assert exports["./gui-experimental"] == "./gui/plugin.toml"
    assert "@opencode/plugin" in pkg["dependencies"]


def test_gui_manifest_uses_native_slot_and_minimal_capability():
    toml = (PLUGIN / "gui" / "plugin.toml").read_text(encoding="utf-8")
    assert 'id = "sessionflow"' in toml
    assert 'contract = "1.22"' in toml
    assert 'capabilities = ["server-rpc"]' in toml
    assert 'name = "sessionflow-shared-chats"' in toml
    assert "process" not in toml  # no local process spawning from GUI half


def test_gui_entry_uses_native_sidebar_slot_and_no_fixed_panel():
    js = (PLUGIN / "gui" / "init.js").read_text(encoding="utf-8")
    assert 'at: "sidebar.section"' in js
    assert "ctx.AddSlot(" in js
    assert "ctx.AddCommand(" in js
    assert "AddPanel" not in js
    assert "fetch(" not in js
    assert "eval(" not in js
    assert "new Function" not in js
    assert "Server.RpcAsync(" in js
    assert "I18n.T(" in js
    assert "Sessions.SetOwner(" in js
    assert "ctx.CreateSignal()" in js
    assert "view.Memo(" in js
    assert "view.Handler(" in js
    assert "session.updated" in js
    # Identity trust: host confirmation, never a ses_ prefix guess.
    assert "result.host_confirmed === true" in js
    assert 'startsWith("ses_")' not in js
    # Generation guard: stale async responses must never overwrite newer state.
    assert "state.attempt !== attempt" in js
    # Chinese status distinguishes compiled context from raw chat.
    assert "compiled" in js
    assert "no_model_call" in native_opencode.UI_TEXT_ZH


def test_localization_catalogs_match_python_adapter_and_are_chinese():
    zh = json.loads((PLUGIN / "gui" / "locales" / "zh-CN.json").read_text(encoding="utf-8"))
    en = json.loads((PLUGIN / "gui" / "locales" / "en.json").read_text(encoding="utf-8"))
    adapter = native_opencode.localized_catalogs()
    assert set(zh) == set(en) == set(adapter["zh-CN"])
    assert zh["section"] == adapter["zh-CN"]["section"]
    assert zh["compiled"] == "接续上下文 ≠ 原始聊天"
    assert zh["no_model_call"] == "仅准备原生会话，不调用模型"
    assert any("\u4e00" <= ch <= "\u9fff" for ch in zh["title"])


def test_rpc_schema_matches_python_contract():
    ts = (PLUGIN / "src" / "rpc.ts").read_text(encoding="utf-8")
    contract = native_opencode.rpc_contract()
    assert 'id: "sessionflow"' in ts
    for method in contract["methods"]:
        assert re.search(r"\b%s\s*:" % re.escape(method), ts), method
    ts_methods = set(re.findall(r"^    ([a-z_]+): \{", ts, re.M))
    assert ts_methods == set(contract["methods"])
    assert "import_native_chat" in ts_methods  # explicit click-triggered official import


def test_server_part_uses_readonly_bridge_and_disables_model_context_by_default():
    ts = (PLUGIN / "src" / "index.ts").read_text(encoding="utf-8")
    for op in ("native_host_projects", "native_host_chats", "sidebar_session",
               "sidebar_shared", "native_host_prepare", "native_host_import",
               "native_host_matrix"):
        assert op in ts
    assert 'opts.injectContext === true' in ts
    assert "ctx.session.prompt" not in ts
    assert "ctx.session.hook(\"context\"" in ts
    assert "VOYAGER_DB" in ts


def test_gui_js_syntax_is_valid():
    r = subprocess.run(
        ["node", "--check", str(PLUGIN / "gui" / "init.js")],
        capture_output=True, text=True, timeout=30,
    )
    assert r.returncode == 0, r.stderr
