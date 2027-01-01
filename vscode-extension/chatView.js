/**
 * R47.1 — Chinese shared-chat Webview (VS Code host).
 *
 * All UI copy is Simplified Chinese; original chat content is rendered verbatim.
 * Data arrives exclusively via postMessage from chatSidebar.js (read-only
 * `sidebar_*` ops).  No fetch, no local server, no resident process, no
 * external Agent call.  Render keys use `entry_id`, never `(sid, seq)`.
 */
const AGENT_LABEL = {
  codex: "Codex", claude: "Claude", grok: "Grok", zcode: "ZCode",
  dsh: "DSH", workbuddy: "WorkBuddy", antigravity: "Antigravity",
  cursor: "Cursor", kiro: "Kiro", opencode: "OpenCode",
};
const AGENT_COLOR = {
  codex: "#2f6f5e", claude: "#b96a2f", grok: "#4b5563", zcode: "#3b5f9e",
  dsh: "#6b4c8a", workbuddy: "#1f7a8c", antigravity: "#a8443a",
  cursor: "#3f6f7a", kiro: "#6b6f3f", opencode: "#555",
};

function label(p) { return AGENT_LABEL[p] || p || "未知"; }
function color(p) { return AGENT_COLOR[p] || "#555"; }

function html(nonce, cspSource) {
  // String.raw keeps the inline script's own \n / \s escapes intact; a plain
  // template literal would consume them and break the generated Webview JS.
  // Strict CSP blocks inline style attributes, so all dynamic colors and
  // layout constraints are expressed as CSS rules/classes below.
  const providerCss = Object.entries(AGENT_COLOR).map(([p, c]) =>
    `.pill.agent[data-provider="${p}"],.dot[data-provider="${p}"]{background:${c}}`
  ).join("\n");
  return String.raw`<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${nonce}' ${cspSource}; script-src 'nonce-${nonce}';">
<title>sessionFlow · 共享聊天</title>
<style nonce="${nonce}">
:root{
  --bg:var(--vscode-editor-background,#f4f2ec); --panel:var(--vscode-sideBar-background,#fffdf8);
  --panel-2:var(--vscode-editorWidget-background,#faf8f2);
  --ink:var(--vscode-editor-foreground,#1b2420); --muted:var(--vscode-descriptionForeground,#6c756e);
  --line:var(--vscode-panel-border,#e3ded3); --accent:var(--vscode-focusBorder,#2f6f5e);
  --accent-soft:rgba(47,111,94,.12); --amber:#b96a2f; --amber-soft:rgba(185,106,47,.12);
  --danger:#b4483c; --danger-soft:rgba(180,72,60,.12);
  --sidebar:var(--vscode-activityBar-background,#17201c);
  --sidebar-ink:var(--vscode-activityBar-foreground,#eaf1ec);
  --sidebar-muted:#9cafa4; --radius:10px;
  --mono:"Cascadia Code","JetBrains Mono",Consolas,"Courier New",monospace;
  --sans:var(--vscode-font-family),"Segoe UI","PingFang SC","Microsoft YaHei",system-ui,sans-serif;
}
*{box-sizing:border-box}
html,body{height:100%;margin:0}
body{font-family:var(--sans);background:var(--bg);color:var(--ink);font-size:13px;line-height:1.55;overflow:hidden}
button,input,textarea,select{font:inherit;color:inherit}
button{cursor:pointer}
.topbar{height:48px;display:flex;align-items:center;justify-content:space-between;padding:0 14px;background:var(--sidebar);color:var(--sidebar-ink);border-bottom:1px solid rgba(0,0,0,.25)}
.brand{display:flex;align-items:center;gap:9px}
.logo{width:26px;height:26px;border-radius:7px;background:linear-gradient(135deg,#3f8a73,#c47a3d);display:grid;place-items:center;font-weight:800;font-size:11px;color:#fff}
.brand b{display:block;font-size:14px}
.brand small{display:block;font-size:10.5px;color:var(--sidebar-muted);margin-top:-2px}
.badge{display:inline-flex;align-items:center;gap:6px;padding:3px 9px;border-radius:999px;font-size:11.5px;border:1px solid var(--line);white-space:nowrap}
.badge.source{background:#22322b;color:#cfe3d7;border-color:#33483d}
.badge.source::before{content:"";width:6px;height:6px;border-radius:50%;background:#6fd0a3}
.btn{border:1px solid var(--line);background:var(--panel);border-radius:7px;padding:5px 10px;font-size:12px}
.btn:hover{background:var(--panel-2)}
.btn.primary{background:var(--accent);border-color:var(--accent);color:#fff}
.btn.ghost{background:transparent;color:#dbe7df;border-color:#3a4d43}
.btn:disabled{opacity:.5;cursor:not-allowed}
.notice{padding:5px 14px;background:rgba(185,106,47,.14);color:var(--amber);font-size:11.5px;border-bottom:1px solid rgba(185,106,47,.25);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.layout{display:flex;height:calc(100vh - 80px);min-height:0;overflow:hidden}
.panel{display:flex;flex-direction:column;min-height:0;min-width:0}
.projects{width:238px;flex:0 0 238px;background:var(--sidebar);color:var(--sidebar-ink)}
.chats{width:290px;flex:0 0 290px;background:var(--panel);border-right:1px solid var(--line);border-left:1px solid rgba(0,0,0,.2)}
.chatview{flex:1;display:flex;flex-direction:column;min-width:0;min-height:0;height:100%;overflow:hidden;background:var(--bg)}
.panel-head{display:flex;align-items:center;justify-content:space-between;padding:11px 12px 7px;gap:6px}
.panel-head h1{font-size:12.5px;margin:0;font-weight:700;letter-spacing:.5px}
.projects .panel-head h1{color:#cfe0d4}
.muted{color:var(--muted);font-size:11px}
.projects .muted{color:var(--sidebar-muted)}
.search{padding:0 10px 7px}
.search input{width:100%;padding:6px 9px;border-radius:7px;border:1px solid var(--line);background:var(--panel);outline:none;font-size:12px}
.projects .search input{background:#111915;border-color:#2c3d34;color:var(--sidebar-ink)}
.list{flex:1;overflow:auto;padding:2px 7px 12px;min-height:0}
.list::-webkit-scrollbar,.messages::-webkit-scrollbar{width:8px}
.list::-webkit-scrollbar-thumb,.messages::-webkit-scrollbar-thumb{background:rgba(120,130,120,.35);border-radius:8px}
.item{width:100%;text-align:left;border:1px solid transparent;background:transparent;color:inherit;border-radius:8px;padding:8px 9px;margin-bottom:3px;display:block}
.projects .item:hover{background:#1f2c26}
.projects .item.active{background:#24362e;border-color:#3d5a4c}
.chats .item:hover{background:var(--panel-2)}
.chats .item.active{background:var(--accent-soft);border-color:var(--accent)}
.item .title{font-weight:600;font-size:12.5px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;word-break:break-word}
.item .path{font-family:var(--mono);font-size:10.5px;color:var(--sidebar-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px}
.item .meta{display:flex;align-items:center;gap:5px;flex-wrap:wrap;margin-top:5px;font-size:10.5px;color:var(--muted)}
.projects .item .meta{color:var(--sidebar-muted)}
.proj-count{font-size:10.5px;color:#a9bdb0;background:#22322b;border-radius:999px;padding:1px 6px;white-space:nowrap;flex:0 0 auto}
.provider-chip{display:inline-flex;align-items:center;padding:1px 6px;border-radius:999px;font-size:10px;border:1px solid var(--line);background:var(--panel-2);white-space:nowrap}
.projects .provider-chip{background:#22322b;border-color:#33483d;color:#cfe3d7}
.dot{display:inline-block;width:6px;height:6px;border-radius:50%;margin-right:3px;background:#888}
.chip{border:1px solid var(--line);background:var(--panel-2);border-radius:999px;padding:3px 8px;font-size:11px;color:var(--muted)}
.chip.active{background:var(--accent-soft);border-color:var(--accent);color:var(--ink);font-weight:600}
.chat-toolbar{padding:0 10px 7px;display:flex;flex-wrap:wrap;gap:5px}
.pill{display:inline-flex;align-items:center;padding:1px 6px;border-radius:999px;font-size:10px;font-weight:600;border:1px solid transparent;white-space:nowrap}
.pill.shared{background:#e9eef7;color:#2e4a73;border-color:#c9d6ea}
.pill.indep{background:#f0efe9;color:#5d625c;border-color:#dedbd0}
.pill.agent{color:#fff;background:#555}
.empty{padding:24px 14px;text-align:center;color:var(--muted);font-size:12px}
.empty b{display:block;color:var(--ink);margin-bottom:4px;font-size:13px}
.loading{padding:14px;color:var(--muted);font-size:12px}
.error-box{margin:10px;padding:10px 12px;border:1px solid var(--danger);background:var(--danger-soft);color:var(--danger);border-radius:9px;font-size:12px}
.error-box button{margin-top:7px}
.chat-header{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;padding:11px 16px 9px;border-bottom:1px solid var(--line);background:var(--panel);flex-wrap:wrap}
.chat-header h2{margin:0;font-size:15px;line-height:1.35;word-break:break-word}
.chat-header .meta{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-top:5px;font-size:11px;color:var(--muted)}
.tabs{display:flex;gap:5px;background:var(--panel-2);border:1px solid var(--line);border-radius:8px;padding:3px}
.tab{border:0;background:transparent;border-radius:6px;padding:5px 9px;font-size:12px;color:var(--muted)}
.tab.active{background:var(--panel);color:var(--ink);font-weight:600}
.banner{margin:10px 16px 0;padding:8px 11px;border-radius:8px;background:var(--accent-soft);border:1px solid rgba(47,111,94,.35);font-size:12px;display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.banner.warn{background:var(--amber-soft);border-color:rgba(185,106,47,.35);color:var(--amber)}
.banner label{display:inline-flex;align-items:center;gap:5px;margin-left:auto;cursor:pointer}
.messages{flex:1;overflow:auto;padding:14px 16px 20px;min-height:0}
.msg{max-width:880px;margin:0 auto 10px}
.msg .msg-head{display:flex;align-items:center;gap:6px;margin-bottom:4px;font-size:10.5px;color:var(--muted);flex-wrap:wrap}
.msg .bubble{padding:9px 12px;border-radius:11px;border:1px solid var(--line);background:var(--panel);white-space:pre-wrap;word-break:break-word;font-size:13px;line-height:1.65}
.msg.user .bubble{background:var(--accent-soft);border-color:rgba(47,111,94,.3)}
.msg.system .bubble{background:var(--panel-2);border-style:dashed;color:var(--muted)}
.msg.simulated .bubble{background:var(--amber-soft);border:1px dashed var(--amber)}
.msg .bubble pre{margin:7px 0 0;padding:8px 9px;background:var(--panel-2);border:1px solid var(--line);border-radius:6px;white-space:pre-wrap;word-break:break-word;font-family:var(--mono);font-size:11px;max-height:300px;overflow:auto}
.msg .bubble summary{cursor:pointer;font-weight:600;font-size:12px}
.label{display:inline-block;font-size:10px;padding:1px 6px;border-radius:4px;background:var(--panel-2);color:var(--muted);margin-right:4px}
.label.raw{background:var(--accent-soft);color:var(--accent)}
.label.warn{background:var(--amber-soft);color:var(--amber)}
.label.err{background:var(--danger-soft);color:var(--danger)}
.load-more{display:flex;justify-content:center;padding:2px 0 12px}
.composer{border-top:1px solid var(--line);background:var(--panel);padding:9px 16px 11px}
.composer-row{max-width:880px;margin:0 auto 7px;display:flex;align-items:center;gap:10px;flex-wrap:wrap;font-size:11.5px;color:var(--muted)}
.composer-row select{border:1px solid var(--line);background:var(--panel-2);border-radius:6px;padding:3px 7px;font-size:12px}
.composer-box{max-width:880px;margin:0 auto;display:flex;gap:8px;align-items:flex-end}
.composer-box textarea{flex:1;resize:none;min-height:40px;max-height:110px;padding:9px 11px;border:1px solid var(--line);border-radius:9px;background:var(--panel);outline:none}
.composer-note{max-width:880px;margin:6px auto 0;font-size:10.5px;color:var(--amber)}
.toast{position:fixed;left:50%;top:56px;transform:translateX(-50%);background:#1f2a25;color:#f0f6f2;padding:8px 15px;border-radius:999px;font-size:12px;z-index:50;max-width:80vw}
.hidden{display:none !important}
#emptyState{margin:auto}
#chatMain{display:flex;flex-direction:column;flex:1;min-height:0;overflow:hidden}
.chat-head-main{min-width:0}
.shared-summary{margin:0 0 10px}
${providerCss}
@media (max-width:980px){.projects{flex-basis:200px;width:200px}.chats{flex-basis:240px;width:240px}}
</style>
</head>
<body>
<header class="topbar">
  <div class="brand"><div class="logo">SF</div><div><b>sessionFlow</b><small>中文跨 Agent 共享聊天</small></div></div>
  <div><span class="badge source" id="sourceBadge" title="只读索引">只读索引 · 真实执行未接入</span></div>
</header>
<div class="notice" id="notice">原型演示已完成；当前为正式侧栏：仅浏览历史，发送为确定性模拟演示，不调用模型、不写入历史。</div>
<main class="layout">
  <aside class="panel projects">
    <div class="panel-head"><h1>项目</h1><span class="muted" id="projectCount"></span></div>
    <div class="search"><input id="projectSearch" placeholder="搜索项目名或路径" autocomplete="off"></div>
    <div class="list" id="projectList"><div class="loading">正在加载项目…</div></div>
  </aside>
  <section class="panel chats">
    <div class="panel-head"><h1 id="chatPanelTitle">聊天记录</h1><span class="muted" id="chatCount"></span></div>
    <div class="search"><input id="chatSearch" placeholder="搜索聊天标题、来源 Agent" autocomplete="off"></div>
    <div class="chat-toolbar" id="providerFilter"></div>
    <div class="list" id="chatList"><div class="empty"><b>先选择一个项目</b>点击项目即可查看跨 Agent 历史聊天</div></div>
  </section>
  <section class="chatview">
    <div id="emptyState" class="empty"><b>选择一条聊天记录</b>点击左侧聊天即可打开完整原始历史</div>
    <div id="errorState" class="error-box hidden"></div>
    <div id="chatMain" class="hidden">
      <header class="chat-header">
        <div class="chat-head-main">
          <h2 id="chatTitle"></h2>
          <div class="meta" id="chatMeta"></div>
        </div>
        <div class="tabs" id="chatTabs">
          <button class="tab active" data-tab="raw">原始聊天</button>
          <button class="tab hidden" data-tab="shared" id="sharedTab">共享会话全部历史</button>
        </div>
      </header>
      <div class="banner hidden" id="sharedBanner">
        <span>共享会话原始历史投影：跨 Agent 消息按时间展示，独立聊天不会自动合并；这不是模型接续上下文。</span>
        <label><input type="checkbox" id="showSystem"> 显示系统注入（非原始聊天）</label>
      </div>
      <div class="banner warn hidden" id="refreshBanner">历史已更新，请刷新</div>
      <div class="messages" id="messages"></div>
      <div class="load-more hidden" id="loadMoreWrap"><button class="btn" id="loadMoreBtn">加载更多历史</button></div>
      <footer class="composer">
        <div class="composer-row">
          <label>执行 Agent <select id="agentSelect"></select></label>
          <label>模拟结果 <select id="simOutcome"><option value="ok">成功</option><option value="failed">执行失败</option><option value="cancelled">取消</option></select></label>
          <span id="agentHint">切换 Agent 不改变当前逻辑聊天身份（模拟演示）</span>
        </div>
        <div class="composer-box">
          <textarea id="composerInput" rows="1" placeholder="输入消息，继续开发…"></textarea>
          <button class="btn primary" id="sendBtn">模拟发送</button>
        </div>
        <div class="composer-note">真实执行未接入：仅确定性模拟适配器，不调用任何 Agent/模型，不写入历史；模拟回复不是真实模型回复。</div>
      </footer>
    </div>
  </section>
</main>
<div id="toast" class="toast hidden"></div>
<script nonce="${nonce}">
(function(){
  "use strict";
  const vscode = acquireVsCodeApi();
  const $ = (id) => document.getElementById(id);
  const AGENT_LABEL = ${JSON.stringify(AGENT_LABEL)};
  const AGENT_COLOR = ${JSON.stringify(AGENT_COLOR)};
  const LABEL = {user:"用户",assistant:"助手",reasoning:"思考",tool_call:"工具调用",
    tool_result:"工具结果",switch_boundary:"切换边界",switch_failed:"切换失败",
    history_gap:"历史缺失",system_injection:"系统注入 · 非原始聊天"};
  const state = {
    projects:[], projectKey:null, projectName:"", projectPath:"",
    projectExpanded:{}, chats:[], providers:{}, chat:null, session:null,
    tab:"raw", shared:null, providerFilter:"", chatQuery:"", projectQuery:"",
    agent:"", showSystem:false, status:null, meta:null,
    rawCursor:null, sharedCursor:null, toastTimer:null, requestId:0
  };
  const saved = vscode.getState();
  if (saved) Object.assign(state, saved);
  function persist(){
    vscode.setState({projectKey:state.projectKey, projectName:state.projectName,
      projectPath:state.projectPath, providerFilter:state.providerFilter,
      chatQuery:state.chatQuery, projectQuery:state.projectQuery,
      agent:state.agent, showSystem:state.showSystem});
  }
  function send(type, extra){
    vscode.postMessage(Object.assign({type}, extra||{}));
  }
  function agentLabel(p){ return AGENT_LABEL[p] || p || "未知"; }
  function fmtTime(ts){
    if (!ts) return "时间未知";
    const d = new Date(ts*1000), now = Date.now(), diff = (now - d.getTime())/1000;
    if (diff >= 0 && diff < 3600) return Math.max(1, Math.floor(diff/60)) + " 分钟前";
    if (diff >= 0 && diff < 86400) return Math.floor(diff/3600) + " 小时前";
    if (diff >= 0 && diff < 86400*7) return Math.floor(diff/86400) + " 天前";
    const pad = (n) => String(n).padStart(2,"0");
    return d.getFullYear()+"-"+pad(d.getMonth()+1)+"-"+pad(d.getDate())+" "+pad(d.getHours())+":"+pad(d.getMinutes());
  }
  function fmtFull(ts){
    if (!ts) return "时间未知";
    const d = new Date(ts*1000), pad = (n) => String(n).padStart(2,"0");
    return d.getFullYear()+"-"+pad(d.getMonth()+1)+"-"+pad(d.getDate())+" "+pad(d.getHours())+":"+pad(d.getMinutes())+":"+pad(d.getSeconds());
  }
  function el(tag, cls, text){
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }
  function clear(node){ while (node.firstChild) node.removeChild(node.firstChild); }
  function toast(msg){
    const t = $("toast"); t.textContent = msg; t.classList.remove("hidden");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => t.classList.add("hidden"), 3000);
  }
  function showError(msg, retry){
    const box = $("errorState"); clear(box); box.classList.remove("hidden");
    box.appendChild(el("div", "", "加载失败：" + msg));
    if (retry){
      const b = el("button", "btn", "重试");
      b.addEventListener("click", () => { box.classList.add("hidden"); retry(); });
      box.appendChild(b);
    }
  }
  function hideError(){ $("errorState").classList.add("hidden"); }
  function agentPill(p){
    const s = el("span", "pill agent", agentLabel(p));
    s.dataset.provider = p || "";
    return s;
  }
  function requestProjects(){ send("projects", {q:state.projectQuery}); }
  function requestChats(){ send("chats", {project:state.projectKey, q:state.chatQuery, provider:state.providerFilter}); }

  function renderProjects(){
    const list = $("projectList"); clear(list);
    $("projectCount").textContent = state.projects.length ? (state.projects.length + " 个项目") : "";
    if (!state.projects.length){
      const e = el("div","empty"); e.appendChild(el("b","","没有匹配的项目"));
      e.appendChild(document.createTextNode("换个关键词或点击刷新")); list.appendChild(e); return;
    }
    state.projects.forEach(p => {
      const expanded = !!state.projectExpanded[p.key];
      const btn = el("button", "item" + (p.key === state.projectKey ? " active" : ""));
      const top = el("div", "title");
      top.appendChild(document.createTextNode((expanded ? "▾ " : "▸ ") + (p.name || p.path)));
      btn.appendChild(top);
      btn.appendChild(el("div", "path", p.path));
      const meta = el("div", "meta");
      const cnt = el("span", "proj-count", p.session_count + " 个聊天");
      meta.appendChild(cnt);
      if (p.unknown) meta.appendChild(el("span", "label warn", "归属待确认"));
      Object.entries(p.providers || {}).slice(0,4).forEach(([prov,n]) => {
        const c = el("span","provider-chip");
        const dot = el("span","dot"); dot.dataset.provider = prov || "";
        c.appendChild(dot); c.appendChild(document.createTextNode(agentLabel(prov)+" "+n));
        meta.appendChild(c);
      });
      if (p.thread_count) meta.appendChild(el("span","provider-chip","共享会话 "+p.thread_count));
      btn.appendChild(meta);
      btn.addEventListener("click", () => {
        const switched = state.projectKey !== p.key;
        state.projectExpanded[p.key] = !expanded;
        if (switched){
          state.projectKey = p.key; state.projectName = p.name; state.projectPath = p.path;
          state.chat = null; state.session = null; state.shared = null; state.tab = "raw";
          state.providerFilter = ""; state.chatQuery = ""; $("chatSearch").value = "";
        }
        persist(); renderProjects();
        send("state", {state:{projectKey:state.projectKey, projectName:state.projectName,
          projectPath:state.projectPath, providerFilter:state.providerFilter}});
        requestChats();
        if (switched) showEmptyChat();
      });
      list.appendChild(btn);
      if (expanded){
        Object.entries(p.providers || {}).forEach(([prov,n]) => {
          const sub = el("button","item");
          sub.appendChild(el("div","title","  ↳ "+agentLabel(prov)+" · "+n+" 条聊天"));
          sub.addEventListener("click", () => {
            state.projectKey = p.key; state.projectName = p.name; state.projectPath = p.path;
            state.providerFilter = prov; persist(); renderProjects(); requestChats();
            send("state", {state:{projectKey:state.projectKey, projectName:state.projectName,
              projectPath:state.projectPath, providerFilter:prov}});
          });
          list.appendChild(sub);
        });
      }
    });
  }
  function showEmptyChat(){
    $("chatMain").classList.add("hidden"); $("emptyState").classList.remove("hidden");
    $("emptyState").textContent = "";
    $("emptyState").appendChild(el("b","","选择一条聊天记录"));
    $("emptyState").appendChild(document.createTextNode("点击左侧聊天即可打开完整原始历史"));
  }
  function renderProviderFilter(){
    const bar = $("providerFilter"); clear(bar);
    const mk = (text, val) => {
      const b = el("button", "chip" + (state.providerFilter === val ? " active" : ""), text);
      b.addEventListener("click", () => { state.providerFilter = val; persist(); requestChats(); });
      bar.appendChild(b);
    };
    const total = Object.values(state.providers).reduce((a,b)=>a+b,0);
    mk("全部 "+total, "");
    Object.entries(state.providers).sort((a,b)=>b[1]-a[1]).forEach(([p,n]) => mk(agentLabel(p)+" "+n, p));
  }
  function renderChats(){
    const list = $("chatList"); clear(list);
    $("chatPanelTitle").textContent = state.projectName || "聊天记录";
    $("chatCount").textContent = state.chats.length ? (state.chats.length + " 条") : "";
    if (!state.chats.length){
      const e = el("div","empty");
      e.appendChild(el("b","", state.chatQuery || state.providerFilter ? "没有匹配的聊天" : "该项目暂无聊天记录"));
      e.appendChild(document.createTextNode(state.chatQuery || state.providerFilter ? "调整搜索词或来源筛选" : "换一个项目看看"));
      list.appendChild(e); return;
    }
    state.chats.forEach(c => {
      const btn = el("button", "item" + (state.chat && state.chat.id === c.id ? " active" : ""));
      btn.appendChild(el("div","title", c.title || c.native_id || c.id));
      const meta = el("div","meta");
      meta.appendChild(agentPill(c.provider));
      meta.appendChild(el("span","", fmtTime(c.updated_at)));
      meta.appendChild(el("span","", (c.message_count || 0) + " 条消息"));
      meta.appendChild(el("span", c.shared ? "pill shared" : "pill indep",
        c.shared ? "共享会话" : "独立聊天"));
      btn.appendChild(meta);
      btn.addEventListener("click", () => openChat(c));
      list.appendChild(btn);
    });
  }
  function setTabs(){
    const isShared = !!(state.chat && state.chat.thread_ids && state.chat.thread_ids.length);
    $("sharedTab").classList.toggle("hidden", !isShared);
    document.querySelectorAll("#chatTabs .tab").forEach(b => b.classList.toggle("active", b.dataset.tab === state.tab));
    $("sharedBanner").classList.toggle("hidden", state.tab !== "shared");
  }
  function openChat(c){
    state.chat = c; state.tab = "raw"; state.shared = null; state.session = null;
    state.rawCursor = null; state.sharedCursor = null;
    state.agent = c.provider;
    $("emptyState").classList.add("hidden"); $("chatMain").classList.remove("hidden");
    hideError(); $("refreshBanner").classList.add("hidden"); setTabs();
    $("chatTitle").textContent = c.title || c.native_id || c.id;
    $("chatMeta").textContent = "";
    $("messages").textContent = "";
    $("messages").appendChild(el("div","loading","正在加载原始聊天…"));
    $("loadMoreWrap").classList.add("hidden");
    renderChats(); setupComposer();
    send("session", {session_id:c.id, cursor:"", limit:50});
  }
  function renderHeader(){
    const s = state.session, meta = $("chatMeta"); clear(meta);
    if (!s) return;
    meta.appendChild(agentPill(s.provider));
    meta.appendChild(el("span","", "项目 "+s.repo));
    meta.appendChild(el("span","", (s.total || 0) + " 条事件"));
    meta.appendChild(el("span","", "更新于 "+fmtTime(s.updated_at)));
    meta.appendChild(el("span", s.thread_ids && s.thread_ids.length ? "pill shared" : "pill indep",
      s.thread_ids && s.thread_ids.length ? "共享会话" : "独立聊天 · 未关联共享会话"));
  }
  function addMessage(entry, opts){
    opts = opts || {};
    const wrap = el("div", "msg " + (opts.cls || ""));
    if (entry && entry.entry_id) wrap.dataset.entryId = entry.entry_id;
    const head = el("div","msg-head");
    if (entry && entry.provider) head.appendChild(agentPill(entry.provider));
    if (entry && entry.ts){
      const t = el("span","", fmtTime(entry.ts)); t.title = fmtFull(entry.ts); head.appendChild(t);
    }
    if (opts.label) head.appendChild(el("span","label "+(opts.labelCls||""), opts.label));
    if (opts.note) head.appendChild(el("span","", opts.note));
    wrap.appendChild(head);
    const bubble = el("div","bubble");
    if (opts.body) bubble.appendChild(opts.body);
    else bubble.textContent = opts.text || "";
    wrap.appendChild(bubble);
    $("messages").appendChild(wrap);
    return wrap;
  }
  function buildEventNode(ev, sharedMode){
    const kind = ev.kind || "";
    const prov = ev.provider || (state.session && state.session.provider) || "";
    const origin = ev.origin || "";
    const isInjection = ev.entry_type === "system_injection" || ev.is_injection ||
      origin === "hook_injection" || origin === "provider_bootstrap" ||
      kind === "meta" || kind === "snapshot";
    const notes = [];
    if (ev.seq_collision) notes.push("序号重复 " + (ev.occurrence || 1) + "/" + (ev.occurrence_total || "?") + "（未去重）");
    if (ev.occurrence_total > 1 && ev.seq !== undefined && ev.seq !== null) notes.push("seq " + ev.seq);
    if (ev.content_version) notes.push("版本 #" + String(ev.content_version).slice(0,8));
    if (sharedMode && ev.branch) notes.push(ev.branch === "sequential" ? "已确认切换" : "并行/未确认因果");
    const entry = {provider:prov, ts:ev.ts, entry_id:ev.entry_id};

    if (ev.entry_type === "switch_boundary" || kind === "switch_boundary"){
      const txt = "从 " + agentLabel(ev.from_provider) + " 切换到 " + agentLabel(ev.to_provider) +
        (ev.causal_order_claimed ? "（已确认顺序）" : "（并行/未确认因果）");
      return addMessage(entry, {cls:"system", label:"切换边界", labelCls:"raw", text:txt, note:notes.join(" · ")});
    }
    if (ev.entry_type === "switch_failed" || kind === "switch_failed"){
      return addMessage(entry, {cls:"system", label:"切换失败", labelCls:"err",
        text:ev.detail || "切换 Agent 未成功", note:notes.join(" · ")});
    }
    if (ev.entry_type === "history_gap" || kind === "gap"){
      return addMessage(entry, {cls:"system", label:"历史缺失", labelCls:"warn",
        text:ev.detail || "部分历史源不可用或已压缩", note:notes.join(" · ")});
    }
    if (isInjection){
      const body = el("div");
      body.appendChild(el("span","label warn","系统注入 · 非原始聊天"));
      const bits = [];
      if (origin) bits.push("来源 "+origin);
      if (kind) bits.push("类型 "+kind);
      if (bits.length) body.appendChild(el("span","label",bits.join(" · ")));
      body.appendChild(el("pre","", ev.content || ev.tool_output || ev.detail || "（该事件没有可显示的文本内容）"));
      return addMessage(entry, {cls:"system", body});
    }
    if (ev.simulated){
      const body = el("div");
      body.appendChild(el("span","label warn","模拟演示 · 非真实模型回复"));
      body.appendChild(el("pre","", ev.content || ""));
      return addMessage(entry, {cls:"simulated", body});
    }
    if (kind === "user"){
      return addMessage(entry, {cls:"user", label:"用户", labelCls:"raw",
        text:ev.content || "", note:notes.join(" · ")});
    }
    if (kind === "assistant" || kind === "reasoning"){
      return addMessage(entry, {cls:"assistant", label:kind === "reasoning" ? "思考" : "助手",
        labelCls:"raw", text:ev.content || "", note:notes.join(" · ")});
    }
    if (kind === "tool_call" || kind === "tool_result"){
      const details = el("details"), summary = el("summary");
      const name = ev.tool_name || (ev.command ? "shell" : "工具");
      const brief = ev.command || ev.tool_input || ev.tool_output || ev.content || "";
      summary.textContent = (kind === "tool_call" ? "工具调用" : "工具结果") + " · " + name +
        (brief ? " — " + String(brief).replace(/\s+/g," ").slice(0,80) : "");
      details.appendChild(summary);
      const parts = [];
      if (ev.command) parts.push("命令：\n"+ev.command);
      if (ev.tool_input) parts.push("输入：\n"+ev.tool_input);
      if (ev.tool_output) parts.push("输出：\n"+ev.tool_output);
      if (ev.content && !ev.command && !ev.tool_output) parts.push(ev.content);
      if (ev.exit_code !== null && ev.exit_code !== undefined) parts.push("退出码："+ev.exit_code);
      details.appendChild(el("pre","", parts.join("\n\n") || "（无内容）"));
      const wrap = addMessage(entry, {cls:"assistant", label:kind === "tool_call" ? "工具调用" : "工具结果",
        body:details, note:notes.join(" · ")});
      if (kind === "tool_result" && ev.exit_code !== null && ev.exit_code !== 0){
        wrap.querySelector(".msg-head").appendChild(el("span","label err","退出码 "+ev.exit_code));
      }
      return wrap;
    }
    const body = el("div");
    body.appendChild(el("span","label", kind || "事件"));
    body.appendChild(el("pre","", ev.content || ev.tool_output || ev.command || ""));
    return addMessage(entry, {cls:"assistant", body, note:notes.join(" · ")});
  }
  function renderMessages(append){
    const box = $("messages");
    if (!append) clear(box);
    if (state.tab === "shared"){
      if (state.shared){
        const b = el("div","banner shared-summary","");
        b.textContent = "共享会话「" + (state.shared.title || state.shared.thread_id || "") + "」 · " +
          (state.shared.session_count || 0) + " 个原生会话 · 共 " + state.shared.total + " 条原始历史" +
          (state.showSystem ? "（含系统注入）" : "（默认隐藏系统注入）");
        box.appendChild(b);
      }
      (append ? state.sharedPage || [] : (state.shared && state.shared.entries) || []).forEach(ev => box.appendChild(buildEventNode(ev, true)));
      if (!append && !(state.shared && state.shared.entries && state.shared.entries.length)){
        box.appendChild(el("div","empty","暂无共享历史"));
      }
      return;
    }
    const page = append ? state.rawPage || [] : (state.session && state.session.entries) || [];
    const nodes = page.map(ev => box.appendChild(buildEventNode(ev, false)));
    if (!append && !page.length){
      box.appendChild(el("div","empty","这条聊天暂无可读事件"));
    }
    if (append && nodes.length) nodes[0].scrollIntoView({block:"start"});
    else if (!append) box.scrollTop = box.scrollHeight;
  }
  function openShared(append){
    const tid = state.chat && state.chat.thread_ids && state.chat.thread_ids[0];
    if (!tid) return;
    state.tab = "shared"; setTabs();
    if (!append){
      $("messages").textContent = "";
      $("messages").appendChild(el("div","loading","正在加载共享会话历史…"));
      $("loadMoreWrap").classList.add("hidden");
    }
    send("shared", {thread_id:tid, cursor:append ? state.sharedCursor : "", limit:50,
      include_system:state.showSystem, append});
  }
  function setupComposer(){
    const sel = $("agentSelect"); clear(sel);
    const providers = Object.keys(state.providers || {});
    if (state.chat && state.chat.provider && !providers.includes(state.chat.provider)){
      providers.unshift(state.chat.provider);
    }
    providers.forEach(p => {
      const o = document.createElement("option");
      o.value = p; o.textContent = agentLabel(p);
      if (p === state.agent) o.selected = true;
      sel.appendChild(o);
    });
    if (!sel.options.length){
      const o = document.createElement("option");
      o.value = state.chat ? state.chat.provider : "";
      o.textContent = agentLabel(state.chat && state.chat.provider);
      sel.appendChild(o);
    }
    $("composerInput").placeholder = "以 " + agentLabel(state.agent) + " 继续当前聊天（模拟演示）…";
  }
  function sendSimulated(){
    const input = $("composerInput"), text = input.value.trim();
    if (!text){ toast("请输入消息内容"); return; }
    if (state.tab === "shared"){
      toast("共享会话视图仅用于浏览历史；请在原始聊天视图进行模拟发送"); return;
    }
    const outcome = $("simOutcome").value;
    send("execute", {agent:state.agent, thread_id:state.chat && state.chat.thread_ids && state.chat.thread_ids[0],
      session_id:state.chat && state.chat.id, text, outcome});
    input.value = "";
  }

  $("projectSearch").addEventListener("input", (e) => {
    state.projectQuery = e.target.value; persist(); requestProjects();
  });
  $("chatSearch").addEventListener("input", (e) => {
    state.chatQuery = e.target.value; persist(); requestChats();
  });
  $("chatTabs").addEventListener("click", (e) => {
    const btn = e.target.closest(".tab"); if (!btn || btn.classList.contains("hidden")) return;
    if (btn.dataset.tab === "raw"){
      state.tab = "raw"; setTabs(); renderMessages(false);
      $("loadMoreWrap").classList.toggle("hidden", !(state.session && state.session.has_more));
    } else openShared(false);
  });
  $("showSystem").addEventListener("change", (e) => {
    state.showSystem = e.target.checked; persist(); openShared(false);
  });
  $("loadMoreBtn").addEventListener("click", () => {
    if (state.tab === "shared") openShared(true);
    else send("session", {session_id:state.chat && state.chat.id,
      cursor:state.rawCursor, limit:50, append:true});
  });
  $("agentSelect").addEventListener("change", (e) => {
    state.agent = e.target.value; persist(); setupComposer();
    $("agentHint").textContent = "已选择执行 Agent：" + agentLabel(state.agent) + " · 逻辑聊天身份不变（模拟演示）";
    toast("已选择执行 Agent：" + agentLabel(state.agent) + "（真实执行未接入）");
  });
  $("sendBtn").addEventListener("click", sendSimulated);
  $("composerInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey){ e.preventDefault(); sendSimulated(); }
  });

  window.addEventListener("message", (event) => {
    const msg = event.data;
    if (!msg || !msg.type) return;
    switch (msg.type){
      case "init": {
        state.status = msg.status; state.meta = msg.meta;
        if (msg.state) Object.assign(state, msg.state);
        if (state.projectQuery) $("projectSearch").value = state.projectQuery;
        if (state.chatQuery) $("chatSearch").value = state.chatQuery;
        $("sourceBadge").textContent = "只读索引 · 真实执行未接入";
        $("sourceBadge").title = state.meta ? ("索引：" + state.meta.db_path + "（只读）") : "只读索引";
        requestProjects(); requestChats();
        if (state.chat) openChat(state.chat);
        return;
      }
      case "selection": {
        Object.assign(state, msg.state || {});
        if (state.chatQuery !== undefined) $("chatSearch").value = state.chatQuery || "";
        if (state.projectQuery !== undefined) $("projectSearch").value = state.projectQuery || "";
        renderProjects(); requestChats(); setupComposer();
        return;
      }
      case "projects": {
        state.projects = (msg.result && msg.result.projects) || [];
        renderProjects(); return;
      }
      case "chats": {
        state.chats = (msg.result && msg.result.chats) || [];
        state.providers = (msg.result && msg.result.providers) || {};
        renderProviderFilter(); renderChats(); setupComposer();
        return;
      }
      case "session": {
        const r = msg.result || {};
        if (r.error){
          $("messages").textContent = "";
          $("loadMoreWrap").classList.add("hidden");
          showError(r.message || r.error, () => send("session", {session_id:state.chat && state.chat.id, cursor:"", limit:50}));
          return;
        }
        hideError(); state.session = Object.assign({}, r, r.session || {});
        state.rawPage = r.entries || []; state.rawCursor = r.next_cursor || null;
        renderHeader(); renderMessages(!!msg.append);
        $("loadMoreWrap").classList.toggle("hidden", !r.has_more);
        return;
      }
      case "shared": {
        const r = msg.result || {};
        if (r.error){
          $("messages").textContent = "";
          $("loadMoreWrap").classList.add("hidden");
          showError(r.message || r.error, () => openShared(false));
          return;
        }
        hideError(); state.shared = r;
        state.sharedPage = r.entries || []; state.sharedCursor = r.next_cursor || null;
        renderMessages(!!msg.append);
        $("loadMoreWrap").classList.toggle("hidden", !r.has_more);
        return;
      }
      case "simulated_turn": {
        const r = msg.result || {};
        const wrap = el("div","msg simulated");
        wrap.appendChild(el("div","msg-head"));
        const head = wrap.firstChild;
        head.appendChild(agentPill(state.agent));
        head.appendChild(el("span","label warn","模拟发送 · 执行层未接入"));
        if (r.status === "failed" || r.status === "cancelled"){
          head.appendChild(el("span","label err", r.status === "failed" ? "模拟执行失败" : "模拟已取消"));
          wrap.appendChild(el("div","bubble", r.error || r.message || "模拟未执行"));
        } else {
          head.appendChild(el("span","", "未调用模型 · 未写入历史"));
          const body = el("div");
          body.appendChild(el("span","label warn","确定性测试适配器 · 非真实模型回复"));
          body.appendChild(el("pre","", (r.events || []).map(e => e.content || "").join("\n\n")));
          wrap.appendChild(body);
        }
        $("messages").appendChild(wrap);
        $("messages").scrollTop = $("messages").scrollHeight;
        toast("模拟演示：未调用任何 Agent/模型，也未写入历史");
        return;
      }
      case "history_updated": {
        $("refreshBanner").classList.remove("hidden");
        $("refreshBanner").textContent = msg.message || "历史已更新，请刷新";
        toast("历史已更新，请刷新");
        return;
      }
      case "refresh": {
        $("refreshBanner").classList.add("hidden");
        requestProjects(); requestChats();
        if (state.chat) openChat(state.chat);
        toast(msg.message || "已触发刷新");
        return;
      }
      case "error": {
        showError(msg.message || "未知错误", () => send("refresh"));
        return;
      }
      default: return;
    }
  });
  send("ready");
})();
</script>
</body>
</html>`;
}

module.exports = { html, AGENT_LABEL, AGENT_COLOR };
