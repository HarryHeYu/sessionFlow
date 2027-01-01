"""R47.2 — canonical native-chat-entry capability matrix and adapter contract.

Evidence discipline (inherited from the applied `jyy` / `jyy1` /
`knowledge-skills` methods, as a method transfer, not an endorsement):

* ``spec`` (what the user asked for) is never downgraded to match an
  ``impl`` (what a host currently exposes).  An absent public contract is an
  implementation blocker, NOT permission to replace the product with a fixed
  panel or a unified client.
* Each cell is graded; an internal implementation clue or a CLI/SDK ability
  is never promoted to a Desktop native-list public contract.

Evidence classes
----------------
PUBLIC_CONTRACT       Documented official extension/import/CLI/SDK contract.
OPEN_SOURCE_SOURCE    Observed in repository source (ours or an open host).
DETERMINISTIC_VERIFIED Verified by isolated non-model deterministic test.
REAL_HOST_VERIFIED    Observed in a real host run (none in this round).
UNVERIFIED            Plausible but not verified; do not claim.
NO_SUPPORT_PATH_FOUND Public docs searched; no supported path found.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

PUBLIC_CONTRACT = "PUBLIC_CONTRACT"
OPEN_SOURCE_SOURCE = "OPEN_SOURCE_SOURCE"
DETERMINISTIC_VERIFIED = "DETERMINISTIC_VERIFIED"
REAL_HOST_VERIFIED = "REAL_HOST_VERIFIED"
UNVERIFIED = "UNVERIFIED"
NO_SUPPORT_PATH_FOUND = "NO_SUPPORT_PATH_FOUND"

EVIDENCE_CLASSES: Tuple[str, ...] = (
    PUBLIC_CONTRACT,
    OPEN_SOURCE_SOURCE,
    DETERMINISTIC_VERIFIED,
    REAL_HOST_VERIFIED,
    UNVERIFIED,
    NO_SUPPORT_PATH_FOUND,
)

CAPABILITIES: Tuple[str, ...] = (
    "project_list_extension",        # C1 原生项目列表扩展/导入
    "chat_list_extension",           # C2 原生聊天列表/侧栏扩展
    "external_history_import",       # C3 外部聊天记录导入
    "native_chat_identity",          # C4 原生聊天身份获取
    "click_open_continue",           # C5 点击聊天后打开/恢复/接续
    "shared_context_consumption",    # C6 当前 Agent 对共享上下文的消费
    "new_history_reflow",            # C7 新聊天记录自动回流
    "official_plugin_or_sdk",        # C8 官方插件/SDK/扩展协议
    "reusable_sessionflow_adapter",  # C9 现有 sessionFlow 适配器复用
    "chinese_localization",          # C10 用户可见功能的中文本地化
)

HOSTS: Tuple[str, ...] = (
    "workbuddy", "codex", "antigravity", "claude", "dsh",
    "zcode", "grok", "cursor", "kiro", "opencode",
)


def capability(evidence: str, note: str, source: str = "") -> Dict[str, str]:
    if evidence not in EVIDENCE_CLASSES:
        raise ValueError("unknown evidence class: %s" % evidence)
    return {"evidence": evidence, "note": note, "source": source}


N = NO_SUPPORT_PATH_FOUND
U = UNVERIFIED
P = PUBLIC_CONTRACT
O = OPEN_SOURCE_SOURCE

#: Canonical host × native-entry capability matrix.  Every ``source`` is a
#: public documentation URL or a path in this repository, never a guessed
#: internal Electron/DB hook.
HOST_MATRIX: Dict[str, Dict[str, Dict[str, str]]] = {
    "workbuddy": {
        "project_list_extension": capability(N, "Desktop 侧栏为任务列表（按文件夹分组），无第三方项目列表扩展契约", "https://www.workbuddy.cn/docs/workbuddy/Overview"),
        "chat_list_extension": capability(N, "仅内置 ui.entry 扩展实现线索，无第三方注册/聊天列表注入文档", "docs/DESKTOP_HOSTS.md"),
        "external_history_import": capability(N, "无公开外部会话导入接口", "voyager/integrations/workbuddy.py"),
        "native_chat_identity": capability(P, "WorkBuddy Code 兼容 Claude 的 SessionStart 钩子含 session_id；Desktop 无公开读取当前会话身份 API", "https://cloud.tencent.com/document/product/1831/134517"),
        "click_open_continue": capability(N, "Desktop 无外部点击打开/恢复原生会话 API；Code CLI 有独立会话入口", "docs/DESKTOP_HOSTS.md"),
        "shared_context_consumption": capability(P, "MCP/Skill 按需查询；Enterprise Hooks SessionStart 可注入 additionalContext（Desktop 适用面 UNVERIFIED）", "https://cloud.tencent.com/document/product/1831/134517"),
        "new_history_reflow": capability(N, "无公开新消息事件/自动附着 API；MCP-assisted 明确不自动关联", "docs/DESKTOP_HOSTS.md"),
        "official_plugin_or_sdk": capability(P, "MCP、Skill、Commands、Agents、Enterprise Hooks、Open API；无桌面 UI 插件 SDK", "https://www.workbuddy.cn/docs/workbuddy/Overview"),
        "reusable_sessionflow_adapter": capability(O, "voyager/integrations/workbuddy.py 可逆 MCP+Skill 安装；voyager/adapters/workbuddy.py", "voyager/integrations/workbuddy.py"),
        "chinese_localization": capability(O, "MCP/Skill 中文文案；宿主 UI 不提供第三方语言包契约", "voyager/integrations/workbuddy.py"),
    },
    "codex": {
        "project_list_extension": capability(N, "无公开第三方项目列表扩展；Settings→Import 为一次性导入", "https://developers.openai.com/codex/import"),
        "chat_list_extension": capability(N, "无原生 thread list 注入 API；社区 CDP 注入方案被禁止", "docs/DESKTOP_HOSTS.md"),
        "external_history_import": capability(P, "Desktop 支持 Claude Code/Cowork/Cursor 导入；CLI /import 最多 50 条近 30 天会话；无任意 JSONL 导入", "https://developers.openai.com/codex/import"),
        "native_chat_identity": capability(P, "hook session_id；Desktop Ctrl+Alt+C 复制会话 ID 与 codex://threads/<id> 深链", "https://developers.openai.com/codex/hooks"),
        "click_open_continue": capability(P, "CLI codex resume <id>；App Server thread/start；Desktop 无外部点击恢复 API", "docs/R46-report.md"),
        "shared_context_consumption": capability(P, "SessionStart additionalContext + AGENTS.md 托管块按需 MCP 回退", "https://developers.openai.com/codex/hooks"),
        "new_history_reflow": capability(P, "CLI NDJSON item.* / hooks；Desktop 无公开事件订阅", "docs/R46-report.md"),
        "official_plugin_or_sdk": capability(P, "hooks.json、MCP、Skills、App Server JSON-RPC、TS/Python SDK", "https://developers.openai.com/codex/hooks"),
        "reusable_sessionflow_adapter": capability(O, "voyager/adapters/codex.py、voyager/integrations/codex.py 与 codex_session_start.py", "voyager/adapters/codex.py"),
        "chinese_localization": capability(O, "AGENTS.md/Skill 可中文；桌面 UI 无第三方语言包契约", "voyager/integrations/codex.py"),
    },
    "antigravity": {
        "project_list_extension": capability(N, "无公开第三方项目列表扩展", "https://www.antigravity.google/docs/cli-conversations"),
        "chat_list_extension": capability(N, "agy conversations list 为只读 CLI 列表；无原生会话列表注入 API", "https://www.antigravity.google/docs/cli-conversations"),
        "external_history_import": capability(N, "无任意外部聊天导入；ACP session/load 仅覆盖同体系 CLI/ACP 会话", "docs/R46-report.md"),
        "native_chat_identity": capability(P, "hooks conversationId / rootConversationId；agy conversations list 给完整 ID", "https://www.antigravity.google/docs/hooks"),
        "click_open_continue": capability(P, "agy -r <id>、/resume <id>、ACP session/resume；App/IDE 会话在 agy acp 返回 -32002", "https://www.antigravity.google/docs/cli-conversations"),
        "shared_context_consumption": capability(P, "SessionStart/PreInvocation/PostInvocation injectSteps.systemMessage", "https://www.antigravity.google/docs/hooks"),
        "new_history_reflow": capability(P, "stream-json / ACP session/update；App/IDE 无公开事件订阅", "docs/R46-report.md"),
        "official_plugin_or_sdk": capability(P, "hooks.json、插件包、ACP v1、MCP、agy CLI stream-json", "https://www.antigravity.google/docs/hooks"),
        "reusable_sessionflow_adapter": capability(O, "voyager/adapters/antigravity.py、integrations/antigravity.py 与 antigravity_session_start.py", "voyager/adapters/antigravity.py"),
        "chinese_localization": capability(O, "注入文本可中文；宿主 UI 无第三方语言包契约", "voyager/integrations/antigravity.py"),
    },
    "claude": {
        "project_list_extension": capability(N, "插件组件限定 skills/agents/hooks/MCP/LSP/monitors/output-styles/themes，无项目列表扩展", "https://code.claude.com/docs/en/plugins-reference"),
        "chat_list_extension": capability(N, "无原生会话列表注入 API", "https://code.claude.com/docs/en/hooks"),
        "external_history_import": capability(N, "无外部会话导入 API", "https://code.claude.com/docs/en/hooks"),
        "native_chat_identity": capability(P, "SessionStart 公共输入 session_id、cwd、transcript_path", "https://code.claude.com/docs/en/hooks"),
        "click_open_continue": capability(P, "claude --resume <session-id>；Agent SDK 会话续接", "docs/R46-report.md"),
        "shared_context_consumption": capability(P, "SessionStart additionalContext / initialUserMessage / sessionTitle 与插件 hooks", "https://code.claude.com/docs/en/hooks"),
        "new_history_reflow": capability(P, "项目 JSONL 读取 + Stop/PostToolUse hooks + stream-json", "docs/R46-report.md"),
        "official_plugin_or_sdk": capability(P, "plugins-reference、hooks、MCP、Agent SDK、CLI -p stream-json", "https://code.claude.com/docs/en/plugins-reference"),
        "reusable_sessionflow_adapter": capability(O, "voyager/adapters/claude.py、integrations/claude.py、claude_session_start.py", "voyager/adapters/claude.py"),
        "chinese_localization": capability(O, "Skill/注入文本可中文；宿主 UI 无第三方语言包契约", "voyager/integrations/claude.py"),
    },
    "dsh": {
        "project_list_extension": capability(N, "插件可贡献 tools/systemPrompt.section/lifecycle 事件，无项目列表注入 API", "voyager/integrations/dsh_runtime.py"),
        "chat_list_extension": capability(N, "无原生聊天列表注入 API", "voyager/integrations/dsh_runtime.py"),
        "external_history_import": capability(N, "ACP 明确不支持 session/load、fork、delete；无外部导入", "docs/R46-report.md"),
        "native_chat_identity": capability(P, "DSH 插件 agent/session-start 提供原生 session id；dsh --profile acp session/list", "voyager/integrations/dsh_runtime.py"),
        "click_open_continue": capability(P, "ACP session/resume 与 dsh --resume；不伪造原生身份", "docs/R46-report.md"),
        "shared_context_consumption": capability(P, "ctx.systemPrompt.section 读取 Core 发布的 dsh-delivery 缓存 + sessionflow_* 工具", "voyager/integrations/dsh_delivery.py"),
        "new_history_reflow": capability(P, "dsh_sync 增量扫描 .zstd + agent/turn-stopping、session/flush 事件", "voyager/integrations/dsh_runtime.py"),
        "official_plugin_or_sdk": capability(P, "Cordis 插件 API、ACP profile、SDK JSON-RPC、sessionflow DSH 插件", "docs/R46-report.md"),
        "reusable_sessionflow_adapter": capability(O, "voyager/adapters/dsh.py、integrations/dsh.py、dsh_runtime.py、dsh_delivery.py", "voyager/adapters/dsh.py"),
        "chinese_localization": capability(O, "systemPrompt.section 与 MCP 工具文案可中文；宿主 UI 无第三方语言包契约", "voyager/integrations/dsh_delivery.py"),
    },
    "zcode": {
        "project_list_extension": capability(N, "hooks 配置仅 SessionStart 上下文注入，无项目列表扩展", "voyager/integrations/zcode.py"),
        "chat_list_extension": capability(N, "无原生聊天列表注入 API", "voyager/integrations/zcode.py"),
        "external_history_import": capability(N, "无公开外部聊天导入 API", "voyager/integrations/zcode.py"),
        "native_chat_identity": capability(U, "SessionStart 支持 additionalContext；当前核心未确认稳定原生 session_id 字段", "voyager/integrations/zcode.py"),
        "click_open_continue": capability(U, "CLI 恢复参数未在本机验证；不臆造 flag", "voyager/target_delivery.py"),
        "shared_context_consumption": capability(P, "~/.zcode/cli/config.json hooks.events.SessionStart + hookSpecificOutput.additionalContext", "voyager/integrations/zcode.py"),
        "new_history_reflow": capability(O, "会话索引扫描与 pending attach（需真实 hook 证据确认自动回流）", "voyager/adapters/zcode.py"),
        "official_plugin_or_sdk": capability(P, "ZCode hooks（hooks.enabled + SessionStart）、skills、MCP", "voyager/integrations/zcode.py"),
        "reusable_sessionflow_adapter": capability(O, "voyager/adapters/zcode.py、integrations/zcode.py、zcode_session_start.py", "voyager/adapters/zcode.py"),
        "chinese_localization": capability(O, "statusMessage/注入文本可中文；宿主 UI 无第三方语言包契约", "voyager/integrations/zcode.py"),
    },
    "grok": {
        "project_list_extension": capability(N, "TUI /resume 与 /sessions 为内置选择器，无插件注入项目列表 API", "https://docs.grok.com/build/features/sessions"),
        "chat_list_extension": capability(N, "无公开聊天列表扩展 API", "https://docs.grok.com/build/features/sessions"),
        "external_history_import": capability(P, "grok import 仅支持从 Claude Code 导入；无任意跨 Agent 外部历史导入", "https://docs.grok.com/build/cli/reference"),
        "native_chat_identity": capability(P, "grok -p --output-format json 返回 sessionId；-s 命名新会话 UUID；hooks sessionId", "https://docs.grok.com/build/features/sessions"),
        "click_open_continue": capability(P, "/resume、grok --resume <id>、-r、-c、grok agent stdio (ACP)", "https://docs.grok.com/build/features/sessions"),
        "shared_context_consumption": capability(P, "--rules / --append-system-prompt 与 Grok hooks（被动 hook stdout 忽略）", "https://docs.grok.com/build/cli/reference"),
        "new_history_reflow": capability(P, "chat_history.jsonl / updates.jsonl 索引与 --rules 规则刷新", "voyager/integrations/grok.py"),
        "official_plugin_or_sdk": capability(P, "grok plugin、hooks、MCP、ACP stdio、JSON 输出", "https://docs.grok.com/build/cli/reference"),
        "reusable_sessionflow_adapter": capability(O, "voyager/adapters/grok.py、integrations/grok.py、grok_native.py、grok_session_start.py", "voyager/adapters/grok.py"),
        "chinese_localization": capability(O, "规则/注入文本可中文；TUI 无第三方语言包契约", "voyager/integrations/grok_native.py"),
    },
    "cursor": {
        "project_list_extension": capability(N, "Agents Window workspaceOpen 可返回 pluginPaths，但不扩展项目/文件夹列表", "https://cursor.com/docs/hooks"),
        "chat_list_extension": capability(N, "Hooks 仅提供 sessionStart 上下文与工具拦截，无原生聊天列表注入 API", "https://cursor.com/docs/hooks"),
        "external_history_import": capability(N, "无公开外部 transcript 导入 API；Codex/Grok 的导入目标是 Cursor 而非由 Cursor 导入任意历史", "https://cursor.com/docs/hooks"),
        "native_chat_identity": capability(P, "sessionStart session_id（same as conversation_id）、conversation_id、transcript_path", "https://cursor.com/docs/hooks"),
        "click_open_continue": capability(N, "无公开外部按 ID 打开/恢复 Agents Window 聊天 API", "https://cursor.com/docs/hooks"),
        "shared_context_consumption": capability(P, "sessionStart additional_context（fire-and-forget）与 postToolUse additional_context", "https://cursor.com/docs/hooks"),
        "new_history_reflow": capability(P, "transcript_path / CURSOR_TRANSCRIPT_PATH 只读索引 + stop 钩子", "https://cursor.com/docs/hooks"),
        "official_plugin_or_sdk": capability(P, "Hooks、MCP、VS Code 扩展生态（扩展视图属于独立面板，不等价原生列表）", "https://cursor.com/docs/hooks"),
        "reusable_sessionflow_adapter": capability(O, "voyager/adapters/cursor.py、integrations/cursor.py、cursor_session_start.py", "voyager/adapters/cursor.py"),
        "chinese_localization": capability(O, "注入文本可中文；宿主 UI 无第三方语言包契约", "voyager/integrations/cursor.py"),
    },
    "kiro": {
        "project_list_extension": capability(N, ".kiro/ 配置跨 IDE/CLI/Web 共享，但不扩展原生项目列表", "https://docs.kiro.dev/"),
        "chat_list_extension": capability(N, "SessionStart/SessionEnd 钩子与 Steering/Specs 无聊天列表注入 API", "https://kiro.dev/docs/hooks/types"),
        "external_history_import": capability(N, "无公开外部会话导入 API", "https://kiro.dev/docs/hooks/types"),
        "native_chat_identity": capability(P, "CLI V3 SessionStart（兼容 agentSpawn）输入含 session_id、cwd", "https://kiro.dev/docs/hooks/types"),
        "click_open_continue": capability(P, "kiro-cli 会话管理与 ACP 集成；IDE 无外部按 ID 打开 API", "https://docs.kiro.dev/"),
        "shared_context_consumption": capability(P, "SessionStart exit 0 的 STDOUT 加入 agent context；支持 session_type matcher", "https://kiro.dev/docs/hooks/types"),
        "new_history_reflow": capability(O, "SessionEnd/Stop 钩子与索引扫描（IDE 仅运行 SessionStart）", "https://kiro.dev/docs/hooks/types"),
        "official_plugin_or_sdk": capability(P, "Hooks、Steering、Specs、MCP、Skills、Powers、ACP integrations、Kiro for VS Code", "https://docs.kiro.dev/"),
        "reusable_sessionflow_adapter": capability(O, "voyager/adapters/kiro.py、integrations/kiro.py、kiro_session_start.py", "voyager/adapters/kiro.py"),
        "chinese_localization": capability(O, "Steering/注入文本可中文；宿主 UI 无第三方语言包契约", "voyager/integrations/kiro.py"),
    },
    "opencode": {
        "project_list_extension": capability(P, "GUI 实验性插件 AddSlot at sidebar.section / sidebar.footer 向应用 shell 命名 slot 挂载插件 UI；文档未定义项目树直接替换或默认列表注入 API", "https://opencode.ai/docs/build/plugins/gui"),
        "chat_list_extension": capability(P, "GUI AddSlot at sidebar.section（Sidebar and home 分组）为宿主侧栏内新增插件渲染区；session.panel.new.list 属 Session and panels 分组。文档仅定义『在命名 shell slot 内添加内容』，未证明可直接扩展默认原生聊天列表模型，需真实宿主验证", "https://opencode.ai/docs/build/plugins/gui"),
        "external_history_import": capability(P, "官方 opencode session import <json> --standalone --directory，保留指定 info.id 且幂等；已由 Core 封装", "voyager/integrations/opencode_import.py"),
        "native_chat_identity": capability(P, "官方导入 + export 回验确认 native_session_id 与目录归属；Sessions.SetOwner 仅在 host_confirmed=true 时调用，不凭 ses_ 前缀判断", "voyager/integrations/opencode_import.py"),
        "click_open_continue": capability(P, "opencode --session <id> 与 ctx.session.prompt({sessionID, text})；需用户点击与授权", "voyager/integrations/opencode_import.py"),
        "shared_context_consumption": capability(P, "server 插件 ctx.session.hook('context') / ctx.session.hook('prompt') 注入事实；与原始历史严格区分", "https://opencode.ai/docs/build/plugins/server"),
        "new_history_reflow": capability(P, "ctx.event.subscribe + Server.OnEvent('session.updated') + Core 增量扫描与 pending 自动附着", "https://opencode.ai/docs/build/plugins/server"),
        "official_plugin_or_sdk": capability(P, "@opencode/plugin Server/TUI/GUI/RPC 四部分，plugin.toml contract 1.22 + capabilities", "https://opencode.ai/docs/build/plugins/"),
        "reusable_sessionflow_adapter": capability(O, "voyager/chat_sidebar.py、voyager/integrations/opencode_import.py、voyager/adapters/opencode.py、voyager/host_adapters/opencode.py", "voyager/host_adapters/opencode.py"),
        "chinese_localization": capability(P, "GUI 插件 locales/zh-CN.json + I18n.T，保留宿主语言与英文回退", "https://opencode.ai/docs/build/plugins/gui"),
    },
}

# Only capability evidence derivable from actual deterministic verification in
# R47.2 is upgraded to DETERMINISTIC_VERIFIED after the test suite runs.
# The matrix above intentionally records public-contract / source evidence
# separately from verification results.

NATIVE_LIST_SUPPORTED = ("opencode",)


@dataclass(frozen=True)
class NativeHostAdapter:
    """Non-executing contract describing one host's native-entry integration."""

    provider: str
    label_zh: str
    surface: str
    slot_or_entry: str
    native_list_injection: str
    identity_field: str
    resume_entry: str
    context_entry: str
    reflow_entry: str
    localization_entry: str
    required_capabilities: Tuple[str, ...] = field(default_factory=tuple)
    official_feature_request: str = ""

    @property
    def capabilities(self) -> Dict[str, Dict[str, str]]:
        return HOST_MATRIX[self.provider]

    def plan(self) -> Dict[str, Any]:
        """Return a deterministic, model-free integration plan for this host."""
        blocked = [
            cap for cap in CAPABILITIES
            if self.capabilities[cap]["evidence"] == NO_SUPPORT_PATH_FOUND
        ]
        return {
            "provider": self.provider,
            "label_zh": self.label_zh,
            "surface": self.surface,
            "native_slot_or_entry": self.slot_or_entry,
            "native_list_injection": self.native_list_injection,
            "native_list_supported": self.provider in NATIVE_LIST_SUPPORTED,
            "identity_field": self.identity_field,
            "resume_entry": self.resume_entry,
            "context_entry": self.context_entry,
            "reflow_entry": self.reflow_entry,
            "localization_entry": self.localization_entry,
            "required_capabilities": list(self.required_capabilities),
            "blocked_capabilities": blocked,
            "official_feature_request": self.official_feature_request,
            "real_host_verified": False,
            "model_invoked": False,
            "host_private_db_modified": False,
        }


OPENCODE_ADAPTER = NativeHostAdapter(
    provider="opencode",
    label_zh="OpenCode",
    surface="OpenCode Desktop 原生侧栏 + OpenCode Server 插件 + CLI",
    slot_or_entry="GUI AddSlot at sidebar.section (plugin-contributed sidebar section, not default chat list)",
    native_list_injection="PUBLIC_CONTRACT (experimental, contract 1.22; sidebar shell slot, not default chat-list model extension)",
    identity_field="ses_... (ctx.session.create / opencode session import)",
    resume_entry="opencode --session <id> / ctx.session.prompt({sessionID})",
    context_entry="ctx.session.hook('context')",
    reflow_entry="ctx.event.subscribe + Core incremental scan",
    localization_entry="locales/zh-CN.json + I18n.T",
    required_capabilities=("server-rpc",),
    official_feature_request="",
)

ADAPTERS: Dict[str, NativeHostAdapter] = {"opencode": OPENCODE_ADAPTER}


def host_matrix_json() -> Dict[str, Any]:
    """Serializable full matrix for documentation and deterministic tests."""
    return {
        "hosts": list(HOSTS),
        "capabilities": list(CAPABILITIES),
        "evidence_classes": list(EVIDENCE_CLASSES),
        "native_list_supported_hosts": list(NATIVE_LIST_SUPPORTED),
        "matrix": HOST_MATRIX,
        "adapters": {k: v.plan() for k, v in ADAPTERS.items()},
        "real_host_verified": False,
    }
