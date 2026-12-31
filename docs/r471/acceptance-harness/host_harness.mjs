/**
 * R47.1 isolated clickable acceptance harness.
 *
 * Wires the REAL extension.js activate(), chatSidebar.js controller,
 * chatView.js Webview HTML and `python -m voyager.api serve` stdio bridge to
 * a headless Chromium page.  Only VS Code's host API is shimmed; this is NOT
 * a real VS Code host test and will be disclosed as such.
 *
 * All data is synthetic and confined to tmp/acceptance.
 */
import fs from "node:fs";
import path from "node:path";
import { spawn, execFileSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";
import Module, { createRequire } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(process.argv[2]);
const DB = path.join(HERE, "synthetic.db");
const SHOTS = path.join(HERE, "shots");
const PORT = 9300 + (process.pid % 600);
const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";

fs.mkdirSync(SHOTS, { recursive: true });

/* ---------- minimal VS Code host shim ---------- */
const treeProviders = {};
const commands = {};
const webviewState = {};
let panel = null;

class EventEmitter {
  constructor() { this.listeners = []; this.event = (fn) => { this.listeners.push(fn); return { dispose() {} }; }; }
  fire(v) { for (const fn of this.listeners) fn(v); }
}
class TreeItem {
  constructor(label, collapsibleState) { this.label = label; this.collapsibleState = collapsibleState; }
}
class ThemeIcon { constructor(id) { this.id = id; } }
const vscodeShim = {
  EventEmitter, TreeItem, ThemeIcon,
  TreeItemCollapsibleState: { None: 0, Collapsed: 1, Expanded: 2 },
  ViewColumn: { Beside: -2 },
  workspace: {
    workspaceFolders: [{ uri: { fsPath: REPO } }],
    getConfiguration: () => ({
      pythonPath: "C:/Python314/python.exe",
      repoPath: REPO,
      dbPath: DB,
    }),
  },
  window: {
    createOutputChannel: (name) => ({ appendLine: (s) => console.error("[bridge]", name, s), clear() {}, show() {}, dispose() {} }),
    registerTreeDataProvider: (id, p) => { treeProviders[id] = p; },
    createWebviewPanel: (viewType, title, column, options) => {
      let onMsg = null;
      const obj = {
        viewType, title, column, options,
        webview: {
          cspSource: "vscode-webview:",
          html: "",
          postMessage: (m) => { if (typeof hostPost === "function") hostPost(m); },
          onDidReceiveMessage: (fn) => { onMsg = fn; },
        },
        reveal() {},
        onDidDispose() {},
        _onMessage: (m) => onMsg && onMsg(m),
      };
      panel = obj;
      return obj;
    },
    showInformationMessage() {}, showErrorMessage() {},
  },
  commands: {
    registerCommand: (id, fn) => { commands[id] = fn; },
    executeCommand: (id, ...args) => commands[id] && commands[id](...args),
  },
  env: { clipboard: { writeText: async () => {} } },
};
let hostPost = null;
const origLoad = Module._load;
Module._load = function (request, parent, isMain) {
  if (request === "vscode") return vscodeShim;
  return origLoad.apply(this, arguments);
};
const ext = createRequire(import.meta.url)(path.join(REPO, "vscode-extension", "extension.js"));
Module._load = origLoad;

const context = {
  subscriptions: [],
  workspaceState: {
    get: (k) => webviewState[k],
    update: (k, v) => { webviewState[k] = v; },
  },
};
ext.activate(context);
await commands["voyager.openChatView"]();
if (!panel) throw new Error("extension.activate did not create a WebviewPanel");

/* ---------- CDP client ---------- */
let ws = null, seq = 0;
const pending = new Map();
let evalQueue = Promise.resolve();

function cdp(method, params = {}) {
  return new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
}
function enqueue(fn) {
  const next = evalQueue.then(fn, fn);
  evalQueue = next.catch(() => {});
  return next;
}
async function cdpEval(expression) {
  const r = await cdp("Runtime.evaluate", {
    expression, returnByValue: true, awaitPromise: true,
  });
  if (r.exceptionDetails) {
    throw new Error("JS exception: " + (r.exceptionDetails.exception?.description || r.exceptionDetails.text));
  }
  return r.result?.value;
}
function evalJS(expression) { return enqueue(() => cdpEval(expression)); }
hostPost = (msg) => {
  console.error("[host->ui]", msg.type, msg.result?.error || "");
  return enqueue(() => cdpEval(
    `window.dispatchEvent(new MessageEvent('message', {data: ${JSON.stringify(msg)}}));`));
};

async function connectCDP() {
  let url = null;
  for (let i = 0; i < 80; i++) {
    try {
      const res = await fetch(`http://127.0.0.1:${PORT}/json`);
      const targets = await res.json();
      const t = targets.find((x) => x.type === "page" && x.url.includes("webview.html"));
      if (t) { url = t.webSocketDebuggerUrl; break; }
    } catch {}
    await new Promise((r) => setTimeout(r, 100));
  }
  if (!url) throw new Error("CDP page target not found");
  ws = new WebSocket(url);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.method === "Runtime.exceptionThrown") {
      console.error("[page exception]", m.params?.exceptionDetails?.exception?.description || m.params?.exceptionDetails?.text);
    }
    if (m.method === "Runtime.consoleAPICalled" && m.params?.type === "error") {
      console.error("[page console]", m.params.args?.map(a => a.value || a.description).join(" "));
    }
    if (m.id && pending.has(m.id)) {
      const p = pending.get(m.id);
      pending.delete(m.id);
      if (m.error) p.reject(new Error(m.error.message)); else p.resolve(m.result);
    }
  };
  await cdp("Runtime.enable");
  await cdp("Page.enable");
}

/* ---------- UI driving helpers ---------- */
const assertions = [];
function check(label, cond, detail = "") {
  assertions.push({ label, pass: !!cond, detail });
  if (!cond) throw new Error(`ASSERTION FAILED: ${label} ${detail}`);
}
async function waitFor(expression, label, timeoutMs = 12000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    if (await evalJS(expression)) return;
    await new Promise((r) => setTimeout(r, 60));
  }
  let diag = "";
  try {
    diag = await cdpEval(`JSON.stringify({
      outbox: window.__outbox,
      state: window.__vscodeState,
      projects: document.getElementById('projectList')?.textContent,
      notice: document.getElementById('notice')?.textContent,
      readyState: document.readyState
    })`);
  } catch (e) { diag = "diag error: " + e.message; }
  throw new Error("TIMEOUT waiting for " + label + " :: " + expression + " :: " + diag);
}
const click = (sel) => evalJS(`(()=>{const e=document.querySelector(${JSON.stringify(sel)});if(!e)throw new Error('missing '+${JSON.stringify(sel)});e.click();return true;})()`);
const clickText = (sel, text) => evalJS(`(()=>{const t=${JSON.stringify(text)};const e=[...document.querySelectorAll(${JSON.stringify(sel)})].find(x=>x.textContent.includes(t));if(!e)throw new Error('missing text '+t);e.click();return true;})()`);
const setVal = (sel, val, evt = "input") => evalJS(`(()=>{const e=document.querySelector(${JSON.stringify(sel)});if(!e)throw new Error('missing '+${JSON.stringify(sel)});e.value=${JSON.stringify(val)};e.dispatchEvent(new Event(${JSON.stringify(evt)},{bubbles:true}));return true;})()`);
async function shot(name) {
  await evalJS("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))");
  await new Promise((r) => setTimeout(r, 180));
  const r = await cdp("Page.captureScreenshot", { format: "png", fromSurface: true });
  const file = path.join(SHOTS, name);
  fs.writeFileSync(file, Buffer.from(r.data, "base64"));
  return file;
}
const dom = () => evalJS(`({
  title: document.title,
  badge: document.getElementById('sourceBadge')?.textContent || '',
  notice: document.getElementById('notice')?.textContent || '',
  projectCount: document.getElementById('projectCount')?.textContent || '',
  chatCount: document.getElementById('chatCount')?.textContent || '',
  chatTitle: document.getElementById('chatTitle')?.textContent || '',
  projects: [...document.querySelectorAll('#projectList .item .title')].map(e=>e.textContent.trim()),
  chats: [...document.querySelectorAll('#chatList .item')].map(e=>({
     title:e.querySelector('.title')?.textContent||'',
     text:e.textContent,
     active:e.classList.contains('active')})),
  chips: [...document.querySelectorAll('#providerFilter .chip')].map(e=>e.textContent.trim()),
  msgCount: document.querySelectorAll('#messages .msg').length,
  entryIds: [...document.querySelectorAll('#messages .msg[data-entry-id]')].map(e=>e.dataset.entryId),
  msgText: document.getElementById('messages')?.textContent || '',
  loadMoreHidden: document.getElementById('loadMoreWrap')?.classList.contains('hidden'),
  refreshBanner: document.getElementById('refreshBanner')?.textContent || '',
  refreshBannerHidden: document.getElementById('refreshBanner')?.classList.contains('hidden'),
  errorState: document.getElementById('errorState')?.textContent || '',
  errorHidden: document.getElementById('errorState')?.classList.contains('hidden'),
  agentHint: document.getElementById('agentHint')?.textContent || '',
  agent: document.getElementById('agentSelect')?.value || '',
  agentOptions: [...document.querySelectorAll('#agentSelect option')].map(o=>o.value),
  sharedTabHidden: document.getElementById('sharedTab')?.classList.contains('hidden'),
  activeTab: document.querySelector('#chatTabs .tab.active')?.dataset.tab || '',
  persisted: window.__vscodeState || null
})`);

/* ---------- prepare webview HTML ---------- */
let html = panel.webview.html;
const nonce = html.match(/nonce="([^"]+)"/)[1];
const shim = `<script nonce="${nonce}">
window.__outbox=[];
window.__vscodeState=null;
window.acquireVsCodeApi=function(){return {
  postMessage:function(m){window.__outbox.push(m);},
  getState:function(){return window.__vscodeState;},
  setState:function(s){window.__vscodeState=s;}
};};
</script>`;
html = html.replace("<body>", "<body>\n" + shim);
const htmlPath = path.join(HERE, "webview.html");
fs.writeFileSync(htmlPath, html, "utf8");

/* ---------- launch headless Edge ---------- */
const profile = path.join(HERE, "edge-profile-" + Date.now());
const browser = spawn(EDGE, [
  "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
  "--disable-extensions", `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${profile}`, "--window-size=1440,900",
  pathToFileURL(htmlPath).href,
], { stdio: "ignore" });

let pumpTimer = null;
const main = async () => {
  setTimeout(() => {
    console.error("HARD TIMEOUT: acceptance harness exceeded 120s");
    process.exit(2);
  }, 120000).unref();
  await connectCDP();
  // host -> webview message pump
  pumpTimer = setInterval(() => {
    enqueue(async () => {
      const msgs = await cdpEval("window.__outbox.splice(0)");
      for (const m of msgs || []) {
        console.error("[ui->host]", m.type);
        await panel._onMessage(m);
      }
    }).catch((e) => { console.error("[pump]", e.message); });
  }, 40);

  await waitFor(`document.querySelectorAll('#projectList .item').length >= 2`, "projects loaded");
  let d = await dom();
  check("中文界面标题与执行边界", d.title.includes("共享聊天") && d.badge.includes("只读索引") && d.badge.includes("真实执行未接入"), d.badge);
  check("中文边界提示明确非真实模型", d.notice.includes("不调用模型") && d.notice.includes("确定性模拟"), d.notice);
  check("多项目隔离-项目列表含两个合成项目", d.projects.length === 2 && d.projects.some(x => x.includes("proj-alpha")) && d.projects.some(x => x.includes("proj-beta")), JSON.stringify(d.projects));
  await shot("01-initial.png");

  // Native TreeDataProvider (part of the VS Code extension contribution)
  const rootItems = await treeProviders["voyager.projects"].getChildren();
  check("原生项目树提供两个项目", rootItems.length === 2, JSON.stringify(rootItems.map(i => i.label)));

  /* click Alpha */
  await clickText("#projectList .item", "proj-alpha");
  await waitFor(`document.querySelectorAll('#chatList .item').length === 3`, "alpha chats");
  d = await dom();
  check("多项目隔离-Alpha 仅显示本项目 3 条聊天", d.chats.length === 3 && d.chats.every(c => !c.title.includes("Beta")), JSON.stringify(d.chats.map(c => c.title)));
  check("同一项目多 Provider", d.chips.length === 4 && d.chips.some(x => x.includes("Codex")) && d.chips.some(x => x.includes("Claude")) && d.chips.some(x => x.includes("Grok")), JSON.stringify(d.chips));
  await shot("02-alpha-project.png");

  /* provider filter */
  await clickText("#providerFilter .chip", "Grok");
  await waitFor(`document.querySelectorAll('#chatList .item').length === 1`, "grok filter");
  d = await dom();
  check("来源 Agent 筛选生效", d.chats.length === 1 && d.chats[0].title.includes("重复序号"), JSON.stringify(d.chats));
  await shot("03-provider-filter.png");
  await clickText("#providerFilter .chip", "全部");
  await waitFor(`document.querySelectorAll('#chatList .item').length === 3`, "all providers");

  /* click Beta for isolation */
  await clickText("#projectList .item", "proj-beta");
  await waitFor(`document.querySelectorAll('#chatList .item').length === 1`, "beta chats");
  d = await dom();
  check("多项目隔离-Beta 仅显示独立聊天", d.chats.length === 1 && d.chats[0].title.includes("Beta 独立聊天") && d.chats[0].text.includes("独立聊天"), JSON.stringify(d.chats));
  const emptyVisible = await evalJS(`document.getElementById('chatMain').classList.contains('hidden')`);
  check("切换项目右侧回到选择提示", emptyVisible);
  await shot("04-beta-isolated.png");

  /* back to Alpha, open 60-event raw chat */
  await clickText("#projectList .item", "proj-alpha");
  await waitFor(`document.querySelectorAll('#chatList .item').length === 3`, "alpha again");
  await clickText("#chatList .item", "Alpha 主开发（分页）");
  await waitFor(`document.querySelectorAll('#messages .msg').length === 50`, "first raw page 50");
  d = await dom();
  check("点击聊天打开完整原始历史首页 50 条", d.msgCount === 50 && d.chats.find(c => c.active)?.title.includes("Alpha 主开发"));
  check("原始历史存在分页入口", d.loadMoreHidden === false);
  check("原始历史渲染键 entry_id 唯一", d.entryIds.length === 50 && new Set(d.entryIds).size === 50);
  await shot("05-raw-history-page1.png");

  await click("#loadMoreBtn");
  await waitFor(`document.querySelectorAll('#messages .msg').length === 60`, "raw page 2 appended");
  d = await dom();
  check("原始历史完整分页-追加后共 60 条不丢已加载页", d.msgCount === 60 && d.entryIds.length === 60 && new Set(d.entryIds).size === 60, "count=" + d.msgCount);
  check("原始历史分页末条可见", d.msgText.includes("Alpha 主开发消息 60"));
  await shot("06-raw-history-page2.png");

  /* duplicate seq chat */
  await clickText("#chatList .item", "Alpha 重复序号与系统注入");
  await waitFor(`document.getElementById('messages').textContent.includes('重复序号用例 A')`, "dup seq chat");
  d = await dom();
  const dupNotes = (await evalJS(`[...document.querySelectorAll('#messages .msg-head')].filter(e=>e.textContent.includes('序号重复')).map(e=>e.textContent)`));
  check("重复 seq 不丢失事件-7 条全部渲染且 entry_id 唯一", d.msgCount === 7 && d.entryIds.length === 7 && new Set(d.entryIds).size === 7, "count=" + d.msgCount);
  check("重复 seq 显式标注 occurrence 与未去重", dupNotes.length === 5 && dupNotes.every(t => t.includes("未去重")), JSON.stringify(dupNotes));
  const header = await evalJS(`document.getElementById('chatMeta').textContent`);
  check("原始聊天头部显示项目与来源而不含 undefined", header.includes("proj-alpha") && !header.includes("undefined"), header);
  check("无更多历史时隐藏加载更多按钮", d.loadMoreHidden === true);
  await shot("07-duplicate-seq.png");

  /* shared history tab + pagination + system injection */
  check("共享会话标签可见", d.sharedTabHidden === false);
  await click("#sharedTab");
  await waitFor(`document.querySelectorAll('#messages .msg').length === 50`, "shared first page");
  d = await dom();
  check("共享会话视图默认隐藏系统注入", d.msgText.includes("默认隐藏系统注入") && !d.msgText.includes("系统注入正文"));
  await click("#loadMoreBtn");
  await waitFor(`document.querySelectorAll('#messages .msg').length === 68`, "shared full history");
  d = await dom();
  check("共享会话全部历史完整分页与重复 seq 保留", d.msgCount === 68 && new Set(d.entryIds).size === 68, "count=" + d.msgCount);
  await shot("08-shared-history.png");

  await evalJS(`(()=>{const e=document.getElementById('showSystem');e.checked=true;e.dispatchEvent(new Event('change',{bubbles:true}));return true;})()`);
  await waitFor(`document.getElementById('messages').textContent.includes('系统注入正文')`, "system injection shown");
  d = await dom();
  check("系统注入以非原始聊天标签展示", d.msgText.includes("系统注入 · 非原始聊天") && d.msgText.includes("系统注入正文"));
  await shot("09-system-injection.png");

  /* concurrent history change -> refresh required */
  const mutate = spawn("C:/Python314/python.exe", [path.join(HERE, "mutate_concurrent.py"), REPO], { stdio: "pipe" });
  await new Promise((resolve, reject) => {
    let out = "", err = "";
    mutate.stdout.on("data", x => out += x);
    mutate.stderr.on("data", x => err += x);
    mutate.on("exit", c => c === 0 ? resolve(out) : reject(new Error(err)));
  });
  await click("#loadMoreBtn");
  await waitFor(`!document.getElementById('refreshBanner').classList.contains('hidden')`, "history_updated banner");
  d = await dom();
  check("并发历史更新提示刷新且拒绝使用旧游标", d.refreshBanner.includes("历史已更新，请刷新") && d.errorState.includes("加载失败"), d.errorState);
  await shot("10-concurrent-refresh.png");

  // trigger explicit refresh command and verify banner clears
  await commands["voyager.refreshSidebar"]();
  await waitFor(`document.getElementById('refreshBanner').classList.contains('hidden')`, "refresh banner cleared");
  check("刷新后恢复视图", (await dom()).errorHidden === true);

  /* Agent switch preserves logical chat identity + simulated execution */
  await clickText("#chatTabs .tab", "原始聊天");
  await waitFor(`document.getElementById('messages').textContent.includes('重复序号用例 A')`, "raw tab back");
  const before = await dom();
  await setVal("#agentSelect", "claude", "change");
  d = await dom();
  check("Agent 切换不改变逻辑聊天身份", d.chatTitle === before.chatTitle && d.agent === "claude" && d.agentHint.includes("逻辑聊天身份不变") && d.entryIds[0] === before.entryIds[0], d.agentHint);
  await setVal("#composerInput", "继续开发中文侧栏");
  await click("#sendBtn");
  await waitFor(`document.querySelectorAll('#messages .msg.simulated').length === 1`, "simulated turn");
  d = await dom();
  check("模拟执行与真实执行明确区分", d.msgText.includes("模拟发送 · 执行层未接入") && d.msgText.includes("确定性测试适配器 · 非真实模型回复") && d.msgText.includes("未调用模型 · 未写入历史") && d.badge.includes("真实执行未接入"), d.badge);
  check("模拟回复进入同一逻辑聊天", d.chatTitle === before.chatTitle && d.msgText.includes("继续开发中文侧栏"));
  console.error("[shot11 diag]", await evalJS(`JSON.stringify({sim:document.querySelectorAll('#messages .msg.simulated').length, scroll:document.getElementById('messages').scrollTop + '/' + document.getElementById('messages').scrollHeight + '/' + document.getElementById('messages').clientHeight})`));
  await shot("11-agent-switch-simulated.png");

  await setVal("#simOutcome", "failed", "change");
  await setVal("#composerInput", "触发模拟失败");
  await click("#sendBtn");
  await waitFor(`document.getElementById('messages').textContent.includes('模拟执行失败')`, "simulated failure");
  d = await dom();
  check("模拟失败分支可验证", d.msgText.includes("模拟执行失败") && d.badge.includes("真实执行未接入"));
  console.error("[shot12 diag]", await evalJS(`JSON.stringify({sim:document.querySelectorAll('#messages .msg.simulated').length, tail:document.getElementById('messages').textContent.slice(-180), scroll:document.getElementById('messages').scrollTop + '/' + document.getElementById('messages').scrollHeight})`));
  console.error("[layout diag]", await evalJS(`JSON.stringify(['.layout','.chatview','#chatMain','#messages'].map(s=>{const e=document.querySelector(s);const c=getComputedStyle(e);return {s,client:e.clientHeight,scroll:e.scrollHeight,overflow:c.overflow,display:c.display,flex:c.flex,height:c.height,style:e.getAttribute('style')}}))`));
  await shot("12-simulated-failure.png");

  /* DB must remain untouched by UI simulation (only concurrent mutate wrote) */
  console.log(JSON.stringify({ assertions, treeProjectCount: rootItems.length }, null, 2));
};

function cleanup() {
  if (pumpTimer) clearInterval(pumpTimer);
  for (const s of context.subscriptions) { try { s.dispose(); } catch {} }
  try {
    execFileSync("taskkill", ["/PID", String(browser.pid), "/T", "/F"], { stdio: "ignore" });
  } catch {}
}
main().then(() => {
  cleanup();
  process.exit(0);
}).catch((e) => {
  console.error(e.stack || e.message);
  console.error("ASSERTIONS SO FAR:\n" + JSON.stringify(assertions, null, 2));
  cleanup();
  process.exit(1);
});
