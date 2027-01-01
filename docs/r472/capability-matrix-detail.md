# R47.2 → R47.4 — 10 宿主 × 10 能力明细（由 HOST_MATRIX 生成）

单一事实源：`voyager/host_adapters/base.py::HOST_MATRIX`。
生成命令：`python docs/r472/acceptance-harness/render_matrix.py <repo-root>`。
本文件由脚本生成，请勿手工修改。

证据等级：`PUBLIC_CONTRACT` 公开契约 / `OPEN_SOURCE_SOURCE` 实际源码（源码级） / `DET_ON_REAL_EXPORT` 基于真实导出数据的确定性回流（sessionFlow 侧逻辑，非宿主行为） / `REAL_CLI_VERIFIED` 真实 CLI 命令的退出码与输出 / `REAL_LIST_QUERY_VERIFIED` 真实原生列表查询（数据层，非 GUI/TUI 渲染） / `DETERMINISTIC_VERIFIED` 隔离非模型确定性验证 / `REAL_HOST_VERIFIED` 真实宿主完整验收（GUI/TUI 显示 + 点击 + 模型上下文） / `UNVERIFIED` 未验证 / `NO_SUPPORT_PATH_FOUND` 未找到支持路径。

真实宿主证据分层（R47.4）：全部宿主的 `REAL_HOST_VERIFIED` 均为 **0 项**——没有任何宿主完成原生聊天共享的完整真实验收，OpenCode 也不例外。已取得的分层真实证据（`REAL_CLI_VERIFIED` 4 项、`REAL_LIST_QUERY_VERIFIED` 2 项、`DET_ON_REAL_EXPORT` 1 项）仅来自 OpenCode 的 R47.3-A 授权隔离非模型验收（`docs/r473/acceptance/evidence/run2-acceptance-result.json`），且每一格都在来源中引用了该运行的通过步骤；这些分层证据相加也不等于 `REAL_HOST_VERIFIED`。尚未验证：GUI/TUI 实际显示、点击打开与接续、模型上下文消费、自动双向同步。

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
| OpenCode | `REAL_LIST_QUERY_VERIFIED` | 官方导入 --directory 经 location.get→project.resolve 写入 session_v2.project_id/directory；真实运行：导入会话出现在该项目自己的 session list（directory/projectId 一致），不出现在其他项目的列表。GUI 项目列表的实际显示未验证；sidebar.section 仅上游 ≥2.6.x | `anomalyco/opencode@042d0832 packages/core/src/session/transfer.ts; docs/r473/acceptance/evidence/run2-acceptance-result.json#S2,S9` |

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
| OpenCode | `REAL_LIST_QUERY_VERIFIED` | 官方 session import 经 SessionEvent.Created→projector 写入 session_v2（root）；session.list（GET /api/session）是同一张表按 project/directory + parent_id IS NULL 的查询，TUI /sessions 与 Desktop/Web 首页均调用它。真实运行：导入会话出现在该原生列表查询，与原生会话在列表模型上不可区分；重复导入不产生第二条；子会话不进根列表。TUI/Desktop 的实际渲染未验证 | `anomalyco/opencode@042d0832 packages/core/src/session/{transfer,store,projector}.ts; docs/r473/acceptance/evidence/run2-acceptance-result.json#S2,S3,S6,S8,S9` |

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
| OpenCode | `REAL_CLI_VERIFIED` | POST /api/experimental/session/import（CLI opencode session import <json> --standalone --directory）。真实 CLI：创建、同 id 409 不覆盖（宿主内已续聊 / 外来内容均不删除）、导出逐字回验（1,000 条无截断）、回验失败只回滚本次创建、并发导入只有一个创建者、删除只限本轮确认创建的会话。不能向已有原生会话追加历史——2.0.29 无增量更新接口（R47.4） | `anomalyco/opencode@042d0832 packages/core/src/session/transfer.ts; docs/r473/acceptance/evidence/run2-acceptance-result.json#S2,S3,S4,S5,S6b,S7,S11,S12,S10` |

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
| OpenCode | `REAL_CLI_VERIFIED` | 导出回验返回 info.id 与 location.directory；真实运行中与计划 id / 请求目录一致才 host_confirmed；已存在会话须以前缀内容匹配确认（外来内容 → content_mismatch、不删除），绝不凭 ses_ 前缀 | `voyager/integrations/opencode_import.py; docs/r473/acceptance/evidence/run2-acceptance-result.json#S2,S5,S12,S13` |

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
| OpenCode | `OPEN_SOURCE_SOURCE` | opencode --session <id>（继续，不存在则创建）/ run --session / acp --session；TUI /sessions 选择器与 Desktop/Web 首页点击打开同一会话——源码级。真实点击打开与恢复未验证（需人工：R47.3-A M1–M4）；2.0.29 无会话深链 | `anomalyco/opencode@042d0832 packages/cli/src/commands/commands.ts; docs/r473/R47.3-A-report.md` |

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
| OpenCode | `PUBLIC_CONTRACT` | server 插件 ctx.session.hook('context') / ctx.session.hook('prompt') 注入事实；与原始历史严格区分。模型对共享上下文的消费未验证（未授权调用模型） | `https://opencode.ai/docs/build/plugins/server` |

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
| OpenCode | `DET_ON_REAL_EXPORT` | 真实导出 → 扫描索引 → resolve_pending_attaches 按精确原生 id 附着到同一 WorkThread → pending 关闭 → 下一载荷不重复：基于真实导出数据的 sessionFlow 确定性链路（不是宿主行为）。宿主内真实续聊后的自动回流、以及自动双向同步均未验证；2.0.29 无原生历史增量追加 | `voyager/host_adapters/opencode.py; docs/r473/acceptance/evidence/run2-acceptance-result.json#S13` |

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
| OpenCode | `OPEN_SOURCE_SOURCE` | 2.0.29：JS 插件 {id, setup(ctx)}（ctx.session.hook / ctx.event.subscribe / ctx.rpc.register）+ HTTP API（/api/session*，/openapi.json），其中 import/export/list/delete 已由真实 CLI 执行；plugin.toml contract 1.22 的 GUI 插件仅上游 ≥2.6.x | `anomalyco/opencode@042d0832 packages/plugin/src/promise/adapter.ts; docs/r473/acceptance/evidence/run2-acceptance-result.json#S2,S3,S10` |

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
| OpenCode | `REAL_CLI_VERIFIED` | 适配器路径在真实宿主上执行：import_native_chat → host_confirmed（导出回验）→ lease + pending 记录 → 附着；R47.4：B1 已含当前全部历史时续用 B1，不再重复创建 | `voyager/host_adapters/opencode.py; docs/r473/acceptance/evidence/run2-acceptance-result.json#S13` |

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
| OpenCode | `REAL_CLI_VERIFIED` | 中文会话标题经真实导入保留，并在原生列表查询中一致返回（合成中文标题）；宿主 UI 本身无第三方语言包契约，GUI 插件 locales 仅上游 ≥2.6.x | `docs/r473/acceptance/evidence/run2-acceptance-result.json#S2` |

