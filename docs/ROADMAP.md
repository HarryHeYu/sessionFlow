# Roadmap: product delivery, desktop hosts, and long-term use

> sessionFlow compiles scattered local agent histories into the context the next
> agent actually needs. This roadmap is organised by **what users can install,
> use and maintain** — not by internal engineering rounds.

**Published release (installable today):** Core `v1.10.0` / Plugin `v1.5.0` /
Bridge schema `1`. Install pins in this repository name the immutable `v1.10.0`
tag. See [Maintenance Guide](MAINTENANCE.md) for the compatibility matrix and
[Canonical verification matrix](verification-matrix.md) for the exact evidence
boundary of every claim. Desktop integration behaviour has been verified with
deterministic isolated tests and synthetic provider histories only; real host
consumption is `NOT VERIFIED — REAL PROVIDER EXECUTION PROHIBITED`. The v1.9.0
tag remains the previous published release.

**Prepared candidate (unpublished):** Core `v1.11.0` / Plugin `v1.5.0` /
Bridge schema `1`. It adds read-only project discovery, shared timeline with
cursor pagination and stable event identity, WorkBuddy MCP configuration
correctness, read-only SQLite handle lifecycle fixes, history-fidelity and
injected-record isolation, additive Bridge ops, and the **experimental**
OpenCode official native import (real CLI verified only; GUI/TUI, click,
model consumption and new-history reflow are `NOT VERIFIED`). The Chinese
VS Code panel and Dashboard are optional auxiliary surfaces. Codex
`thread/inject_items` is a source-level candidate only and is not implemented.
Published install pins stay on `v1.10.0` until the candidate is approved and
tagged. See [releases/v1.11.0.md](releases/v1.11.0.md).

The historical engineering phase record is preserved as an archive:
[legacy continuity-engine roadmap](archive/roadmap-legacy-continuity-engine.md)
([中文](archive/roadmap-legacy-continuity-engine.zh-CN.md)). It is history,
not the active plan.

---

## 1. What v1.9.0 delivers today

These capabilities are **published and installable**:

- Local-first index over ten agent formats (Codex, Claude Code, DSH, Grok CLI,
  ZCode, Cursor, Kiro, Antigravity, OpenCode, WorkBuddy), with provider files
  opened read-only.
- WorkThreads, checkpoints, structured current task state, Full and Delta
  continuation, goal-conditioned ranking and context budgets.
- CLI, MCP server, stdio API, DSH plugin (seven `sessionflow_*` tools) and VS Code
  surface over one compiler.
- Native `SessionStart` hooks for Claude Code, Codex CLI and Grok CLI; dated
  historical zero-touch runs exist for those CLI surfaces only.
- Evidence Verify, storage diagnostics, safe backup, watcher advisory lock and
  ambiguous-thread refusal (no default continuation when a repo has multiple
  active threads).

**What v1.9.0 does not do:** it does not provide a verified zero-touch desktop
journey for Codex Desktop, WorkBuddy Desktop or Antigravity. Selecting a desktop
app and expecting the previous agent's work to appear automatically is not a
supported v1.9.0 promise.

---

## 2. The v1.10.0 candidate — desktop host integration

The v1.10.0 candidate does not add a new underlying architecture, a new
provider, or a new Bridge schema. It makes the **existing** Core engine reachable
from the three desktop hosts people actually open, and hardens delivery where
an interrupted hook could otherwise lose context. Store schema gains an
**additive** migration (project identity tables and `threads.project_id` /
`origin`); Plugin v1.5.0 remains the compatible companion.

| Host | What the candidate changes | Access mode | Real host consumption |
|---|---|---|---|
| **Codex Desktop** | Shared-directory bind guard (`validate_bindable_path`), eight-state read-only `diagnose()` via `integrate status`, on-demand MCP-assisted fallback in the managed skill block, `[L0 Thread State]` documented as a model hint rather than a delivery ACK | `SessionStart` hook + on-demand MCP fallback | `NOT VERIFIED` |
| **WorkBuddy Desktop** | Reversible MCP config generation (`$WORKBUDDY_CONFIG_DIR/mcp.json`) and `voyager-continuity` Skill, `integrate install/status/remove workbuddy`, explicit non-guessing session attach contract | `MCP_ASSISTED`, `zero_touch=False`, `auto_attach=False` | `NOT VERIFIED` |
| **Antigravity** | Legacy `PreInvocation` compatibility without duplicate registration or forced migration, `install/verify/remove` hardening, conditional atomic frontier rollback, recovery of an unconfirmed frontier after hard termination | Native `PreInvocation` hook (`SessionStart` / `PreInvocation`) | `NOT VERIFIED` |

**Honest boundary for all three:** the candidate can register configuration,
emit protocol-valid context, and recover a Full Context after an interrupted
delivery. Whether the desktop host actually consumed and used that context in a
live model turn is **not verified** in this repository. No zero-touch (L4) or
automatic new-work write-back (L5) desktop path is claimed. See
[Desktop host guide](DESKTOP_HOSTS.md) for commands, state interpretation and
natural acceptance steps.

### Delivery correctness fixes in the candidate

- **Concurrent hook safety:** Antigravity receiver state uses a single
  `BEGIN IMMEDIATE` read-modify-write transaction; a failed hook can only roll
  back its own frontier and dedup stamp and cannot overwrite state already
  committed by another hook.
- **Hard termination recovery:** when the stdout hook process commits a frontier
  but dies before emitting protocol stdout, the next invocation clears the
  unconfirmed frontier and falls back to Full Context instead of permanently
  skipping the undelivered events. `prepared`, `emitted` and `consumed` remain
  distinct; no host ACK is fabricated.
- **Project identity safety:** a Codex Desktop project cannot be bound to a
  shared provider directory, workspace root, or `.workbuddy-ai` directory; only
  a concrete project leaf is bindable.

---

## 3. Mainlines

### A. Product delivery

1. **Keep the published tag reproducible.** `v1.10.0` remains the pinned install
   target until the v1.11.0 candidate is reviewed, tagged and published.
2. **Release v1.10.0 with Plugin v1.5.0 unchanged.** Bridge schema stays `1`;
   Store schema gains an additive migration (project identity tables and
   `threads.project_id` / `origin`). Plugin v1.5.0 remains functionally
   compatible with Core v1.10.0. Version bump is for desktop-facing capability
   and release clarity, not a protocol break.
3. **Single release gate.** Full regression, wheel/sdist build, isolated install,
   upgrade/rollback rehearsal, and release consistency checks before any tag is
   pushed. Tags are immutable; no remote operation happens without explicit
   authorization.
4. **Clear public copy.** README, Quickstart, Changelog, capability and
   verification matrices, Maintenance Guide, and desktop host guide separate
   what is published from what is candidate, and separate configuration success
   from verified host consumption.

### B. Desktop host integration

1. **Codex Desktop:** project binding safety, eight-state diagnosis, on-demand
   MCP fallback without restoring unconditional first-turn queries.
2. **WorkBuddy Desktop:** installable, inspectable and reversible MCP + Skill
   configuration; explicit `thread_id` continuation and non-guessing
   `voyager_thread_attach`; no private database or UI injection.
3. **Antigravity:** legacy config preservation, no duplicate registration,
   atomic frontier handling, Unicode/surrogate safety, and Full Context recovery
   after interruption.
4. **Host-level truth:** treat stdout emission as `CONTEXT_EMITTED`, never as a
   host ACK. Add no ACK service, message queue or two-phase commit framework.

### C. Real usage and natural acceptance

1. **Natural acceptance steps for each desktop host** are documented in
   [DESKTOP_HOSTS.md](DESKTOP_HOSTS.md) so a user with real accounts can verify
   consumption without synthetic prompts from this repository.
2. **Three-host, two-project, two-thread journeys** are checked deterministically
   in isolated tests: correct project identity, correct WorkThread, no
   cross-project context leakage, Full/Delta, no-change no-repeat, hook-failure
   fallback, and new-session association.
3. **Use-driven prioritisation.** Real defects that appear in day-to-day desktop
   use take priority over speculative adapter expansion or new architecture.

### D. Long-term maintenance

1. **Keep the verification matrix authoritative.** No document may promote a
   UNIT or INTEGRATION result to LIVE VERIFIED; dated historical live evidence
   is never re-labelled as current verification.
2. **Provider format drift.** Synthetic fixtures and idempotent incremental
   scans remain the first line of defence when vendors change storage layouts.
3. **Privacy and safety.** Provider files stay read-only, no telemetry, no
   account, and continuation packages are treated as private. Shared-directory
   binding and ambiguous-thread refusal remain hard invariants.
4. **Maintainable release mechanics.** Compatibility matrix, release notes and
   the pinned-install consistency check stay in sync with every tag.

---

## 4. Verification discipline

| Evidence class | What it allows you to say |
|---|---|
| `UNIT` / `INTEGRATION` | Deterministic behaviour in isolated tests with synthetic provider histories and Mock Hosts. Not host consumption. |
| `INSTALL-ONLY` | Config or artifact installed and read back. Not host activation or model use. |
| `LIVE-HISTORICAL` | A dated real run on one machine; never a property of every install. |
| `NOT VERIFIED` | No sufficient evidence. Implementation existence and unit tests do not promote it. |

The v1.10.0 candidate's desktop work is `UNIT` + `INTEGRATION` only. See
[verification-matrix.md](verification-matrix.md) for every provider and
[DESKTOP_HOSTS.md](DESKTOP_HOSTS.md) for the three desktop hosts specifically.

---

## 5. Explicit non-goals for this cycle

- No new provider, no Core architecture rewrite, no Bridge schema change.
- No private database or UI injection into any desktop host.
- No fabricated host ACK, ACK service, or message queue.
- No unconditional first-turn MCP query restored in Codex.
- No guessing a provider session ID from cwd or recency.
- No real host/model execution, no push, merge, tag or release without explicit
  authorization.
