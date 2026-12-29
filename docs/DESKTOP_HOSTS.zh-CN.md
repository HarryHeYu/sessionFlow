# 桌面宿主接入使用说明（v1.10.0 候选）

> **状态：候选，尚未发布。** 当前正式发布版本为 Core `v1.9.0`，安装命令固定
> `@v1.9.0`。以下命令与行为属于本地准备的 `v1.10.0` 候选，仅通过隔离环境中的
> 确定性测试、合成 provider 历史与 Mock Host 验证。**未启动任何真实桌面宿主或模型。**
>
> 三个宿主的真实消费统一为
> `NOT VERIFIED — REAL PROVIDER EXECUTION PROHIBITED`。配置写入成功不等于宿主已加载、
> 已批准 MCP server，或已使用注入的上下文。

[English](DESKTOP_HOSTS.md) · [公开路线图](ROADMAP.zh-CN.md) ·
[权威验证矩阵](verification-matrix.md)

---

## 状态词汇（诊断前先读）

| 状态 | 含义 | 是否证明宿主消费 |
|---|---|---|
| `CONFIGURED` | 配置文件已写入并回读 | 否 |
| `MCP_ASSISTED` | Agent 可自行选择调用 Voyager MCP 工具 | 否 |
| `CONTEXT_PREPARED` | 已编译接续上下文 | 否 |
| `CONTEXT_EMITTED` | Hook 已成功写出协议 stdout | 否 |
| `HOST_CONSUMPTION` | 宿主/模型是否使用了上下文 | 此处为 `NOT VERIFIED` |

Codex 上下文中的 `[L0 Thread State]` 只是**模型接续提示**，不是可靠的交付 ACK。
它可能过期，也可能来自别的 WorkThread。它的存在不禁止用户明确要求检索历史；
它的缺失也不恢复无条件首轮 MCP 查询。

---

## 1. Codex Desktop

### 候选改动

- `validate_bindable_path()` 禁止把项目绑定到共享 provider 目录：`.codex`、
  `.codex/.chatgpt-projects`、`[desktop].projectlessWorkspaceRoot` 目录、
  `.workbuddy-ai`、文件系统根及共享祖先。守卫在路径规范化
  （`expanduser`、`absolute`、`realpath`、`normcase`）之后执行，覆盖大小写变体与
  Windows Junction。仅允许绑定具体项目 leaf（例如具体的 `g-p-*` 聊天项目目录或
  projectless 聊天 leaf）。
- `voyager integrate status codex --json` 增加只读八态 `desktop_diagnosis`：
  `hook_installed`、`mcp_registered`、`agents_md_managed_block`、
  `desktop_workspace_root`、`project_bound`、`project_id`、`bound_thread_id`、
  `continuity_authorized`、`active_thread`、`thread_id`、`context_generated`、
  `context_emitted`、`host_consumption`、`first_gap`、`next_action`。
- 托管 `AGENTS.md` 块增加**按需 MCP-assisted fallback**：仅当缺少
  `[L0 Thread State]` 且工具列表含 `voyager_context` 时，模型可按需查询一次
  Voyager 获取所需历史。不恢复已退役的无条件首轮 `voyager_startup` 查询。

### 命令

```sh
voyager integrate install codex
voyager integrate status codex --json
voyager project bind <path>              # 只允许具体项目 leaf
voyager project continuity enable
voyager integrate remove codex           # 只移除 Voyager 管理内容
```

按 `desktop_diagnosis` 的 `first_gap` / `next_action` 顺序排查：
`hook_not_installed` → `project_unbound` → `continuity_unauthorized` →
`no_active_thread` / `ambiguous_threads` → `context_generated_not_emitted` →
`context_not_delivered`。当 `context_emitted` 为真时，剩余缺口是宿主消费，
本仓库无法验证。

### 自然验收（由真实 Codex Desktop 账户用户执行）

1. 绑定精确项目 leaf、启用 continuity，确认
   `voyager integrate status codex --json` 报告 `project_bound: true` 且
   `active_thread: single`。
2. 在该项目中正常启动 Codex Desktop，输入自然的接续请求（不输入 Voyager 命令），
   观察是否出现该线程目标与近期工作，以及是否记录 `CONTEXT_EMITTED`。
3. 再开一个共享同一父目录的第二个项目，确认第一个项目的上下文不泄漏。
4. 确认 `[L0 Thread State]` 不阻碍用户明确要求“检索更早历史”。

---

## 2. WorkBuddy Desktop

### 候选改动

- `voyager integrate install workbuddy` 将可逆 MCP server 条目
  `mcpServers.voyager` 写入 `$WORKBUDDY_CONFIG_DIR/mcp.json`（回退到
  `~/.workbuddy-ai` 或 `~/.workbuddy`），并安装
  `<config_dir>/skills/voyager-continuity/SKILL.md` 中的托管块。
- MCP 条目使用当前安装的解释器：
  `{"type": "stdio", "command": "<sys.executable>", "args": ["-m", "voyager.mcp_server"], "timeout": 600}`。
  数据库路径遵循 `VOYAGER_DB` / `VOYAGER_HOME` / 默认 `~/.voyager/index.db`，
  避免新旧 Writer 混用。
- `verify()` / `diagnose()` 返回 `mode="MCP_ASSISTED"`、
  `startup_status="A"`、`auto_attach=False`、`zero_touch=False`，以及
  `host_consumption = NOT VERIFIED — REAL PROVIDER EXECUTION PROHIBITED`。
  WorkBuddy Desktop **没有公开的 session-start hook**。
- `voyager integrate remove workbuddy` 先备份再只移除 Voyager 的 MCP 条目与
  Skill 托管块；其他 MCP server 与 Skill 内容保持不变。
- 会话关联契约：`voyager_thread_attach(thread_id, session_ids)` **不发现当前
  WorkBuddy provider session ID**。继续工作时把同一 `thread_id` 传给
  `voyager_context` 即可；仅当能从 `voyager_list` / `voyager_show` 唯一识别
  WorkBuddy 会话 ID，或用户明确给出时，才调用 attach。禁止凭 cwd 或最近更新时间猜测。

### 命令

```sh
voyager integrate install workbuddy
voyager integrate status workbuddy --json
voyager integrate remove workbuddy
```

安装后如宿主要求，需在 WorkBuddy Desktop 中批准/重启 `voyager` MCP server。
仅安装成功不代表宿主已加载。

### 自然验收（由真实 WorkBuddy Desktop 账户用户执行）

1. 安装后确认 `voyager` MCP server 出现在 WorkBuddy 的 MCP 列表中。
2. 新会话中表达继续既有工作的意图，确认模型能发现 `voyager_context`、解析项目与
   正确的 WorkThread 并获得 Continuation。
3. 同一项目存在两个活动 WorkBuddy 会话时，确认不会触发猜测性 attach；确认新会话
   可通过原 `thread_id` 关联，而不依赖 cwd 或最近更新时间。

---

## 3. Antigravity

### 候选改动

- 识别并**默认保留** legacy 配置形状
  `{"voyager-continuity": {"PreInvocation": [...]}}`（不重复注册、不强制迁移）。
  `--force` 才迁移到当前 `voyager.SessionStart + PreInvocation` 形状。用户无关
  named hooks 保持不变；`remove` 只移除 Voyager 的 named hooks。
- 事件语义：`SessionStart` / `PreInvocation`；注入使用
  `injectSteps.systemMessage`（nested object，跨轮持续）。
- 交付正确性：
  - receiver 状态在单一 `BEGIN IMMEDIATE` 读-改-写事务中更新，两个并发 Hook 进程
    不会互相覆盖；
  - `emit()` 失败时只回滚该链路写入的 frontier 与去重戳，不覆盖其他链路已提交的
    frontier；
  - 当 stdout Hook 进程已提交 frontier、却在写出协议 stdout 前被硬终止时，下一次
    调用清除未确认 frontier 并回退到 Full Context，避免永久跳过未交付事件。不伪造
    宿主 ACK。

### 命令

```sh
voyager integrate install antigravity
voyager integrate status antigravity --json
voyager integrate install antigravity --force   # 仅用于主动迁移 legacy 配置
voyager integrate remove antigravity
```

### 自然验收（由真实 Antigravity 账户用户执行）

1. 确认普通 install 后 `~/.gemini/config/hooks.json` 中的 legacy 条目被保留且
   未重复注册。
2. 正常启动 Antigravity 会话，确认首轮 Full Context 已输出，后续轮次在无丢失时
   仅接收 Delta。
3. 在 frontier 提交后、stdout 写出前中断 Hook（或模拟硬终止），确认下一次调用
   恢复 Full Context 而不是报告 “no new events”。

---

## 本说明不作出的声明

- 不宣称任何已验证的桌面 L4（zero-touch 新会话接续）或 L5（新工作自动回流原
  WorkThread）路径。
- 不宣称 stdout 写入等于宿主或模型已消费上下文。
- 未执行上述自然验收步骤前，不宣称 Codex Desktop、WorkBuddy Desktop 或
  Antigravity 的真实宿主行为。
