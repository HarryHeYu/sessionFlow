# R47.2 — 受阻宿主所需官方能力（功能请求草案，未提交上游）

本文件仅为后续与宿主厂商沟通准备的需求草案。**本轮未向任何上游提交 Issue、PR 或功能请求。**

## 共同最小接口（所有受阻宿主）

| 编号 | 官方能力 | 用途 |
| --- | --- | --- |
| F1 | 原生项目列表与聊天列表的受支持扩展点（声明式贡献或注册 API） | 在宿主自己的原生侧栏展示跨 Agent 共享项目与历史聊天 |
| F2 | 外部会话导入 API（结构化 transcript + 映射的 `native_session_id`） | 不用伪造私有 DB、不注入渲染进程即可创建真实原生聊天 |
| F3 | 当前原生会话身份读取与按 ID 打开/恢复 API | 点击共享聊天后保持逻辑聊天身份一致 |
| F4 | 会话创建 / 消息追加 / 事件订阅契约 | 新消息自动回流同一逻辑聊天 |
| F5 | 用户可见文案的语言包或本地化契约 | 新增功能默认简体中文且保留宿主语言设置 |

## 宿主专属缺口

| 宿主 | 已知可用 | 缺失的官方能力（草案） |
| --- | --- | --- |
| WorkBuddy Desktop | MCP、Skill、Enterprise Hooks（Code CLI）、Open API | 第三方侧栏/任务列表扩展契约；原生会话创建/恢复/导入 API；当前 conversationId 读取 API；会话事件订阅 |
| Codex Desktop | hooks、MCP、App Server/SDK（CLI）、Settings→Import | 原生 thread list 注入或外部会话导入 beyond Claude Code/Cowork/Cursor 30 天；Desktop 当前会话 ID 读取与事件订阅 |
| Antigravity App/IDE | hooks `conversationId`、ACP v1、agy CLI | App/IDE 会话在 `agy acp` 的 `-32002` 限制；原生会话列表扩展；任意外部 transcript 导入 |
| Claude Code | plugins（skills/agents/hooks/MCP/LSP）、`--resume` | 原生会话列表扩展；外部会话导入；桌面 UI 语言包 |
| Cursor / Grok Build Agents Window | hooks `sessionStart`/`additional_context`、`workspaceOpen` pluginPaths | 原生聊天列表注入；按 ID 打开/恢复 Agents Window 会话；外部 transcript 导入 |
| Kiro | SessionStart hooks、Steering、Specs、MCP、ACP | 原生聊天列表扩展；外部会话导入；IDE 当前会话 ID 与事件订阅 |
| Grok CLI TUI | `grok import`（仅 Claude Code）、`/resume`、`sessionId`、hooks | 任意 Provider 外部会话导入；TUI `/resume` 选择器的受支持外部项贡献 |
| ZCode | `SessionStart` hook + `additionalContext` | 稳定的原生 `session_id` 字段文档；原生恢复参数文档；会话列表扩展 |
| DSH | Cordis 插件 `systemPrompt.section`、生命周期事件、ACP `session/list|resume` | 桌面/Web UI 原生会话列表扩展；ACP `session/load` 或外部会话导入 |

## 上游贡献评估（开源宿主）

- **OpenCode**：已存在公开 GUI 插件槽位 + RPC + 官方 `session import`，无需上游接口贡献即可实现最小原生侧栏集成；GUI API 仍为 experimental（contract 1.22），后续需跟踪契约稳定性。
- **DSH**：`sessionflow` Cordis 插件已通过 `systemPrompt.section` 与生命周期事件完成上下文消费与自动回流；若要进入原生聊天列表，仍需上游新增列表贡献接口（F1/F2）。
- **Claude Code / Codex CLI / Antigravity CLI / Grok CLI / Kiro CLI**：已具备 hooks/CLI 级上下文注入与恢复能力，但列表级共享需各自上游新增 F1/F2，不能通过私有 DB 写入或渲染进程注入代替。
