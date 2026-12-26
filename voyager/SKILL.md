---
name: voyager
description: >
  Retrieve cross-agent history for every AI coding agent on this machine
  (Codex, Claude Code, ZCode, DSH, Grok, Cursor, Kiro, Antigravity) via
  the voyager CLI. Local-only index; never writes provider session files.
---

# Voyager — cross-agent history retrieval

You (the agent reading this) share the machine with other AI coding
agents. Their past sessions are indexed locally by `voyager`.

## Session start: check before you recover

Whether the active WorkThread's context is already in your context depends
on the agent you are running in, so do not assume it either way — look.

- Claude Code, Codex CLI and Grok CLI have a Voyager startup hook, and
  `voyager integrate install <provider>` registers it.
- DSH, OpenCode and WorkBuddy have no startup surface: nothing is injected,
  and nothing will arrive later.
- For ZCode, Cursor, Kiro and Antigravity a hook handler exists but is
  registered by hand, so it may or may not fire on this machine.

The injected context is a document with an `[L0 Thread State]` section
(`format: tiered-v1`): the active WorkThread's goal, recent real
conversation and work, and repository state.

1. **The block is there.** Startup context is the hook's job. Do NOT call
   `voyager_startup`, `voyager continue`, or any other Voyager command at
   session start to "recover" that context — it is already in your context;
   just continue the work.
2. **The block is not there and you are continuing earlier work.** Do not
   wait for it. Ask the index — these are read-only:
   - `voyager status` — the active WorkThread for this repository;
   - `voyager preview` — the context `voyager continue` would hand off;
   - `voyager search "<topic>"` — older facts;
   - `voyager show <id>` — one session timeline;
   - `voyager brief` — recent cross-agent activity.

   With the `voyager api` bridge the read-only ops are `current_work`,
   `continue_context`, `search`, `recent` and `session`; the DSH plugin
   exposes these as `sessionflow_current_work`, `sessionflow_continue`,
   `sessionflow_search`, `sessionflow_recent` and `sessionflow_session`.
3. **The block is not there and the user is starting something new.** There
   is nothing to recover; do not run Voyager at session start.

`voyager continue` is not a read: it refreshes the index, takes the
WorkThread lease and writes a bundle file. Use it when the user asks to
continue or hand off work, not to look something up.

Use this skill for RETRIEVAL of older history: when the user explicitly
asks about past work, or something older than the injected window matters
and is not covered by your context. The CLI below is fast, local and
provenance-bound.

## When to use what

| User says / needs | Do this |
|---|---|
| "what are my agents doing lately" / recent activity | `voyager brief` |
| "where did we handle X" / find an older fact | `voyager search "X"` |
| "what did agent Y do on repo Z" | `voyager list --platform Y --repo Z` |
| read one session in detail | `voyager show <id>` (add limits, see NEVER) |
| what did everyone do on this project | `voyager repo <path>` |
| user explicitly asks to hand off / continue in another agent | `voyager handoff <id> --to <agent>` / `voyager merge <a> <b> --to <agent>` |
| user explicitly asks to switch agent and keep working | `voyager switch <agent>` — launches `claude`, `codex` or `grok` only |
| another indexed agent (DSH, ZCode, Cursor, Kiro, Antigravity, OpenCode, WorkBuddy) should continue the work | `voyager continue <id> --to <agent>` — writes the bundle and names its path; there is no launch path, so the user pastes the file in |
| with a specific objective | add `--goal "..."` to handoff / merge / continue |
| large context, keep it small | add `--budget compact` (or `balanced` / `full` / `Nk`) |
| see what a command would do before running it | add `--plan` to switch / continue / handoff — read-only |

## Rules

1. Prefer `voyager brief` / `voyager search` over `voyager list` dumps —
   they are one-shot digests.
2. `voyager show <id>` prints a bounded timeline; that is the right dose.
   NEVER dump a full `voyager export` into the conversation — export to a
   file and point the user at it instead.
3. NEVER write into any agent's session directory
   (`~/.codex/sessions`, `~/.claude/projects`, `~/.grok/sessions`,
   `~/.dsh/sessions`, ...). Voyager reads them; nothing else may touch them.
4. NEVER bypass or force-release a WorkThread lease — `--steal` is for the
   user to type, not for you to decide.
5. Bundles/packages are files: hand over the path (`~/.voyager/bundles/...`),
   do not inline more than the ranked-evidence section.
6. Index freshness is handled automatically (`voyager watch` or the
   built-in pre-compile scan) — do not run `scan --force` "to be safe".

## Cross-agent handoff

When the user says "switch to Codex" / "交给 Codex" / "hand this to Claude":

- `voyager switch <agent>` — resolves the active WorkThread, handles the
  lease, compiles the continuation and launches the target. It accepts only
  `claude`, `codex` and `grok`: the agents that can be started with a
  "read this file and continue" prompt.
- When the user phrases it in their own words ("继续上一个 Agent 的工作",
  "切换到 Codex", "接续 Grok 中未完成的任务", "找回当前项目之前的工作"), pass
  `--intent "<their words>"` to `voyager continue` (or `voyager switch --intent`
  when naming one of `claude`/`codex`/`grok` as target). The phrase is parsed
  deterministically: a normal new task is refused with `NOT_CONTINUATION`
  and zero side effects, and an ambiguous repo with several active threads
  still exits 2 and lists the candidate threads.
- Every other indexed agent is a `--to` target instead:
  `voyager continue <id> --to <agent>` or `voyager handoff <id> --to <agent>`.
  Voyager writes the bundle and names its path, and says plainly that
  there is no launch path — give the path to the user.
- Add `--goal "..."` and `--budget compact` as needed.
- Do NOT explain handoff parameters to the user — just run the switch.

## Notes

- Session ids accept unique prefixes.
- `voyager thread ...` manages WorkThreads (list/show/create/attach/close/
  unlock). Threads are the task-centric view over multiple sessions.
- The index is local (`~/.voyager/index.db`); there is no cloud sync.
