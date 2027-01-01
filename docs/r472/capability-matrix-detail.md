# R47.2 — 10 宿主 × 10 能力明细（由 HOST_MATRIX 生成）

单一事实源：`voyager/host_adapters/base.py::HOST_MATRIX`。
生成命令：`python docs/r472/acceptance-harness/render_matrix.py <repo-root>`。
本文件由脚本生成，请勿手工修改。

证据等级：`PUBLIC_CONTRACT` 公开契约 / `OPEN_SOURCE_SOURCE` 实际源码 / `DETERMINISTIC_VERIFIED` 确定性验证 / `REAL_HOST_VERIFIED` 真实宿主验证 / `UNVERIFIED` 未验证 / `NO_SUPPORT_PATH_FOUND` 未找到支持路径。

全部宿主的 `REAL_HOST_VERIFIED` 均为 0 项；本轮未执行真实宿主验收。

## C1 原生项目列表扩展/导入 (`project_list_extension`)

| 宿主 | 证据等级 | 说明 | 来源 |
| --- | --- | --- | --- |
| WorkBuddy | `NO_SUPPORT_PATH_FOUND` | Desktop 侧栏为任务列表（按文件夹分组），无第三方项目列表扩展契约 | `https://www.workbuddy.cn/docs/workbuddy/Overview` |
| Codex | `NO_SUPPORT_PATH_FOUND` | 无公开第三方项目列表扩展；Settings→Import 为一次性导入 | `https://developers.openai.com/codex/import` |
| Antigravity | `NO_SUPPORT_PATH_FOUND` | 无公开第三方项目列表扩展 | `https://www.antigravity.google/docs/cli-conversations` |
| Claude Code | `NO_SUPPORT_PATH_FOUND` | 插件组件限定 skills/agents/hooks/MCP/LSP/monitors/output-styles/themes，无项目列表扩展 | `https://code.claude.com/docs/en/plugins-reference` |
| DSH | `NO_SUPPORT_PATH_FOUND` | 插件可贡献 tools/systemPrompt.section/lifecycle 事件，无项目列表注入 API | `voyager/integrations/dsh_runtime.py` |
| ZCode | `NO_SUPPORT_PATH_FOUND` | hooks 配置仅 SessionStart 上下文注入，无项目列表扩展 | `voyager/integrations/zcode.py` |
| Grok | `NO_SUPPORT_PATH_FOUND` | TUI /resume 与 /sessions 为内置选择器，无插件注入项目列表 API | `https://docs.grok.com/build/features/sessions` |
| Cursor | `NO_SUPPORT_PATH_FOUND` | Agents Window workspaceOpen 可返回 pluginPaths，但不扩展项目/文件夹列表 | `https://cursor.com/docs/hooks` |
| Kiro | `NO_SUPPORT_PATH_FOUND` | .kiro/ 配置跨 IDE/CLI/Web 共享，但不扩展原生项目列表 | `https://docs.kiro.dev/` |
| OpenCode | `PUBLIC_CONTRACT` | GUI 实验性插件 AddSlot at sidebar.section / sidebar.footer 向应用 shell 命名 slot 挂载插件 UI；文档未定义项目树直接替换或默认列表注入 API | `https://opencode.ai/docs/build/plugins/gui` |

## C2 原生聊天列表/侧栏扩展 (`chat_list_extension`)

| 宿主 | 证据等级 | 说明 | 来源 |
| --- | --- | --- | --- |
| WorkBuddy | `NO_SUPPORT_PATH_FOUND` | 仅内置 ui.entry 扩展实现线索，无第三方注册/聊天列表注入文档 | `docs/DESKTOP_HOSTS.md` |
| Codex | `NO_SUPPORT_PATH_FOUND` | 无原生 thread list 注入 API；社区 CDP 注入方案被禁止 | `docs/DESKTOP_HOSTS.md` |
| Antigravity | `NO_SUPPORT_PATH_FOUND` | agy conversations list 为只读 CLI 列表；无原生会话列表注入 API | `https://www.antigravity.google/docs/cli-conversations` |
| Claude Code | `NO_SUPPORT_PATH_FOUND` | 无原生会话列表注入 API | `https://code.claude.com/docs/en/hooks` |
| DSH | `NO_SUPPORT_PATH_FOUND` | 无原生聊天列表注入 API | `voyager/integrations/dsh_runtime.py` |
| ZCode | `NO_SUPPORT_PATH_FOUND` | 无原生聊天列表注入 API | `voyager/integrations/zcode.py` |
| Grok | `NO_SUPPORT_PATH_FOUND` | 无公开聊天列表扩展 API | `https://docs.grok.com/build/features/sessions` |
| Cursor | `NO_SUPPORT_PATH_FOUND` | Hooks 仅提供 sessionStart 上下文与工具拦截，无原生聊天列表注入 API | `https://cursor.com/docs/hooks` |
| Kiro | `NO_SUPPORT_PATH_FOUND` | SessionStart/SessionEnd 钩子与 Steering/Specs 无聊天列表注入 API | `https://kiro.dev/docs/hooks/types` |
| OpenCode | `PUBLIC_CONTRACT` | GUI AddSlot at sidebar.section（Sidebar and home 分组）为宿主侧栏内新增插件渲染区；session.panel.new.list 属 Session and panels 分组。文档仅定义『在命名 shell slot 内添加内容』，未证明可直接扩展默认原生聊天列表模型，需真实宿主验证 | `https://opencode.ai/docs/build/plugins/gui` |

## C3 外部聊天记录导入 (`external_history_import`)

| 宿主 | 证据等级 | 说明 | 来源 |
| --- | --- | --- | --- |
| WorkBuddy | `NO_SUPPORT_PATH_FOUND` | 无公开外部会话导入接口 | `voyager/integrations/workbuddy.py` |
| Codex | `PUBLIC_CONTRACT` | Desktop 支持 Claude Code/Cowork/Cursor 导入；CLI /import 最多 50 条近 30 天会话；无任意 JSONL 导入 | `https://developers.openai.com/codex/import` |
| Antigravity | `NO_SUPPORT_PATH_FOUND` | 无任意外部聊天导入；ACP session/load 仅覆盖同体系 CLI/ACP 会话 | `docs/R46-report.md` |
| Claude Code | `NO_SUPPORT_PATH_FOUND` | 无外部会话导入 API | `https://code.claude.com/docs/en/hooks` |
| DSH | `NO_SUPPORT_PATH_FOUND` | ACP 明确不支持 session/load、fork、delete；无外部导入 | `docs/R46-report.md` |
| ZCode | `NO_SUPPORT_PATH_FOUND` | 无公开外部聊天导入 API | `voyager/integrations/zcode.py` |
| Grok | `PUBLIC_CONTRACT` | grok import 仅支持从 Claude Code 导入；无任意跨 Agent 外部历史导入 | `https://docs.grok.com/build/cli/reference` |
| Cursor | `NO_SUPPORT_PATH_FOUND` | 无公开外部 transcript 导入 API；Codex/Grok 的导入目标是 Cursor 而非由 Cursor 导入任意历史 | `https://cursor.com/docs/hooks` |
| Kiro | `NO_SUPPORT_PATH_FOUND` | 无公开外部会话导入 API | `https://kiro.dev/docs/hooks/types` |
| OpenCode | `PUBLIC_CONTRACT` | 官方 opencode session import <json> --standalone --directory，保留指定 info.id 且幂等；已由 Core 封装 | `voyager/integrations/opencode_import.py` |

## C4 原生聊天身份获取 (`native_chat_identity`)

| 宿主 | 证据等级 | 说明 | 来源 |
| --- | --- | --- | --- |
| WorkBuddy | `PUBLIC_CONTRACT` | WorkBuddy Code 兼容 Claude 的 SessionStart 钩子含 session_id；Desktop 无公开读取当前会话身份 API | `https://cloud.tencent.com/document/product/1831/134517` |
| Codex | `PUBLIC_CONTRACT` | hook session_id；Desktop Ctrl+Alt+C 复制会话 ID 与 codex://threads/<id> 深链 | `https://developers.openai.com/codex/hooks` |
| Antigravity | `PUBLIC_CONTRACT` | hooks conversationId / rootConversationId；agy conversations list 给完整 ID | `https://www.antigravity.google/docs/hooks` |
| Claude Code | `PUBLIC_CONTRACT` | SessionStart 公共输入 session_id、cwd、transcript_path | `https://code.claude.com/docs/en/hooks` |
| DSH | `PUBLIC_CONTRACT` | DSH 插件 agent/session-start 提供原生 session id；dsh --profile acp session/list | `voyager/integrations/dsh_runtime.py` |
| ZCode | `UNVERIFIED` | SessionStart 支持 additionalContext；当前核心未确认稳定原生 session_id 字段 | `voyager/integrations/zcode.py` |
| Grok | `PUBLIC_CONTRACT` | grok -p --output-format json 返回 sessionId；-s 命名新会话 UUID；hooks sessionId | `https://docs.grok.com/build/features/sessions` |
| Cursor | `PUBLIC_CONTRACT` | sessionStart session_id（same as conversation_id）、conversation_id、transcript_path | `https://cursor.com/docs/hooks` |
| Kiro | `PUBLIC_CONTRACT` | CLI V3 SessionStart（兼容 agentSpawn）输入含 session_id、cwd | `https://kiro.dev/docs/hooks/types` |
| OpenCode | `PUBLIC_CONTRACT` | 官方导入 + export 回验确认 native_session_id 与目录归属；Sessions.SetOwner 仅在 host_confirmed=true 时调用，不凭 ses_ 前缀判断 | `voyager/integrations/opencode_import.py` |

## C5 点击聊天后打开/恢复/接续 (`click_open_continue`)

| 宿主 | 证据等级 | 说明 | 来源 |
| --- | --- | --- | --- |
| WorkBuddy | `NO_SUPPORT_PATH_FOUND` | Desktop 无外部点击打开/恢复原生会话 API；Code CLI 有独立会话入口 | `docs/DESKTOP_HOSTS.md` |
| Codex | `PUBLIC_CONTRACT` | CLI codex resume <id>；App Server thread/start；Desktop 无外部点击恢复 API | `docs/R46-report.md` |
| Antigravity | `PUBLIC_CONTRACT` | agy -r <id>、/resume <id>、ACP session/resume；App/IDE 会话在 agy acp 返回 -32002 | `https://www.antigravity.google/docs/cli-conversations` |
| Claude Code | `PUBLIC_CONTRACT` | claude --resume <session-id>；Agent SDK 会话续接 | `docs/R46-report.md` |
| DSH | `PUBLIC_CONTRACT` | ACP session/resume 与 dsh --resume；不伪造原生身份 | `docs/R46-report.md` |
| ZCode | `UNVERIFIED` | CLI 恢复参数未在本机验证；不臆造 flag | `voyager/target_delivery.py` |
| Grok | `PUBLIC_CONTRACT` | /resume、grok --resume <id>、-r、-c、grok agent stdio (ACP) | `https://docs.grok.com/build/features/sessions` |
| Cursor | `NO_SUPPORT_PATH_FOUND` | 无公开外部按 ID 打开/恢复 Agents Window 聊天 API | `https://cursor.com/docs/hooks` |
| Kiro | `PUBLIC_CONTRACT` | kiro-cli 会话管理与 ACP 集成；IDE 无外部按 ID 打开 API | `https://docs.kiro.dev/` |
| OpenCode | `PUBLIC_CONTRACT` | opencode --session <id> 与 ctx.session.prompt({sessionID, text})；需用户点击与授权 | `voyager/integrations/opencode_import.py` |

## C6 当前 Agent 对共享上下文的消费 (`shared_context_consumption`)

| 宿主 | 证据等级 | 说明 | 来源 |
| --- | --- | --- | --- |
| WorkBuddy | `PUBLIC_CONTRACT` | MCP/Skill 按需查询；Enterprise Hooks SessionStart 可注入 additionalContext（Desktop 适用面 UNVERIFIED） | `https://cloud.tencent.com/document/product/1831/134517` |
| Codex | `PUBLIC_CONTRACT` | SessionStart additionalContext + AGENTS.md 托管块按需 MCP 回退 | `https://developers.openai.com/codex/hooks` |
| Antigravity | `PUBLIC_CONTRACT` | SessionStart/PreInvocation/PostInvocation injectSteps.systemMessage | `https://www.antigravity.google/docs/hooks` |
| Claude Code | `PUBLIC_CONTRACT` | SessionStart additionalContext / initialUserMessage / sessionTitle 与插件 hooks | `https://code.claude.com/docs/en/hooks` |
| DSH | `PUBLIC_CONTRACT` | ctx.systemPrompt.section 读取 Core 发布的 dsh-delivery 缓存 + sessionflow_* 工具 | `voyager/integrations/dsh_delivery.py` |
| ZCode | `PUBLIC_CONTRACT` | ~/.zcode/cli/config.json hooks.events.SessionStart + hookSpecificOutput.additionalContext | `voyager/integrations/zcode.py` |
| Grok | `PUBLIC_CONTRACT` | --rules / --append-system-prompt 与 Grok hooks（被动 hook stdout 忽略） | `https://docs.grok.com/build/cli/reference` |
| Cursor | `PUBLIC_CONTRACT` | sessionStart additional_context（fire-and-forget）与 postToolUse additional_context | `https://cursor.com/docs/hooks` |
| Kiro | `PUBLIC_CONTRACT` | SessionStart exit 0 的 STDOUT 加入 agent context；支持 session_type matcher | `https://kiro.dev/docs/hooks/types` |
| OpenCode | `PUBLIC_CONTRACT` | server 插件 ctx.session.hook('context') / ctx.session.hook('prompt') 注入事实；与原始历史严格区分 | `https://opencode.ai/docs/build/plugins/server` |

## C7 新聊天记录自动回流 (`new_history_reflow`)

| 宿主 | 证据等级 | 说明 | 来源 |
| --- | --- | --- | --- |
| WorkBuddy | `NO_SUPPORT_PATH_FOUND` | 无公开新消息事件/自动附着 API；MCP-assisted 明确不自动关联 | `docs/DESKTOP_HOSTS.md` |
| Codex | `PUBLIC_CONTRACT` | CLI NDJSON item.* / hooks；Desktop 无公开事件订阅 | `docs/R46-report.md` |
| Antigravity | `PUBLIC_CONTRACT` | stream-json / ACP session/update；App/IDE 无公开事件订阅 | `docs/R46-report.md` |
| Claude Code | `PUBLIC_CONTRACT` | 项目 JSONL 读取 + Stop/PostToolUse hooks + stream-json | `docs/R46-report.md` |
| DSH | `PUBLIC_CONTRACT` | dsh_sync 增量扫描 .zstd + agent/turn-stopping、session/flush 事件 | `voyager/integrations/dsh_runtime.py` |
| ZCode | `OPEN_SOURCE_SOURCE` | 会话索引扫描与 pending attach（需真实 hook 证据确认自动回流） | `voyager/adapters/zcode.py` |
| Grok | `PUBLIC_CONTRACT` | chat_history.jsonl / updates.jsonl 索引与 --rules 规则刷新 | `voyager/integrations/grok.py` |
| Cursor | `PUBLIC_CONTRACT` | transcript_path / CURSOR_TRANSCRIPT_PATH 只读索引 + stop 钩子 | `https://cursor.com/docs/hooks` |
| Kiro | `OPEN_SOURCE_SOURCE` | SessionEnd/Stop 钩子与索引扫描（IDE 仅运行 SessionStart） | `https://kiro.dev/docs/hooks/types` |
| OpenCode | `PUBLIC_CONTRACT` | ctx.event.subscribe + Server.OnEvent('session.updated') + Core 增量扫描与 pending 自动附着 | `https://opencode.ai/docs/build/plugins/server` |

## C8 官方插件/SDK/扩展协议 (`official_plugin_or_sdk`)

| 宿主 | 证据等级 | 说明 | 来源 |
| --- | --- | --- | --- |
| WorkBuddy | `PUBLIC_CONTRACT` | MCP、Skill、Commands、Agents、Enterprise Hooks、Open API；无桌面 UI 插件 SDK | `https://www.workbuddy.cn/docs/workbuddy/Overview` |
| Codex | `PUBLIC_CONTRACT` | hooks.json、MCP、Skills、App Server JSON-RPC、TS/Python SDK | `https://developers.openai.com/codex/hooks` |
| Antigravity | `PUBLIC_CONTRACT` | hooks.json、插件包、ACP v1、MCP、agy CLI stream-json | `https://www.antigravity.google/docs/hooks` |
| Claude Code | `PUBLIC_CONTRACT` | plugins-reference、hooks、MCP、Agent SDK、CLI -p stream-json | `https://code.claude.com/docs/en/plugins-reference` |
| DSH | `PUBLIC_CONTRACT` | Cordis 插件 API、ACP profile、SDK JSON-RPC、sessionflow DSH 插件 | `docs/R46-report.md` |
| ZCode | `PUBLIC_CONTRACT` | ZCode hooks（hooks.enabled + SessionStart）、skills、MCP | `voyager/integrations/zcode.py` |
| Grok | `PUBLIC_CONTRACT` | grok plugin、hooks、MCP、ACP stdio、JSON 输出 | `https://docs.grok.com/build/cli/reference` |
| Cursor | `PUBLIC_CONTRACT` | Hooks、MCP、VS Code 扩展生态（扩展视图属于独立面板，不等价原生列表） | `https://cursor.com/docs/hooks` |
| Kiro | `PUBLIC_CONTRACT` | Hooks、Steering、Specs、MCP、Skills、Powers、ACP integrations、Kiro for VS Code | `https://docs.kiro.dev/` |
| OpenCode | `PUBLIC_CONTRACT` | @opencode/plugin Server/TUI/GUI/RPC 四部分，plugin.toml contract 1.22 + capabilities | `https://opencode.ai/docs/build/plugins/` |

## C9 现有 sessionFlow 适配器复用 (`reusable_sessionflow_adapter`)

| 宿主 | 证据等级 | 说明 | 来源 |
| --- | --- | --- | --- |
| WorkBuddy | `OPEN_SOURCE_SOURCE` | voyager/integrations/workbuddy.py 可逆 MCP+Skill 安装；voyager/adapters/workbuddy.py | `voyager/integrations/workbuddy.py` |
| Codex | `OPEN_SOURCE_SOURCE` | voyager/adapters/codex.py、voyager/integrations/codex.py 与 codex_session_start.py | `voyager/adapters/codex.py` |
| Antigravity | `OPEN_SOURCE_SOURCE` | voyager/adapters/antigravity.py、integrations/antigravity.py 与 antigravity_session_start.py | `voyager/adapters/antigravity.py` |
| Claude Code | `OPEN_SOURCE_SOURCE` | voyager/adapters/claude.py、integrations/claude.py、claude_session_start.py | `voyager/adapters/claude.py` |
| DSH | `OPEN_SOURCE_SOURCE` | voyager/adapters/dsh.py、integrations/dsh.py、dsh_runtime.py、dsh_delivery.py | `voyager/adapters/dsh.py` |
| ZCode | `OPEN_SOURCE_SOURCE` | voyager/adapters/zcode.py、integrations/zcode.py、zcode_session_start.py | `voyager/adapters/zcode.py` |
| Grok | `OPEN_SOURCE_SOURCE` | voyager/adapters/grok.py、integrations/grok.py、grok_native.py、grok_session_start.py | `voyager/adapters/grok.py` |
| Cursor | `OPEN_SOURCE_SOURCE` | voyager/adapters/cursor.py、integrations/cursor.py、cursor_session_start.py | `voyager/adapters/cursor.py` |
| Kiro | `OPEN_SOURCE_SOURCE` | voyager/adapters/kiro.py、integrations/kiro.py、kiro_session_start.py | `voyager/adapters/kiro.py` |
| OpenCode | `OPEN_SOURCE_SOURCE` | voyager/chat_sidebar.py、voyager/integrations/opencode_import.py、voyager/adapters/opencode.py、voyager/host_adapters/opencode.py | `voyager/host_adapters/opencode.py` |

## C10 用户可见功能的中文本地化 (`chinese_localization`)

| 宿主 | 证据等级 | 说明 | 来源 |
| --- | --- | --- | --- |
| WorkBuddy | `OPEN_SOURCE_SOURCE` | MCP/Skill 中文文案；宿主 UI 不提供第三方语言包契约 | `voyager/integrations/workbuddy.py` |
| Codex | `OPEN_SOURCE_SOURCE` | AGENTS.md/Skill 可中文；桌面 UI 无第三方语言包契约 | `voyager/integrations/codex.py` |
| Antigravity | `OPEN_SOURCE_SOURCE` | 注入文本可中文；宿主 UI 无第三方语言包契约 | `voyager/integrations/antigravity.py` |
| Claude Code | `OPEN_SOURCE_SOURCE` | Skill/注入文本可中文；宿主 UI 无第三方语言包契约 | `voyager/integrations/claude.py` |
| DSH | `OPEN_SOURCE_SOURCE` | systemPrompt.section 与 MCP 工具文案可中文；宿主 UI 无第三方语言包契约 | `voyager/integrations/dsh_delivery.py` |
| ZCode | `OPEN_SOURCE_SOURCE` | statusMessage/注入文本可中文；宿主 UI 无第三方语言包契约 | `voyager/integrations/zcode.py` |
| Grok | `OPEN_SOURCE_SOURCE` | 规则/注入文本可中文；TUI 无第三方语言包契约 | `voyager/integrations/grok_native.py` |
| Cursor | `OPEN_SOURCE_SOURCE` | 注入文本可中文；宿主 UI 无第三方语言包契约 | `voyager/integrations/cursor.py` |
| Kiro | `OPEN_SOURCE_SOURCE` | Steering/注入文本可中文；宿主 UI 无第三方语言包契约 | `voyager/integrations/kiro.py` |
| OpenCode | `PUBLIC_CONTRACT` | GUI 插件 locales/zh-CN.json + I18n.T，保留宿主语言与英文回退 | `https://opencode.ai/docs/build/plugins/gui` |

