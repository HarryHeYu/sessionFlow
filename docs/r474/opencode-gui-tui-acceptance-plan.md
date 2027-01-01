# R47.4 — OpenCode 2.0.29 原生 GUI/TUI 非模型验收方案（未执行）

状态：**仅方案。本轮未启动 TUI/Web/Desktop，未发送任何消息，未调用任何模型，未使用任何 Agent 的认证状态。**
执行须由用户单独授权；R47.3-A 的真实 OpenCode 命令授权已于 R47.3-A 结束，不延续至本方案。

## 1. 目标与边界

补齐 R47.3-A 报告 §6 中四项人工步骤里**不需要模型**的三项：

| 步骤 | 内容 | 对应矩阵 |
| --- | --- | --- |
| M1 | TUI `/sessions` 选择器实际显示官方导入的会话（标题、项目归属） | C2 聊天列表「GUI/TUI 实际显示」 |
| M2 | Web 首页（`opencode serve` 提供的页面）实际显示同一会话 | C2 |
| M3 | 选中并打开该会话 → 看到导入的历史消息 → **不输入任何提示词** → 退出 | C5 点击打开与恢复 |

不在范围内：M4（模型消费上下文，需调用模型，禁止）；Desktop 应用（需安装，未授权）；自动同步（未建设）。
即使全部通过，也只提升 C2/C5 的「实际显示 / 点击打开」层，**不等于 `REAL_HOST_VERIFIED`**，是否升级由用户裁决。

## 2. 源码级前置事实（anomalyco/opencode @ 042d0832，锁定版本 2.0.29）

| 事实 | 位置 | 对验收的意义 |
| --- | --- | --- |
| `--standalone` 是**根级**参数：`opencode --standalone --directory <dir>` 以私有服务器启动 TUI，走 `Standalone.start()`，从不调用 `Service.discover` | `packages/cli/src/commands/commands.ts` L38–41（Root params 含 `ServerParams`）；`packages/cli/src/services/server-connection.ts` L41–43 | TUI 与用户既有后台服务（PID 57044，`opencode.exe serve --service`）隔离的**首要保证**，与 R47.3-A 的 CLI 路径相同 |
| 会话列表由 slash 命令 `/sessions`（别名 `/resume`、`/continue`）打开 `DialogSessionList` | `packages/tui/src/app.tsx` L734–736 | M1 的确定入口，无需鼠标坐标 |
| `DialogSessionList` 调用 `data.session.list`（即 `GET /api/session`）并按项目分组 | `packages/tui/src/component/dialog-session-list.tsx` L76–108 | 与 R47.3-A 真实列表查询（S2/S3/S9）是同一查询；本步验证的是**渲染**，不是数据 |
| `opencode serve --hostname <h> --port <p>`「Start the v2 API and web server」 | `commands.ts` L550 起 | M2 的隔离入口（绑定 127.0.0.1、随机端口）；2.0.29 **没有** `web` 子命令 |
| 会话内发送提示词才调用模型；仅打开会话不触发 | `session.prompt` → `admission.admit` → `execution.wake`（R47.4 Phase A） | M3 必须以「不输入、不回车发送」为硬约束 |

## 3. 门禁（任一不满足 → 记录阻塞，不执行）

沿用 R47.3-A 的 7 项门禁（`docs/r473/acceptance/opencode_real_host_acceptance.py` 的 `env_preconditions` / `static_preconditions` / `NetworkMonitor`），并新增：

| # | 门禁项 | 判定方式 |
| --- | --- | --- |
| G1 | TUI 以 `--standalone` 启动 | 启动参数固定；监测无与 49374（用户服务端口）的连接；PID 57044 创建时间/端口前后一致 |
| G2 | 隔离 DB、HOME、XDG 四根、配置、缓存、状态、临时目录 | 同 R47.3-A；**特别注意 `XDG_STATE_HOME`**：后台服务端口文件按状态目录发现，隔离后 `discover` 找不到用户服务（双保险） |
| G3 | 白名单环境 + 禁用开关 | 同 R47.3-A（`OPENCODE_DISABLE_MODELS_FETCH/AUTOUPDATE/…`，死回环代理）；不继承任何认证/API Key |
| G4 | 终端自动化 | Windows ConPTY（如 `pywinpty`）分配伪终端 120×40；**该依赖须先获准安装**，否则改为人工在隔离终端中操作并由脚本截图/读取日志 |
| G5 | 无模型调用 | 全程不输入提示词；如 TUI 在无 provider 配置时弹出登录/选择 provider 界面，只能停留在该界面或退出，**不得登录、不得选择需要联网的 provider**；若无法在不登录的情况下到达 `/sessions`，判定阻塞 |
| G6 | 网络 | 死回环代理 + TCP 监测（诚实边界同 R47.3-A：约 0.75 Hz 采样，是检测手段而非证明） |
| G7 | 资源 | 单步 120 s、整体 900 s、scratch 500 MB；TUI 进程树全部为本轮子进程，结束后逐一核对退出 |
| G8 | 删除范围 | 只删除本轮 `created` 集合内的合成会话；无法证明由本轮创建的，禁止删除 |

## 4. TUI 步骤（M1 + M3）

| 步 | 操作 | 观测 | 通过条件 |
| --- | --- | --- | --- |
| T0 | `opencode --version` | 输出 | `opencode v2.0.29` |
| T1 | 隔离库基线 | `session list` | `[]` |
| T2 | 用 R47.3 夹具 01（中文标题「跨 Agent 共享聊天（合成数据，非真实记录）」）经**适配器路径**导入 | 包装结果 | `created`、导出回验逐字一致、列表可见 |
| T3 | ConPTY 启动 `opencode --standalone --directory <proj-A>`，等待首屏稳定 | 终端文本 | 出现提示框；无「连接到服务」类提示；监测无外联 |
| T4 | 键入 `/sessions` + 回车 | 终端文本 | 列表含 T2 的**中文标题**；不含其他项目（B）的会话 |
| T5 | 选中该会话 + 回车 | 终端文本 | 打开同一会话：标题一致，显示导入的用户/助手消息（4 条） |
| T6 | **不输入任何内容**；等待 3 s | 终端文本、DB、监测 | 消息数不变（导出回验 4/4）、无新增 `session_message`、无模型请求 |
| T7 | 退出（`/exit` 或 Ctrl+C） | 进程表 | 本轮 TUI 及其 standalone 子进程全部退出；PID 57044 不受影响 |
| T8 | 再次 `session list` + 导出 | 输出 | 会话仍在、内容不变、未重复创建 |
| T9 | 清理 | 列表 | 仅删除本轮 `created` 集合；A/B 列表为空；scratch 删除并核对残留 |

## 5. Web 首页步骤（M2）

`opencode serve --hostname 127.0.0.1 --port 0`（隔离环境同上）→ 读取实际端口 → 浏览器自动化打开 `http://127.0.0.1:<port>/` → 首页会话分组中出现 T2 的会话 → 点击 → 右侧显示同一会话的历史 → 不输入 → 关闭浏览器 → 停止本轮 `serve` 进程（**仅本轮 PID**）→ T8/T9 同上。
浏览器自动化工具与 `serve` 进程均属「启动宿主进程」，须在授权中单列。2.0.29 没有 Desktop 应用的自动化入口，Desktop 显示记为**阻塞（需安装，未授权）**。

## 6. 证据与报告

- 每步记录：命令/按键、退出状态、终端文本快照（脱敏）、DB 字节、监测统计、进程树。
- 分层：TUI/Web **实际渲染**与**点击打开**由本方案提供；「模型上下文消费」「自动双向同步」仍为未验证；本方案**不产生** `REAL_HOST_VERIFIED`。
- 结果 JSON 与 R47.3-A 同格式（`kind: REAL_GUI_ACCEPTANCE`，`gui_tui_display_verified`、`click_open_verified`、`model_invoked: false`），并同步更新 `HOST_MATRIX` 的 C2/C5 与 `UNVERIFIED_ASPECTS`（仍受 `tests/test_r474_capability_matrix.py` 的引用校验约束）。

## 7. 已知风险

- 无认证状态下 TUI 的首屏行为未在源码级核实到「能否直接进入 `/sessions`」；若被 provider 选择界面阻断，按 G5 记录阻塞，不绕过。
- 终端文本抓取在 Windows 上受代码页影响（R47.3-A 运行 1 的解码缺口教训）：统一按字节读取、`errors="replace"`、失败计数。
- 列表缓存：客户端对 `session.list` 有缓存与失效逻辑（`packages/client/src/solid/data.ts`），TUI 运行中由外部进程导入的会话**可能不会即时刷新**到已打开的列表；本方案在导入**之后**才启动 TUI，规避该问题，并将「运行中导入的列表刷新」记为未验证。
