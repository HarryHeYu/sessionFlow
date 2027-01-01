/**
 * R47.1 — Chinese shared-chat sidebar controller for VS Code.
 *
 * Thin client over the stdio JSON-lines bridge (`voyager.api`):
 *   - `voyager.projects` / `voyager.chats`: native TreeViews in the activity bar
 *   - `voyager.chat`: full Chinese WebviewPanel (projects / chats / chat) opened
 *     by clicking a project or chat.
 *
 * All data comes from read-only `sidebar_*` ops.  Execution is explicitly
 * unconnected: the only send path is the deterministic simulated adapter,
 * which is labelled as simulated in the UI and never writes to the index.
 * No HTTP server, no resident process, no Electron injection.
 */
const vscode = require("vscode");
const chatView = require("./chatView");

const AGENT_LABEL = {
  codex: "Codex", claude: "Claude", grok: "Grok", zcode: "ZCode",
  dsh: "DSH", workbuddy: "WorkBuddy", antigravity: "Antigravity",
  cursor: "Cursor", kiro: "Kiro", opencode: "OpenCode",
};

function agentLabel(provider) {
  return AGENT_LABEL[provider] || provider || "未知";
}

function fmtTime(ts) {
  if (!ts) return "时间未知";
  const d = new Date(ts * 1000), now = Date.now();
  const diff = (now - d.getTime()) / 1000;
  if (diff >= 0 && diff < 3600) return Math.max(1, Math.floor(diff / 60)) + " 分钟前";
  if (diff >= 0 && diff < 86400) return Math.floor(diff / 3600) + " 小时前";
  if (diff >= 0 && diff < 86400 * 7) return Math.floor(diff / 86400) + " 天前";
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

const DEFAULT_STATE = {
  projectKey: null, projectName: "", projectPath: "",
  chatId: null, chatTitle: "", threadId: null, tab: "raw",
  providerFilter: "", chatQuery: "", projectQuery: "", agent: "",
};

class ChatSidebar {
  constructor(context, deps) {
    this.context = context;
    this.getBridge = deps.getBridge;
    this.repoPath = deps.repoPath;
    this.state = Object.assign({}, DEFAULT_STATE,
      context.workspaceState.get("voyager.chatSidebar", {}));
    this.generation = 0;
    this.panel = null;
    this._projEmitter = new vscode.EventEmitter();
    this._chatEmitter = new vscode.EventEmitter();

    this.projectsProvider = {
      onDidChangeTreeData: this._projEmitter.event,
      getTreeItem: (el) => el,
      getChildren: (el) => this._projectChildren(el),
      refresh: () => this._projEmitter.fire(null),
    };
    this.chatsProvider = {
      onDidChangeTreeData: this._chatEmitter.event,
      getTreeItem: (el) => el,
      getChildren: () => this._chatChildren(),
      refresh: () => this._chatEmitter.fire(null),
    };

    context.subscriptions.push(
      this._projEmitter, this._chatEmitter,
      vscode.window.registerTreeDataProvider("voyager.projects", this.projectsProvider),
      vscode.window.registerTreeDataProvider("voyager.chats", this.chatsProvider),
      vscode.commands.registerCommand("voyager.openChatView", () => this.openChatView()),
      vscode.commands.registerCommand("voyager.refreshSidebar", () => this.refresh()),
      vscode.commands.registerCommand("voyager.searchProjects", () => this.searchProjects()),
      vscode.commands.registerCommand("voyager.filterProviders", () => this.filterProviders()),
      vscode.commands.registerCommand("voyager.selectProvider", (item) =>
        this.selectProvider(item && item.provider, item && item.projectKey,
          item && item.projectName, item && item.projectPath)),
    );
  }

  _persist() {
    this.context.workspaceState.update("voyager.chatSidebar", this.state);
  }

  _post(msg) {
    if (this.panel) this.panel.webview.postMessage(msg);
  }

  async _op(op, params) {
    const res = await this.getBridge(this.context).request(op, params || {});
    if (res.error) throw new Error(res.error);
    return res.result;
  }

  async _projectChildren(element) {
    try {
      if (!element) {
        const res = await this._op("sidebar_projects", { q: this.state.projectQuery });
        return (res.projects || []).map((p) => {
          const item = new vscode.TreeItem(
            `${p.name || p.path}  (${p.session_count} 个聊天)`,
            vscode.TreeItemCollapsibleState.Collapsed);
          item.description = p.unknown ? "归属待确认" : (p.path || "");
          item.tooltip = p.path || p.name;
          item.contextValue = "project";
          item.projectKey = p.key;
          item.projectName = p.name;
          item.projectPath = p.path;
          if (p.key === this.state.projectKey) {
            item.iconPath = new vscode.ThemeIcon("check");
          }
          return item;
        });
      }
      if (element.contextValue === "project") {
        const res = await this._op("sidebar_chats", { project: element.projectKey });
        const out = Object.entries(res.providers || {}).map(([prov, n]) => {
          const item = new vscode.TreeItem(
            `${agentLabel(prov)}  ${n} 条聊天`,
            vscode.TreeItemCollapsibleState.None);
          item.contextValue = "project-provider";
          item.projectKey = element.projectKey;
          item.projectName = element.projectName;
          item.projectPath = element.projectPath;
          item.provider = prov;
          item.iconPath = new vscode.ThemeIcon("person");
          item.command = {
            command: "voyager.selectProvider",
            title: "按来源 Agent 筛选",
            arguments: [item],
          };
          return item;
        });
        const proj = await this._op("sidebar_projects", { q: this.state.projectQuery });
        const found = (proj.projects || []).find((p) => p.key === element.projectKey);
        for (const th of (found && found.threads) || []) {
          const item = new vscode.TreeItem(
            `共享会话：${th.title || th.id}  (${th.members} 个会话)`,
            vscode.TreeItemCollapsibleState.None);
          item.contextValue = "project-thread";
          item.threadId = th.id;
          item.projectKey = element.projectKey;
          item.iconPath = new vscode.ThemeIcon("comments");
          out.push(item);
        }
        return out;
      }
      return [];
    } catch (e) {
      return [new vscode.TreeItem("加载失败：" + e.message,
        vscode.TreeItemCollapsibleState.None)];
    }
  }

  async _chatChildren() {
    if (!this.state.projectKey) {
      const item = new vscode.TreeItem("先选择一个项目",
        vscode.TreeItemCollapsibleState.None);
      item.description = "展开左侧项目列表后点击项目";
      return [item];
    }
    try {
      const res = await this._op("sidebar_chats", {
        project: this.state.projectKey,
        q: this.state.chatQuery,
        provider: this.state.providerFilter,
      });
      return (res.chats || []).map((c) => {
        const item = new vscode.TreeItem(
          c.title || c.native_id || c.id,
          vscode.TreeItemCollapsibleState.None);
        item.description = `${agentLabel(c.provider)} · ${fmtTime(c.updated_at)} · ` +
          (c.shared ? "共享会话" : "独立聊天");
        item.tooltip = `${c.title}\n来源：${agentLabel(c.provider)}\n更新：${fmtTime(c.updated_at)}` +
          (c.shared ? "\n已关联共享会话" : "\n独立聊天，不会自动合并");
        item.contextValue = "chat";
        item.chatId = c.id;
        item.chatTitle = c.title;
        item.provider = c.provider;
        item.threadIds = c.thread_ids || [];
        item.command = {
          command: "voyager.openChatView",
          title: "打开聊天",
          arguments: [{ chatId: c.id, chatTitle: c.title, provider: c.provider,
                        threadIds: c.thread_ids || [] }],
        };
        return item;
      });
    } catch (e) {
      return [new vscode.TreeItem("加载失败：" + e.message,
        vscode.TreeItemCollapsibleState.None)];
    }
  }

  async selectProject(projectKey, projectName, projectPath) {
    this.state.projectKey = projectKey || null;
    this.state.projectName = projectName || "";
    this.state.projectPath = projectPath || "";
    this.state.chatId = null;
    this.state.chatTitle = "";
    this.state.threadId = null;
    this.state.providerFilter = "";
    this._persist();
    this.projectsProvider.refresh();
    this.chatsProvider.refresh();
    this._post({ type: "selection", state: this.state });
  }

  async selectProvider(provider, projectKey, projectName, projectPath) {
    if (projectKey && projectKey !== this.state.projectKey) {
      await this.selectProject(projectKey, projectName, projectPath);
    }
    this.state.providerFilter = provider || "";
    this._persist();
    this.chatsProvider.refresh();
    this._post({ type: "selection", state: this.state });
    this.openChatView();
  }

  async openChatView(opts) {
    if (opts && opts.chatId) {
      this.state.chatId = opts.chatId;
      this.state.chatTitle = opts.chatTitle || "";
      this.state.agent = opts.provider || this.state.agent;
      this.state.threadId = (opts.threadIds || [])[0] || null;
      this.state.tab = "raw";
      this._persist();
      this.chatsProvider.refresh();
    }
    if (this.panel) {
      this.panel.reveal(vscode.ViewColumn.Beside, true);
      this._post({ type: "selection", state: this.state });
      return;
    }
    const panel = vscode.window.createWebviewPanel(
      "voyager.chat",
      "sessionFlow · 共享聊天",
      vscode.ViewColumn.Beside,
      {
        enableScripts: true,
        retainContextWhenHidden: true,
        localResourceRoots: [],
      });
    this.panel = panel;
    const nonce = String(Date.now()) + String(Math.random()).slice(2);
    panel.webview.html = chatView.html(nonce, panel.webview.cspSource);
    panel.onDidDispose(() => { this.panel = null; });
    panel.webview.onDidReceiveMessage((msg) => this._onMessage(msg).catch((e) => {
      this._post({ type: "error", message: e.message, generation: msg && msg.generation });
    }));
  }

  async refresh() {
    this.generation += 1;
    this.projectsProvider.refresh();
    this.chatsProvider.refresh();
    this._post({ type: "refresh", generation: this.generation,
                 message: "历史已刷新（只读索引）" });
  }

  async searchProjects() {
    const q = await vscode.window.showInputBox({
      prompt: "搜索项目名称或路径（留空显示全部）",
      value: this.state.projectQuery || "",
      ignoreFocusOut: true,
    });
    if (q === undefined) return;
    this.state.projectQuery = q;
    this._persist();
    this.projectsProvider.refresh();
    this._post({ type: "selection", state: this.state });
    this.openChatView();
  }

  async filterProviders() {
    if (!this.state.projectKey) {
      vscode.window.showInformationMessage("请先选择一个项目");
      return;
    }
    const res = await this._op("sidebar_chats", { project: this.state.projectKey });
    const items = ["全部"].concat(Object.entries(res.providers || {})
      .sort((a, b) => b[1] - a[1])
      .map(([p, n]) => `${agentLabel(p)} (${n})`));
    const pick = await vscode.window.showQuickPick(items, {
      placeHolder: "按来源 Agent 筛选聊天",
    });
    if (!pick) return;
    const found = Object.keys(res.providers || {}).find(
      (p) => pick.startsWith(agentLabel(p)));
    this.state.providerFilter = found || "";
    this._persist();
    this.chatsProvider.refresh();
    this._post({ type: "selection", state: this.state });
    this.openChatView();
  }

  async _onMessage(msg) {
    if (!msg || !msg.type) return;
    if (msg.generation !== undefined && msg.generation < this.generation) return;
    const g = this.generation;
    switch (msg.type) {
      case "ready": {
        const [status, meta] = await Promise.all([
          this._op("sidebar_execution_status"),
          this._op("sidebar_meta"),
        ]);
        this._post({ type: "init", generation: g, state: this.state,
                     status, meta });
        return;
      }
      case "projects": {
        const result = await this._op("sidebar_projects", { q: msg.q || "" });
        this._post({ type: "projects", generation: g, q: msg.q || "", result });
        return;
      }
      case "chats": {
        const result = await this._op("sidebar_chats", {
          project: msg.project || "", q: msg.q || "",
          provider: msg.provider || "",
        });
        this._post({ type: "chats", generation: g, result });
        return;
      }
      case "session": {
        const result = await this._op("sidebar_session", {
          session_id: msg.session_id || "", cursor: msg.cursor || "",
          limit: msg.limit || 50,
        });
        if (result && (result.error === "stale_cursor" || result.error === "invalid_cursor")) {
          this._post({ type: "history_updated", generation: g,
                       message: "历史已更新，请刷新" });
        }
        this._post({ type: "session", generation: g,
                     append: !!msg.append, result });
        return;
      }
      case "shared": {
        const result = await this._op("sidebar_shared", {
          thread_id: msg.thread_id || "", cursor: msg.cursor || "",
          limit: msg.limit || 50,
          include_system: !!msg.include_system,
        });
        if (result && (result.error === "stale_cursor" || result.error === "invalid_cursor")) {
          this._post({ type: "history_updated", generation: g,
                       message: "历史已更新，请刷新" });
        }
        this._post({ type: "shared", generation: g,
                     append: !!msg.append, result });
        return;
      }
      case "execute": {
        const result = await this._op("sidebar_execution_simulate", {
          agent: msg.agent || "", thread_id: msg.thread_id || "",
          session_id: msg.session_id || "", text: msg.text || "",
          outcome: msg.outcome || "ok",
        });
        this._post({ type: "simulated_turn", generation: g, result });
        return;
      }
      case "state": {
        Object.assign(this.state, msg.state || {});
        this._persist();
        this.projectsProvider.refresh();
        this.chatsProvider.refresh();
        return;
      }
      case "refresh": {
        await this.refresh();
        return;
      }
      default:
        return;
    }
  }
}

function activateChatSidebar(context, deps) {
  return new ChatSidebar(context, deps);
}

module.exports = { activateChatSidebar, ChatSidebar, agentLabel, fmtTime };
