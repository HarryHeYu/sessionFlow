// R47.2 — OpenCode Desktop native sidebar slot.
// Plain .js GUI plugins use CommonJS (documented in OpenCode GUI plugin API).
// This contributes to OpenCode's own `sidebar.section` slot; it does NOT
// create a fixed panel, a unified client, or inject a renderer.
const plugin = require("@opencode/plugin");

module.exports = plugin.defineWindow((ctx) => {
  const Server = ctx.GetService("Server");
  const I18n = ctx.GetService("I18n");
  const Sessions = ctx.GetService("Sessions");
  const changed = ctx.CreateSignal();

  let state = {
    tag: "idle",
    attempt: 0,
    projects: [],
    activeProject: "",
    activeProjectPath: "",
    chats: [],
    notice: "",
  };

  const refresh = () => {
    const attempt = ++state.attempt;
    state = { ...state, tag: "loading", notice: "" };
    changed.Fire();
    task.spawn(async () => {
      try {
        const res = await Server.RpcAsync("sessionflow", "sidebar_projects", {});
        if (state.attempt !== attempt) return;
        if (!res || !res.ok) {
          state = { ...state, tag: "error", notice: I18n.T("error") };
          changed.Fire();
          return;
        }
        const projects = (res.json && res.json.result && res.json.result.projects) || [];
        const chosen = projects.find((p) => p.key === state.activeProject) || projects[0];
        const active = chosen ? chosen.key : "";
        const activePath = chosen ? (chosen.path || "") : "";
        state = { ...state, tag: "ready", projects, activeProject: active,
          activeProjectPath: activePath, chats: [] };
        changed.Fire();
        if (active) loadChats(active);
      } catch (e) {
        if (state.attempt !== attempt) return;
        state = { ...state, tag: "error", notice: I18n.T("error") };
        changed.Fire();
      }
    });
  };

  const loadChats = (projectKey, projectPath) => {
    const attempt = ++state.attempt;
    state = { ...state, activeProject: projectKey,
      activeProjectPath: projectPath !== undefined ? projectPath : state.activeProjectPath,
      tag: "loading", chats: [] };
    changed.Fire();
    task.spawn(async () => {
      try {
        const res = await Server.RpcAsync("sessionflow", "sidebar_chats", {
          project: projectKey,
        });
        if (state.attempt !== attempt) return;
        if (!res || !res.ok) {
          state = { ...state, tag: "error", notice: I18n.T("error") };
          changed.Fire();
          return;
        }
        const chats = (res.json && res.json.result && res.json.result.chats) || [];
        state = { ...state, tag: "ready", chats, notice: "" };
        changed.Fire();
      } catch (e) {
        if (state.attempt !== attempt) return;
        state = { ...state, tag: "error", notice: I18n.T("error") };
        changed.Fire();
      }
    });
  };

  // Clicking a shared chat in the native sidebar is the explicit user action
  // that prepares/creates the official OpenCode native session.  No model is
  // prompted by this plugin; resume happens through OpenCode's own UI.
  const openChat = (chat) => {
    const attempt = ++state.attempt;
    const rpc = chat.thread_ids && chat.thread_ids.length
      ? "import_native_chat"
      : "prepare_native_chat";
    const input = chat.thread_ids && chat.thread_ids.length
      ? { thread_id: chat.thread_ids[0], directory: state.activeProjectPath, execute: true }
      : { session_id: chat.id };
    state = { ...state, tag: "loading", notice: "" };
    changed.Fire();
    task.spawn(async () => {
      try {
        const res = await Server.RpcAsync("sessionflow", rpc, input);
        if (state.attempt !== attempt) return;
        const result = res && res.json && res.json.result;
        if (!res || !res.ok || !result || !result.ok) {
          const msg = (result && result.message_zh) || I18n.T("import_failed");
          state = { ...state, tag: "ready", notice: msg };
          changed.Fire();
          return;
        }
        const nativeId = result.native_session_id || "";
        // Identity trust rule: only a host-confirmed official import (export
        // round-trip + project directory match) may be marked as an OpenCode
        // native session.  A `ses_` prefix, planned id, or foreign agent's
        // native_id is never sufficient for Sessions.SetOwner.
        if (result.host_confirmed === true && nativeId) {
          Sessions.SetOwner(nativeId, {
            badge: "sessionFlow",
            hideFromList: false,
          });
        }
        const notice = result.mode === "existing_native_session"
          ? I18n.T("no_list_injection") + "：" + (result.notes_zh || []).join(" ")
          : result.host_confirmed !== true
            ? I18n.T("import_failed") + (result.identity_trust_reason || "") +
              (result.import_result && result.import_result.error ? "：" + result.import_result.error : "")
            : I18n.T("imported") + (result.resume_display || nativeId);
        state = { ...state, tag: "ready", notice };
        changed.Fire();
      } catch (e) {
        if (state.attempt !== attempt) return;
        state = { ...state, tag: "ready", notice: I18n.T("import_failed") };
        changed.Fire();
      }
    });
  };

  I18n.Changed.Connect(() => changed.Fire());
  Server.OnEvent("session.updated", { allServers: true }).Connect(() => refresh());

  ctx.AddCommand({
    id: "refresh",
    title: "sessionFlow: " + I18n.T("refresh"),
    run: () => refresh(),
  });

  ctx.AddSlot({
    id: "sessionflow-shared-chats",
    at: "sidebar.section",
    render: (view) => view.Memo("sessionflow-shared-chats",
      `${changed.Version()}:${state.tag}:${state.activeProject}:${state.chats.length}`,
      () => {
        const rows = [ui.text(I18n.T("section"), {
          size: 11,
          weight: "semibold",
          color: "text-weak",
        })];
        if (state.tag === "loading") {
          rows.push(ui.text(I18n.T("loading"), { size: 11, color: "text-weak" }));
        } else if (state.tag === "error") {
          rows.push(ui.text(I18n.T("error"), { size: 11, color: "status-danger" }));
        } else {
          for (const p of state.projects) {
            rows.push(ui.button({
              text: (p.key === state.activeProject ? "▸ " : "  ") + (p.label_zh || p.name || p.path),
              size: "small",
              onPress: view.Handler(() => loadChats(p.key, p.path || "")),
            }));
          }
          if (!state.chats.length) {
            rows.push(ui.text(I18n.T("empty"), { size: 11, color: "text-weak" }));
          } else {
            for (const c of state.chats) {
              rows.push(ui.button({
                text: (c.provider_label_zh || c.provider || "") + " · " +
                  (c.title || c.native_id || c.id) +
                  (c.shared ? " [" + I18n.T("shared") + "]" : ""),
                size: "small",
                onPress: view.Handler(() => openChat(c)),
              }));
            }
          }
        }
        if (state.notice) {
          rows.push(ui.text(state.notice, { size: 11, color: "text-weak" }));
        }
        rows.push(ui.text(I18n.T("compiled"), { size: 10, color: "text-weak" }));
        return ui.col({ w: "full", gap: 4, pad: 8 }, rows);
      }),
  });

  refresh();
});
