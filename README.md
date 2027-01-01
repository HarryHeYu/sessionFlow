# sessionFlow 🧭

[![tests](https://github.com/HarryHeYu/sessionFlow/actions/workflows/test.yml/badge.svg)](https://github.com/HarryHeYu/sessionFlow/actions/workflows/test.yml)
[![release](https://img.shields.io/github/v/release/HarryHeYu/sessionFlow)](https://github.com/HarryHeYu/sessionFlow/releases)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](https://github.com/HarryHeYu/sessionFlow/blob/main/LICENSE)

**Continue work across AI coding agents without losing what happened before.**

sessionFlow is a local-first index and continuity layer over the session history your coding agents already write to disk. It is **not a memory database** and **not a cloud service**. It is also more than session search: it compiles what happened before — goal, files touched, commands run, failed attempts and open items — into context the next agent can read and check.

sessionFlow itself works on local files: no account, no cloud service and no telemetry. The AI agent you choose to launch may still make its own provider calls.

(The CLI command is `voyager`; the GitHub project is sessionFlow. This repo is **not** DSH-only — the [DSH plugin](https://github.com/HarryHeYu/dsh-sessionflow) is one client of it, and the core is a general-purpose local tool.)

## The problem

You got halfway through a task in Codex, then switched to Claude Code, DSH or another agent. The next agent cannot see:

- what goal you were pursuing;
- which files were changed and why;
- which commands and tests were already run;
- which approaches were tried and rejected;
- what remained unfinished.

Re-explaining all of that costs time. Starting over repeats work. Plain session search can find the old transcript, but it does not turn scattered sessions into a continuation the next agent can act on.

## What sessionFlow does

- **Indexes local coding-agent sessions** from adapters such as Codex, Claude Code, DSH, Grok, ZCode, Cursor, Kiro, Antigravity, OpenCode and WorkBuddy.
- **Groups related work into WorkThreads**, so several sessions and agents become one project history.
- **Compiles continuation context** with provenance: each claim names the event it came from.
- **Lets another agent continue** through a context package or bundle, instead of making you retype the state of the work.

```mermaid
flowchart LR
  C["Codex"] --> A["Adapters"]
  CL["Claude Code"] --> A
  D["DSH"] --> A
  G["Grok / ZCode / Cursor / Kiro / Antigravity / OpenCode / WorkBuddy"] --> A
  A --> I[("Local SQLite index")]
  I --> W["WorkThread"]
  W --> B["Continuation bundle"]
  B --> N["Next agent"]
  U["CLI / MCP / DSH plugin / VS Code surface"] -. reads .-> I
```

## Strongest proof

In a small controlled 3-task benchmark where critical requirements existed only in prior agent sessions, control agents completed 0/3 tasks; agents given sessionFlow continuation completed 2/3.

Small internal sample; not statistically significant.

See the [causal continuity protocol](docs/causal-continuity-benchmark.md) and the [canonical verification matrix](docs/verification-matrix.md) for exactly what was and was not verified.

## 3–5 minute demo

- `voyager demo` seeds a synthetic index; no real agent history or credential is needed.
- The [public continuity proof demo](examples/continuity-proof/) shows the same idea with a clean fixture: the hidden requirement exists only in a prior session, and a deterministic verifier checks both the control and sessionFlow conditions.
- Full commands are in the [quick start](#quick-start) and [5-minute walkthrough](docs/QUICKSTART.md).
- The shortest safe path is [Try sessionFlow in five minutes](docs/TRY-SESSIONFLOW.md).

| Start here | |
|---|---|
| **Install** | `pipx install "sessionflow[all] @ git+https://github.com/HarryHeYu/sessionFlow.git@v1.11.0"` — [details](#install) |
| **Current release** | [v1.11.0](https://github.com/HarryHeYu/sessionFlow/releases/tag/v1.11.0) · Python ≥ 3.10 · Windows / macOS / Linux |
| **Verification truth** | [Canonical verification matrix](docs/verification-matrix.md) separates UNIT, INTEGRATION, historical live, R16/R17-only, BLOCKED and NOT VERIFIED claims. |
| **Maintaining it** | [Known issues, compatibility matrix, release checklist](docs/MAINTENANCE.md) |
| **Try / feedback** | [5-minute path](docs/TRY-SESSIONFLOW.md) · [issue forms](https://github.com/HarryHeYu/sessionFlow/issues/new/choose) |

> **Current release:** Core 1.11.0 is published as tag `v1.11.0` with wheel and sdist assets. The pins above install that immutable tag. Work still in development lives on `main` or a candidate branch and is never represented here as the published release.

## Verification boundary

- **Cross-agent continuation:** LIVE VERIFIED in real Core CLI and WorkBuddy A→B/C runs (`LIVE-R16`), with historical DSH fixture runs (`LIVE-HISTORICAL`).
- **Native Resume:** NOT VERIFIED end to end. The commands exist; authenticated provider runs were not performed here.
- **VS Code:** package and isolated install verified (`LIVE-R16` / `INSTALL-ONLY`); full GUI activation and one-click-switch E2E are NOT VERIFIED.
- **All provider adapters:** indexed adapters are not equally live-verified. Check the [verification matrix](docs/verification-matrix.md) before making a provider-specific claim.

## Desktop host integration — v1.10.0

Desktop host integration landed in `v1.10.0`; the published `v1.11.0`
install above still does **not** provide a verified
zero-touch desktop journey. It adds minimal desktop host integration for three
hosts:

| Host | Integration | Mode |
|---|---|---|
| Codex Desktop | shared-directory bind guard, eight-state `voyager integrate status codex --json` diagnosis, on-demand MCP-assisted fallback | hook + on-demand MCP |
| WorkBuddy Desktop | reversible `mcp.json` + Skill installation (`voyager integrate install workbuddy`) | `MCP_ASSISTED`, no session-start hook |
| Antigravity | legacy `PreInvocation` compatibility, atomic frontier rollback, Full Context recovery after hard termination | native `PreInvocation` hook |

All three are verified with deterministic isolated tests and synthetic provider
histories only. **Real host consumption is
`NOT VERIFIED — REAL PROVIDER EXECUTION PROHIBITED`**; no L4 zero-touch or L5
automatic write-back desktop path is claimed. Commands, state vocabulary and
natural acceptance steps are in [docs/DESKTOP_HOSTS.md](docs/DESKTOP_HOSTS.md)
([中文](docs/DESKTOP_HOSTS.zh-CN.md)); the product-oriented plan is in
[docs/ROADMAP.md](docs/ROADMAP.md).

## Shared history — v1.11.0

The published `v1.11.0` release adds:

| Area | What v1.11.0 adds | Boundary |
|---|---|---|
| Project discovery | read-only `voyager_projects` across indexed providers | no Project/WorkThread creation, no history body, no auto-injection |
| Shared timeline | one WorkThread's original events across agents, switch boundaries, cursor pagination, stable event identity | read-only projection; duplicate `seq` preserved and labelled |
| WorkBuddy MCP | shared index path via `VOYAGER_DB`, idempotent UTF-8 Skill rewrite, config/protocol status split | no private DB, no UI injection |
| Storage and fidelity | read-only SQLite handle closed on every exit; injected records and import copies excluded from continuation; loss report counts unmapped events | import-copy dedupe is provenance-gated by the existing official-import record; unconfirmed sessions keep every turn |
| OpenCode native import | **experimental** official `session import` with export read-back, rollback and host-confirmed identity | real CLI verified only; GUI/TUI, click, model and reflow NOT VERIFIED |
| Bridge | additive `sidebar_*` and `native_host_*` ops | Bridge schema stays `1`; Plugin v1.5.0 compatible |

The Chinese VS Code shared-chat panel and Dashboard are **optional auxiliary
surfaces**, not the core continuation entry and not a replacement for native
host sidebars. `REAL_HOST_VERIFIED` remains `0` for every host and capability.
Codex `thread/inject_items` is a source-level candidate only and is **not**
implemented. Published install pins name the immutable `v1.11.0` tag. Details: [releases/v1.11.0.md](docs/releases/v1.11.0.md).

[中文说明](https://github.com/HarryHeYu/sessionFlow/blob/main/README.zh-CN.md)

## A day with sessionFlow

```
Morning    Codex implements the SQLite migration
Afternoon  Claude Code reviews the code
Evening    DSH keeps debugging the edge case

sessionFlow:
  find the previous reasoning   -> voyager search "sqlite migration"
  pick the work back up         -> voyager continue
  hand it to another agent      -> voyager switch codex
```

Every line there is a real command. `switch` can only *launch* `claude`, `codex`
and `grok`; DSH has no launch path and no startup hook, so the evening step is
`voyager continue <id> --to dsh`, which writes the continuation bundle for DSH
to read. [Capability levels](docs/CAPABILITY_LEVELS.md) says exactly what each
agent can do.

sessionFlow itself does not upload session files: it reads the session files your
agents already wrote, normalizes them into one SQLite index you can search,
continue from, hand off to another agent, or query straight from inside an
agent over MCP / the DSH plugin.

![Voyager architecture: multiple agents, multiple storage formats, one index](https://raw.githubusercontent.com/HarryHeYu/sessionFlow/main/docs/screenshots/architecture.png)

Agents keep their session data in different formats; Voyager normalizes them into one
SQLite index you can search, continue from, hand off to another agent, or query
straight from inside an agent over MCP.

![Voyager in action](https://raw.githubusercontent.com/HarryHeYu/sessionFlow/main/docs/screenshots/usage.png)

```
$ voyager list
ID                                    PROV   UPDATED            MSG TOOL  TITLE
a1b2c3d4-...                          zcode  2026-09-13 01:13   162  206  重构存储引擎的写入路径
9f8e7d6c-...                          codex  2026-07-06 22:52    76  168  修复多线程下载器的竞态条件
5e4d3c2b-...                          claude 2026-07-17 12:46    89   70  分析数据集结构并设计评测脚本
```

Use cases live in [docs/use-cases.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/use-cases.md) — lost context,
agent switching, engineering memory.

## Why

Every agent keeps its own history in its own format: Codex writes rollout
JSONL, Claude Code writes project JSONL plus a file-version chain, ZCode
uses SQLite, DSH compresses JSONL with zstd. You work across all of them —
Voyager makes that history *one* thing you can query.

- **Cross-agent timeline per repo** — what did all your agents do to this
  project, and when?
- **Full-text search everywhere** — find the session where someone ran
  that one command or touched that one file (CJK substring search works).
- **Real exports** — human-readable Markdown, or lossless JSON with both
  the normalized and the raw events.
- **Native resume commands** — Voyager reports the platform's resume command. End-to-end native resume is **NOT VERIFIED**; see the [verification matrix](docs/verification-matrix.md).

## Install

```sh
# isolated CLI install — no virtualenv juggling (recommended)
pipx install "sessionflow[all] @ git+https://github.com/HarryHeYu/sessionFlow.git@v1.11.0"

# or with pip (user-level); `python -m pip` on Windows, where `pip` may not be on PATH
python -m pip install "sessionflow[all] @ git+https://github.com/HarryHeYu/sessionFlow.git@v1.11.0"
```

**Voyager is not yet published on PyPI.** The `voyager` name there belongs to an
unrelated nearest-neighbour search library, so a bare `pip install voyager`
installs the wrong project — always use the `@ git+…` form above. The selected
PyPI distribution name is `sessionflow`; see the
[distribution contract](docs/distribution.md). The maintained install command
changes only after the production package has been verified.

The `@v1.11.0` pins the currently published release tag, which is what makes a
reinstall reproducible and is what the released DSH plugin recommends. Drop the
`@v1.11.0` to follow `main` (which may carry unpublished changes) instead. Check the
installed version with:

```sh
voyager --version        # must print 1.11.0
```

> **Upgrading from v1.2.0 (or v1.1.0) needs no migration.** Your index is read as-is: no
> rows change, and the only difference is one index the new version adds for its
> own speed. Rolling back is safe because nothing was migrated — v1.1.0 reads
> the same database and ignores the extra index.

> **Core 1.11.0 is the current published release.** It adds read-only project
> discovery, shared history with cursor pagination and stable event identity,
> provenance-gated import-copy isolation and the **experimental** OpenCode
> official native import (real CLI verified only; GUI/TUI, model consumption
> and reflow are NOT VERIFIED). Store schema has **no destructive migration**
> and Bridge schema remains `1`; Plugin v1.5.0 remains functionally
> compatible. The change list is under `[1.11.0]` in `CHANGELOG.md` and
> `docs/releases/v1.11.0.md`. See [Upgrade and rollback
> limits](docs/QUICKSTART.md#upgrade-and-rollback-limits) before upgrading
> from v1.10.0; do not mix old and new Writers on one database.

`[all]` = DSH support (`zstandard`) + MCP server (`mcp`). The two are
optional and only needed for those features:

```sh
pip install "sessionflow @ git+https://github.com/HarryHeYu/sessionFlow.git@v1.11.0"          # core
pip install "sessionflow[dsh] @ git+https://github.com/HarryHeYu/sessionFlow.git@v1.11.0"     # + DSH
pip install "sessionflow[mcp] @ git+https://github.com/HarryHeYu/sessionFlow.git@v1.11.0"     # + MCP server
```

Working on Voyager itself:

```sh
git clone https://github.com/HarryHeYu/sessionFlow && cd sessionFlow
pip install -e ".[all,dev]"    # editable + extras + pytest
python -m pytest tests/ -q     # 1467 passed, 8 skipped (measured at v1.5.0)
```

Python ≥ 3.10. Windows / macOS / Linux. If `voyager` is not on your PATH,
run it as `python -m voyager.cli`.

## Checking what a handoff claims

A continuation bundle does not just summarise what an agent said — every tool
observation and every assistant claim carries a reference to the event it came
from:

```
- `pytest -q`  # exit 1 · seq 2 · #cbd4d070
All 42 tests pass. · seq 3 · #c5009a39
```

`voyager show` prints the same pointer on every line, so you can go from a claim
to the message behind it. And you can check whether that pointer still lands on
the same content:

```sh
voyager evidence verify codex:01ab… 3 c5009a39
```

It answers with one of five states and a matching exit code, so a script can
branch on it:

| State | Exit | What it means |
|---|---|---|
| `MATCH` | 0 | the event at that position is the one the reference was made from |
| `MISMATCH` | 1 | something else is there now — the transcript changed under the reference |
| `NOT_FOUND` | 2 | no event at that position (or no such session) |
| `UNVERIFIABLE` | 3 | the reference carried no digest, so only the position could be checked |
| `INVALID_REFERENCE` | 4 | the reference is malformed — e.g. a digest that is not 8 hex characters |

`--json` gives the same thing machine-readable. `voyager evidence verify --help`
prints these five states with their exit codes, and
[the walkthrough](docs/QUICKSTART.md) has one runnable example per state on the
synthetic demo index.

**What `MATCH` means, and what it does not.** It means the indexed event is the
one the reference was made from. It does **not** mean the claim is true — nothing
here decides that — and it is not a signature: the fingerprint is eight hex
characters, and anyone who rewrites a transcript can recompute it. The source
check compares `mtime` and `size`, which is not byte equality. Both limits are
stated in the command's own output, on every path.

## Feedback and adoption

Use the [issue chooser](https://github.com/HarryHeYu/sessionFlow/issues/new/choose) for bugs, provider compatibility, continuation quality or feature requests. Please redact real session text and private paths. Adoption is measured without telemetry; see [docs/ADOPTION.md](docs/ADOPTION.md).

## Quick Start

### Fast Demo — no agents needed (2 minutes)

`voyager demo` seeds a small **synthetic** index — four agents working one
"authentication flow" thread across a working day. No real agent, no real
data, nothing to install beyond sessionFlow itself:

```sh
voyager demo
voyager --db ~/.voyager/demo.db search "authentication"   # hits 2 agents
voyager --db ~/.voyager/demo.db search "JWT refresh token"
voyager --db ~/.voyager/demo.db show codex:demo-auth-01   # compiled session
```

`--db` is a global option: put it **before** the subcommand (`dashboard` and
`evidence` accept it only there).

The demo index (`~/.voyager/demo.db`) is separate from your real one — delete it
whenever you like. Two things in its output look like errors and are not: every
session is marked `[source missing]`, because the demo's events exist only in the
index and no transcript files were written to disk (real retained history gets
the same label after a provider rotates its files — still searchable, not
resumable); and `show` prints a `#seq/digest` pointer on each line, which is the
reference Evidence Verify checks. What that looks like:

![Search every AI coding conversation locally](https://raw.githubusercontent.com/HarryHeYu/sessionFlow/main/docs/assets/search.png)

![Understand how your coding decisions evolved](https://raw.githubusercontent.com/HarryHeYu/sessionFlow/main/docs/assets/timeline.png)

![Move context across agents](https://raw.githubusercontent.com/HarryHeYu/sessionFlow/main/docs/assets/continue.png)

All screenshots are generated from the synthetic demo
(`scripts/make_screenshots.py`) — no real user data in this README.

### Real Usage — your own agents (5 minutes)

**Before the first scan.** `voyager scan` opens the session files your agents
already wrote to disk (`~/.codex`, `~/.claude`, …) and builds a local index at
`~/.voyager/index.db`. Nothing is uploaded and the provider files are opened
read-only — but that history can contain source code, prompts, command output and
file contents. The dashboard and every continuation package are generated **from
that index**, so they inherit it: treat `dashboard.html`, `handoff-*.md` and
`~/.voyager/bundles/` as private and do not paste them into issues or chats.

Start with one agent rather than all of them:

```sh
voyager scan --platform codex    # codex | claude | zcode | dsh | opencode, comma-separated
```

Once at least one of your agents has session history on this machine:

```sh
voyager scan                # discover + index every supported agent
voyager list                # all sessions, newest first
voyager list --repo myproj  # sessions for one repo
voyager show <id>           # full message / tool-call timeline
voyager search "tensorboard"
voyager repo E:/code/myproj # cross-agent timeline for a repository
```

`voyager scan` walks every supported agent's local storage and builds the
index at `~/.voyager/index.db`; it is incremental and only re-reads what
changed. The application home and index path can be moved with `VOYAGER_HOME`
and `VOYAGER_DB`; provider source directories are never redirected. See
[storage operations](docs/STORAGE_OPERATIONS.md) for path precedence, safe
backup/restore, read-only diagnostics and watcher semantics. To keep the index
current with zero manual steps, run a watcher in the background (OS autostart,
or your own launcher script — voyager does not install one for you), polling
every 5 minutes:

```sh
voyager watch --interval 300    # re-scan every 5 minutes, forever

voyager export <id> --format md   # or --format json (includes raw events)
voyager resume <id>         # native resume, for sessions that really support it
voyager handoff <id> --to codex   # context package for another agent
voyager continue            # one command to pick your latest work back up
voyager thread list         # WorkThreads: task-centric session groups
voyager switch codex        # switch the active thread to claude, codex or grok
voyager skill install       # teach other agents about voyager
voyager brief               # 48h digest of what every agent is doing
voyager files <id>          # files the session touched
voyager diff <id>           # Claude sessions: rebuilt before/after diffs
voyager stats               # index statistics
```

**Cross-agent handoff** is **work continuation**, not session migration
(the other agent cannot inherit hidden tool state or cached reasoning).
`voyager handoff <id> --to codex` extracts the session into a Context
Package (goal, instructions, files touched, commands, errors, where the
work stopped) and shows the launch command; add `--launch` to start it.
The target is told to read the package file and continue — works for
`claude`, `codex` and `grok`; other targets get the file to paste.
Same-provider pickup still uses native resume (`codex resume`, …).

**Launch targets are exactly three.** `voyager switch` accepts `claude`, `codex`
and `grok` and refuses any other agent by name, because only those three can be
started with a "read this file and continue" prompt. Every indexed agent can
still be the *target* of `voyager continue <id> --to <agent>` or
`voyager handoff <id> --to <agent>`: Voyager writes the bundle, records the
pending attach and prints the path — and says plainly that there is no launch
path, so the bundle has to be pasted into that agent by hand.

**One command to continue**: `voyager continue` picks your newest session
and does the right thing — native resume where the session really supports it
(Claude Code, Grok CLI, and Codex terminal sessions), an automatic handoff
package for the rest. It is a write, not a read: it refreshes the
index first (an incremental scan of your provider directories), takes the
WorkThread lease while it works, and produces a file — `--no-launch` prints the
command instead of starting it, and `-o` decides where the package goes.
`voyager continue --repo myproj
--launch` goes straight back into a specific project; multi-session
synthesis (`voyager merge A B C`) groups the work into a **WorkThread**
and cross-agent switch is one command (`voyager switch codex` — lease
aware, see [docs/ROADMAP.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/ROADMAP.md)).

**See before you run it**: `--plan` on `switch`, `continue` and `handoff` is a
read-only preview of the same decision — which action will be taken and why,
what will be written, whether a provider's own session store would be touched.
The plan never selects one transport and executes another: its
`effective_action` is what execution does.

`switch`, `continue`, `handoff` and `merge` are four spellings of **one
engine** (`continuity.handoff_thread` — see
[docs/DECISIONS.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/DECISIONS.md) D14), so they cannot drift apart. When
the work sits in a WorkThread, all four take the single-writer lease, prefer
the native resume, record the pending attach that lets the next `scan` adopt
the target agent's new session, and warn — never stash — on a dirty tree.
`handoff` is the export spelling: `--to` names the agent that will *read* the
package, so it always compiles one. `--steal` takes over a live lease
explicitly; without it a second agent is refused by name.

**Goal-conditioned & budgeted**: add `--goal "finish adapter tests"` to
rank the evidence, and `--budget compact|balanced|full|Nk` to cap the
bundle size (estimate printed). Without `--goal`/`--budget` the output is
unchanged.

**Transcript mode (opt-in, experimental)**: `voyager switch codex --mode
transcript` writes a NEW native session containing a flattened
user/assistant transcript (tools/state dropped) so the target resumes
natively. Only codex/grok pass the resume gate today (claude timed out,
dsh unverified) — the default remains the Continuation Bundle, and the
transcript is never chosen for you: it runs only when you ask for it with
`--mode transcript` or `--strategy transcript`. This is
work continuation, not session teleportation: hidden tool state and
provider runtime state never move.

**Everyday flow** — `brief` to see what's moving, `export` to read one
session in full (a 2,915-message DSH session → a 20 MB Markdown file),
`continue` or `handoff` to pick it back up. Full recipes in
[docs/WORKFLOWS.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/WORKFLOWS.md).

Session ids are matched by prefix; if a prefix is ambiguous Voyager lists
the candidates and exits. `resume` runs the native agent's own command
(e.g. `codex resume <id>`); providers without a CLI resume path say so
explicitly instead of pretending. So does a session whose answer is no:
the decision is made per session, when you ask — a session whose source
file is gone, or whose surface does not support resume (for Codex: anything
but the terminal UI), is refused with the reason, however an older index
labelled it.

## Startup Continuity — product status

**Core functionality**: implemented and covered by tests; which agents get it
without doing anything is listed below.  
**Runtime auto-trigger**: Claude Code, Grok CLI and Codex CLI have native `SessionStart` hooks, and Voyager registers them. Claude Code firing its hook is **live-verified as of 2026-09-24**, Grok as of 2026-09-25, and **Codex CLI as of 2026-09-28**: a normally launched Codex CLI session in the same repo received the `tiered-v1` context before its first turn and continued the current WorkThread on a bare `继续`. This is surface-scoped; IDE, Desktop, Remote, Cloud and ordinary ChatGPT Chat are not covered by that run.

The `startup_continuity()` function correctly discovers WorkThreads, auto-attaches sessions, and compiles continuation context. What varies per provider is whether a session start can reach that function *without the user doing anything*.

**Provider classification**:

Codex CLI is now on the native-hook path: `voyager integrate install codex` writes
`~/.codex/hooks.json`, and the fail-open handler emits the shared
`hookSpecificOutput.additionalContext` envelope with `tiered-v1` context before
the first turn. Its handler, identity propagation, and idempotent lifecycle
are covered by integration tests, and a live provider firing is **verified**
(2026-09-28): hook delivery, native auto-attach, and zero-touch continuation.

**Codex CLI zero-touch continuity — live-verified 2026-09-28 (Codex CLI surface only)**:

| Capability | Status |
|---|---|
| native SessionStart hook | PASS |
| tiered-v1 context delivery | PASS |
| zero-touch cross-agent continuity | PASS |
| native auto-attach | PASS |

That table is **one run on one machine**, written down that day. It predates
the evidence table, so `voyager verify codex` cannot show it; what that command
derives for Codex on your machine is the current answer, and no zero-touch
Codex chain has been recorded since. Treat the PASS rows as a dated
observation, not as a property of every install.

Open Codex CLI normally in the same repo and type nothing but `继续`: it continues
the current WorkThread without calling `voyager_startup`, `voyager_continue`,
or any retrieval command.

**Boundary**: this is **semantic continuity**, not native transcript
teleportation. The provider still starts a new native conversation; Voyager
supplies the goal, the recent real work and the repository state — not a replay
of the previous session's hidden tool state.

| Provider | Skill | MCP | Status                | What it means                          |
|----------|-------|-----|-----------------------|----------------------------------------|
| Claude   | Y     | R   | `H` — hook registered | Native `SessionStart` hook installed; the provider **has** been observed firing it live (2026-09-24). `H` is a static capability reading, not live evidence |
| Codex CLI | Y     | R   | `H` — hook registered | Native `SessionStart` hook installed; **Codex CLI** was observed firing it live (2026-09-28) and a bare `继续` continued the WorkThread with no Voyager command. Other Codex surfaces are not covered. |
| Grok CLI | Y     | N   | `H` — hook registered | Native `SessionStart` hook installed; the provider **has** been observed firing it live (2026-09-25). `H` is a static capability reading, not live evidence |
| DSH      | Y     | N   | `N` — no mechanism    | No startup hook and no native resume. Pull-only: `voyager continue --plan`, or the DSH plugin's tools |

> **Single source of truth.** The table below is published from
> `voyager/capability_matrix.py`, which is also what `voyager doctor` and
> `voyager integrate status --deep` read. Each cell is a *declared* capability
> capped by what this machine has actually observed, so the docs cannot claim a
> live verification the code never earned. Run `voyager doctor` to regenerate the
> machine's view of it.

### Search

```
voyager search <text> [--limit N] [--json]
    [--provider codex,claude]   [--repo SUBSTR]
    [--since 7d | 2026-09-30]   [--until ...]
    [--kind user,assistant,tool_call]   [--tool SUBSTR]   [--file SUBSTR]
    [--origin human,provider_bootstrap] [--human-only]
```

The text is always one quoted FTS5 phrase -- `pytest -q`, `a:b` and `"unbalanced`
are ordinary text to a human and operators to FTS5 -- so the query never has to be
escaped by hand. The filters are the structured half, and they only ever narrow
where to look: `--human-only` excludes turns a provider injected through the user
channel, `--since 7d` accepts relative days or a date, and combining them is a
conjunction. Chinese substring search works: 3+ character phrases go through
the trigram index, and 1-2 character phrases take a literal scan of the same
indexed text (milliseconds when they hit; a full scan of 469k events costs
~0.4 s when they do not, which is the only way to prove absence).

### WorkThread commands

```
voyager thread list|show|create|attach        # the basics
voyager thread activity <thread> [--json]     # who contributed what
voyager thread summarize <thread> [--json]    # one brief across every agent
voyager thread checkpoint <thread> [--decision D] [--constraint C] [--todo T]
voyager thread status <thread> [--json]       # current structured state
voyager thread checkpoint <create|list|show|update|export|restore>
voyager thread close|reopen|archive <thread>  # explicit lifecycle
voyager thread stale [--days N] [--json]      # active but idle
voyager continue --thread <thread> --delta    # checkpoint + new evidence
voyager switch <agent> --thread <thread> --delta
```

Save and inspect the current task state before handing work to another agent.
A checkpoint is explicit, immutable WorkThread state; the next bundle starts
from it instead of making the next agent re-read the whole history. With a
checkpoint present, `continue --delta`, `switch --delta` and `handoff --delta`
carry only current state plus canonical events after the checkpoint frontier.
Full mode remains the default; a legacy checkpoint or no checkpoint falls back
to full with an explicit reason. These capabilities ship in the published
v1.7.0 install.

A brief is a derivation over the canonical WorkThread -- deterministic, offline,
and independent of any model: the authoritative fields come from the thread
itself, the recent turns are grouped per agent and read oldest-first, and open
items exist only because a checkpoint recorded them. `reopen` warns when it would
leave two active threads for one repository, because ambiguity is a choice the
user makes, never something a timestamp settles.

#### When a repository has more than one active WorkThread

Nothing picks one for you. `voyager continue` and `voyager switch` print every
candidate and exit non-zero; `voyager status` reports `AMBIGUOUS`; the bridge
ops answer with `thread_ambiguous: true` and a `thread_candidates` list, and the
one they return is labelled a *default* rather than a decision. Name the thread
to proceed:

```
voyager continue --thread thr_xxxx     # or `voyager switch claude --thread ...`
voyager thread close <id>              # if one line of work is finished
```

Recency may suggest a default; it never establishes intent. A session that was
merely re-scanned must not be able to take the headline away from the session the
work was handed to, which is also why the bundle names the rule that chose it.

### Dashboard

```
voyager dashboard [--out PATH] [--repo R] [--json]
```

Renders **one self-contained HTML file** (default `~/.voyager/dashboard.html`):
projects, WorkThreads, the active thread and its agent members, recent activity
with a client-side filter, checkpoints, provider health and the open items. It is
an observation panel, not a chat client -- no server, no CDN, no network requests,
no JavaScript dependencies. Everything it shows comes from the same sources as
`voyager doctor` and `voyager thread summarize`, so the page cannot tell a
different story from the commands.

### Observability commands

```
voyager doctor [--json]              # is this installation healthy, and why not
voyager verify [provider] [--json]   # declared / observed / effective per provider
voyager integrate status --deep      # every capability dimension, with its evidence

voyager db check   [--json]          # read-only integrity diagnosis
voyager db storage [--json] [--deep] # read-only size/space diagnostics
voyager db backup  [--json]          # consistent snapshot via SQLite's backup API
voyager db repair  [--json]          # plan by default; --apply runs the safe steps
voyager db compact [--json]          # VACUUM (maintenance, deliberately not "repair")
```

`db repair` never runs `VACUUM` — that is `db compact`. `db repair` plans by default and
`--apply` is the authorisation; there is no confirmation bypass.

**Verification levels** — these are deliberately *not* the same claim:

| Level | Meaning |
|---|---|
| SUPPORTED | Voyager can read the provider's session data |
| CONFIGURED | the provider's native startup hook is registered on this machine |
| UNIT_VERIFIED | the handler and envelope are covered by tests, **and** a real payload was driven through it end to end |
| LIVE_VERIFIED | the provider itself was observed firing the hook |
| ZERO_TOUCH_LIVE_VERIFIED | that, **and** a bare `继续` continued the WorkThread with no Voyager command |

| Provider | Startup surface | Recorded live run (dated) |
|---|---|---|
| Claude Code | native `SessionStart` | **ZERO_TOUCH_LIVE_VERIFIED**, 2026-09-24 |
| Grok CLI | native `SessionStart` | **ZERO_TOUCH_LIVE_VERIFIED**, 2026-09-25 |
| Codex CLI | native `SessionStart` (`~/.codex/hooks.json`) | **ZERO_TOUCH_LIVE_VERIFIED** on Codex CLI, 2026-09-28 (one dated CLI run; the tiered-v1 developer message arrived before the first `继续`, and that turn made zero `voyager_*` calls). Not evidence for IDE, Desktop, Remote, Cloud or ChatGPT Chat |
| ZCode | native hooks (`~/.zcode/cli/config.json`, `hooks.events.SessionStart`) | none written up. Declared **UNIT_VERIFIED** — the handler is driven end to end with a real payload. The evidence table on the project's verification machine holds one complete provider-fired chain (2026-12-12): an observation, not a promoted declaration |
| Cursor | native hooks (`~/.cursor/hooks.json`, `sessionStart`) | none. Declared **UNIT_VERIFIED** — the provider has not been observed firing it |
| Kiro | native hooks (`SessionStart` / `AgentSpawn`, `.kiro/hooks/*.json`) | none. Declared **UNIT_VERIFIED** — hooks are project-scoped, so installing is a per-project choice |
| Antigravity | native hooks (`PreInvocation`, `~/.gemini/config/hooks.json`) | none. Declared **UNIT_VERIFIED** — injects only on the first invocation |
| DSH | none found — profiles/plugins/ACP only | not applicable. `voyager verify dsh` reports `NOT_FOUND_IN_CURRENT_AUDIT` for the startup surface: sessions are indexed, and work is handed over as a bundle |

A unit test is never reported as a live verification here: ZCode, Cursor, Kiro and
Antigravity are *configured* and their handlers are exercised against real
payloads, but until the provider has actually fired the hook they stay at
UNIT_VERIFIED.

**The table above is a dated record, not a reading of your machine.** The reading
is `voyager verify <provider>`, which prints the *declared*, *observed* and
*effective* state and can be lower than the record: the Claude Code run of
2026-09-24 predates the evidence table, so that table does not contain it, and a
hook that fired without a recorded emission does not count. Neither source can
lift a claim above what the code declares. The reconciliation as of 2026-12-12 is
in [docs/verification-matrix.md](docs/verification-matrix.md).

Legend: **Y** = installed, **R** = registered, **N** = unsupported, **A** = available/manual setup needed.

Startup status: **`Y`** = zero-touch verified live, **`H`** = native hook registered, **`A`** = startup-assisted, **`N`** = no hook. The letter is derived from **static capability and configuration only**.

Live verification is now a separate, persisted thing: `voyager verify` reports, per provider, the *declared* state (what the code supports), the *observed* state (what this machine has actually seen, derived from an append-only `verification_events` table) and the *effective* state (the weaker of the two). Observation can only lower a claim, never raise it above what the code supports, and `voyager verify` is strictly read-only — it cannot manufacture the evidence it reports. Run `voyager doctor` for the whole picture. Both Claude Code's trigger (2026-09-24) and Grok's (2026-09-25) *have* been observed live, and both still report `H`. Run `voyager integrate status` for the configuration answer on your machine.

### How native hooks work here

Claude Code reads `SessionStart` hooks from `~/.claude/settings.json`. Codex reads them from `~/.codex/hooks.json`. Voyager writes the documented nested shape for each provider and preserves unrelated hooks:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "startup",
        "hooks": [
          {"type": "command", "command": "\"<abs python>\" \"<abs>/claude_session_start.py\"", "timeout": 120}
        ]
      }
    ]
  }
}
```

`voyager integrate install claude` writes this for you (it is additive — your own hooks are preserved, and the file is backed up first). The installed command uses absolute paths, so it does not depend on the interpreter being on `PATH`.

For Codex, `voyager integrate install codex` registers an absolute `SessionStart` command in `~/.codex/hooks.json`. Codex passes its native `session_id` and `cwd` on stdin; Voyager responds with `hookSpecificOutput.additionalContext` using the shared `tiered-v1` continuation format. The hook is fail-open and never blocks a Codex session if the index is unavailable.

**Three things are verified.** The handler is verified end-to-end: it emits a protocol-valid payload, caps the injected context at 9,000 UTF-16 code units, spills the full bundle to `~/.voyager/context/`, and exits 0. The *registration* is verified: `voyager integrate status` reads the file back. And the **provider firing the hook is verified too** (2026-09-24) — the manual run below recorded a `SessionStart` whose `session_id` belongs to Claude Code itself, not the verifier's synthetic one:

```sh
claude --debug hooks --init-only     # expect: Found 1 hook matchers in settings
```

That line was observed on 2026-09-24, and the real `session_id` it carried then completed the whole chain: transcript discovered → indexed → pending row resolved → session attached to WorkThread `thr_0854d50b88`, with no Voyager command. What is **still** unproven is that the model actually *read and used* the injected context, and no provider prints `Y` — the CLI letter comes from static configuration, not from this observation. See [docs/DOGFOOD.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/DOGFOOD.md#live-verification-2026-09-24--done) for the evidence table.

### What works right now ✅

- `startup_continuity()` handles discovery, attach, staleness detection
- Auto-attach works when conditions are safe (exact repo match, single thread)
- Context compilation reuses existing ranker+budget+continuation pipeline
- A compiled context bundle is cached in the store and reused across session starts (5-minute TTL, invalidated by git changes or thread membership changes)
- Ambiguity protection: explicit error if multiple active threads
- Auto-registration creates config files for Codex/Claude (`voyager integrate install <provider>`), including the native Claude Code and Codex CLI hooks

### How to use today 🔧

Recommended workflows:

1. **Native hook (Claude Code)**: `voyager integrate install claude`, then restart Claude Code. No further action — if the hook fires, context is injected before your first turn.
2. **Explicit commands**: `voyager switch <agent>` (launches `claude`, `codex` or `grok`) or `voyager continue [id]`
3. **MCP-assisted**: in-agent tool call `voyager_startup(provider="codex", cwd="$PWD")`
4. **Skill guidance**: read `SKILL.md` in the agent's skill directory

**`A` (startup-assisted) means**: the runtime will not reach Voyager on its own, so you must invoke it via one of the workflows above. For Codex CLI this no longer applies once `voyager integrate install codex` has registered the native `SessionStart` hook (live-verified on Codex CLI, 2026-09-28): the hook reaches Voyager before the first turn, so `voyager_startup` is not needed and should not be called — startup context is the hook's job, and the skill is retrieval-only.

```sh
voyager integrate install claude   # skill + MCP + native SessionStart hook
voyager integrate install codex    # skill + MCP + native SessionStart hook
voyager integrate status           # per-provider truth, including whether the hook is registered
voyager integrate remove claude    # removes only Voyager's entries, leaves your hooks alone
```

See [docs/DOGFOOD.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/DOGFOOD.md) for the detailed verification procedure.

## Integration — teach agents about Voyager

Install the Skill file into known agent directories:

```sh
voyager skill install      # installs SKILL.md at ~/.{agent}/skills/voyager/SKILL.md
```

The Skill instructs agents when to use Voyager commands and when NOT to (never export full sessions).

To register Voyager as an MCP server so agents can query it with native tools:

```sh
voyager integrate install codex    # skill + MCP + native SessionStart hook (~/.codex/hooks.json)
voyager integrate install claude   # skill + MCP + native SessionStart hook (~/.claude/settings.json)
voyager integrate status           # per-provider truth, incl. whether the hook is registered
voyager integrate remove <provider>  # undo every step (skill + mcp + bootstrap + hook)
```

These commands now **auto-create** config files if they don't exist - no manual setup needed for first-time installation. Re-running is idempotent, and `install` merges rather than overwrites: your own hooks and settings are preserved, and the file is backed up before it is rewritten.

For verification of actual zero-touch startup behavior, see [docs/DOGFOOD.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/DOGFOOD.md) and [claude_continuity_verdict.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/archive/root-reports-2026-09/claude_continuity_verdict.md).

<a id="supported-platforms"></a>
## Platform adapters

"Has an adapter" is the *lowest* of the capability levels: it means the
agent's sessions are indexed and searchable. It says nothing about whether work
can be handed to that agent, whether it can be launched with a bundle, or
whether any of that has been observed working — those are separate levels, and
[docs/CAPABILITY_LEVELS.md](docs/CAPABILITY_LEVELS.md) names each agent's.

| Platform | Source | Messages | Tool calls | Shell exit | File diffs | Tokens | Resume |
|---|---|---|---|---|---|---|---|
| Codex (terminal UI / VS Code / Desktop) | rollout JSONL | ✅ | ✅ | ✅ | ❌ | ✅ | ⚠️ terminal-UI sessions only (`codex resume`) |
| Claude Code | project JSONL + file-history | ✅ | ✅ | ✅ | ✅ version chain | ✅ | ✅ `claude --resume` |
| ZCode | SQLite (`~/.zcode/cli/db`) | ✅ | ✅ | ✅ | ⚠️ file events (edits stay in raw) | ✅ usage tables | ❌ desktop only |
| DSH | zstd JSONL (`~/.dsh/sessions`) | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ no native resume |
| Grok CLI | `chat_history.jsonl` + `summary.json` | ✅ | ✅ | ❌ | ❌ | ❌ | ✅ `grok -r` |
| Cursor | `state.vscdb` (SQLite) | ✅ | ✅ | ❌ | ⚠️ in raw | ⚠️ | ❌ IDE only |
| Kiro IDE | workspace-session JSON | ✅ | ❌ not persisted | ❌ | ❌ | ❌ | ❌ IDE only |
| Antigravity | conversation SQLite (protobuf) | ⚠️ heuristic | ⚠️ heuristic | ⚠️ text | ⚠️ snapshots on disk | ❌ | ❌ IDE only |
| OpenCode | read-only SQLite (`~/.local/share/opencode`) | ✅ | ✅ | ⚠️ shell only | ❌ | ✅ session totals | ❌ read-only index |
| WorkBuddy | CodeBuddy-style JSONL (`~/.workbuddy-ai/projects`) | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ read-only index |

The **Resume** column names the command Voyager will run for that provider — it
says the command exists and is wired up, **not** that a resume has been observed
to work. No native resume has been exercised end to end on any provider, so
treat every `✅` there as `NOT VERIFIED` until the verification table above
carries a row saying otherwise. (The `*_continuity_verdict.md` files cover hook
injection, which is a different capability.)

Resume is also decided **per session**, never per provider. For Codex only a
session produced by the terminal UI is resumable; sessions from the VS Code
extension, Codex Desktop, `codex exec` and guardian sub-agent threads are
indexed but refused. For every provider a session whose source file is gone is
refused, whatever an older index row still says — the answer is re-derived each
time you ask, and `--json` output carries the reason as `resume_blocked`.

OpenCode is indexed **read-only** from its SQLite database, in all three shapes
it ships: `session_v2` with a `session_part` table (v2.2.x), `session_v2` with
the message content inline in `session_message.data` (v2.0.x), and the pre-v2
`session`/`message`/`part` layout. That gives you messages, tool calls and
results in `search`/`show`/`repo` and lets another agent continue from the
context — it is **not** native resume, and no resume command, startup hook or
transcript writer exists for it. All three shapes are covered by synthetic
fixtures (`tests/test_opencode.py`); discovery and message mapping were also
observed once on a real v2.0.29 install, recorded in
`docs/audits/2026-11-opencode-v20x-real-gate.md`. That is one install on one
platform, so native resume and cross-agent continuation stay unverified. Set
`VOYAGER_OPENCODE_DB` to point at a specific database.

WorkBuddy desktop conversations are indexed **read-only** from the JSONL files
under `~/.workbuddy-ai/projects/<project>/`. The adapter maps user/assistant
messages, reasoning, tool calls and results; it does not touch `workbuddy.db`,
does not write to WorkBuddy storage, and has no native resume, startup hook or
transcript writer. Only file structure, database tables and JSON key/value
types were inspected on a local install — no real conversation text was read —
and all mapping tests use synthetic fixtures. Set
`VOYAGER_WORKBUDDY_PROJECTS` to point at a specific projects directory. See
`docs/audits/2026-11-workbuddy-provider-recon.md`.

Cursor and Antigravity adapters are marked experimental: Cursor reads its
key-value store read-only and Antigravity decodes protobuf blobs
heuristically (no public schema). Full per-field availability matrix and
data-source paths for every tool are in [docs/RECON.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/RECON.md).

## DeepSeek Harness integration

DeepSeek Harness integration: <https://github.com/HarryHeYu/dsh-sessionflow>

[`dsh-sessionflow`](https://github.com/HarryHeYu/dsh-sessionflow) is a thin DSH
plugin that exposes search, current work, continuation, merge and evidence
verification as seven `sessionflow_*` tools, so a DSH agent can pick up work
from Codex, Claude Code, Grok and the rest without leaving the harness. Its
current release is **plugin v1.5.0**, tested against **core v1.11.0** over
**bridge schema 1** — the two repos are versioned independently, and the schema
is what actually binds them.

It is a *client* of this repo, not a second implementation: the core stays the
single source of truth, and the plugin talks to it over the stable JSON surface
(`voyager integration-info --json`, `voyager api`, `voyager merge --json`).

## Tests & CI

Adapters are the part of Voyager that breaks when a vendor ships a storage
change, so every platform has a regression test against a **synthetic**
fixture — no real session data, no agent installation needed:

```
tests/
├── fixtures/          # codex/claude/dsh/grok/kiro JSON+JSONL, zcode/cursor/antigravity SQL seeds
├── conftest.py        # builds tmp trees (incl. zstd + SQLite) and repoints adapters at them
├── test_codex.py  test_claude.py  test_zcode.py  test_dsh.py  test_grok.py
├── test_cursor.py  test_kiro.py  test_antigravity.py  test_adapters.py
├── test_store.py  test_export.py  test_handoff.py  test_cli.py  test_mcp.py
├── test_claude_session_start_hook.py   # the SessionStart entrypoint: protocol, size cap, spill, logging
├── test_codex_session_start.py         # Codex envelope, rollout-authoritative cwd
├── test_zcode_session_start.py         # ZCode envelope, camelCase payload aliases
├── test_cursor_session_start.py        # Cursor top-level additional_context, workspace_roots
├── test_kiro_antigravity_session_start.py  # Kiro raw stdout, Antigravity injectSteps gating
├── test_hook_payload.py                # the shared UTF-16 cap, both-ends cut, spill
├── test_provenance.py                  # origin classification and the NULL sentinel
├── test_l1_bands.py                    # STRONG/WEAK/UNKNOWN/BOOTSTRAP_ONLY and the scheduler
└── test_context_cache.py               # the persisted context cache, incl. hostile input
```

```sh
python -m pytest tests/ -q                # 1467 passed, 8 skipped at v1.5.0 — adapters, store, continuity, budget, leases, switch, skill, API, MCP, integration, evidence, provider hooks
python scripts/run_tests_core_only.py     # core-only simulated: a subset that skips the DB-backed suites
```

Those numbers are from this checkout with **no optional extras installed**. The
collected count does not depend on the extras; the pass/skip split does. With
`mcp`, `zstandard`, `Pillow` and the `dsh` extra present, the dependency-gated
skips disappear and what is left is the **data-dependent** class:
`tests/test_unicode_preservation.py` reads the default local index and skips
when it holds no Chinese-titled session (`:33`) or no sessions at all (`:103`).
On Windows one more skips — `test_zcode_unreadable.py:162`, because `chmod` does
not deny reads there. Neither class is a platform gate.

CI ([.github/workflows/test.yml](https://github.com/HarryHeYu/sessionFlow/blob/main/.github/workflows/test.yml)) runs the suite
on Python 3.10–3.13 (Linux) and 3.10/3.13 (Windows — the adapters deal with
`%APPDATA%`, drive letters and backslashes), plus a core-only job proving the
CLI works with zero optional dependencies. The store tests cover the
"don't wreck my thousands of sessions" contract: repeated scans never
duplicate, changed sources are re-parsed, vanished sources are pruned.

## Design

Provider files are read-only. Adapters translate each platform's events into
one normalized model (`Session` / `Event`) while keeping the raw provider
event alongside — nothing is lost, giant blobs are truncated with a pointer
back to the source. Everything lands in a local SQLite index with FTS5
(trigram, plus a literal fallback for 1-2 character CJK phrases). Scans are
idempotent: sources are
tracked by `(mtime, size)` and re-parsed only when they change; sessions
whose source files vanish are pruned.

Details in [docs/architecture.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/architecture.md),
[docs/DECISIONS.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/DECISIONS.md), [docs/API.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/API.md) and
[docs/FAQ.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/FAQ.md) and everyday recipes in
[docs/WORKFLOWS.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/WORKFLOWS.md).

## What's next

The published roadmap is organised by product delivery, desktop host
integration, real usage and long-term maintenance:
[docs/ROADMAP.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/ROADMAP.md)
· [中文](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/ROADMAP.zh-CN.md).
The historical engineering phase record is archived at
[docs/archive/roadmap-legacy-continuity-engine.md](docs/archive/roadmap-legacy-continuity-engine.md).
Other post-1.0 ideas live in
[docs/POST-1.0.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/POST-1.0.md).

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) covers the layout, the architecture rules and
what a PR needs. Two things worth knowing before you start:

- **The core owns behaviour; the DSH plugin owns the bridge.** Search, merge,
  continuity, provenance and provider parsing are implemented once, here. The
  [plugin](https://github.com/HarryHeYu/dsh-sessionflow) calls them and never
  re-implements them.
- **Say which verification level you reached** — `UNIT_TESTED`,
  `INTEGRATION_TESTED`, `LIVE_VERIFIED`, or `NOT_VERIFIED`. A synthetic test is
  not a live run, and the docs here are written to keep that distinction.

Claimable work and its scope live in
[docs/ROADMAP.md](https://github.com/HarryHeYu/sessionFlow/blob/main/docs/ROADMAP.md)
and the [plugin's ROADMAP](https://github.com/HarryHeYu/dsh-sessionflow/blob/main/ROADMAP.md).
Work flow: issue discussion → fork/branch → draft PR → CI and review → merge.
No fixed dates.

## License

MIT — see [LICENSE](https://github.com/HarryHeYu/sessionFlow/blob/main/LICENSE).
