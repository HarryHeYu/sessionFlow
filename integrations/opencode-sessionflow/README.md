# sessionFlow — OpenCode 原生侧栏共享聊天适配器（R47.2）

本目录是 sessionFlow 在 **OpenCode 自身原生侧栏** 中的最小宿主适配器。它不创建独立客户端、不新增固定面板、不启动常驻服务、不修改宿主私有数据库，也不注入渲染进程。

## 公开契约依据

| 能力 | OpenCode 公开契约 | 本插件落点 |
| --- | --- | --- |
| 宿主侧栏区挂载 | GUI 插件 `ctx.AddSlot({ at: "sidebar.section" })`（contract 1.22，实验性；在应用 shell 的命名 slot 内新增插件渲染区，**不是**默认原生聊天列表模型扩展） | `gui/init.js` |
| 原生侧栏数据读取 | `Server.RpcAsync("sessionflow", method, input)` + `ctx.rpc.register` | `src/rpc.ts`、`src/index.ts` |
| 官方原生会话导入 | `opencode session import <json> --standalone --directory <dir>` | `voyager/integrations/opencode_import.py` |
| 原生会话身份 | 仅在官方导入成功 + export 回验确认 id 与目录归属（`host_confirmed=true`）后确认 `native_session_id`；准备阶段只给 `planned_session_id` | `voyager/host_adapters/opencode.py` |
| 共享上下文消费 | `ctx.session.hook("context")`（默认关闭） | `src/index.ts` |
| 中文界面 | `locales/zh-CN.json` + `I18n.T`，英文回退 | `gui/locales/` |

## 工作方式

1. Window half 在 OpenCode 应用 shell 的 `sidebar.section` 命名 slot 中渲染插件贡献的项目与历史聊天区（简体中文，保留宿主语言与 Agent 品牌名）；该 slot 属于宿主侧栏内的新增区，文档未证明可直接向默认原生聊天列表注入条目。
2. Server half 通过短生命周期 `python -m voyager.api serve` stdio JSON-lines 桥接读取现有 Core 只读 `sidebar_*` 与 `native_host_*` ops；无常驻 HTTP 服务、无第二套会话数据库。
3. 用户点击共享聊天时，走现有官方 `opencode session import` 路径准备真实 `ses_...` 原生会话并导出回验；不调用模型、不伪造原生身份。原始历史与编译上下文严格区分。

## 安装条件（本轮未安装）

需要用户单独授权后，在隔离环境或本机 OpenCode 配置中加载本插件目录，并声明 `capabilities = ["server-rpc"]`。当前仅完成公开契约实现与隔离非模型确定性验证，**未执行真实 OpenCode Desktop 宿主验收**。

## 边界

- OpenCode GUI 插件 API 标注为 experimental（contract 1.22），随宿主版本可能变化。
- 导入仅映射可无损表达的文本消息；工具事件等在 `loss_report` 中明确标注，不伪装为原生工具调用。
- 对来自其他 Agent 的独立聊天只展示与说明，不伪造 OpenCode 原生会话身份。
