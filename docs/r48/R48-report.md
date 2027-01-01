# R48 — 原生宿主路径收敛与发布范围审查报告

**结论摘要**：接受并冻结 R47.4；Phase A 代码级核对未发现需修改代码的明确正确性缺陷；Phase B 在三个优先宿主中，**Codex（rust-v0.157.1）找到唯一具备「对已有原生会话做非模型历史增量追加」的官方路径 `thread/inject_items`**，WorkBuddy 与 Antigravity 仅找到恢复/分叉/ACP 会话查看路径，未找到任意外部历史导入或默认原生聊天列表注入的公开路径。Phase C 现有共享会话核心足以表达当前契约，不需新增表或常驻服务。Phase D 给出 v1.11.0 建议发布范围与门禁。Phase E 给出 OpenCode 2.0.29 真实 GUI/TUI 验收的隔离条件与阻塞。本轮不合并、不发布、不启动任何真实宿主。

证据分层：`OFFICIAL_DOC` 官方文档、`SOURCE_PINNED` 已安装版本对应源码、`REAL_CLI` 真实 CLI 执行证据、`DETERMINISTIC` 隔离确定性验证、`CONTRACT_ONLY` 契约/桩层、`UNVERIFIED` 未验证、`NO_PUBLIC_PATH_FOUND` 未找到公开支持路径（不等于绝对不可能）。

---

## 1. R47.4 冻结核验（交付 1）

| 项 | 实测值 | 结论 |
|---|---|---|
| 实现 Commit | `656e0e72d16b5f075210f36e5698a944bba69dfc` | 冻结 |
| 实现 Tree SHA | `e78fe5c07dd581015018b956dae20703c238f7ae` | 一致 |
| 报告 Commit | `b0222f09a4a2c4f44f5092c2beb3ab164d165904` | 冻结 |
| 报告 Tree SHA | `ac12b6f727d5a70e0fa118359a15ae8d6f9197c8` | 与 `r48-native-convergence` HEAD 一致 |
| 冻结分支 | `r474-native-delta-sync` | 保持不动 |
| R48 工作分支 | `r48-native-convergence`（基于 `b0222f0`） | 工作区干净（0 变更） |
| Bundle | `E:/sessionflow-scratch/r474/backup/sessionflow-r451-r474.bundle` | `git bundle verify` 通过，含 `b0222f0`；SHA-256 `35651f50ddfb52cc7c3b7d500cefd164ceef87fc03c01ce6420a861f7b64dcc6` |

祖先链逐项核对通过：`58453db`（R45.1）、`344db72`（R46.1）、`e4a95e3`（B1）、`837bcef`（R47.1 实现）、`19fb535`（R47.1 报告）、`656e0e7`（R47.4 实现）全部为 `b0222f0` 祖先。保留 R45.1–R47.4 全部有效资产、历史分支与 bundle；未重复执行 920 项广幅回归、未重复 R47.3-A 真实 CLI 验收、未启动 R47.4.1。

---

## 2. OpenCode 阶段收敛裁决（交付 2，Phase A）

### 2.1 证据边界（接受，不重复验证）

- `REAL_CLI`（R47.3-A，隔离 OpenCode 2.0.29 standalone）：官方 `session import`、`session export`、`session list`、`session delete`、冲突回滚、项目隔离、1,000 条大历史逐字保真、并发导入归属、lease/pending 绑定全部 PASS（15 步）。
- `SOURCE_PINNED`（`anomalyco/opencode @ v2.0.29`）：官方导入仅创建或按相同 id 幂等返回 409，**不向已存在原生会话追加历史**；`externalAgentConfig/import` 只支持 Claude Code 与 Cursor 导入来源；`thread/resume.history` 标注 `FOR CODEX CLOUD - DO NOT USE`（Codex）。
- `UNVERIFIED`：GUI/TUI 实际展示、点击恢复、模型消费、真实新消息自动回流；已有原生会话的外部历史增量追加在 2.0.29 官方接口下不可用。
- **不绕过**：不写私有 DB、不注入内部协议、不删除旧会话、不新增固定面板；保留现有原生导入适配器与 `docs/r474/opencode-gui-tui-acceptance-plan.md`。

### 2.2 原生会话复用条件逐项核对

代码位置：`voyager/integrations/opencode_import.py::existing_native_sessions`（L501–537）、`voyager/host_adapters/opencode.py::prepare_native_chat`（L289–356）与 `import_native_chat`（L450–500）、`voyager/auto.py::resolve_pending_attaches`（L53–75）。

| 核对项 | 源码真实条件 | 裁决 |
|---|---|---|
| 可信原生会话身份 | `prepare_native_chat` 只给 `planned_session_id`（内容寻址），`native_session_id=""`、`host_confirmed=False`；仅当官方导入成功、导出回验 `verified_session_id` 与计划 id 一致、导出目录与共享项目目录一致时才给 `native_session_id` 并记 lease/pending（`official_import_export_verified`） | 符合；前缀匹配不作为身份确认 |
| WorkThread 归属 | `existing_native_sessions` 仅查询 `thread_sessions JOIN sessions WHERE thread_id=? AND provider='opencode'`；`resolve_pending_attaches` 再要求 provider、repo/cwd、出生时间、精确 native id、唯一候选、无其他线程争用 | 符合 |
| 历史前缀与来源 | `_turn_list` 取 `(is_user, text)` 文本轮次；`_is_prefix(thread_turns, native_turns)` 判定 `up_to_date`，并计算 `missing_turns`；导入载荷过滤 `INJECTED_USER_ORIGINS` 与工具/推理事件，逐个计入 `loss_report` | 符合前缀判定；身份仍由映射与导出回验决定，不靠前缀 |
| 尚未回流的新消息 | 若原生会话已有超出共享线程的新轮次，`_is_prefix` 仍为真 → 继续该会话；这些新消息在下次扫描前不进入 WorkThread，表现为 pending/待回流 | 明确降级，未伪造已同步；依赖扫描周期 |
| 并行开发与历史分叉 | 若原生会话与线程前缀分叉（`up_to_date=False`），`action="create_new_native_session"`，创建完整快照，原会话保留不变，不做静默合并或删除 | 明确降级；无自动冲突合并（属已知边界） |

**结论**：R47.4 复用条件同时覆盖可信身份、WorkThread 归属、历史前缀、未回流新消息与分叉降级，且前缀匹配不单独作为身份确认依据。未发现明确正确性反例，**本轮不修改代码**。

### 2.3 导入副本识别是否依赖可信来源

`voyager/integrations/opencode_import.py::_drop_imported_copies`（L435–472）与 `voyager/continuity.py::_imported_copy_ids` 使用共同规则：同 `(is_user, text)`、不同成员会话（`other_sid != sid`）、`Δts ≤ COPY_TS_WINDOW_S = 0.002`；成员会话来自同一 WorkThread 的 `thread_sessions` 映射，而非全库文本比对。R47.4 保真测试已覆盖「相同文本独立消息不误去重」「副本不再次成为原始历史」「真实新消息不被误判为副本」。

**边界记录**：该规则是「可信 WorkThread 成员归属 + 角色/文本/2 ms 时间窗」的受约束启发式，**不是**宿主显式回报的 `import_copy` 来源标记；跨会话在同一毫秒内的合法相同文本仍属理论上不可区分的边界。R47.4 未发现可复现反例，故保持现有实现并记录边界。

### 2.4 保留的 GUI/TUI 验收要求

`docs/r474/opencode-gui-tui-acceptance-plan.md` 保留：必须区分 TUI 会话选择器与 Desktop 默认原生侧栏，二者不得互相替代；展示原始历史须真实且不得把编译上下文冒充原始聊天；未完成消息须明确展示。本轮不启动真实 OpenCode GUI/TUI 或任何宿主二进制。

---

## 3. 三优先宿主官方原生会话契约矩阵（交付 3，Phase B）

版本锚点（只读元数据，不执行二进制、不读认证文件）：
- **Codex**：已安装 `@openai/codex` `0.157.1`，对应源码 `rust-v0.157.1`（`E:/sessionflow-scratch/r48/reference/codex`）。
- **Antigravity**：已安装 `version` 文件 `44.9.1`（`C:/Users/He_Yu_Hao/AppData/Local/Programs/antigravity/version`）。
- **WorkBuddy**：本机安装程序版本元数据未定位（本轮为当前 WorkBuddy 宿主）；官方文档锚点为 CodeBuddy Agent SDK `v0.1.0+` 与 CodeBuddy CLI 参考最新版。**版本范围待确认**，不得将最新文档视为旧版本支持。

| 能力 | WorkBuddy（CodeBuddy 文档） | Codex `rust-v0.157.1` | Antigravity `44.9.1` |
|---|---|---|---|
| 原生项目与聊天列表扩展/注入 | `NO_PUBLIC_PATH_FOUND` | `SOURCE_PINNED`：默认列表 `INTERACTIVE_SESSION_SOURCES=[Cli, VSCode, Custom("atlas"), Custom("chatgpt")]`（`rollout_lib.rs:88`）；无公开侧栏列表注入 API | `OFFICIAL_DOC`：ACP 扩展显示 CLI 会话并自动导入旧 ACP 会话（同 session ID）；无任意列表注入 |
| 官方会话创建 | `OFFICIAL_DOC`：SDK `query()` 返回 `session_id`；CLI `--acp/--serve` | `SOURCE_PINNED`：`thread/start`（app-server `--session-source vscode` 默认，`main.rs:50-52`） | `OFFICIAL_DOC`：ACP / CLI 会话 |
| 外部历史导入 | `NO_PUBLIC_PATH_FOUND`（仅会话恢复/分叉） | `OFFICIAL_DOC`：`externalAgentConfig/import`（SESSIONS），仅 Claude Code / Cursor 两种来源 | `NO_PUBLIC_PATH_FOUND`（ACP 自动导入限自家旧 ACP 会话） |
| 已有历史增量追加 | `NO_PUBLIC_PATH_FOUND`（Hooks 仅注入系统/用户上下文，不改 transcript） | **`SOURCE_PINNED`：`thread/inject_items`（非 experimental）**，见 §4.1 | `NO_PUBLIC_PATH_FOUND`（Hooks `PreInvocation` 注入型上下文） |
| 原生会话打开与恢复 | `OFFICIAL_DOC`：SDK `resume`、CLI `--resume <id>` / `--continue` | `SOURCE_PINNED`：`thread/resume`；`thread/resume.history` 标注 `FOR CODEX CLOUD - DO NOT USE`（`thread.rs:357`） | `OFFICIAL_DOC`：`/resume <conversation-id>`、`agy -c/--continue` 选择器 |
| 当前原生会话 ID | `OFFICIAL_DOC`：`session_id` 初始化消息 | `SOURCE_PINNED`：`thread/start` 与 `thread/resume` 返回 id | `OFFICIAL_DOC`：会话 ID 与 `/fork` 输出 |
| 新消息观察与导出 | `NO_PUBLIC_PATH_FOUND`（无公开 transcript 导出/事件订阅契约） | `SOURCE_PINNED`：app-server 通知/事件流；rollout 追加落盘 | `NO_PUBLIC_PATH_FOUND`（无公开 transcript 导出契约） |
| 原生列表刷新 | `UNVERIFIED` | `SOURCE_PINNED`：默认列表过滤集与 rollout list；刷新触发时机未验证 | `OFFICIAL_DOC`：ACP 会话列表随目录/扩展加载 |
| 官方扩展、SDK、CLI 或服务接口 | `OFFICIAL_DOC`：Agent SDK、CLI、ACP、Hooks、MCP | `SOURCE_PINNED`：app-server JSON-RPC、CLI、Hooks | `OFFICIAL_DOC`：ACP、CLI、Hooks |
| 宿主/接口版本范围 | SDK `v0.1.0+`；本机版本未锚定 | `rust-v0.157.1` 实源码锚定 | 本机 `44.9.1`；文档版本范围未逐条锚定 |
| 验证边界 | `CONTRACT_ONLY` / `NO_PUBLIC_PATH_FOUND` | `SOURCE_PINNED`；**未执行真实 app-server** | `CONTRACT_ONLY` / `NO_PUBLIC_PATH_FOUND` |

---

## 4. 三个优先宿主各自的可行路径与阻塞（交付 4）

### 4.1 Codex `rust-v0.157.1` —— 唯一具备官方增量追加路径

- **关键发现**：`common.rs:864` 定义 `ThreadInjectItems => "thread/inject_items"`；`turn_processor.rs:972-1002` 的 `thread_inject_items_response_inner` 加载线程 → `ensure_direct_input_allowed` → 校验 Responses API `ResponseItem` → `thread.inject_response_items(items)`；源码注释「Append raw Responses API items to the thread history without starting a user turn」，处理器注释「This history-only API runs without run_turn」；经 `checkpoint_preparation` 持久化到 rollout。`can_accept_direct_input`（`thread_input.rs:16-24`）仅禁止 multi-agent v2 的 `ThreadSpawn` 子代理，常规线程可用；协议中未标 experimental。
- **默认列表可见性**：`main.rs:50-52` 默认 `--session-source vscode`，`rollout_lib.rs:88` 的 `INTERACTIVE_SESSION_SOURCES` 包含 `VSCode`，因此通过 app-server 创建/恢复的线程属于默认列表范围，无需冒充其他客户端。
- **官方外部导入与后缀追加**：`externalAgentConfig/import` 仅支持 Claude Code 与 Cursor 来源；`eam_append.rs::append_existing_session` 证明官方自己实现「向已导入冷线程追加精确缺失后缀」并要求来源 SHA-256 与目的地未分叉，失败关闭。
- **不可用项**：`thread/resume.history`（`thread.rs:357`）明确 `[UNSTABLE] FOR CODEX CLOUD - DO NOT USE`。
- **A→B→A→B 评估**：`thread/inject_items` + `thread/start`（vscode source）+ 默认列表过滤集构成**首次出现的、可反复切换的官方路径候选**；但本轮仅源码级核对，**未执行真实 app-server、未验证 Codex Desktop 默认列表实际刷新、未验证注入项在后续模型轮次中的消费与回流**。
- **阻塞与后续**：需单独授权后在隔离 Codex HOME 上做非模型 app-server 契约验收；禁止读取真实 Codex 认证缓存或订阅。

### 4.2 WorkBuddy —— 恢复/分叉可用，原生列表与任意导入受阻

- **可行**：CodeBuddy Agent SDK `v0.1.0+` 文档提供 `session_id`、会话恢复、会话分叉；CLI 提供 `--resume <id>`、`--continue`；另有 ACP、Hooks、MCP。
- **受阻**：未找到公开「任意外部 transcript 导入」「已有原生会话历史增量追加」「默认原生项目/聊天列表注入或刷新」契约。MCP 工具可调用 ≠ 出现在默认原生聊天列表；Hook 注入上下文 ≠ 原始历史入库。
- **所需官方能力**：见 `docs/r472/feature-requests.md` F1–F5；本机宿主版本范围未锚定，需先确认版本与接口对应关系。

### 4.3 Antigravity `44.9.1` —— ACP 会话查看，非通用导入

- **可行**：ACP 扩展显示 Antigravity CLI 保存的会话并将旧 ACP 未导入会话按同一 session ID 自动导入；CLI 提供 `/resume <conversation-id>`、`/fork`、`agy -c/--continue` 选择器；Hooks 支持 `PreInvocation` 条件注入。
- **受阻**：自动导入仅限自家旧 ACP 会话，不支持任意外部 Agent 历史导入或已有会话增量追加；未找到默认原生侧栏列表注入或刷新 API。Hooks 注入在历史中保留，但不等同于原始跨 Agent 聊天记录。
- **所需官方能力**：F1–F5；`44.9.1` 对应文档版本范围仍需逐条核对。

---

## 5. 现有共享会话核心的复用边界（交付 5，Phase C）

现有实现已覆盖：WorkThread 稳定共享逻辑身份（`thread_sessions`）、Shared Timeline 原始事件投影、Continuity Engine（含 `_imported_copy_ids` 副本规则）、Watcher 增量扫描、pending attach（`thread_pending_sessions`，按精确 native id 键控）、lease 并发归属、`voyager/host_adapters/` 与 5 个 additive `native_host_*` ops。

| 契约要素 | 现有表达是否充分 | 复用方案 / 必要差异 |
|---|---|---|
| 稳定共享聊天身份 | 充分 | 复用 `thread_id` + `thread_sessions` |
| 多宿主原生会话映射 | 充分 | 复用 `sessions.provider/native_id` + `thread_sessions` |
| 原始事件与导入副本来源 | 充分（有边界） | 复用 `events.origin` + `_drop_imported_copies` / `_imported_copy_ids`；无宿主显式副本来源标记 |
| 已同步历史版本 | 部分 | 现有前缀/turn 计数可表达；若引入 Codex `inject_items`，需记录「目标线程已注入到哪个共享历史版本」，否则重放可能重复注入（**契约差异，仅记录，不实现**） |
| 尚未同步的新消息 | 充分 | 复用 pending attach + 扫描周期；`up_to_date` 判断已披露 |
| 原生会话冲突与分叉 | 充分（显式降级） | 复用 `native_sync.action` 与 `missing_turns`；OpenCode 采取新快照，不静默合并 |
| 宿主增量能力不足时的显式降级 | 充分 | 复用 `native_sync` / `identity_trust_reason` / `loss_report` |

**结论**：无新增数据库表、通用适配框架、常驻服务或新状态管理系统的必要；不为尚未获得官方支持的接口编写大规模测试桩。

---

## 6. v1.11.0 建议发布范围及依赖关系（交付 6，Phase D）

基线：`remotes/github/main` = `cc212d6`（安装命令 pin 至 v1.10.0），tag `v1.10.0` 存在；`main..b0222f0` 为 **83 files changed, +14195 / -147**。

| 分类 | 具体内容 | 建议 |
|---|---|---|
| 可独立交付的底层功能 | R45.1 项目发现 `project_discovery.py`、R46.1 `shared_timeline.py`、`chat_sidebar.py` 只读查询、事件身份修复与历史分页、R47.1 中文语言资源、Core/Bridge additive ops（schema 仍为 1） | **建议纳入 v1.11.0**；无宿主依赖，低风险 |
| 已有真实证据的实验性宿主功能 | OpenCode 原生导入适配器（`host_adapters/opencode.py`、`integrations/opencode_import.py`、`integrations/opencode-sessionflow/`）、R47.3-A 真实 CLI 证据、R47.4 重复切换/副本保真边界 | **建议以实验性标记纳入**；文档必须写明「仅 CLI import/export/list 已真实验证，GUI/TUI 与增量追加未验证」 |
| 可选辅助界面 | VS Code 固定中文共享聊天面板（`vscode-extension/chatSidebar.js`、`chatView.js`、`voyager/dashboard.py`） | **保留为可选辅助功能**，非核心入口，不继续扩建 |
| 尚未完成的宿主集成 | WorkBuddy / Codex / Antigravity 及其他 6 宿主原生列表注入；Codex `thread/inject_items` 仅源码证据 | **不纳入发布功能声明**，仅作为后续路线与契约记录 |
| 测试、报告与开发期资产 | `docs/r471`–`docs/r474` 报告与验收夹具、`tests/test_r45*`–`tests/test_r474*` | 测试与报告随源码纳入；大体积截图/夹具可保留在 docs 作为证据，不进安装包 |

### 七个重点判断

1. **无需等待原生宿主完全打通即可发布**：项目发现、Shared Timeline、只读共享聊天查询与分页、中文语言资源、Bridge additive ops、事件身份修复。
2. **强耦合不能简单拆分**：`chat_sidebar.py` ↔ `shared_timeline.py` ↔ `api.py` ↔ VS Code 侧栏 ↔ R47.1 事件身份/分页修复；`opencode_import.py` ↔ `host_adapters/opencode.py` ↔ R47.4 复用/副本规则 ↔ R47.3-A CLI 证据。按「底层 + 实验性 OpenCode」整包发布比 cherry-pick 更安全。
3. **固定 VS Code 面板**：保留为可选辅助功能，不作为默认入口；停止扩建。
4. **OpenCode 实验性标记**：在 README、`capability-matrix`、新增中英文状态提示中统一写明「OpenCode 2.0.29 官方 CLI 导入/导出/列表已真实验证；GUI/TUI 展示与点击恢复未验证；不支持向已有原生会话增量追加；`sidebar.section` 为 shell 侧栏区，不等同于扩展默认原生聊天列表」。
5. **DSH 插件 Bridge schema 兼容性**：`voyager/api.py::BRIDGE_SCHEMA_VERSION = 1` 未升级；`dsh-sessionflow/src/bridge.ts::REQUIRED_SCHEMA_VERSION = 1`，`assertCompatible` 兼容，无需 schema bump。注意 DSH 插件 `RELEASED_CORE_TAG = v1.5.0` 为独立仓库安装 pin，发布 v1.11.0 时需同步核对两仓文档与安装指引。
6. **版本声明/文档/矩阵一致性**：`pyproject.toml` 仍为 `1.10.0`，`vscode-extension/package.json` 为 `0.1.0`；发布准备阶段需与 README pin、CHANGELOG、release notes 统一两阶段版本策略，避免 phantom pin。R47.2 矩阵已修正 `sidebar.section` 混称，与 `status()` 的 `native_sidebar_slot_kind` / `extends_default_native_chat_list=False` 一致。
7. **最终发布门禁**：全量 pytest（当前基线 2351 passed / 11 skipped / 31 subtests，R47.4 广幅回归 920 passed / 1 skipped）、`test_docs` 与 `check_consistency.py`、R47.3-A 隔离 CLI 契约门禁、Bridge schema 兼容测试、`.github/workflows/test.yml` 的 Python 3.10–3.13 × Linux/Windows 矩阵、`release.yml` / `publish.yml` 干跑与安装产物验证。

---

## 7. 最小整合与发布门禁计划（交付 7 上半）

1. **版本与文档**：将 `pyproject.toml`、CHANGELOG、release notes、README 安装 pin 按两阶段流程统一到 v1.11.0；同步 DSH 插件兼容矩阵与安装指引；不改动已发布 v1.10.0 tag。
2. **实验性标记**：为 OpenCode 适配器与插件增加统一「实验性 / 仅 CLI 已验证 / 无增量追加」中英文说明；保持 `BRIDGE_SCHEMA_VERSION = 1`。
3. **门禁顺序**：定向单元（R45.1–R47.4）→ 广幅回归（920 级）→ 全量回归（2351 级）→ 隔离 R47.3-A 非模型 CLI 验收 → 两仓一致性检查 → CI 跨平台矩阵 → 构建/隔离安装/升级回滚 → 授权后 tag 与 Release。
4. **不执行**：本轮不合并、rebase、cherry-pick、推送、打 tag 或发布。

---

## 8. 后续真实宿主验收授权方案（交付 7 下半 / 交付 8）

### 8.1 OpenCode 2.0.29 非模型验收（须单独授权，本轮不启动）

**必须区分**：TUI 会话选择器（CLI `session list` / TUI resume）与 Desktop 默认原生侧栏是两种不同表面；TUI 通过不等于 Desktop 默认侧栏通过，反之亦然。

启动期源码核查（`E:/sessionflow-scratch/r48/reference/opencode @ v2.0.29`）：
- `packages/cli/src/services/standalone.ts`：standalone 派生 `serve --stdio --port 0`，使用随机 `OPENCODE_PASSWORD` 与 stdin 租约，**`extendEnv: true` 继承父环境**，因此必须在父进程侧做白名单环境而非仅删除个别变量。
- `packages/cli/src/server-process.ts:113-116`：`models.fetch = !OPENCODE_DISABLE_MODELS_FETCH`、`config.directory = OPENCODE_CONFIG_DIR`、`config.project = !OPENCODE_CONFIG_PROJECT_DISABLE`、`database.path = databasePath(global.data)`；`services/updater.ts:534` 按 `OPENCODE_DISABLE_AUTOUPDATE` 跳过更新。
- `packages/util/src/global.ts:17,79` 与 `global-roots.ts`：`OPENCODE_TEST_HOME` / `XDG_DATA_HOME` / `XDG_CONFIG_HOME` / `XDG_STATE_HOME` / `XDG_CACHE_HOME` 决定全局根；`packages/cli/src/database-path.ts:6` 支持 `OPENCODE_DB`。
- `packages/core/src/credential.ts`：凭据存储在隔离数据库表中，故隔离 `OPENCODE_DB` 即隔离凭据读取。
- `packages/cli/src/services/service-config.ts:42,118` 与 `service-registration.ts`：服务发现文件 `service.json` 位于 `global.state`（`XDG_STATE_HOME/opencode`），默认端口 `0xc0de = 49374`；隔离 `XDG_STATE_HOME` 可避免发现用户真实服务。

**最小隔离条件**：白名单环境 + 上述 XDG/DB/CONFIG 全部指向 scratch + `OPENCODE_DISABLE_MODELS_FETCH=1`、`OPENCODE_DISABLE_AUTOUPDATE=1`、`OPENCODE_DISABLE_EMBEDDED_WEB_UI=1`、`OPENCODE_DISABLE_FILEWATCHER=1`、`OPENCODE_CONFIG_PROJECT_DISABLE=1` + 死回环代理 + 断言无认证/API Key/OAuth 变量 + 单命令与总时长预算 + 插件目录仅指向隔离配置。

**诚实阻塞**：R47.3-A 采用的分层代理与低频 TCP 抽样监测**是检测手段而非强制网络隔离**；当前进程非管理员、无 Windows Sandbox、无法按程序路径加防火墙规则。真实 GUI/TUI 启动仍可能访问模型目录或在采样间隙发起连接；若授权前不能建立可靠内核级隔离，应明确报告阻塞，不启动真实宿主。

**验收内容（授权后）**：TUI 会话选择器展示导入会话与点击恢复；Desktop 默认原生侧栏是否真实渲染插件槽位、`sidebar.section` 是否融合默认列表；上下文消费与新消息回流；未完成消息展示与原始历史真实性。

### 8.2 WorkBuddy / Codex / Antigravity

- **Codex**：仅因发现 `thread/inject_items` 官方路径，可提出最小非模型验收计划：隔离 `CODEX_HOME` 与白名单环境 → app-server 启动 `thread/start --session-source vscode` → `thread/inject_items` 追加合成 Responses items → `thread/items` / rollout 导出回验 → 默认列表可见性检查 → 幂等与失败关闭。**本轮不执行。**
- **WorkBuddy / Antigravity**：当前未发现可支撑原生列表共享的官方路径，不提出真实宿主操作计划；待厂商提供 F1–F5 或明确版本契约后再评估。

---

## 9. 必要的定向修复、测试及资源记录（交付 9）

- **定向修复**：本轮未发现明确正确性缺陷，**未修改任何源码或测试**；R47.4 Tree SHA 与冻结身份保持一致。
- **测试**：未重复 920 项广幅回归与 R47.3-A 真实 CLI 验收；采用已冻结的真实统计：R47.4 广幅回归 920 passed / 1 skipped、R47.2 全量回归 2351 passed / 11 skipped / 31 subtests passed、R47.4 新增 15 passed。
- **临时资源与清理**：仅只读元数据与参考源码/文档快照检查（`E:/sessionflow-scratch/r48/reference/`、`E:/sessionflow-scratch/r48/tmp/`）；报告定稿后已定向删除这两个可重建临时目录，释放 **9,094,659 字节（约 8.67 MiB）**，保留 `E:/sessionflow-scratch/r48/worktrees/` 与 `backup/`。未创建合成数据库或常驻进程，未启动任何真实宿主二进制；未修改真实主库、真实 `~/.workbuddy-ai`、PATH、Hook、Watcher、MCP；未调用外部 Agent 或模型服务；未提交上游 Issue/PR。本轮创建的残留进程 0；进程核查中观察到 1 个用户既有的 Codex Desktop `app-server` 进程（PID 54556），未连接、未停止、未修改。

---

## 10. 最终 Commit、Tree、分支及 bundle 状态（交付 10）

| 项 | 值 |
|---|---|
| 冻结实现 Commit / Tree | `656e0e72d16b5f075210f36e5698a944bba69dfc` / `e78fe5c07dd581015018b956dae20703c238f7ae` |
| 冻结报告 Commit / Tree | `b0222f09a4a2c4f44f5092c2beb3ab164d165904` / `ac12b6f727d5a70e0fa118359a15ae8d6f9197c8` |
| 当前分支 / HEAD | `r48-native-convergence` / `bd7c302d6694a5d788aa679a6bc379ac8cefa6cf`（报告 Tree `96cf83fc8cea38a99c7db2197c7c5c3cbb1b287a`） |
| 工作区 | 干净（仅新增 `docs/r48/R48-report.md`） |
| R47.4 冻结 Bundle | `E:/sessionflow-scratch/r474/backup/sessionflow-r451-r474.bundle`；`git bundle verify` 通过；SHA-256 `35651f50ddfb52cc7c3b7d500cefd164ceef87fc03c01ce6420a861f7b64dcc6`（未改动） |
| R48 备份 Bundle | `E:/sessionflow-scratch/r48/backup/sessionflow-r451-r48.bundle`；`git bundle verify` 通过；`git bundle list-heads` 确认含 `r48-native-convergence` 末端提交与 `r474-native-delta-sync` 冻结提交（`b0222f0`） |
| 推送 / 合并 / 发布 | 均未执行 |

**停止状态（中文）**：R47.4 已冻结；已实现与隔离验证通过的范围保持 R47.4 原状；真实宿主 GUI/TUI、点击恢复、模型消费与新消息回流**尚未验证**；WorkBuddy 与 Antigravity 原生列表共享**未找到公开支持路径**（不等于绝对不可能）；Codex 仅**源码级发现** `thread/inject_items` 官方增量追加路径，待用户决定优先宿主、降级策略与 v1.11.0 发布范围。
