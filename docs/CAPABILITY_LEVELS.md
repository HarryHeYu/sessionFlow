# Capability levels

**What can you actually do with agent X in sessionFlow?** "Supported provider"
stopped answering that question: an agent whose sessions are only searchable and
an agent that continues a WorkThread before its first turn were both called
"supported". This page replaces the phrase with a ladder, names the rung each
provider is on, and keeps *implemented* separate from *observed*.

**Status:** maintained. Each rung names the code that decides it, and
`tests/test_r301_docs_truth.py` pins the per-provider table against that code.
When the code and this page disagree, the code is the contract and this page is
the bug.

## The ladder

Each rung includes the ones below it.

| # | Level | What you can do | Decided by |
|---|---|---|---|
| 1 | **INDEXED** | Sessions are discovered, parsed and searchable: `scan`, `list`, `show`, `search`, `repo`, `export` | an adapter in `voyager/adapters/` |
| 2 | **WORKTHREAD-CAPABLE** | Sessions can join a WorkThread (`thread attach`, `merge`) and the thread views work across agents (`thread show`, `summarize`, `status`) | `store.thread_attach` — provider-agnostic |
| 3 | **BUNDLE-CAPABLE** | The provider's sessions can be the **source** of a compiled Continuation Bundle or Context Package | `continuity.handoff_thread` reading normalised events |
| 4 | **TARGET-DELIVERABLE** | The provider can be the **`--to` target**: Voyager compiles the bundle *for* it, and there is a channel through which the context reaches it | the delivery channel, below |
| 5 | **AUTO-ATTACH-CAPABLE** | A new session of the provider joins the WorkThread without a manual `thread attach` | `auto.resolve_pending_attaches` on the next scan, or a startup hook that records the native session id |
| 6 | **ZERO-TOUCH / E2E VERIFIED** | **Observed, not implemented**: a normally launched session received continuity and joined its WorkThread with no Voyager command | evidence only — a complete `verification_events` chain, or a dated written record |

Three things this ladder is built to make hard to misread:

- **BUNDLE-CAPABLE is about the source.** It says a bundle can be compiled
  *from* this agent's sessions. It does not say any target received one.
- **Rung 6 is different in kind.** Rungs 1–5 are statements about code and a
  test can check them. Rung 6 is a statement about one machine on one date. It
  is never implied by the rung below it, and quoting it without the date
  turns a record into a promise.
- **Native resume is not a rung.** It is a separate, per-session capability
  that can exist at any rung and says nothing about continuity. See
  [Native resume](#native-resume-is-per-session).

## Delivery channels (rung 4)

| Channel | How the context reaches the agent | Providers |
|---|---|---|
| **launch** | `voyager switch <agent>` (or `--launch` on `continue`, `handoff`, `merge`) starts the agent with a "read this file and continue" prompt | `claude`, `codex`, `grok` — exactly `continuity.PROMPT_TARGETS` |
| **plugin pull** | The agent's model calls a plugin tool and receives the bundle as the tool result | `dsh`, through the DSH plugin's `sessionflow_*` tools over the `voyager api` ops |
| **manual paste** | Voyager writes the bundle and names its path; a human pastes it into the agent | every other indexed provider |

`voyager switch` accepts **only** the three launch targets and refuses any other
name with exit code 2. Every indexed provider is still a `--to` target of
`voyager continue <id> --to <agent>` and `voyager handoff <id> --to <agent>`. For
a target without a launch path the bundle is written, the pending attach is
recorded, the WorkThread lease is released at once, and the output says there is
no launch path.

## Where each provider stands (implemented)

Every indexed provider is also WORKTHREAD-CAPABLE, and every indexed provider is
AUTO-ATTACH-CAPABLE through scan adoption: the pending-attach code does not look
at the provider, it looks for the session a handoff launched (same provider, same
repo or cwd, started after the handoff, not yet attached). What differs is the
startup hook, which can attach a session *before* any handoff.

| Provider | Indexed | Bundle source | Delivery | Startup hook | Native resume | Transcript writer |
|---|---|---|---|---|---|---|
| Claude Code | yes | yes | launch | `~/.claude/settings.json`, registered by `voyager integrate install claude` | `claude --resume` | no |
| Codex | yes — terminal UI, VS Code, Desktop, `codex exec` | yes | launch | `~/.codex/hooks.json`, registered by `voyager integrate install codex`; **Codex CLI only** | terminal-UI sessions only: `codex resume` | yes, opt-in (`--mode transcript`) |
| Grok CLI | yes | yes | launch | `~/.grok/hooks/voyager.json` (records the attach) plus a launcher shim that writes the rules file — the context arrives only when Grok is started through `~/.voyager/bin`; both registered by `voyager integrate install grok` | `grok -r` | yes, opt-in |
| ZCode | yes | yes | manual paste | handler exists; registered by hand in `~/.zcode/cli/config.json` | no — the adapter sets `can_resume = False` | no |
| DSH | yes | yes | plugin pull, or manual paste | none | no — no resume command Voyager can build | no |
| Cursor | yes | yes | manual paste | handler exists; registered by hand in `~/.cursor/hooks.json` | no | no |
| Kiro IDE | yes | yes | manual paste | handler exists; project-scoped `.kiro/hooks/` | no | no |
| Antigravity | yes — heuristic parsing | yes | manual paste | handler exists; registered by hand in `~/.gemini/config/hooks.json` | no | no |
| OpenCode | yes — read-only | yes | manual paste | none | no | no |
| WorkBuddy | yes — read-only | yes | manual paste | none | no | no |

"Handler exists" means the code that would handle the hook is in
`voyager/integrations/` and is covered by tests; it does not mean the provider
has been seen firing it. "Yes" in any column is a statement about code.

### Desktop host integration (v1.10.0 candidate, unpublished)

The table above describes the published `v1.9.0` core. The locally prepared
`v1.10.0` candidate adds minimal desktop host integration without changing the
six-rung ladder or promoting any desktop host to rung 6:

| Desktop host | Candidate configuration | Delivery mode | Observed in isolated tests | Real host consumption |
|---|---|---|---|---|
| Codex Desktop | `voyager integrate install/status/remove codex`, shared-directory bind guard, eight-state `desktop_diagnosis` | hook + on-demand MCP-assisted fallback | project identity, no cross-project leak, fallback, ambiguous threads | `NOT VERIFIED` |
| WorkBuddy Desktop | `voyager integrate install/status/remove workbuddy`, `mcp.json` + `voyager-continuity` Skill | rung 4 `MCP_ASSISTED` (`zero_touch=False`, `auto_attach=False`) | config install/verify/remove, explicit `thread_id`, non-guessing attach | `NOT VERIFIED` |
| Antigravity | legacy `PreInvocation` preserved, current `voyager.SessionStart + PreInvocation` | native `PreInvocation` hook | Full/Delta, no-change no-repeat, atomic rollback, hard-termination Full recovery | `NOT VERIFIED` |

`CONTEXT_EMITTED` (protocol stdout written) is not a host ACK and does not
establish rung 6. See [DESKTOP_HOSTS.md](DESKTOP_HOSTS.md) for commands and
natural acceptance steps.

### DSH, stated precisely

DSH is INDEXED, WORKTHREAD-CAPABLE, BUNDLE-CAPABLE and TARGET-DELIVERABLE (plugin
pull or manual paste). It has **no startup hook and no native resume**:

- `voyager switch dsh` is refused — DSH is not a launch target.
- `voyager continue <id> --to dsh` writes the bundle and records the pending
  attach; the next scan adopts the new DSH session into the WorkThread.
- There is no zero-touch DSH startup injection. A new DSH session must first
  call `sessionflow_current_work` (or `sessionflow_continue` with an explicit
  id) before its next action can be said to have used the context.
- `voyager resume <id>` refuses a DSH session. `dsh --resume` needs a `--profile`
  that a session does not record, so Voyager builds no command.

## Native resume is per session

A provider tick means *some* sessions of that provider are resumable, never all
of them. The answer is computed when you ask (`continuity.concrete_resume`) and
never trusted from an older index row:

| Refusal | Meaning |
|---|---|
| `source_missing` | the session's source file is gone; history is retained, nothing is resumed |
| `surface` | the session's producer cannot be resumed — for Codex, anything but the terminal UI (VS Code, Desktop, `codex exec`, guardian sub-agents) |
| `unsupported` | the provider has no resume command Voyager can build |

No native resume has been exercised end to end on any provider. Every resume
tick in the README is `NOT VERIFIED`; see
[verification-matrix.md](verification-matrix.md).

## What has been observed

Nothing in the implemented table above is a claim that something was seen
working. Two sources answer that, and they can legitimately differ:

1. **Dated written records** — [DOGFOOD.md](DOGFOOD.md),
   [verification-matrix.md](verification-matrix.md). A record of one run on one
   date: Claude Code 2026-09-24, Grok 2026-09-25, Codex CLI 2026-09-28.
2. **`voyager verify <provider>`** — the *declared*, *observed* and *effective*
   state on the machine you are on. The observed state is derived only from the
   append-only `verification_events` table, and it can be lower than the record:
   an observation made before the table existed is not in it, and a hook that
   fired without a recorded emission does not count.

Neither source can lift a claim above what the code declares, and
`voyager verify` cannot manufacture the evidence it reports.

As of 2026-12-12, on the project's verification machine: Claude Code `UNIT_VERIFIED`
(five chains, none with a recorded emission), Codex CLI `LIVE_VERIFIED`, Grok
`LIVE_VERIFIED`, ZCode `UNIT_VERIFIED` effective with one complete provider-fired
chain observed, Antigravity `UNIT_VERIFIED` (the hook fired many times; no chain
records an emission), and no chains for Cursor, Kiro or DSH. Readings for
Claude, Antigravity, Cursor and Kiro are not comparable across R30.1: that round
fixed the evidence wiring in their handlers.

## How this relates to the other classifications

[CONCEPT_MODEL.md](CONCEPT_MODEL.md) owns the enumerations; this page does not
add one.

| Classification | Question | Defined in |
|---|---|---|
| Capability level (this page) | what can sessionFlow do with this agent? | the six rungs above |
| Verification level | how strongly is one capability claim supported? | `voyager/capability_matrix.py` — `NOT_FOUND_IN_CURRENT_AUDIT` … `ZERO_TOUCH_LIVE_VERIFIED`, per dimension, read through `voyager verify` |
| Integration surface | how does sessionFlow get invoked inside an agent? | `voyager/integrations/capabilities.py::ZeroTouchLevel` |

The integration-surface enum belongs to a per-machine detector whose values have
gone stale before. No user-facing module reads it
(`tests/test_capability_consistency.py`); it is not a source of capability
truth.

## Writing rule

Name the level. "DSH is indexed and bundle-deliverable; it has no startup hook
and no native resume" is a checkable sentence. "DSH is supported" and "DSH is
unsupported" are both wrong: the first claims rungs DSH does not have, the
second denies the three it does.

Where existing help text still says "supported" (for example `voyager scan
--help`), read it as INDEXED and nothing more.
