import { Plugin } from "@opencode/plugin";
import { spawn } from "node:child_process";
import { SessionFlow } from "./rpc.js";

// Server half of the sessionFlow native OpenCode adapter.
// All shared-index reads go through the existing Core stdio JSON-lines bridge
// (short-lived child process per call; no resident HTTP service).  When a user
// explicitly clicks a shared chat in OpenCode's native sidebar, the existing
// official `opencode session import` path creates a real native session with
// its exact native ID; no model is prompted here.

type CoreResponse = { id?: number; result?: any; error?: string };

function callCore(
  op: string,
  params: Record<string, any>,
  options: { python: string; dbPath: string; timeoutMs: number; cwd: string },
): Promise<any> {
  return new Promise((resolve, reject) => {
    const env = { ...process.env };
    if (options.dbPath) env.VOYAGER_DB = options.dbPath;
    const child = spawn(
      options.python,
      ["-m", "voyager.api", "serve"],
      { cwd: options.cwd || process.cwd(), env, stdio: ["pipe", "pipe", "pipe"] },
    );
    let out = "";
    let err = "";
    let done = false;
    const timer = setTimeout(() => {
      if (!done) { done = true; child.kill(); reject(new Error("sessionFlow bridge timeout")); }
    }, options.timeoutMs);
    child.stdout.on("data", (chunk) => {
      if (done) return;
      out += chunk.toString("utf8");
      const idx = out.indexOf("\n");
      if (idx < 0) return;
      done = true;
      clearTimeout(timer);
      child.kill();
      try {
        const parsed = JSON.parse(out.slice(0, idx)) as CoreResponse;
        if (parsed.error) reject(new Error(parsed.error));
        else resolve(parsed.result);
      } catch (e) { reject(e); }
    });
    child.stderr.on("data", (chunk) => { err += chunk.toString("utf8"); });
    child.on("error", (e) => {
      if (!done) { done = true; clearTimeout(timer); reject(e); }
    });
    child.on("close", () => {
      if (!done) {
        done = true;
        clearTimeout(timer);
        reject(new Error("sessionFlow bridge closed: " + err.slice(0, 300)));
      }
    });
    child.stdin.write(JSON.stringify({ id: 1, op, params }) + "\n");
    child.stdin.end();
  });
}

export default Plugin.define({
  id: "sessionflow",
  async setup(ctx) {
    const opts = (ctx.options || {}) as Record<string, any>;
    const coreOptions = {
      python: String(opts.python || "python"),
      dbPath: String(opts.dbPath || process.env.VOYAGER_DB || ""),
      cwd: String(opts.repoPath || ctx.location.directory),
      timeoutMs: Number(opts.timeoutMs || 20000),
    };
    const call = (op: string, params: Record<string, any> = {}) =>
      callCore(op, params, coreOptions);

    const registration = await ctx.rpc.register(SessionFlow, {
      sidebar_projects: async (input) => ({ result: await call("native_host_projects", input) }),
      sidebar_chats: async (input) => ({ result: await call("native_host_chats", input) }),
      sidebar_session: async (input) => ({ result: await call("sidebar_session", input) }),
      sidebar_shared: async (input) => ({ result: await call("sidebar_shared", input) }),
      prepare_native_chat: async (input) => ({ result: await call("native_host_prepare", input) }),
      import_native_chat: async (input) => {
        const params = { ...input, execute: input.execute !== false };
        return { result: await call("native_host_import", params) };
      },
      sidebar_status: async () => ({
        result: {
          provider: "opencode",
          native_list_slot: "sidebar.section",
          native_sidebar_slot_kind: "plugin_contributed_sidebar_section",
          extends_default_native_chat_list: false,
          rpc_id: "sessionflow",
          read_only: true,
          model_invoked: false,
          real_host_verified: false,
          matrix: await call("native_host_matrix"),
        },
      }),
    });

    // Optional compiled context injection, disabled by default.  It is never
    // the original raw chat and never invokes an external agent.
    let contextHook: any = null;
    if (opts.injectContext === true) {
      contextHook = await ctx.session.hook("context", (event) => {
        event.system.push({
          type: "text",
          text: "sessionFlow 共享会话基础设施已连接；原始历史请通过只读查询单独获取，编译上下文不等于原始聊天。",
        });
      });
    }

    return () => {
      registration.dispose();
      if (contextHook) contextHook.dispose();
    };
  },
});
