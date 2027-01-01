# R47.2 — 各 Agent 原生聊天共享集成能力矩阵

状态（R47.4 更新）：公开契约与源码调查 + 隔离非模型确定性验证；**OpenCode 2.0.29 已取得分层真实证据**
（真实 CLI、真实原生列表查询、基于真实导出的确定性回流，来自 R47.3-A 授权隔离验收）；**全部 10 个宿主的
`REAL_HOST_VERIFIED` 仍为 0 项**——没有任何宿主完成原生聊天共享的完整真实验收。

证据等级：`PUBLIC_CONTRACT` 公开契约 / `OPEN_SOURCE_SOURCE` 实际源码（源码级） / `DET_ON_REAL_EXPORT` 基于真实导出数据的确定性回流（sessionFlow 侧逻辑，非宿主行为） / `REAL_CLI_VERIFIED` 真实 CLI 命令的退出码与输出 / `REAL_LIST_QUERY_VERIFIED` 真实原生列表查询（数据层，非 GUI/TUI 渲染） / `DETERMINISTIC_VERIFIED` 隔离非模型确定性验证 / `REAL_HOST_VERIFIED` 真实宿主完整验收（GUI/TUI 显示 + 点击 + 模型上下文） / `UNVERIFIED` 未验证 / `NO_SUPPORT_PATH_FOUND` 未找到支持路径。

分层等级相加**不等于** `REAL_HOST_VERIFIED`：后者指该能力在真实宿主上对用户完整可见可用，目前无任何一格达到。

## 1. 原生列表共享总览

| 宿主 | 项目列表 | 聊天列表 | 外部导入 | 原生身份 | 点击接续 | 上下文消费 | 自动回流 | 中文界面契约 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| WorkBuddy | ✗ | ✗ | ✗ | ✓(仅 Code CLI) | ✗ | ✓(Desktop 适用面 ?) | ✗ | ✗ |
| Codex | ✗ | ✗ | ✓(限 Claude/Cursor 近 30 天) | ✓ | ✓(CLI/App Server) | ✓ | ✓(CLI) | ✗ |
| Antigravity | ✗ | ✗ | ✗ | ✓ | ✓(CLI/IDE hooks) | ✓ | ✓(CLI) | ✗ |
| Claude Code | ✗ | ✗ | ✗ | ✓ | ✓(CLI) | ✓ | ✓ | ✗ |
| DSH | ✗ | ✗ | ✗ | ✓ | ✓(ACP) | ✓ | ✓ | ✗ |
| ZCode | ✗ | ✗ | ✗ | ? | ? | ✓ | ✓(源码) | ✗ |
| Grok | ✗ | ✗ | ✓(仅 Claude Code) | ✓ | ✓(TUI/CLI) | ✓ | ✓ | ✗ |
| Cursor / Grok Build | ✗ | ✗ | ✗ | ✓ | ✗(Agents Window) | ✓ | ✓ | ✗ |
| Kiro | ✗ | ✗ | ✗ | ✓(CLI V3) | ✓(CLI/ACP) | ✓ | ✓(源码) | ✗ |
| OpenCode 2.0.29 | ◐(真实列表查询) | ◐(真实列表查询) | ◐(真实 CLI) | ◐(真实 CLI) | ✓(源码级) | ✓(契约) | ◐(真实导出+确定性) | ◐(真实 CLI) |

✓ 仅表示该能力存在公开契约或现有源码实现，**不代表真实宿主已验收**；◐ 表示取得了分层真实证据但完整能力未在真实宿主验收（GUI/TUI 显示、点击、模型上下文、自动同步未验证）；✗ 表示未找到支持路径；? 表示未验证。OpenCode 各格引用的真实运行步骤见生成明细的"来源"列（`…run2-acceptance-result.json#S…`）。

**版本锁定后的形态界定（R47.3）**：`sidebar.section`（GUI 插件 `AddSlot`，实验性 contract 1.22）仅存在于上游 ≥ 2.6.x，**锁定版本 2.0.29 源码中不存在**；它本来也只是在宿主侧栏内新增插件渲染区，不等于扩展默认原生列表。在 2.0.29 上进入默认原生列表的官方路径是 `session import`：导入会话与原生会话在 `session.list` 查询模型上不可区分（R47.3-A 真实列表查询 S2/S3/S9），但 **TUI/Desktop 的实际渲染与点击打开尚未验证**。其余 9 个宿主是「未找到公开支持路径」，并非绝对不可能实现。

**已知限制（R47.4）**：2.0.29 没有向已存在原生会话追加历史的官方接口（同 id 导入 → 409 不写入；`prompt`/`synthetic` 仅入队并唤醒模型；`fork` 产生子会话）。共享聊天在别处有新轮次时，再次打开只能新建一个完整快照的原生会话，旧会话保留不变；仅当既有原生会话已含当前全部历史时才续用它。

逐能力 10×10 明细与每条来源 URL/仓库路径以 `voyager/host_adapters/base.py::HOST_MATRIX` 为单一事实源：

- 自动生成明细：`docs/r472/capability-matrix-detail.md`（`python docs/r472/acceptance-harness/render_matrix.py <repo-root>`）
- 桥接 JSON 导出：`native_host_matrix` op（附加 `real_evidence_layers` / `real_evidence_run` / `unverified_aspects`）

## 2. 核心裁决（规格 / 实现 / 观察分离）

- **规格（用户要求）**：在每个 Agent 自己的原生项目列表与聊天侧栏中，直接展示其他 Agent 的共享项目与历史聊天；点击聊天即可在当前 Agent 中继续；新产生的聊天自动进入同一个共享会话；不需要独立客户端、固定面板、手动 MCP 查询或 CLI 交接。
- **实现（公开契约允许的范围）**：10 个宿主中 9 个没有原生项目/聊天列表注入或任意外部历史导入的公开契约；OpenCode 具备官方原生会话导入（2.0.29）。
- **观察（R47.3-A 真实运行 + 本轮）**：OpenCode 的导入、导出回验、列表查询、项目隔离、重复导入、回滚与并发归属在隔离真实宿主上 15/15 PASS；确定性链路「真实导出 → 索引 → 附着 → 下一载荷不重复」成立。**GUI/TUI 实际显示、点击打开与恢复、模型上下文消费、真实新消息回流与自动双向同步未验证。**

## 3. 真实宿主验收状态（R47.4）

| 层 | 状态 |
| --- | --- |
| 真实 CLI 命令（import/export/list/delete/--version） | **已获得**（R47.3-A，OpenCode 2.0.29 隔离 standalone） |
| 真实原生列表查询（`session list` = `GET /api/session`） | **已获得**：导入会话可见、重复导入无第二条、项目隔离、子会话不进根列表 |
| 基于真实导出的确定性回流 | **已获得**：S13 |
| GUI/TUI 实际显示 | 未验证（M1 TUI `/sessions`、M2 Desktop/Web 首页） |
| 点击打开与恢复 | 未验证（M3；`opencode --session <id>` 仅源码级） |
| 模型上下文消费 / 自动双向同步 | 未验证（M4 / 未建设） |
| `REAL_HOST_VERIFIED` | **全部宿主 0 项** |

不得把分层真实证据表述为「OpenCode 原生聊天共享已完成」，也不得再以「全部宿主真实验证为 0」掩盖已取得的真实 CLI 与列表查询证据。
