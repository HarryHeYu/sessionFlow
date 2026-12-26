# Post-1.0 — Polish & Ecosystem Backlog

> Continuity Engine core (index → WorkThread → goal rank → budget →
> skill → lease → switch → API client) is **shipped** as of `311645e`.
>
> This file is a mixed-status backlog, not a list of future work: several items
> below have since shipped and are struck through with the reason, and others
> were measured and deliberately **not** done — those stay, because "we decided
> against this and here is the evidence" is worth more than a blank line.
> Anything still live below is genuinely **not started**.

## 0. Structured WorkThread State (R26) — **IMPLEMENTED**

A WorkThread now has an explicit, immutable checkpoint with goal, decisions,
constraints, TODO, blockers, last verification, files and notes. `voyager
thread checkpoint <thread>` writes it; `voyager thread status <thread>` reads
it; Continuation Bundles consume the latest checkpoint before older evidence.
The Store migration is additive, Bridge schema stays `1` and Plugin keeps seven
tools. Contract: [WORKTHREAD_STATE.md](WORKTHREAD_STATE.md). This capability is
released in Core `v1.7.0`.

### Delta Continuation (R27) — **IMPLEMENTED**

Explicit `--delta` mode compiles the latest checkpoint, the canonical events
after its immutable frontier, and fresh runtime state. `voyager continue`,
`voyager switch` and `voyager handoff` share `continuity.handoff_thread()`; full
mode remains the default and legacy/no-checkpoint threads fall back to full with
an observable reason. Contract: [DELTA_CONTINUATION.md](DELTA_CONTINUATION.md).
This capability is released in Core `v1.7.0`.

## 1. VS Code Context Composer (issue #8, remainder)

**Shipped 2026-10-02**: the Context Composer webview — checkbox session
picker scoped to the repo, goal + budget controls, live Continuation Bundle
preview with the token estimate, dropped/trimmed reporting, and a copyable
CLI command. The activity-bar icon `media/voyager.svg` also now exists;
`package.json` had pointed at it since the scaffold landed, but `media/` was
never created, so the icon had always been blank.

**Shipped since** (O6 truth-up, 2026-10-03): the **timeline view**
(`vscode-extension/timeline.js`, command `voyager.openTimeline`, backed by
`voyager/timeline.py`) and the **one-click switch** (`voyager.switchThread`).
The switch does not launch the agent from the webview: it runs
`voyager switch <agent>` in a terminal, so the lease flow (D13) still decides
who may write the WorkThread and the webview never writes directly.

Still pending:

- packaging: marketplace listing, published VSIX

## 2. Auto-clustering research (re-scoped from issue #3)

`continue --repo` currently resolves the newest **active, persisted**
WorkThread deterministically — silent clustering was deliberately rejected.
Research backlog, only behind an explicit opt-in:

- multi-signal scoring (repo_root + 48h window + branch + file overlap +
  FTS title/goal overlap) with a confidence threshold and a loud
  "clustered these sessions" preview before anything persists
- false-positive regression corpus built from real multi-task repos

## 3. Transcript writer gates (issue #10, remainder)

Current support: **codex ✅ / grok ✅** (probe HIT, lease-gated, new id
only). Still unsupported, each needs its own repeatable gate:

- **Claude** — headless `claude -p --resume` of a synthetic JSONL timed
  out (60s) on 2026-09-16; re-probe periodically
- **DSH** — synthetic-session resume unverified; probe required
- after any HIT: writer + fixture round-trip tests, then flip the gate

## 4. Performance & robustness

- ~~scoped scan~~ — **provider-limited scan done (O6)**: `handoff` / `merge`
  scan only the providers they can read (the named sessions' providers plus
  their WorkThread's member providers), falling back to a full scan whenever
  that set cannot be proven; `continue` honours an explicit `--platform`.
  `switch` still scans all (its thread is resolved inside the engine, and
  resolving it early would duplicate that logic).  Repo-limited scanning is
  **not** done — the O1 cost model (spawn count, not bytes) does not justify it.
- **filesystem event watcher** — replace the 300s `voyager watch` poll
  with OS file events (correctness must not depend on it, D12)
- ~~ZCode incremental watermark (per-session max sequence) instead of
  full-provider re-scan on mtime change~~ — **measured 2026-10-02 and NOT
  justified.** The full re-scan's wall clock is ~100 % process-startup tax
  (31 `git` spawns × 1.34 s in this sandbox), not database work: the parse
  itself is sub-second, and `git_info`'s per-cwd cache already collapses 78
  sessions to 9 lookups, so there is no N+1 to remove. Building the watermark
  would optimise a cost that does not exist while adding a "missed session"
  risk. See DECISIONS.md D4. Re-open only behind a non-sandbox measurement.
- Cursor token counts (currently often 0) — dig into `agentKv` usage
  payloads

## 5. Packaging & release polish

- publish to PyPI under a final name, then `pipx install <name>` becomes
  the README quickstart (three lines: install → scan → search)
- signed release tags + GitHub Releases with wheels
- optional `[llm]` extra (opt-in narrative refinement of bundles; never
  in core, D10)
- `voyager upgrade` / version pinning notes

## 6. Ecosystem

- more adapters (OpenCode, Goose, Aider, Continue — survey in
  docs/RECON.md §0 lists them as not-installed/unverified)
- **MCP**: `voyager_continue` / `voyager_switch` / `voyager_context` / 
  `voyager_thread_list/show/attach/close` are all shipped and available
- real-world dogfood pass: run the full flow against multi-week, multi-agent
  history and file robustness issues as they surface
