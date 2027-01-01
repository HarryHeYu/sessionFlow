// R47.2 — deterministic OpenCode native sidebar acceptance harness.
// Runs the real gui/init.js against documented OpenCode Window-host API stubs,
// backed by the real Python stdio JSON-lines bridge on a synthetic SQLite DB.
// No real OpenCode host, no model, no resident service, no private DB.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import vm from "node:vm";
import { execFileSync } from "node:child_process";

const REPO = path.resolve(process.argv[2]);
const FIXTURE = path.resolve(process.env.R472_FIXTURE_DIR ||
  path.join(os.tmpdir(), "sessionflow-r472-fixture"));
const GUI = path.join(REPO, "integrations", "opencode-sessionflow", "gui");
const DB = path.join(FIXTURE, "synthetic.db");
const PYTHON = process.env.R472_PYTHON || "C:/Python314/python.exe";
const assertions = [];

function check(name, ok, detail = "") {
  assertions.push({ name, pass: !!ok, detail });
  if (!ok) console.error("FAIL:", name, detail);
}

const zh = JSON.parse(fs.readFileSync(path.join(GUI, "locales", "zh-CN.json"), "utf8"));
const en = JSON.parse(fs.readFileSync(path.join(GUI, "locales", "en.json"), "utf8"));

function bridge(op, params = {}) {
  const payload = JSON.stringify({ id: 1, op, params }) + "\n";
  const out = execFileSync(PYTHON, ["-m", "voyager.api", "serve"], {
    cwd: REPO,
    env: { ...process.env, VOYAGER_DB: DB },
    input: payload,
    encoding: "utf8",
    timeout: 30000,
  });
  const line = out.split("\n").find((s) => s.trim());
  const parsed = JSON.parse(line);
  if (parsed.error) return { ok: false, error: parsed.error };
  return { ok: true, json: { result: parsed.result } };
}

const OP_BY_RPC = {
  sidebar_projects: "native_host_projects",
  sidebar_chats: "native_host_chats",
  prepare_native_chat: "native_host_prepare",
  import_native_chat: "native_host_import",
  sidebar_session: "sidebar_session",
  sidebar_shared: "sidebar_shared",
};

const rpcCalls = [];
const owners = [];
const contributions = { slots: [], commands: [], panels: [] };
let lastTree = null;

const Server = {
  RpcAsync: async (rpcId, method, input) => {
    rpcCalls.push({ rpcId, method, input });
    assertRpcId(rpcId);
    const op = OP_BY_RPC[method];
    if (!op) return { ok: false, error: "unknown rpc: " + method };
    // Harness must never spawn a real `opencode` binary.  For an explicit
    // click (execute=true) it validates the prepared payload through the real
    // Python bridge, then returns a clearly labelled HOST_CONFIRMATION_STUB
    // that mimics official import + export round-trip identity confirmation
    // and project-directory ownership.  This is NOT a real host import.
    if (method === "import_native_chat" && input.execute === true) {
      const prepared = bridge("native_host_prepare", { thread_id: input.thread_id,
        directory: input.directory });
      if (!prepared.ok || !prepared.json.result.ok) return prepared;
      const r = prepared.json.result;
      const payload = r.import_payload;
      const reqDir = path.resolve(payload.info.location.directory);
      const owned = path.resolve(input.directory || "") === reqDir &&
        reqDir.startsWith(FIXTURE);
      const sid = r.planned_session_id;
      return {
        ok: true,
        json: {
          result: {
            ...r,
            executed: true,
            host_confirmed: owned,
            identity_trust_reason: owned
              ? "HOST_CONFIRMATION_STUB:official_import_export_verified"
              : "project_directory_mismatch",
            native_session_id: owned ? sid : "",
            resume_display: owned ? "opencode --session " + sid : "",
            import_result: {
              ok: owned,
              verified_export: owned,
              verified_session_id: owned ? sid : "",
              verified_directory: owned ? reqDir : "",
            },
          },
        },
      };
    }
    const safeInput = method === "import_native_chat"
      ? { ...input, execute: false }
      : input;
    return bridge(op, safeInput);
  },
  OnEvent: () => ({ Connect() {} }),
};
const I18n = {
  T: (k) => zh[k] || en[k] || k,
  Changed: { Connect() {} },
};
const Sessions = {
  SetOwner: (id, opts) => owners.push({ id, opts }),
};
const ui = {
  col: (props, children) => ({ kind: "col", props, children }),
  frame: (props, children) => ({ kind: "frame", props, children }),
  text: (text, props) => ({ kind: "text", text, props }),
  button: (props) => ({ kind: "button", text: props.text, props }),
};
const ctx = {
  GetService: (name) => ({
    Server, I18n, Sessions,
  }[name]),
  CreateSignal: () => ({
    v: 0,
    Fire() { this.v += 1; },
    Version() { return this.v; },
  }),
  AddSlot: (c) => { contributions.slots.push(c); },
  AddCommand: (c) => { contributions.commands.push(c); },
  AddPanel: (c) => { contributions.panels.push(c); },
};

function assertRpcId(rpcId) {
  if (rpcId !== "sessionflow") throw new Error("unexpected rpc id: " + rpcId);
}

const sandbox = {
  require: (id) => {
    if (id === "@opencode/plugin") return { defineWindow: (fn) => fn };
    throw new Error("unexpected require: " + id);
  },
  module: { exports: null },
  ctx, ui, I18n, Server, Sessions,
  task: { spawn: (fn) => { Promise.resolve(fn()).catch((e) => console.error("task error", e)); } },
  console,
  setTimeout,
};
vm.createContext(sandbox);
const js = fs.readFileSync(path.join(GUI, "init.js"), "utf8");
vm.runInContext(js, sandbox, { filename: "gui/init.js" });
sandbox.module.exports(ctx);

const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function settle(condition, label) {
  for (let i = 0; i < 80; i += 1) {
    await wait(40);
    // Re-render on each poll: the real OpenCode host re-invokes Memo when
    // CreateSignal().Fire() invalidates the sidebar section.
    render();
    if (condition()) return;
  }
  throw new Error("TIMEOUT waiting for " + label +
    " | lastTree=" + flatText().slice(0, 400) +
    " | rpcCalls=" + JSON.stringify(rpcCalls.slice(-3)));
}

function render() {
  const slot = contributions.slots[0];
  if (!slot) return null;
  lastTree = slot.render({ Memo: (_k, _v, fn) => fn(), Handler: (fn) => fn });
  return lastTree;
}
function buttons(tree = lastTree) {
  const out = [];
  const walk = (n) => {
    if (!n) return;
    if (n.kind === "button") out.push(n);
    for (const c of n.children || []) walk(c);
  };
  walk(tree);
  return out;
}
function flatText(tree = lastTree) {
  const out = [];
  const walk = (n) => {
    if (!n) return;
    if (n.kind === "text") out.push(n.text);
    if (n.text && n.kind !== "button") out.push(n.text);
    for (const c of n.children || []) walk(c);
  };
  walk(tree);
  return out.join(" | ");
}

const main = async () => {
  await settle(() => contributions.slots.length > 0, "AddSlot");
  render();
  check("挂载到 OpenCode 原生 sidebar.section 槽位",
    contributions.slots.length === 1 && contributions.slots[0].at === "sidebar.section");
  check("未创建独立固定面板（AddPanel 调用为 0）", contributions.panels.length === 0);
  check("贡献刷新命令且中文标题", contributions.commands.length === 1 &&
    contributions.commands[0].title.includes("刷新共享聊天"));

  // Projects render as native sidebar buttons, not as a "项目" heading.
  await settle(() => buttons().some((b) => b.text.includes("proj-alpha")),
    "initial projects loaded");
  render();
  let bs = buttons();
  check("原生侧栏显示两个合成项目且默认加载 Alpha",
    bs.some((b) => b.text.includes("proj-alpha")) && bs.some((b) => b.text.includes("proj-beta")));
  check("界面为简体中文并区分原始历史/编译上下文",
    flatText().includes(zh.section) && flatText().includes("接续上下文 ≠ 原始聊天"));

  await settle(() => buttons().some((b) => b.text.includes("Alpha 主开发")), "alpha chats loaded");
  render();
  bs = buttons();
  check("Alpha 项目显示 Codex 与 Claude Code 共享聊天",
    bs.some((b) => b.text.includes("Codex · Alpha 主开发") && b.text.includes("共享会话")) &&
    bs.some((b) => b.text.includes("Claude Code · Alpha 接续设计")));
  check("项目隔离：Alpha 列表不含 Beta 独立聊天",
    !bs.some((b) => b.text.includes("Beta 独立聊天")));

  const alphaChat = bs.find((b) => b.text.includes("Codex · Alpha 主开发"));
  alphaChat.props.onPress();
  await settle(() => owners.length > 0, "native session prepared");
  render();
  check("点击共享聊天使用官方 import_native_chat 且 execute=true",
    rpcCalls.some((c) => c.method === "import_native_chat" &&
      c.input.execute === true && c.input.thread_id),
    JSON.stringify(rpcCalls.filter((c) => c.method === "import_native_chat")));
  check("仅在宿主确认后获得原生会话身份并标记 owner badge（HOST_CONFIRMATION_STUB）",
    owners.length === 1 && owners[0].id.startsWith("ses_") &&
    owners[0].opts.badge === "sessionFlow" && owners[0].opts.hideFromList === false,
    JSON.stringify(owners));
  check("中文状态提示明确区分原生会话与模型调用",
    flatText().includes("已准备官方原生会话") && flatText().includes("接续上下文 ≠ 原始聊天"));

  const betaProject = buttons().find((b) => b.text.includes("proj-beta"));
  betaProject.props.onPress();
  await settle(() => buttons().some((b) => b.text.includes("Beta 独立聊天")), "beta chats loaded");
  render();
  bs = buttons();
  check("切换到 Beta 后仅显示 WorkBuddy 独立聊天",
    bs.some((b) => b.text.includes("WorkBuddy · Beta 独立聊天") && b.text.includes("独立聊天")) &&
    !bs.some((b) => b.text.includes("Alpha 主开发")));
  const betaChat = bs.find((b) => b.text.includes("Beta 独立聊天"));
  betaChat.props.onPress();
  await settle(() => flatText().includes("不得伪造原生会话身份"), "independent chat handled");
  render();
  check("独立聊天仅准备说明，不伪造 OpenCode 原生身份",
    rpcCalls.some((c) => c.method === "prepare_native_chat") && owners.length === 1 &&
    flatText().includes(zh.no_list_injection));

  const passed = assertions.filter((a) => a.pass).length;
  console.log(JSON.stringify({
    total: assertions.length,
    passed,
    failed: assertions.length - passed,
    assertions,
  }, null, 2));
  if (passed !== assertions.length) process.exitCode = 1;
};

main().catch((e) => {
  console.error(e.stack || e.message);
  console.error("ASSERTIONS SO FAR:", JSON.stringify(assertions, null, 2));
  process.exitCode = 1;
});
