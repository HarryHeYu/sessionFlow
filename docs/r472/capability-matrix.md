# R47.2 — 各 Agent 原生聊天共享集成能力矩阵

状态：公开契约与源码调查 + 隔离非模型确定性验证；**无真实宿主验证**。

证据等级：`PUBLIC_CONTRACT` 公开契约 / `OPEN_SOURCE_SOURCE` 实际源码 / `DETERMINISTIC_VERIFIED` 确定性验证 / `REAL_HOST_VERIFIED` 真实宿主验证 / `UNVERIFIED` 未验证 / `NO_SUPPORT_PATH_FOUND` 未找到支持路径。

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
| OpenCode | ✓(shell slot) | ✓(侧栏新增区，非默认列表) | ✓(官方 session import) | ✓(官方导入回验) | ✓ | ✓ | ✓ | ✓(locales) |

✓ 仅表示该能力存在公开契约或现有源码实现，**不代表真实宿主已验收**；✗ 表示未找到支持路径；? 表示未验证。

**唯一具备宿主侧栏命名 shell slot 挂载公开契约的宿主：OpenCode（GUI 插件 `sidebar.section`，实验性 contract 1.22）。**

**重要形态界定**：`sidebar.section` 属于 OpenCode 应用 shell 的 `Sidebar and home` 命名 slot，官方定义是「在命名 shell slot 内添加内容」，即**在宿主侧栏内新增插件渲染区**，不等于直接扩展默认原生聊天/会话列表模型；`session.panel.new.list`（`Session and panels` 分组）的具体列表融合行为亦未在文档定义。因此 OpenCode 当前形态与用户「原生聊天列表中直接展示」的规格仍有差距，需真实宿主验证或上游接口确认。其余 9 个宿主是「未找到公开支持路径」，并非绝对不可能实现。

逐能力 10×10 明细与每条来源 URL/仓库路径以 `voyager/host_adapters/base.py::HOST_MATRIX` 为单一事实源：

- 自动生成明细：`docs/r472/capability-matrix-detail.md`（`python docs/r472/acceptance-harness/render_matrix.py <repo-root>`）
- 桥接 JSON 导出：`native_host_matrix` op

## 2. 核心裁决（规格 / 实现 / 观察分离）

- **规格（用户要求）**：在每个 Agent 自己的原生项目列表与聊天侧栏中，直接展示其他 Agent 的共享项目与历史聊天；点击聊天即可在当前 Agent 中继续；新产生的聊天自动进入同一个共享会话；不需要独立客户端、固定面板、手动 MCP 查询或 CLI 交接。
- **实现（公开契约允许的范围）**：10 个宿主中 9 个没有原生项目/聊天列表注入或任意外部历史导入的公开契约；OpenCode 具备实验性 GUI 侧栏槽位与官方原生会话导入。
- **观察（本轮验证）**：OpenCode 最小适配器完成隔离非模型确定性验证；**全部 10 个宿主的真实宿主验收均为未执行**。

## 3. 真实宿主验收状态

本轮全部宿主的 `REAL_HOST_VERIFIED` 均为 **0 项**。不得把公开契约、源码实现或浏览器/测试桩验证表述为真实宿主交互通过。
