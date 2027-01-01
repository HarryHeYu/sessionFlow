# R50-A — v1.11.0 最终发布候选验收报告

**结论摘要**：R49 冻结已核验；基于 R49 创建独立验收分支 `r50a-release-acceptance`。Phase A 重新审查八组历史副本反例，确认原启发式存在发布候选正确性缺陷（普通会话跨会话 2 ms 内相同文本被误删、已确认导入副本在时间偏移/重新索引后漏判、毫秒舍入可能先保留副本），已做最小修复：副本去重改为由既有官方导入 pending 记录（`thread_pending_sessions` / `thread_pending` 的 `opencode official session import (` 前缀）提供来源依据，不新增表或列；未确认来源时保留全部历史；原始历史与 Shared Timeline 始终保留全部行。Phase B–D 使用真实构建的 wheel/sdist、源码目录外隔离安装、真实公开 v1.10.0 合成库升级与 DSH 插件 v1.5.0 真实 Core 契约完成验收。Phase E 完成文档一致性、能力声明与跨平台 CI 准备。本轮未推送、未合并、未打 tag、未发布，未启动任何真实宿主或模型。

**最终标记**：`LOCAL RELEASE ACCEPTANCE COMPLETE / REMOTE CI AUTHORIZATION REQUIRED`

证据分层：`OFFICIAL_RELEASE` / `REAL_ARTIFACT` / `ISOLATED_INSTALL` / `DETERMINISTIC` / `CONTRACT_ONLY` / `UNVERIFIED`。

---

## 1. R49 冻结核验（交付 1）

| 项 | 实测值 | 结论 |
|---|---|---|
| 冻结 Commit | `0450cf4db24dfe313af0bdf0591c7a507d18e1f2` | 一致 |
| 冻结 Tree | `2948a5a878db536a9ff49191ccc0107699e8c430` | 一致 |
| 冻结分支 | `r49-release-v1110` | 未改动 |
| 祖先链 | R49 为 R50-A 基线 HEAD 祖先；R45.1–R49 完整祖先链保留 | 完整 |
| Bundle | `E:/sessionflow-scratch/r49/backup/sessionflow-r451-r49.bundle`；`git bundle verify` 通过；SHA-256 `3371d02f57fdbe34440ad1c79cfeef7990c5edbe68f75d2760c900fae149dedc` | 一致 |
| 工作区 | 基线干净；本轮在独立分支 `r50a-release-acceptance` 修改 | 合规 |

未修改任何既有冻结分支或历史提交。

---

## 2. Phase A — 八组历史副本反例最终裁决（交付 2）

### 2.1 修复前规则与影响路径

修复前 `voyager/integrations/opencode_import.py::_drop_imported_copies` 与 `voyager/continuity.py::_imported_copy_ids` 使用同一启发式：同 `(is_user, text)`、不同成员会话、`Δts ≤ COPY_TS_WINDOW_S = 0.002` 秒，保留时间戳较早的一条。

路径影响：

- **原始历史（`events` 表）**：始终保留全部行，不去重。
- **Shared Timeline（`shared_timeline.build_shared_timeline`）**：始终保留全部 indexed 行，不去重。
- **L1 上下文（`continuity.build_tiered_bundle` → `_imported_copy_ids`）**：会跳过被识别的副本。
- **原生导入载荷（`opencode_import.collect_thread_text_events` → `_drop_imported_copies`）**：会丢弃被识别的副本。

### 2.2 修复后规则（provenance-gated）

- 新增 `IMPORT_NOTE_PREFIX = "opencode official session import ("` 与只读 `import_records(store, thread_id)`：仅从既有 `thread_pending_sessions` 与 `thread_pending`（`provider='opencode'` 且 note 前缀匹配）解析已确认导入会话，返回 `{session_id: import_recorded_at}`；任何查询异常返回空映射（保守保留历史）。
- `_copy_pair(a, b)`：同会话永不为副本对；仅当至少一方是已确认导入会话时才可能成对；满足 `|Δts| ≤ 2 ms`，或已确认导入会话与其对应事件均不晚于该导入记录时间（覆盖时间戳偏移、舍入与重新索引漂移）即判定为副本对。
- `_drop_imported_copies(events, import_records=None)`：无导入记录时直接返回全部事件；只有已确认导入会话的事件是副本候选；原消息优先保留（即使副本因毫秒舍入排在前面）；两个都已确认导入时保留最早一条；同会话事件始终全部保留。
- `collect_thread_text_events` 与 `continuity._imported_copy_ids` 均传入 `import_records(store, thread_id)`；`build_tiered_bundle` 提前计算 `thread_id` 并传递。
- **未新增表、未新增列、未新增第二套权威数据库、未关闭全部去重。**

### 2.3 八组反例实测（最终源码，`probe_copies.py`）

`payload` = 原生导入载荷保留文本数；`L1` = L1 中 `user: Alpha 需求一` 次数；`raw` / `timeline` = 原始历史与 Shared Timeline 行数。

| # | 反例 | 修复前 | 修复后（payload / L1 / raw / timeline） | 裁决 |
|---|---|---|---|---|
| 01 | 同会话两条相同消息 | 保留 2 条 | payload 6（含两条“重复文本”）/ L1 1 / raw 6 / timeline 6 | 同会话不去重，正确 |
| 02 | 普通会话跨会话相同消息间隔 500 ms | 保留 2 条 | payload 5（两条“Alpha 需求一”）/ L1 2 / raw 5 / timeline 5 | 保留独立消息，正确 |
| 03 | 普通会话跨会话相同消息 Δts=1 ms（无导入记录） | **误判为副本，仅 1 条** | payload 5（两条）/ L1 2 / raw 5 / timeline 5 | 已修复：未确认来源不再删除 |
| 04 | 已确认导入副本 +5 ms | **漏判，保留 2 条** | payload 4（1 条）/ L1 1 / raw 5 / timeline 5 | 已修复：已确认副本仍去重 |
| 05 | 已确认导入副本因毫秒舍入早 0.9 ms | **可能保留副本而丢原消息** | payload 4 / L1 1 / raw 5 / timeline 5；保留原消息 `codex:a1`，丢弃副本 | 已修复：原消息优先 |
| 06 | 已确认导入副本重新索引 +20 s | **漏判，保留 2 条** | payload 4（1 条）/ L1 1 / raw 5 / timeline 5 | 已修复：导入记录边界覆盖漂移 |
| 07 | 已确认导入副本同时间戳 | 识别为副本 | payload 4 / L1 1 / raw 5 / timeline 5 | 正确 |
| 08 | 无导入记录的同时间戳副本 | **误判为副本** | payload 5（两条）/ L1 2 / raw 5 / timeline 5 | 已修复：无法确认时保留历史 |

**裁决**：

1. 修复前确实存在用户/模型无法看到独立真实消息的路径：L1 上下文与原生导入载荷（反例 03、08）。修复后未确认会话不再被错误排除。
2. 修复前已确认导入副本在时间戳偏移 >2 ms（反例 04）或重新索引（反例 06）后会重新传播；修复后按导入记录边界仍可去重。
3. 原始历史与 Shared Timeline 在全部反例中始终保留全部行，不受副本识别影响。
4. 毫秒舍入导致副本排在原消息之前时（反例 05），修复后保留原消息。
5. 无导入记录时不去重，可能保留重复轮次，但不会删除独立真实消息；重复切换的线性增长由 `test_r474_repeated_switch.py` 与新增 `test_repeated_switches_with_offset_copies_stay_linear` 验证，未引入持续增长。
6. 不将测试通过等同于反例不存在：反例 04/06 依赖导入记录存在；若导入记录被清除，系统按“无法确认则保留历史”处理，可能保留重复但不会丢失独立消息，此边界已写入 release notes 与 verification matrix。

### 2.4 最小修复与回归（交付 3）

修改文件：

- `voyager/integrations/opencode_import.py`：新增 `IMPORT_NOTE_PREFIX`、`import_records`、`_copy_pair`；重写 `_drop_imported_copies`；`collect_thread_text_events` 传入导入记录。
- `voyager/continuity.py`：`_imported_copy_ids` 增加 `thread_id` 并传入导入记录；`build_tiered_bundle` 传递 `tid`。
- `tests/test_r50a_copy_provenance.py`（新增）：7 个反例回归测试。
- `tests/test_r473_native_session_closure.py`、`tests/test_r474_fidelity_boundaries.py`：为既有测试夹具补写官方导入 pending 记录，原断言保持不变。
- 文档与 CI：`docs/releases/v1.11.0.md`、`CHANGELOG.md`、`docs/verification-matrix.md`、`README.md`、`README.zh-CN.md`、`.github/workflows/test.yml`。

回归结果：

- R50-A 及保真/切换定向：`test_r50a_copy_provenance.py`、`test_r474_fidelity_boundaries.py`、`test_r473_native_session_closure.py`、`test_r474_repeated_switch.py` → **31 passed**（最终源码复跑）。
- 更大定向集：14 个共享历史/侧栏/事件身份/宿主适配器文件 → **99 passed**；continuity/handoff 5 个文件 → **92 passed**；合计 **191 passed**。
- 文档/一致性/打包门禁：`test_docs.py`、`test_consistency.py`、`test_r29_distribution.py`、`test_release_ready.py`、`test_capability_consistency.py`、`test_scan_consistency.py`、`test_r301_docs_truth.py`、`test_release_yml_dist_check.py`、`test_workflows.py` → **108 passed, 2 skipped**（skip 为 `skills-ref` 未安装与无 `[Unreleased]` 节）。

---

## 3. Phase B — 真实发行物构建（交付 4、5）

构建方式：在隔离 scratch 中以最终工作树文件重建源码副本，`python -m build` 生成 wheel 与 sdist；使用 `twine check` 与审计脚本检查内容、元数据、禁止材料及与源码逐文件一致性。

| 发行物 | 大小（字节） | 文件数 | SHA-256 | `twine check` |
|---|---:|---:|---|---|
| `sessionflow-1.11.0-py3-none-any.whl` | 606,781 | 96 | `91c1d1f6098793fc8b095be3d73e7305b479668c03527a81cc70e556d761a431` | PASSED |
| `sessionflow-1.11.0.tar.gz` | 1,139,495 | 301 | `10e39f618eb3dde35fd43f537795ce0225eb44f5eaded38fc2fddb2e43f56089` | PASSED |

核验结果：

- 版本：wheel 与 sdist 均为 `Name: sessionflow`、`Version: 1.11.0`、`License-Expression: MIT`、`Requires-Python: >=3.10`，元数据一致。
- `voyager.host_adapters` 完整进入 wheel 与 sdist：`__init__.py`、`base.py`、`opencode.py`。
- 运行时子包：`adapters`、`host_adapters`、`integrations` 均包含；资源包含 `voyager/SKILL.md`、`voyager/integrations/codex_hidden_relay.ps1`、`voyager/integrations/grok_shim.exe`；入口为 `voyager = voyager.cli:main` 与 `voyager-mcp = voyager.mcp_server:main`。
- 禁止材料：未包含 `.db`/`.sqlite`/`.bundle`/`.pyc`/`.env`/认证文件/日志、`venv`/`__pycache__`/`node_modules`/`.git`；wheel 不含 `tests/`；sdist 含 200 个 tests，不含 `docs/` 与 `scripts/`。
- wheel 与最终源码逐文件比对：**0 差异**。
- 保留路径：`E:/sessionflow-scratch/r50a/dist/`；审计证据：`E:/sessionflow-scratch/r50a/evidence/audit_final2.json`。

---

## 4. Phase C — 源码目录外隔离安装与运行（交付 6）

- 隔离环境：Python 3.12.7 临时 venv（wheel 与 sdist 各一），位于源码工作树之外；`pip install --no-index --no-deps` 安装实际发行物；sdist 由临时 wheel 缓存中的 setuptools 构建后安装。
- 加载证明：两个环境 `voyager.__file__` 均位于各自 venv 的 `Lib/site-packages/voyager/__init__.py`；`importlib.metadata.version("sessionflow") == "1.11.0"`。
- 合成数据 smoke（wheel 与 sdist 均 `ok: true`）：
  - CLI `--version`、`--help`、`integration-info --json`、`search --json`、`thread list`。
  - 项目发现：`total=1`，身份状态与计数正确。
  - 历史搜索与 Shared Timeline：`total=5`；游标分页完整遍历。
  - 重复 `seq` 事件身份：保留 2 行，`logical_event_id` / `entry_id` 不同，`seq_collision=True`。
  - WorkThread 与 Continuity 基本操作：`build_tiered_bundle`、`current_work`、`continue_context`。
  - MCP 非模型协议：隔离环境未安装 `mcp` extra 时给出明确安装提示而非崩溃；工具协议在可用环境下可调用。
  - Bridge schema `1`；旧 ops 与新增 `sidebar_*` / `native_host_*` ops 存在并可调用。
  - OpenCode 适配器：`status` 只读、不调用模型、不宣称真实宿主已验证；`prepare_native_chat` 确定性且 `executed=False`；`import_native_chat(execute=False)` 保持 gate；`context_hook_text` 标识编译上下文。未启动真实宿主。
- 证据：`evidence/smoke_final2_wheel.json`、`evidence/smoke_final2_sdist.json`。

---

## 5. Phase D — 稳定版本升级与兼容性（交付 7、8）

### 5.1 真实公开 v1.10.0 → 候选 v1.11.0 合成库升级

- 旧发行物：GitHub Release `v1.10.0` 的 `sessionflow-1.10.0-py3-none-any.whl`（552,180 字节），安装于独立 venv；合成旧库含 2 sessions、5 events、1 thread、2 thread_sessions、1 project、1 project_alias、1 条旧式 `thread_pending`。
- 候选 wheel 打开旧库结果：
  - `PRAGMA integrity_check == ok`。
  - schema 变化：`tables_added=[]`、`tables_missing=[]`、`columns_added={}`、`columns_missing=[]`、`type_mismatch=[]`；无破坏性迁移。
  - 旧行全部保留（含 FTS 表）；`thread_pending_sessions` 从 0 行按 additive 回填为 1 行。
  - 项目身份、项目 alias、WorkThread 标题及成员 `["codex:a1", "claude:a2"]` 保留。
  - 项目发现 `total=1`、`identity_status=persisted`、`session_count=2`、`thread_count=1`。
  - Shared Timeline `total=5`，游标分页完整；重复 `seq` 行 2 条且 `seq_collision=True`、logical id 不同。
  - Bridge schema `1`；13 个原有 ops 与新增 native host ops 均存在。
  - 损坏文件：抛出 `IndexUnreadableError`，文件字节未改写。
  - 备份恢复：升级前 `create_backup` 备份 SHA-256 `514e8c23c9d61d388f596a4bf43ba6042cba9f49452c96db60db4fdb06c2a17f`；复制后用 v1.10.0 旧环境打开，仍为 2 sessions / 5 events / 成员 `["codex:a1", "claude:a2"]`，原备份 SHA-256 未变。
- 未复制真实主库；未对真实数据库做降级。
- 证据：`evidence/phase_d_final2.json`。

### 5.2 DSH 插件 v1.5.0 实际兼容性

- 插件来源：`E:/code/dsh-sessionflow` 的公开 tag `v1.5.0`（`package.json` version 1.5.0），独立导出并构建；其 `REQUIRED_SCHEMA_VERSION = 1`。
- 以候选 v1.11.0 隔离环境为真实 Core 运行 `tests/core-compatibility.test.ts`（`SESSIONFLOW_CORE_CONTRACT=1`、`CORE_LANE=main`、`EXPECTED_CORE_VERSION=1.11.0`、`EXPECTED_SCHEMA=1`）：
  - **2 passed, 0 failed**（真实 Core 契约：schema、版本、ops、七个工具、两个读调用；R35 可选参数能力契约）。
- 结论：DSH 插件 v1.5.0 与候选 Core v1.11.0 协议兼容，无需强制升级插件版本；插件自身安装 pin 属独立仓库，不在本次 Core 发行中修改。
- 证据：`evidence/dsh_v150_final.txt`。

---

## 6. Phase E — 最终版本、文档与能力声明（交付 9）

- 版本区分：`pyproject.toml`、`CHANGELOG.md`、`docs/releases/v1.11.0.md` 为 `1.11.0` 候选；README / README.zh-CN / QUICKSTART / MAINTENANCE 的正式安装 pin 保持 `v1.10.0`，明确候选未发布、获批并打 tag 前不改变 pin。
- README / README.zh-CN：候选能力表更新为“副本去重以既有官方导入记录为来源依据；未确认会话保留全部轮次”；明确中文 VS Code 面板与 Dashboard 仅为可选辅助功能，不替代宿主原生侧栏。
- CHANGELOG 与 release notes：新增 R50-A import-copy provenance 条目；release notes 说明无新增表/列、Store 与 Shared Timeline 保留全部行；Known limitations 更新为 provenance-gated 及导入记录清除时保留历史、可能保留重复轮次。
- HOST_MATRIX 分层证据：单一事实源 `voyager/host_adapters/base.py::HOST_MATRIX` 未变；`docs/r472/capability-matrix-detail.md` 防漂移测试通过；`REAL_HOST_VERIFIED` 仍为 `0`。
- OpenCode：保持 **experimental** 声明；仅真实 CLI 证据，GUI/TUI、点击恢复、模型消费与新历史回流未验证。
- Codex：`thread/inject_items` 仍为源码级候选、**未实现**；保留无幂等键、活动 turn 注入可能进入运行中输入队列、Desktop 与 CLI 版本对应未验证、原生侧栏及聊天展示未验证、模型接续及自动回流未验证等边界。未启动 Codex app-server。
- WorkBuddy / Antigravity / 其他宿主：未扩大调查或声明。
- 文档/一致性/工作流测试：108 passed, 2 skipped。

---

## 7. 最终候选跨平台 CI 执行计划（交付 10）

所有门禁绑定到**实际推送的最终 Commit / Tree**：CI 在 checkout 后以 `git rev-parse HEAD` 与 `git rev-parse HEAD^{tree}` 记录并校验；任何本地历史测试数字不替代该 Commit 上的远端全量结果。本轮不推送；下一阶段获得推送授权后执行。

现有 `.github/workflows/test.yml`（push `main` / `pull_request` / `workflow_dispatch`）覆盖：

| 门禁 | 作业 | 内容 |
|---|---|---|
| 完整 Core 测试 | `test` | Ubuntu py3.10–3.13 + Windows py3.10–3.13，`pytest tests/ -q` + `check_consistency.py` |
| 零可选依赖 | `core-only` | Ubuntu py3.10/3.13，`pip install -e .`，CLI 与 MCP 缺 extra 提示 |
| 历史 mutation 门禁 | `r26` / `r27` / `r28` / `r30` / `r301` / `r31` acceptance | 各阶段定向测试 + 文档一致性 + `scripts/check_r*_mutations.py` |
| 打包与分发契约 | `distribution-contract` | py3.13 Linux：`test_r29_distribution`、`test_cli`、`test_docs`、`python -m build`、`twine check`、wheel 名称/入口/top_level 校验 |
| macOS 冒烟 | `macos-smoke` | py3.13：安装、CLI、demo 隔离与 handoff 回归 |
| **R50-A 新增门禁** | `r50a-acceptance` | py3.12 Linux + Node 22：R50-A 副本 provenance 回归（4 个测试文件）；`check_consistency.py` + `test_docs`/`test_consistency`/`test_scan_consistency`/`test_scratch_hygiene`（隐私与文档一致性）；真实 `python -m build` + `twine check` + 隔离 venv 安装 wheel 并校验 `site-packages`、版本 `1.11.0` 与 `voyager --version`；检出公开 DSH 插件 `v1.5.0`，`npm ci && npm run build` 后以 `EXPECTED_CORE_VERSION=1.11.0`、`EXPECTED_SCHEMA=1` 运行 `tests/core-compatibility.test.ts` |

执行顺序建议：推送候选分支并创建 PR → 等待 `test`、`core-only`、6 个 acceptance、`distribution-contract`、`macos-smoke`、`r50a-acceptance` 全部通过 → 记录该次运行绑定的 Commit/Tree 与运行 URL → 若全部通过再进入 tag / 发布审批；`release.yml` 仅在 tag 推送时触发，本轮不执行。

---

## 8. 提交、Tree、分支、Bundle 与资源清理（交付 11）

- 分支：`r50a-release-acceptance`（基于 `0450cf4db24dfe313af0bdf0591c7a507d18e1f2`）。
- 冻结分支 `r49-release-v1110`、既有 bundle 与 R45.1–R49 资产均未改动。
- 备份 bundle：`E:/sessionflow-scratch/r50a/backup/sessionflow-r451-r50a.bundle`（`git bundle verify` 通过，含 `r50a-release-acceptance` 与冻结分支）；本报告收尾提交随后并入该 bundle。
- 资源清理：删除 `E:/sessionflow-scratch/r50a/tmp/`、旧 `dist/`、`dist_final/` 与 `build/`，释放 **137,402,457 字节（约 131.04 MiB）**；保留 `worktrees/`、`dist/`（最终 wheel/sdist）、`evidence/` 与 `backup/`。未启动常驻服务或真实宿主；未触碰真实主库、认证缓存、真实宿主配置、PATH、Hook、Watcher、MCP；未调用其他 Agent 或模型服务；未推送、合并、打 tag 或发布。

---

## 9. 最终实测记录

- 实现与报告提交：`efcfc5396df6d196818d2fd93a13f509626a9f20`（Tree `c40104c154d8c54254fcfb83c93a1f2279a53dea`），分支 `r50a-release-acceptance`。
- 冻结基线：`0450cf4db24dfe313af0bdf0591c7a507d18e1f2`（Tree `2948a5a878db536a9ff49191ccc0107699e8c430`）。
- 最终发行物：`sessionflow-1.11.0-py3-none-any.whl`（606,781 字节，SHA-256 `91c1d1f6098793fc8b095be3d73e7305b479668c03527a81cc70e556d761a431`）；`sessionflow-1.11.0.tar.gz`（1,139,495 字节，SHA-256 `10e39f618eb3dde35fd43f537795ce0225eb44f5eaded38fc2fddb2e43f56089`）。
- 定向回归：R50-A 相关 31 passed；更大定向集 191 passed；文档/一致性/打包 108 passed, 2 skipped。
- 隔离安装 smoke：wheel 与 sdist 均 `ok: true`。
- v1.10.0 合成库升级：无破坏性 schema 变化，旧行完整保留，备份可被旧版打开。
- DSH 插件 v1.5.0：2 passed, 0 failed。
- 最终标记：`LOCAL RELEASE ACCEPTANCE COMPLETE / REMOTE CI AUTHORIZATION REQUIRED`。
