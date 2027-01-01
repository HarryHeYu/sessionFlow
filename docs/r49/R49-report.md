# R49 — 发布候选收敛与 Codex 原生同步契约报告

**结论摘要**：R48 冻结已核验；基于冻结提交创建独立分支 `r49-release-v1110` 完成 v1.11.0 候选版本、文档与打包收敛（发现并修复 `voyager.host_adapters` 未进入 wheel/sdist 的真实打包缺陷）。Codex `rust-v0.157.1` 的 `thread/inject_items` 是官方、非模型的历史追加接口，但其源码同时暴露 4 个必须约束的边界：无幂等键、活动 turn 时进入运行中 turn 的输入队列、无 Desktop 界面源码证据、`--session-source vscode` 仅决定 SessionSource 而不证明 Desktop 侧栏可见。副本识别启发式经 8 组确定性反例确认存在已知边界（跨会话 2 ms 内相同文本误判、时间偏移 >2 ms 的副本漏判、崩溃窗口），未发现属于发布候选的新增正确性缺陷，故不改核心逻辑。本轮未推送、未打 tag、未发布、未启动任何真实宿主。

证据分层：`OFFICIAL_DOC` / `SOURCE_PINNED`（锁定版本源码）/ `REAL_CLI` / `DETERMINISTIC` / `CONTRACT_ONLY` / `UNVERIFIED` / `NO_PUBLIC_PATH_FOUND`。

---

## 1. R48 冻结核验（交付 1）

| 项 | 实测值 | 结论 |
|---|---|---|
| 冻结 Commit | `ce38749671f8c05ff59082f585ba27e6aca24c81` | 一致 |
| 冻结 Tree | `a21c89f1db8ef2521cfa58a25d7dc3035faf99af` | 一致 |
| 冻结分支 | `r48-native-convergence` | 未改动 |
| 祖先链 | R45.1 `58453db` / R46.1 `344db72` / B1 `e4a95e3` / R47.1 `837bcef`+`19fb535` / R47.4 `656e0e7`+`b0222f0` / R48 `ce38749` 全部为 HEAD 祖先 | 完整 |
| Bundle | `E:/sessionflow-scratch/r48/backup/sessionflow-r451-r48.bundle`；`git bundle verify` 通过，`list-heads` 含 `r48-native-convergence`；SHA-256 `fd239c91…4d7d` | 一致 |
| 工作区 | 0 变更 | 干净 |

保留 R45.1–R48 全部源码、测试、报告与备份；未重复全面宿主调查，未重新执行 R47.3-A 真实 CLI 验收。

---

## 2. 独立发布准备分支（交付 2）

- 工作树：`E:/sessionflow-scratch/r49/worktrees/core`
- 分支：`r49-release-v1110`，基于 `ce38749671f8c05ff59082f585ba27e6aca24c81`
- 未重写、未 rebase、未 cherry-pick、未删除任何冻结分支或历史提交。

---

## 3. 实际纳入与排除功能清单（交付 3）

公开 `main` = `cc212d6`（v1.10.0）；候选相对 main 为 84 files changed, +14400 / -147（含本报告与新增文件）。按依赖关系整包保留完整祖先链，不做拆分 cherry-pick。

### 3.1 纳入 v1.11.0 稳定候选

| 功能 | 来源提交 | 证据边界 |
|---|---|---|
| 只读项目发现 `project_discovery.py` / `voyager_projects` | `58453db` | 隔离测试 + 合成夹具 |
| WorkBuddy MCP 配置正确性（统一 `VOYAGER_DB`、UTF-8 幂等 Skill、状态区分 `NOT_PROBED`） | `58453db`、`344db72` | 隔离测试 |
| Shared Timeline、切换边界、WorkBuddy-first 只读接续 | `344db72` | 隔离测试 + 合成夹具 |
| 全历史游标分页与一致的项目路径过滤 | `e4a95e3` | 隔离测试 |
| 事件身份修复（`entry_id` vs `logical_event_id`，重复 `seq` 保留并标注） | `837bcef` | 隔离测试 |
| 历史保真与系统注入记录隔离（`INJECTED_USER_ORIGINS`、导入副本不进入 L1、损失报告逐类计数） | `656e0e7` | 隔离测试 + 合成夹具 |
| 只读 SQLite 连接生命周期修复（`chat_sidebar.shared()` finally 关闭） | `12a42c8` | 隔离测试 |
| 向后兼容 Bridge additive ops（`sidebar_*`、`native_host_*`，`BRIDGE_SCHEMA_VERSION = 1`） | `837bcef`–`4d59afe` | 单元/契约测试 |
| 打包修复：`voyager.host_adapters` 纳入 wheel/sdist | 本轮 R49 | 静态包清单测试（见 §4） |

### 3.2 作为实验性能力保留

- OpenCode 官方原生导入适配器（`voyager/host_adapters/opencode.py`、`integrations/opencode_import.py`、`integrations/opencode-sessionflow/`）：真实 CLI 证据仅覆盖 `session import/export/list/delete` 与冲突回滚（R47.3-A 15/15 两次）；GUI/TUI 展示、点击恢复、模型消费、新历史回流均未验证；`sidebar.section` 是 shell 侧栏区，不扩展默认原生聊天列表。

### 3.3 仅作可选辅助功能

- 中文 VS Code 共享聊天面板（`vscode-extension/chatSidebar.js`、`chatView.js`）与 Dashboard：不作为核心接续入口，不替代宿主原生侧栏，不继续扩建。

### 3.4 不纳入已支持功能声明

- Codex `thread/inject_items`：仅源码级契约核查（§7），未实现适配器。
- 其余宿主（WorkBuddy、Antigravity 及其余六个）的原生项目/聊天列表共享：未找到公开支持路径。
- 任何固定面板替代原生侧栏、统一客户端或独立桌面应用的方案。

---

## 4. 版本、文档及打包一致性结果（交付 4）

| 项 | 状态 |
|---|---|
| Core 版本 | `pyproject.toml` = `1.11.0`；`CHANGELOG.md` 新增 `[1.11.0] — 2027-01-01`；新增 `docs/releases/v1.11.0.md` |
| 两阶段 pin 策略 | README / README.zh-CN / QUICKSTART 的安装 pin 与 “Current release” 保持 `v1.10.0`（唯一已存在 tag）；`scripts/check_consistency.py --no-strict` 全部 14 项 OK |
| README / README.zh-CN | 新增 v1.11.0 候选（未发布）章节，中文默认；明确实验性、辅助界面与未验证边界 |
| QUICKSTART | 顶部注明 v1.11.0 候选未发布、pin 保持 v1.10.0 |
| MAINTENANCE | 新增 “Prepared candidate (unpublished)” 与 v1.11.0 升级/回滚限制；兼容矩阵首行仍为已发布 `v1.10.0 / v1.5.0 / 1` |
| ROADMAP / ROADMAP.zh-CN | 修正仍称 v1.10.0 为候选的旧文案；新增 v1.11.0 候选说明；安装 pin 指向 `v1.10.0` |
| 验证矩阵 | 新增共享历史（UNIT+INTEGRATION）与 OpenCode 实验性导入（REAL_CLI/REAL_LIST_QUERY/DET_ON_REAL_EXPORT，`REAL_HOST_VERIFIED=0`）两行 |
| Bridge schema | `BRIDGE_SCHEMA_VERSION = 1`；DSH 插件 `REQUIRED_SCHEMA_VERSION = 1`，`assertCompatible` 兼容，无需 bump |
| DSH 插件兼容 | Core v1.11.0 与插件 v1.5.0 兼容；插件 `RELEASED_CORE_TAG = v1.5.0` 属独立仓库 pin，本轮不改、不发布 |
| VS Code 扩展版本 | `vscode-extension/package.json` 独立版本 `0.1.0`，与 Core 版本解耦；不改动 |
| HOST_MATRIX 与生成文档 | 单一事实源 `voyager/host_adapters/base.py::HOST_MATRIX` 未变；`docs/r472/capability-matrix-detail.md` 防漂移测试通过；`REAL_HOST_VERIFIED` 明确定义为“完整用户可见能力”，全部宿主为 0 |
| 实验性标记 | README / README.zh-CN / release notes / 验证矩阵 / 维护指南统一标注 OpenCode 为实验性，不将真实 CLI 证据描述为 GUI 或模型接续验证 |
| 中文界面与错误 | 新增候选说明与报告使用简体中文；保留 Agent 品牌名；既有中文 UI 资源未改 |

### 打包范围核查与真实缺陷修复

- **发现缺陷**：`[tool.setuptools].packages` 原为 `["voyager", "voyager.adapters", "voyager.integrations"]`，遗漏 `voyager.host_adapters`；而 `voyager/api.py` 在模块导入时无条件 `from .host_adapters import ...`，导致安装 wheel/sdist 后 `voyager` CLI/API 无法导入。
- **最小修复**：将 `voyager.host_adapters` 加入 `pyproject.toml` 包列表；新增回归测试 `tests/test_r29_distribution.py::test_every_voyager_subpackage_is_included_in_wheel_and_sdist`，断言所有含 `__init__.py` 的 `voyager.*` 子包均在打包列表内。
- **打包范围**：setuptools 仅打包 `voyager` 包树（含 `SKILL.md`、`integrations/*.ps1`、`grok_shim.exe`）；不包含 `docs/`、`tests/`、`integrations/opencode-sessionflow/`、`vscode-extension/`、临时 DB、参考源码、venv、Git bundle 或缓存。仓库内已核查无 `synthetic.db`、`proj-*`、`*.bundle` 等测试垃圾被跟踪。
- **构建工具限制**：本机基础 Python 无 `setuptools`，仅有 `build`；未联网下载构建依赖，因此未实际生成 wheel/sdist，改为静态包清单断言 + CI 构建门禁（§6）。

---

## 5. 本地定向验证结果（交付 5）

- `scripts/check_consistency.py --repo . --plugin-root E:/code/dsh-sessionflow --no-strict`：14 项全部 OK。
- 定向 pytest（文档、一致性、分发、发布就绪、R45.1–R47.4 核心套件）：见 §11 实测记录。
- 副本识别确定性反例脚本（不写仓库，使用合成事件）：8 组结果见 §9。
- 未执行完整跨平台 CI、未构建/安装 wheel、未运行真实宿主；历史阶段 2351 / 920 / 15 项证据不代替最终候选全量验证。

---

## 6. 最终全量 CI 与发布门禁计划（交付 6，等待下一轮授权）

1. **定向回归**：`tests/test_docs.py`、`test_consistency.py`、`test_r29_distribution.py`、`test_release_ready.py`、`test_r451*`–`test_r474*`。
2. **全量 Core 测试**：`python -m pytest tests/ -q`（预期基线 ≥ 2352，含新增打包测试；需在隔离 `PYTHONPATH` 下运行以规避本机 delete-guard 干扰）。
3. **跨平台 CI**：推送候选分支后由 `.github/workflows/test.yml` 执行 Python 3.10–3.13 × Linux/Windows 矩阵与 macOS 包/安装 smoke；本轮无推送授权，不触发远端 CI。
4. **mutation 门禁**：`scripts/check_r26_mutations.py`、`check_r27_mutations.py`、`check_r28_mutations.py`、`check_r301_mutations.py`、`check_r30_mutations.py`、`check_r31_mutations.py`、`check_r32_mutations.py`（按既有顺序）。
5. **DSH 插件测试与 Bridge 兼容**：在 `E:/code/dsh-sessionflow` 运行其测试（只读执行，不改插件仓库）；确认 `REQUIRED_SCHEMA_VERSION = 1` 与 `assertCompatible` 对 Core v1.11.0 通过。
6. **wheel/sdist 构建与安装验证**：`python -m build` → `twine check dist/*` → 隔离 venv 安装 wheel → `voyager --version`、`voyager demo --db <temp>`、`import voyager.api`、`from voyager.host_adapters import opencode`；确认 `top_level.txt` 含 `voyager`，wheel 含 `voyager/host_adapters/*`。
7. **旧稳定版本升级兼容**：用 v1.10.0 合成索引打开 v1.11.0（只增不减、无破坏性迁移），再验证回滚限制与备份恢复；不得使用真实主库。
8. **文档与能力矩阵一致性**：`check_consistency.py`（严格模式，需 tag 存在）、`test_r474_capability_matrix.py`、`test_docs.py`；`render_matrix.py` 重生成并核对无漂移。
9. **隐私与打包安全**：检查 sdist/wheel 文件清单不含 `*.db`、`*.bundle`、`*.log`、参考源码、venv、`docs/` 与验收大资产；不包含真实历史或认证信息。
10. **发布顺序（授权后）**：先推送候选分支并等 CI 全绿 → 应用最终 pin 补丁（README/README.zh-CN/QUICKSTART/MAINTENANCE 首行与兼容矩阵）本地提交 → `python scripts/check_release_ready.py --version 1.11.0 --repo . --plugin-root ../dsh-sessionflow` → 打 annotated tag → 同一命令推送 commit 与 tag → 观察 `release.yml` 产出并核对资产。**本轮不执行任何一步。**

---

## 7. Codex `thread/inject_items` 精确契约及证据（交付 7）

锁定源码：`openai/codex` tag `rust-v0.157.1` → commit `36650394c5b38c2990ccf2a3457165ca3e9d9726`（只取必要文件至 `E:/sessionflow-scratch/r49/tmp/ref/`，已清理）。

| # | 问题 | 结论（源码级） | 证据 |
|---|---|---|---|
| 1 | 能否不调用模型创建原生 thread | 可以：`thread/start` 走 `thread_start_task` → `start_thread(StartThreadOptions{...})`，创建并返回 thread，不提交 turn、不调用 `run_turn`。但线程初始化仍可能读取配置/skills 等，未做真实运行验证 | `app-server/src/request_processors/thread_processor.rs` L1125–1310、L1488 |
| 2 | 能否向已有 thread 注入历史 | 可以：`thread/inject_items` → `load_thread` → `ensure_direct_input_allowed` → 反序列化 `ResponseItem` → `validate_response_item_image_urls` → `thread.inject_response_items(items)` | `app-server-protocol/.../common.rs` L863–868；`turn_processor.rs` L971–1001 |
| 3 | 支持哪些消息类型与角色 | `items` 是任意 Responses API `ResponseItem` JSON：`Message`（`role` 为字符串：user/assistant/system/developer 等，`content` 为 `ContentItem`：InputText/InputImage/InputAudio/OutputText）、`AgentMessage`、`Reasoning`、`LocalShellCall`、`FunctionCall`、`ToolSearchCall`、`FunctionCallOutput`、`CustomToolCall`、`CustomToolCallOutput`、`ToolSearchOutput`、`WebSearchCall`、`ImageGenerationCall`、`Compaction`、`ConfigurationUpdate`、`CompactionTrigger`、`ContextCompaction`、`AdditionalTools`、`Other`。空列表被拒绝；图片 URL 需通过校验 | `protocol/src/models.rs` L878–1106（`ResponseItem`/`ContentItem`）；`codex_thread.rs` L694–700（empty → InvalidRequest） |
| 4 | 是否持久化到原生历史 | 源码意图是持久化：`inject_response_items` → `inject_response_items_for_turn` → `session.inject_client_response_items`（无活动 turn 时 `record_annotated_conversation_items` → `record_conversation_items`）→ `checkpoint_preparation()` → `try_ensure_rollout_materialized(PersistContext::ThreadPreparation)`。真实 rollout 落盘与重启回读未运行验证 | `core/src/codex_thread.rs` L683–727、L307–311；`core/src/session/inject.rs` L93–121 |
| 5 | `thread/read` 能否读取注入内容 | `thread/read`（`include_turns`）读取 ThreadStore/已加载线程的持久化历史；`thread/items/list` 直接 `thread_store.list_items` 读 append-only rollout。注入项以会话历史项记录，源码路径指向可回读；但具体投影为 `Thread.turns/items` 的形态未做真实运行验证 | `thread_processor.rs` L860–880、L2794–2884、L3402–3442；`common.rs` L858–862 |
| 6 | `thread/list` 的实际过滤条件 | 默认（`sourceKinds` 为空/缺省）使用 `INTERACTIVE_SESSION_SOURCES = [Cli, VSCode, Custom("atlas"), Custom("chatgpt")]`；显式 `sourceKinds` 时仅 `Cli`/`VsCode` 直接映射，`Exec`/`AppServer`/`SubAgent*`/`Unknown` 走 post-filter；`archived` 默认 `false`；另有 `modelProviders`、`cwd`、`projectId`、`parentThreadId`/`ancestorThreadId`、`searchTerm`、`useStateDbOnly` 过滤。`originators` 本地 app-server 明确不支持 | `app-server/src/filters.rs` L1–75；`rollout/src/lib.rs` L88–95；`thread_processor.rs` L2494–2620；`main.rs` L50–55 |
| 7 | Desktop 默认侧栏与聊天记录是否有源码证据 | **没有**。仓库仅含 `codex-cli`、`codex-rs`（含 app-server/TUI）、`sdk` 等，无 Desktop 界面源码；`--session-source vscode` 只写入 rollout 的 `SessionSource`，**不能据此推断 Desktop 默认侧栏/聊天列表实际显示** | 仓库 tree `36650394…`：顶层无 desktop 前端目录；`main.rs` L50–55 |
| 8 | 关闭后能否恢复同一 thread | 源码提供 `thread/resume` 与持久化 rollout；`thread/resume.history` 明确标注 `[UNSTABLE] FOR CODEX CLOUD - DO NOT USE`，不可用作产品路径。恢复后注入项是否完整回读未运行验证 | `thread.rs` L357（`FOR CODEX CLOUD`）；`thread_processor.rs` / `thread_lifecycle.rs` |
| 9 | 重复注入是否幂等 | **无幂等键、无去重**。同一 `items` 重复调用会再次追加/入队；只有空列表与非法项校验。调用方必须自行保证至多一次或按前缀校验后再注入 | `turn_processor.rs` L971–1001；`session/inject.rs` L104–121；`codex_thread.rs` L683–727 |
| 10 | 并发、部分失败、进程中断如何处理 | 协议层对 `ThreadInjectItems` 使用 `serialization: thread_id(params.thread_id)`，同一 thread 的请求被串行化；但若该 thread 有活动 turn，`inject_if_running` 会把 items 送入活动 turn 的输入队列（可能被运行中的模型消费），并非纯历史追加；无活动 turn 才记录历史。多 item 无跨项事务/回滚，进程中断后是否落盘取决于 rollout 物化时机；均未真实运行验证 | `common.rs` L863–868；`session/inject.rs` L15–120；`codex_thread.rs` L683–727 |
| 11 | 注入是否可能触发模型、Hook、插件或认证访问 | 处理函数本身不调用 `run_turn`、不提交 turn、不发模型请求；但无活动 turn 时会 `new_default_turn` / `capture_step_context` 构建上下文，可能读取配置、skills、插件快照等；线程加载/恢复也可能初始化会话。认证读取与插件副作用未逐行追踪，验收时必须用隔离 HOME 与网络监测断言无模型出站 | `turn_processor.rs` L971–1001；`codex_thread.rs` L694–727 |
| 12 | 本机实际 Codex 版本与锁定源码是否对应 | npm `@openai/codex` = `0.157.1`，与 `rust-v0.157.1` 对应；但用户既有 Codex Desktop 应用包为 `OpenAI.Codex_26.1218.14179.0`（独立版本序列，进程 PID 54556），其内置 app-server 是否等同锁定源码**未验证**，不得默认视为同一版本 | `C:/Users/He_Yu_Hao/AppData/Roaming/npm/node_modules/@openai/codex/package.json`；既有进程命令行路径 |

**结论**：`thread/inject_items` 足以支撑“对已有原生 thread 追加历史且不启动新 turn”的候选路径，但不满足完整原生闭环的证明：Desktop 列表展示无源码证据、无幂等键、活动 turn 语义不同、版本对应仅限 npm CLI。不得将 `--session-source vscode` 等同于 Desktop 默认侧栏可见；不得使用 `thread/resume.history`。

---

## 8. Codex 隔离非模型真实验收方案（交付 8，本轮不执行）

**前提**：仅在下一轮获得明确授权后执行；不启动用户既有 Codex Desktop app-server，不读真实认证缓存，不调用模型。

1. **版本锁定**：记录隔离环境中 `codex --version` 与二进制 SHA-256；仅当等于 `0.157.1`（或明确接受对应关系）才继续。
2. **隔离环境**：独立临时 `CODEX_HOME`、`HOME`/`USERPROFILE`、`APPDATA`/`LOCALAPPDATA`、`TMP`；白名单子进程环境（无 `OPENAI_API_KEY`、无 OAuth/token、无继承代理）；死回环代理 + 网络监测；单命令/总时长与磁盘预算；仅允许回环。
3. **非模型创建**：启动 `codex app-server --session-source vscode`（stdio），调用 `thread/start` 创建 thread，断言返回 thread id 且无 turn/model 请求；记录 rollout 文件。
4. **注入**：在 thread 空闲时调用 `thread/inject_items` 写入小型合成 `Message`（user/assistant 各一条，不含真实数据）；断言响应成功、无模型请求、无 hook/插件外部调用。
5. **回读**：`thread/read`（含 `include_turns`）、`thread/items/list`、`thread/turns/list` 读取注入内容，逐字比对；确认注入项是否以预期形态出现（这是本轮未证明的关键点）。
6. **持久化与恢复**：关闭 app-server，重启后 `thread/resume` 同一 id，再次回读；确认注入内容仍在。
7. **列表可见性（API 层）**：`thread/list` 默认过滤下确认该 thread 可见；显式 `sourceKinds` 行为记录。**仅证明 API 列表，不证明 Desktop 侧栏**。
8. **负例**：重复注入同一 items → 观察是否重复追加（预期重复，记录实际）；活动 turn 期间注入 → 观察是否进入 turn 输入队列；空 items → 预期 InvalidRequest；多 agent v2 `ThreadSpawn` 子代理 → 预期拒绝。
9. **崩溃/部分失败**：在注入后、本地确认记录前模拟进程终止，检查 rollout 实际内容与重试后的重复情况；记录恢复边界。
10. **退出与清理**：终止本轮启动的 app-server，删除临时 `CODEX_HOME`、DB、rollout 与日志；核查无残留进程、未触碰用户既有 PID 54556 与真实 `~/.codex`。

**验收判定**：仅当 1–6 与 8 在隔离环境可重复通过，且明确记录 Desktop 展示未验证时，才可将 Codex 列为“官方注入 API 已验证”；否则继续记录为源码级候选。

---

## 9. 副本识别与增量一致性反例裁决（交付 9）

### 9.1 现有表达是否足以支撑未来 Codex 增量注入

| 要素 | 现状 | 裁决 |
|---|---|---|
| 来源事件身份 | `events.id` / `(sid, seq)` / `entry_id` vs `logical_event_id` | 可表达 |
| 目标原生 thread 身份 | `sessions.provider/native_id` + `thread_sessions` + lease | 可表达 |
| 已注入历史边界 | 无独立字段；仅有前缀/turn 计数与 pending attach | **不足**：若 Codex 无幂等键，需要持久化“已注入到共享历史哪个版本/边界”，否则重试可能重复注入；本轮不新增表，记录为接入前契约差异 |
| 注入请求与宿主确认 | OpenCode 有 `host_confirmed` / `identity_trust_reason`；Codex 无 | 需新增宿主确认语义（接入时设计） |
| 成功注入后、确认前崩溃 | OpenCode：官方导入后才 `bind_native_session` 写 lease/pending；崩溃窗口无预记录，重试同载荷因 409+导出回验可幂等确认；若期间新增轮次则 planned id 变化，可能新建快照，旧原生会话需扫描后人工处理 | 已知边界，不属本轮发布候选新增缺陷 |
| 重试幂等性 | OpenCode 依赖内容寻址 id + 宿主 409；Codex `inject_items` 无幂等键 | 接入时必须由 sessionFlow 侧做前置边界校验或幂等记录 |
| 原生新增历史回流 | 扫描 + `resolve_pending_attaches` 精确 native id 匹配 | 可表达 |
| 并行历史分叉 | `existing_native_sessions` 前缀比较 → 分叉时不续用旧会话，创建新快照，原会话保留 | 显式降级，可表达 |

### 9.2 副本启发式确定性反例（合成事件，脚本不落库）

规则：`_drop_imported_copies` 同 `(is_user, text)`、不同成员会话、`Δts ≤ 0.002 s`；同一会话内不去重。

| 反例 | 输入 | 实测输出 | 裁决 |
|---|---|---|---|
| 两条独立但相同的真实消息（同一会话） | 同文本、同角色、Δts=1 ms、同 sid | 2 条全保留 | 符合预期 |
| 两条独立相同消息（跨会话，间隔 500 ms） | 同文本、不同 sid | 2 条全保留 | 符合预期 |
| 两条独立相同消息（跨会话，Δts ≤ 2 ms） | 同文本、不同 sid、Δts=1 ms | **误判为副本，仅保留 1 条** | 已知误判边界；非新增回归 |
| 时间戳偏移的导入副本（+5 ms） | 同文本、不同 sid、Δts=5 ms | **未识别为副本，2 条都保留** | 已知漏判边界（真实 OpenCode 导出偏移未超过该窗口） |
| 宿主时间戳舍入（秒→毫秒、亚毫秒舍入） | Δts ≤ 2 ms | 识别为副本，保留 1 条 | 在窗口内可识别 |
| 重新索引后的副本（时间戳晚 20 s） | 同文本、不同 sid、Δts=20 s | **未识别，2 条都保留** | 已知边界：依赖原始时间戳接近 |
| 重新索引后同时间戳副本 | Δts=0 | 识别为副本 | 符合预期 |

**裁决**：启发式存在已知误判/漏判边界，但 R47.3-A/R47.4 真实导出证据下未出现可复现的发布候选正确性缺陷；本轮不改副本规则、不新增通用同步表或常驻服务，只在报告与文档中明确边界。未来 Codex 接入必须使用宿主确认 + 显式注入边界记录，不能仅依赖文本/时间戳启发式。

---

## 10. 提交、Tree、分支、Bundle 与资源清理（交付 10）

- 分支：`r49-release-v1110`；提交记录见 §11。
- 保留：冻结分支 `r48-native-convergence`、`r474-native-delta-sync`、`r471-chinese-shared-chat` 与既有 bundle 均未改动。
- 备份 bundle：`E:/sessionflow-scratch/r49/backup/sessionflow-r451-r49.bundle`（`git bundle verify` 通过，含 `r49-release-v1110` 与冻结分支）。
- 临时资源：`E:/sessionflow-scratch/r49/tmp/` 下的参考源码、pytest 临时目录、缓存与脚本在提交前清理；未创建合成数据库持久文件、未启动常驻服务、未启动任何真实宿主；未触碰真实主库、认证缓存、真实 `~/.workbuddy-ai`、PATH、Hook、Watcher、MCP；未调用外部 Agent 或模型服务；未提交上游 Issue/PR；未推送、合并、打 tag 或发布。

---

## 11. 最终实测记录

- 元数据一致性：`scripts/check_consistency.py --repo . --plugin-root E:/code/dsh-sessionflow --no-strict` → 14 项全部 OK。
- 定向 pytest（15 个测试文件：docs、consistency、r29_distribution、release_ready、r451/r461/r462/r471/r472/r473/r474）→ **177 passed, 2 skipped**（skip 为 `skills-ref` 未安装与无 `[Unreleased]` 节）；新增打包回归测试通过。
- 副本识别确定性反例脚本：8 组输出与 §9.2 一致，未落库、未改动源码。
- 临时资源清理：删除 `E:/sessionflow-scratch/r49/tmp/`（参考源码快照、pytest 临时目录、缓存），释放 **20,520,071 字节（约 19.57 MiB）**；保留 `worktrees/` 与 `backup/`。
- 未执行完整全量回归、未构建 wheel/sdist、未运行真实宿主、未触发远端 CI（无推送授权）；历史 2351 / 920 / 15 项证据不代替最终候选全量验证。
- 实现与报告提交：`57754120b98ec7cf9355232e8d6f122e65f0bdc1`（Tree `f9faddf3c641a68415838a631ada786434c1fdd5`），分支 `r49-release-v1110`。
- 备份 bundle：`E:/sessionflow-scratch/r49/backup/sessionflow-r451-r49.bundle`；`git bundle verify` 通过，`list-heads` 含 `r49-release-v1110` 与冻结分支；本报告收尾提交随后并入该 bundle。
- 冻结分支 `r48-native-convergence`（`ce38749`）、`r474-native-delta-sync`（`b0222f0`）、`r471-chinese-shared-chat`（`19fb535`）与各自既有 bundle 均未改动。
