# 公开路线图：产品交付、桌面宿主接入与长期维护

> sessionFlow 将分散在本机的 Agent 历史编译成下一个 Agent 真正需要的上下文。
> 本路线图按**用户可安装、可使用、可维护**的主线组织，不再以内部工程阶段编号为主线。

**当前正式发布版本（可直接安装）：** Core `v1.10.0` / Plugin `v1.5.0` /
Bridge schema `1`。仓库内安装命令固定指向不可变的 `v1.10.0` tag。兼容矩阵见
[维护指南](MAINTENANCE.md)，每项声明的证据边界见
[权威验证矩阵](verification-matrix.md)。桌面接入行为只在隔离环境通过确定性测试与
合成 provider 历史验证；真实宿主消费统一为
`NOT VERIFIED — REAL PROVIDER EXECUTION PROHIBITED`。`v1.9.0` 仍为上一正式版本。

**已准备的候选版本（尚未发布）：** Core `v1.11.0` / Plugin `v1.5.0` /
Bridge schema `1`。新增只读项目发现、共享时间线与游标分页、稳定事件身份、
WorkBuddy MCP 配置正确性、只读 SQLite 句柄生命周期修复、历史保真与注入记录隔离、
增量 Bridge ops，以及**实验性** OpenCode 官方原生导入（仅真实 CLI 已验证；
GUI/TUI、点击、模型消费与新历史回流均 `NOT VERIFIED`）。中文 VS Code 面板与
Dashboard 为可选辅助功能。Codex `thread/inject_items` 仅为源码级候选，尚未实现。
候选版获批并打 tag 前，正式安装 pin 保持 `v1.10.0`。详见
[releases/v1.11.0.md](releases/v1.11.0.md)。

历史工程阶段记录已归档：
[旧版 Continuity Engine 路线图](archive/roadmap-legacy-continuity-engine.zh-CN.md)
([English](archive/roadmap-legacy-continuity-engine.md))。它属于历史档案，不是当前计划。

---

## 1. v1.9.0 今天交付什么

以下能力**已正式发布并可安装**：

- 覆盖十种 Agent 格式的本地优先索引（Codex、Claude Code、DSH、Grok CLI、ZCode、
  Cursor、Kiro、Antigravity、OpenCode、WorkBuddy），对 provider 文件只读打开。
- WorkThread、checkpoint、结构化当前任务状态、Full/Delta 接续、目标排序与上下文预算。
- 共享同一编译器的 CLI、MCP server、stdio API、DSH 插件（七个 `sessionflow_*` 工具）
  与 VS Code 界面。
- Claude Code、Codex CLI、Grok CLI 的原生 `SessionStart` hook；这三类 **CLI 表面**
  有带日期的历史 zero-touch 实测记录。
- Evidence Verify、存储诊断、安全备份、watcher 咨询锁，以及歧义 WorkThread 拒绝
  （仓库存在多个活动线程时不返回默认接续）。

**v1.9.0 不提供什么：** 它没有为 Codex Desktop、WorkBuddy Desktop、Antigravity 提供
已验证的桌面 zero-touch 旅程。打开桌面应用就期望自动出现上一个 Agent 的工作上下文，
不是 v1.9.0 的承诺。

---

## 2. v1.10.0 候选 — 桌面宿主接入

v1.10.0 候选**不新增底层架构、不新增 Provider、不改变 Bridge schema**。它让现有 Core
能力真正进入用户日常打开的三个桌面宿主，并修复中断交付可能永久丢失上下文的问题。
Store schema 有**只增不减**的迁移（项目身份表与 `threads.project_id` / `origin`）；
Plugin v1.5.0 仍是兼容搭配。

| 宿主 | 候选改动 | 接入方式 | 真实宿主消费 |
|---|---|---|---|
| **Codex Desktop** | 共享目录绑定守卫（`validate_bindable_path`）、八态只读 `diagnose()`（通过 `integrate status`）、托管 Skill 块中的按需 MCP-assisted fallback；明确 `[L0 Thread State]` 只是模型接续提示而非交付 ACK | `SessionStart` hook + 按需 MCP fallback | `NOT VERIFIED` |
| **WorkBuddy Desktop** | 可检查、可撤销的 MCP 配置生成（`$WORKBUDDY_CONFIG_DIR/mcp.json`）与 `voyager-continuity` Skill；`integrate install/status/remove workbuddy`；不猜测会话 ID 的 attach 契约 | `MCP_ASSISTED`，`zero_touch=False`，`auto_attach=False` | `NOT VERIFIED` |
| **Antigravity** | 兼容 legacy `PreInvocation`，不重复注册、不强制迁移；`install/verify/remove` 加固；条件原子 frontier 回滚；硬终止后恢复未确认 frontier | 原生 `PreInvocation` hook（`SessionStart` / `PreInvocation`） | `NOT VERIFIED` |

**三者共同的诚实边界：** 候选可以注册配置、输出协议合法的上下文、在交付中断后恢复
Full Context。桌面宿主是否在真实模型轮次中消费并使用了该上下文，本仓库**未验证**。
不宣称任何桌面 zero-touch（L4）或新工作自动回流原 WorkThread（L5）路径。命令、状态
解释与自然验收步骤见[桌面宿主使用说明](DESKTOP_HOSTS.zh-CN.md)。

### 候选中的交付正确性修复

- **并发 Hook 安全：** Antigravity receiver 状态使用单一 `BEGIN IMMEDIATE`
  原子读-改-写事务；失败 Hook 只回滚自己的 frontier 与去重戳，不覆盖其他 Hook
  已提交的状态。
- **硬终止恢复：** 当 stdout Hook 进程已提交 frontier、却在输出协议 stdout 前终止时，
  下一次调用清除未确认 frontier 并回退到 Full Context，避免永久跳过未交付事件。
  `prepared`、`emitted`、`consumed` 严格区分，不伪造宿主 ACK。
- **项目身份安全：** Codex Desktop 项目不能绑定到共享 provider 目录、workspace root
  或 `.workbuddy-ai` 目录；仅允许绑定具体项目 leaf。

---

## 3. 四条主线

### A. 产品交付

1. **保持已发布 tag 可复现。** 在 v1.11.0 候选审核、打 tag 并发布之前，`v1.10.0` 仍是固定安装目标。
2. **发布 v1.10.0，Plugin 保持 v1.5.0。** Bridge schema 保持 `1`；Store schema
   有只增不减的迁移（项目身份表与 `threads.project_id` / `origin`）。Plugin v1.5.0
   与 Core v1.10.0 功能兼容。版本递增面向桌面能力与使用清晰度，不是协议破坏。
3. **统一发布门禁。** 打 tag 前完成全量回归、wheel/sdist 构建、隔离安装、升级回滚
   演练与发布一致性检查。tag 不可变；未经明确授权不做任何远端操作。
4. **公开文案一致。** README、Quickstart、Changelog、能力矩阵、验证矩阵、维护指南
   与桌面宿主说明严格区分「已发布」与「候选」，区分「配置生成成功」与「宿主已消费」。

### B. 桌面宿主接入

1. **Codex Desktop：** 项目绑定安全、八态诊断、按需 MCP fallback，不恢复无条件首轮查询。
2. **WorkBuddy Desktop：** 可安装、可检查、可撤销的 MCP + Skill 配置；显式 `thread_id`
   接续与不猜测的 `voyager_thread_attach`；不写私有数据库、不注入 UI。
3. **Antigravity：** 保留 legacy 配置、不重复注册、原子 frontier 处理、Unicode/surrogate
   安全，以及中断后 Full Context 恢复。
4. **宿主层事实：** stdout 写入等于 `CONTEXT_EMITTED`，绝不等于宿主 ACK。不建设 ACK
   服务、消息队列或两阶段提交框架。

### C. 真实使用与自然验收

1. 在[桌面宿主使用说明](DESKTOP_HOSTS.zh-CN.md)中为三个宿主分别给出自然验收步骤，
   让持有真实账户的用户自行验证宿主消费，本仓库不发送合成测试 prompt。
2. 三宿主 × 双项目 × 双线程旅程在隔离测试中确定性覆盖：正确项目身份、正确
   WorkThread、不泄漏另一项目上下文、Full/Delta、无变化不重复、Hook 失败 fallback、
   新会话关联。
3. **由真实使用驱动优先级。** 日常桌面使用中暴露的真实缺陷优先于推测性的 Adapter
   扩张或新架构建设。

### D. 长期维护

1. **验证矩阵是权威来源。** 任何文档不得把 UNIT/INTEGRATION 提升为 LIVE VERIFIED；
   带日期的历史实测不得改标为当前验证。
2. **Provider 格式漂移。** 合成 fixture 与幂等增量扫描仍是 vendor 改动存储布局时的
   第一道防线。
3. **隐私与安全。** provider 文件保持只读，无遥测、无账户；接续包视为私有内容。
   共享目录绑定守卫与歧义线程拒绝是不可退让的硬约束。
4. **可持续的发布机制。** 兼容矩阵、release notes 与固定安装一致性检查随每个 tag 同步。

---

## 4. 验证纪律

| 证据类别 | 允许的表述 |
|---|---|
| `UNIT` / `INTEGRATION` | 隔离测试中的确定性行为，使用合成 provider 历史与 Mock Host。不代表宿主消费。 |
| `INSTALL-ONLY` | 配置或产物已安装并回读。不代表宿主激活或模型使用。 |
| `LIVE-HISTORICAL` | 某台机器某一天的实测记录；绝不等同于每次安装的固有属性。 |
| `NOT VERIFIED` | 证据不足。代码实现与单元测试不能提升该状态。 |

v1.10.0 候选的桌面工作目前为 `UNIT` + `INTEGRATION`。各 Provider 见
[verification-matrix.md](verification-matrix.md)，三个桌面宿主见
[DESKTOP_HOSTS.zh-CN.md](DESKTOP_HOSTS.zh-CN.md)。

---

## 5. 本周期明确的非目标

- 不新增 Provider、不重写 Core 架构、不改变 Bridge schema。
- 不向任何桌面宿主写入私有数据库或注入 UI。
- 不伪造宿主 ACK，不建设 ACK 服务或消息队列。
- 不恢复 Codex 中无条件首轮 MCP 查询。
- 不凭 cwd 或最近更新时间猜测 provider session ID。
- 未经明确授权，不执行真实宿主/模型调用，不 push、merge、tag 或 release。
