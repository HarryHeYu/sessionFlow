# Desktop host integration guide (v1.10.0 candidate)

> **Status: candidate, unpublished.** The published release is Core `v1.9.0`,
> installable with `@v1.9.0`. The commands and behaviours below belong to the
> locally prepared `v1.10.0` candidate. They have been verified with
> deterministic isolated tests, synthetic provider histories and Mock Hosts.
> **No real desktop host or model was launched.**
>
> Real host consumption is
> `NOT VERIFIED — REAL PROVIDER EXECUTION PROHIBITED` for all three hosts.
> Configuration written successfully is not proof that the host loaded it,
> approved the MCP server, or used the injected context.

[中文版](DESKTOP_HOSTS.zh-CN.md) · [Roadmap](ROADMAP.md) ·
[Verification matrix](verification-matrix.md)

---

## State vocabulary (read this before diagnosing)

| State | Meaning | Does it prove host consumption? |
|---|---|---|
| `CONFIGURED` | Config file written and read back | No |
| `MCP_ASSISTED` | The agent can call Voyager MCP tools when it chooses | No |
| `CONTEXT_PREPARED` | Continuation context compiled | No |
| `CONTEXT_EMITTED` | Hook wrote protocol stdout successfully | No |
| `HOST_CONSUMPTION` | Whether the host/model used the context | `NOT VERIFIED` here |

`[L0 Thread State]` in Codex context is a **model continuation hint**, not a
reliable delivery ACK. It can be stale or from another WorkThread. Its presence
does not forbid a user's explicit historical query; its absence does not restore
unconditional first-turn MCP queries.

---

## 1. Codex Desktop

### What the candidate changes

- `validate_bindable_path()` rejects binding a project to shared provider
  directories: `.codex`, `.codex/.chatgpt-projects`, the
  `[desktop].projectlessWorkspaceRoot` directory, `.workbuddy-ai`, filesystem
  roots and shared ancestors. Path normalisation (`expanduser`, `absolute`,
  `realpath`, `normcase`) runs before the guard, including case variants and
  Windows junctions. Only a concrete project leaf (for example a specific
  `g-p-*` chat project directory or a projectless chat leaf) is bindable.
- `voyager integrate status codex --json` includes a read-only eight-state
  `desktop_diagnosis`: `hook_installed`, `mcp_registered`,
  `agents_md_managed_block`, `desktop_workspace_root`, `project_bound`,
  `project_id`, `bound_thread_id`, `continuity_authorized`, `active_thread`,
  `thread_id`, `context_generated`, `context_emitted`, `host_consumption`,
  `first_gap`, `next_action`.
- The managed `AGENTS.md` block adds an **on-demand MCP-assisted fallback**:
  only when `[L0 Thread State]` is absent and `voyager_context` is in the tool
  list, the model may query Voyager once for needed history. It does not restore
  the retired unconditional first-round `voyager_startup` query.

### Commands

```sh
voyager integrate install codex
voyager integrate status codex --json
voyager project bind <path>              # concrete project leaf only
voyager project continuity enable
voyager integrate remove codex           # removes only Voyager-managed entries
```

Read `first_gap` / `next_action` from `desktop_diagnosis` in order:
`hook_not_installed` → `project_unbound` → `continuity_unauthorized` →
`no_active_thread` / `ambiguous_threads` → `context_generated_not_emitted` →
`context_not_delivered`. When `context_emitted` is true, the remaining gap is
host consumption, which this repository cannot verify.

### Natural acceptance (user with a real Codex Desktop account)

1. Bind the exact project leaf, enable continuity, and confirm
   `voyager integrate status codex --json` reports `project_bound: true` and
   `active_thread: single`.
2. Launch Codex Desktop normally in that project and type a natural continuation
   request (no Voyager command). Observe whether the thread's goal and recent
   work appear and whether `CONTEXT_EMITTED` is recorded.
3. Try a second project sharing the same parent directory and confirm no context
   from the first project leaks.
4. Confirm that `[L0 Thread State]` does not block an explicit "search older
   history" request.

---

## 2. WorkBuddy Desktop

### What the candidate changes

- `voyager integrate install workbuddy` writes the reversible MCP server entry
  `mcpServers.voyager` into `$WORKBUDDY_CONFIG_DIR/mcp.json` (falling back to
  `~/.workbuddy-ai` or `~/.workbuddy`) and installs the managed block of the
  `voyager-continuity` Skill at `<config_dir>/skills/voyager-continuity/SKILL.md`.
- The MCP entry uses the current installed interpreter:
  `{"type": "stdio", "command": "<sys.executable>", "args": ["-m", "voyager.mcp_server"], "timeout": 600}`.
  Database path resolution follows `VOYAGER_DB` / `VOYAGER_HOME` / default
  `~/.voyager/index.db`, avoiding mixed Writer versions.
- `verify()` / `diagnose()` report `mode="MCP_ASSISTED"`,
  `startup_status="A"`, `auto_attach=False`, `zero_touch=False`, and
  `host_consumption = NOT VERIFIED — REAL PROVIDER EXECUTION PROHIBITED`.
  There is **no public session-start hook** in WorkBuddy Desktop.
- `voyager integrate remove workbuddy` backs up and removes only Voyager's MCP
  entry and Skill managed block; unrelated MCP servers and Skill content stay.
- Session association contract: `voyager_thread_attach(thread_id, session_ids)`
  **does not discover the current WorkBuddy provider session ID**. Continue by
  passing the same `thread_id` to `voyager_context`. Attach only when a WorkBuddy
  session ID is uniquely identified from `voyager_list` / `voyager_show` or
  explicitly given by the user. No guessing from cwd or recency.

### Commands

```sh
voyager integrate install workbuddy
voyager integrate status workbuddy --json
voyager integrate remove workbuddy
```

After install, approve/restart the `voyager` MCP server in WorkBuddy Desktop if
the host requires it. Installation alone does not mean the host loaded it.

### Natural acceptance (user with a real WorkBuddy Desktop account)

1. Install and confirm the `voyager` MCP server appears in WorkBuddy's MCP list.
2. In a new session, express intent to continue existing work; verify that the
   model discovers `voyager_context`, resolves the project and the correct
   WorkThread, and obtains a Continuation.
3. Check that a second active WorkBuddy session in the same project does not
   cause a guessed attach; verify a new session can be associated with the
   original `thread_id` without relying on cwd or recency.

---

## 3. Antigravity

### What the candidate changes

- Legacy configuration shape `{"voyager-continuity": {"PreInvocation": [...]}}`
  is recognised and **preserved by default** (no duplicate registration, no
  forced migration). `--force` migrates it to the current
  `voyager.SessionStart + PreInvocation` shape. Unrelated named hooks are kept.
  `remove` removes only Voyager's named hooks.
- Event semantics: `SessionStart` / `PreInvocation`; injection uses
  `injectSteps.systemMessage` (nested object, persistent across turns).
- Delivery correctness:
  - receiver state is updated in one `BEGIN IMMEDIATE` read-modify-write
    transaction, so two concurrent Hook processes cannot clobber each other;
  - a failed `emit()` rolls back only the frontier and dedup stamp written by
    that chain, never a frontier already committed by another chain;
  - if the stdout Hook process commits a frontier and is then hard-killed before
    writing stdout, the next invocation clears the unconfirmed frontier and
    falls back to Full Context, so the undelivered events are not permanently
    skipped. No host ACK is fabricated.

### Commands

```sh
voyager integrate install antigravity
voyager integrate status antigravity --json
voyager integrate install antigravity --force   # opt-in legacy migration only
voyager integrate remove antigravity
```

### Natural acceptance (user with a real Antigravity account)

1. Verify the existing `~/.gemini/config/hooks.json` legacy entry is preserved
   without duplication after a normal install.
2. Launch a normal Antigravity session and confirm the first full context is
   emitted and subsequent turns receive only Delta when nothing is lost.
3. Interrupt a hook between frontier commit and stdout write (or simulate a hard
   termination) and confirm the next invocation recovers the Full Context
   instead of reporting "no new events".

---

## What this guide does not claim

- No verified L4 (zero-touch desktop new-session continuity) or L5 (new work
  automatically flowing back to the original WorkThread) desktop path.
- No claim that stdout emission means the host or model consumed the context.
- No claim about real Codex Desktop, WorkBuddy Desktop or Antigravity host
  behaviour without the natural acceptance steps above.
