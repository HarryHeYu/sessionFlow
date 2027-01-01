# ChangeLog

All notable changes to Voyager are documented here. Format loosely follows
[Keep a Changelog](https://keepachangelog.com/); versions are dated.

## [1.11.1] — 2027-01-01

Core `v1.11.1` publishes the v1.11.0 product content. The `v1.11.0` tag was
pushed together with its commit before the commit's full CI had run — a
release-procedure defect, since corrected. Its Release workflow failed at
suite verification on one stale docs version assertion, so **no v1.11.0
Release was ever published and no public artifacts exist for it**; the
immutable `v1.11.0` tag is kept untouched. `v1.11.1` points at the verified
tree: the product code is identical to the `v1.11.0` tag tree, and the
difference is the corrected docs assertion, the corrected release procedure
and this documentation.

Cumulative product changes since `v1.10.0` (the latest published release
before this one): read-only project discovery, shared conversation timeline
with cursor pagination and stable event identity, WorkBuddy MCP
configuration correctness, read-only SQLite connection lifecycle fixes,
history-fidelity and injected-record isolation, backward-compatible Bridge
additive ops, and cross-platform project path-identity hardening. OpenCode's
official native session import ships as an **experimental** capability
verified only through its real CLI (`REAL_HOST_VERIFIED` remains `0` for
every host; GUI/TUI, click-to-resume, model consumption and new-history
reflow are `NOT VERIFIED`). The Chinese VS Code shared-chat panel and
Dashboard remain **optional auxiliary surfaces**, not the core continuation
entry. Store schema has **no destructive migration** (R47.1/R46.1 tables are
additive where present) and Bridge schema remains `1`; Plugin
`dsh-sessionflow` stays `v1.5.0` with seven tools. The complete feature
detail below under **[1.11.0]** applies verbatim to 1.11.1.

### Fixed

- **Release procedure (R50-C.1).** MAINTENANCE now mandates CI-first
  tagging: the final release commit is pushed to main alone, its entire
  required CI matrix must finish green, and only then is the annotated tag
  pushed — alone, never together with the commit. Enforcement points:
  `check_consistency.py` accepts exactly one coherent release-in-preparation
  state (pyproject == CHANGELOG newest == release notes == every install
  pin, strictly newer than the newest existing tag); `check_release_ready.py`
  gains fail-closed `--remote`, `--expect-commit` and `--require-green-ci`
  preconditions (remote main must equal the expected commit and that commit
  must have a completed `tests` run with every job green); `release.yml`
  refuses a tag whose commit has no green `tests` run; and the pre-tag gate
  queries the real GitHub remote instead of a possibly stale `origin`.
- **Docs assertion follow-through.** The R27 docs-consistency check names
  the maintained previous release (`v1.10.0`) instead of a hard-coded
  `v1.9.0` string, and the release-boundary, compatibility-matrix and
  distribution tests now pin 1.11.1.

## [1.11.0] — 2027-01-01

Core `v1.11.0` is a cumulative minor release: read-only project discovery,
shared conversation timeline with cursor pagination and stable event identity,
WorkBuddy MCP configuration correctness, read-only SQLite connection lifecycle
fixes, history-fidelity and injected-record isolation, and backward-compatible
Bridge additive ops. OpenCode's official native session import is included as
an **experimental** capability verified only through its real CLI; the Chinese
VS Code shared-chat panel and Dashboard remain **optional auxiliary surfaces**,
not the core continuation entry. Store schema has **no destructive migration**
(R47.1/R46.1 tables are additive where present) and Bridge schema remains `1`.

### Added

- **Read-only project discovery.** `voyager_projects` / `project_discovery.py`
  lists historical projects across indexed providers with provider, path and
  WorkThread counts, without creating projects, authorizing continuation or
  injecting history. (R45.1)
- **Shared conversation timeline and switch boundaries.** `shared_timeline.py`
  projects one WorkThread's original events across agents, records immutable
  confirmed switch boundaries, and keeps WorkBuddy-first continuity read-only.
  (R46.1)
- **Full-history cursor pagination and consistent project path filters.**
  Cursor pagination returns complete history pages without silent truncation;
  project path filters normalise consistently. (R46.2 B1)
- **Chinese shared-chat read-only sidebar (optional auxiliary surface).**
  `chat_sidebar.py`, Bridge `sidebar_*` ops, and a VS Code webview sidebar with
  Simplified Chinese UI. Stable event identity distinguishes `entry_id` from
  `logical_event_id` and preserves duplicate `seq` occurrences instead of
  dropping them. Not the core continuation entry. (R47.1)
- **Native host adapter contract and OpenCode experimental adapter.**
  `voyager/host_adapters/` records a 10-host × 10-capability matrix with graded
  evidence; OpenCode GUI plugin (`sidebar.section`) and Server RPC bridge use
  official `opencode session import` with export read-back, rollback and
  host-confirmed native identity. (R47.2–R47.4)

### Fixed

- **WorkBuddy MCP configuration correctness.** The MCP entry resolves the same
  index path as the CLI (`VOYAGER_DB`), the managed Skill block is rewritten
  idempotently with UTF-8, and status distinguishes config from protocol
  probing. (R45.1)
- **SQLite read-only connection lifecycle.** The shared-timeline projection
  closes its read-only handle on every exit, so the index file is not held
  open until garbage collection. (R47.3-A)
- **History fidelity and injected-record isolation.** Continuation and import
  exclude injected user records (`provider_bootstrap`, `hook_injection`,
  `provider_synthetic`), cross-session import copies do not re-enter the
  continuation window, and loss reports count every unmapped event type.
  (R47.4)
- **Import-copy provenance (R50-A).** Copy detection now requires the existing
  official-import pending record: ordinary sessions are never deduplicated on
  matching text/role/timestamp alone, confirmed copies are still removed with
  timestamp offsets, host rounding or re-index drift, and the original turn
  wins when rounding sorts a copy first. No schema change; raw history and
  Shared Timeline keep every row. (R50-A)
- **Cross-platform project path keys (R50-B/R50-C).** Windows-origin paths
  (drive letters, backslash separators) canonicalise to one lower-cased
  forward-slash key on every host, so Windows-shaped and case-variant repo
  aliases are recognised on Linux and macOS; POSIX paths keep their exact
  case and literal backslash bytes, so case-differing POSIX directories and
  filenames containing backslashes never aggregate, while query surfaces add
  the documented case-alias fallback without touching persisted identity.
  The WorkBuddy MCP entry reports the interpreter command forward-slash on
  every platform. (R50-B, R50-C)
- **Native identity trust boundary.** A native session id is reported only
  after official import plus export verification and project-directory match;
  a content-addressed planned id or another agent's `native_id` is never
  claimed as the host's native session. (R47.2, R47.4)

### Changed

- **Packaging:** `voyager.host_adapters` is included in wheel/sdist builds.
- **Not included as supported features:** Codex native incremental injection
  (`thread/inject_items` is source-level only), native list sharing for the
  other nine hosts, and any fixed-panel replacement for native chat lists.

## [1.10.0] — 2026-12-29

Core `v1.10.0` is a cumulative minor release: desktop host integration
(Codex Desktop, WorkBuddy Desktop, Antigravity), persistent project identity
with an opt-in default project thread, receiver-scoped cross-agent delivery,
and delivery correctness fixes. Store schema has an **additive** migration and
Bridge schema remains `1`. Desktop behaviour is verified with deterministic
isolated tests and synthetic provider histories only; real host consumption is
`NOT VERIFIED — REAL PROVIDER EXECUTION PROHIBITED`.

### Added

- **Desktop host integration.**
  - Codex Desktop: shared-directory bind guard after path normalisation,
    eight-state read-only `desktop_diagnosis` in `voyager integrate status codex
    --json`, on-demand MCP-assisted fallback in the managed `AGENTS.md` block;
    `[L0 Thread State]` documented as a model continuation hint, not a delivery
    ACK.
  - WorkBuddy Desktop: `voyager integrate install|status|remove workbuddy`
    writes a reversible `mcpServers.voyager` entry in WorkBuddy's `mcp.json`
    and installs the `voyager-continuity` Skill; `MCP_ASSISTED`,
    `zero_touch=False`, `auto_attach=False`, explicit non-guessing attach.
  - Antigravity: legacy `{"voyager-continuity": {"PreInvocation": [...]}}`
    recognised and preserved by default; `--force` opts in to migration to
    `voyager.SessionStart + PreInvocation`; unrelated named hooks preserved.
- **Persistent project identity and opt-in default project thread.** Additive
  `projects`, `project_aliases`, `threads.project_id` and `threads.origin`
  schema; inode / path-alias / Git-root-commit anchors; `voyager project
  status|bind|unbind|confirm` and `voyager project continuity enable|on|off`;
  explicit threads always win; default project thread is off by default and
  refused for home, drive root, temp and provider state directories.
- **Cross-agent target delivery and receivers.** `voyager intent`, health chain,
  safe uninstall with config backups, atomic Grok rules refresh; target delivery
  for Antigravity, ZCode, Cursor, Kiro, OpenCode (V2 plugin and official
  `session import` with readback/rollback) and DSH (systemPrompt cache and
  one-shot `--patch`); per-receiver, per-native-session delivery frontiers and
  exact pending identity in `receiver_state`.
- **Temporal and workspace-aware continuation signals.** Temporal identity and
  workspace freshness in continuation compilation; explicit delta source label.
- **Desktop host guide and product roadmap.** `docs/DESKTOP_HOSTS.md`
  (`docs/DESKTOP_HOSTS.zh-CN.md`) documents commands, state vocabulary and
  natural acceptance steps. `docs/ROADMAP.md` (`docs/ROADMAP.zh-CN.md`) is reset
  to product delivery, desktop host integration, real usage and long-term
  maintenance; the historical internal-phase list is archived under
  `docs/archive/`.

### Fixed

- **Antigravity concurrent frontier rollback no longer clobbers another hook.**
  Receiver state is updated in a single `BEGIN IMMEDIATE` transaction; a failed
  `emit()` rolls back only its own frontier and dedup stamp.
- **Antigravity hard termination no longer permanently loses context.** When the
  stdout hook process commits a frontier and dies before emitting protocol
  stdout, the next invocation clears the unconfirmed frontier and falls back to
  Full Context. `prepared`, `emitted` and `consumed` remain distinct; no host
  ACK is fabricated.
- **WorkBuddy `remove()` write-back order.** The MCP entry is removed before the
  config is written back; unrelated MCP servers and Skill content are preserved.
- **Project and storage safety.** Non-directory project paths rejected; WAL
  contention classification prefers SQLite raw/extended error codes with text
  fallback; opening a current index no longer takes the write lock; `continuity
  off` stays effective for a project even before it has a thread.
- **Windows and adapter reliability.** Windows `.cmd` launch arguments are
  flattened to one line; OpenCode import is idempotent with readback and
  rollback; DSH delivery cache trust boundaries and receiver frontier lifecycle
  defects closed.
- **Cross-platform project identity and Python 3.10 configuration.** Path
  separators are normalised on Windows and POSIX, a Python 3.10 TOML fallback
  keeps the Codex Desktop shared-root guard active, and a reused directory
  `(dev, ino)` can no longer inherit a deleted project's identity; explicit
  binds, renames, moves and content anchors remain intact.
- **Planner / Executor launcher agreement.** Planner `launch_supported` now
  mirrors the launcher availability used by execution.

### Compatibility

- Bridge schema remains `1`; Store schema has an additive migration
  (`projects`, `project_aliases`, `thread_pending_sessions`,
  `threads.project_id`, `threads.origin` and indexes). No CLI command, provider
  identity, session ID, Bridge op or MCP tool was removed.
- Plugin v1.5.0 remains functionally compatible and is the companion for this
  release; no Plugin release is included. The unpublished DSH `systemPrompt` /
  lifecycle-runtime companion plugin changes are not part of Plugin v1.5.0.
- **Upgrade/rollback limits:** do not run old and new Writers against the same
  database; in-place downgrade after using project-level continuity is not
  guaranteed to preserve business semantics; prefer restoring a consistent
  pre-upgrade backup (which loses state created during the upgrade window);
  large-index migration performance is not verified. See
  `docs/releases/v1.10.0.md`.

## [1.9.0] — 2026-12-23

### Changed

- **An ambiguous request no longer returns a default continuation.** When a repository has more than one active WorkThread and no `thread_id` was given, `current_work` returns no `continuation`: the planner and the response both refuse with `thread_ambiguous`, so a client must retry with an explicit `thread_id` instead of treating the most recently active thread as the answer. `thread`, `thread_candidates` and `thread_default_reason` are still returned, and `continue_context` keeps its documented read-only preview for that case, carrying the same refusal metadata. A client that read the preview of the default thread must pass `thread_id`; explicit and unambiguous requests are unchanged.
- Checkpoint `state["notes"]` are rendered in a separate provenance-bound `## State Notes` section (source reference or explicit note marker; missing provenance is `UNVERIFIED: missing provenance`; long notes are bounded and budget trimming is reported). Notes are not promoted into `## Current Task State`.
- `voyager scan --platform` help and `voyager verify` provider choices list all ten providers (verify now accepts `opencode` and `workbuddy`).

### Added

- Optional delta continuation on the two read operations. `continue_context(delta=True)` and `current_work(delta=True)` compile the same checkpoint delta bundle as `handoff_thread(context_mode="delta")`. A missing or legacy frontier still falls back to full context, and the reply reports the effective mode, availability, event count and reason instead of only describing delta in the read-only plan.
- Thread-scoped search. `voyager search --thread <id>`, the stdio API `search(thread_id=...)` and the MCP `voyager_search(thread_id=...)` restrict hits to the sessions attached to that WorkThread; an unknown thread matches nothing (a filter, never a fallback selector), and it combines as a conjunction with the existing filters. No schema or index change.
- `integration_info` advertises additive param-level capability tokens (`continue_context.delta`, `current_work.delta`, `search.thread_id`) alongside the op list, so a thin client can gate an optional parameter before sending it. `ops`, Bridge schema `1` and the CLI/MCP/Plugin tool surface are unchanged; older cores simply omit the tokens.
- The canonical read-only `plan` projection carries additive `checkpoint_available` (`true`/`false`, or `null` for an ambiguous/invalid thread). Existing requested/effective context mode, delta fallback and refusal fields remain the single planner-owned contract.
- Additive agent-facing continuation metadata: `current_work` exposes a lightweight checkpoint summary and `current_work` / `continue_context` expose the canonical read-only planner projection. Bridge schema remains 1, Store schema is unchanged, and execution still uses the single handoff engine.
- A short external trial path (`docs/TRY-SESSIONFLOW.md`) and a no-telemetry adoption baseline (`docs/ADOPTION.md`).
- GitHub issue forms for provider compatibility reports and continuation quality reports, alongside the existing bug report and feature request forms.
- `docs/CAPABILITY_LEVELS.md`: a maintained ladder from INDEXED to ZERO-TOUCH / E2E VERIFIED, with mechanism capability kept separate from verification level.
- `docs/R31_BIDIRECTIONAL_CONTINUITY.md`: the maintained contract for Codex → DSH → Codex WorkThread continuity, including explicit DSH first retrieval, pending/native identity, delta evidence return and L1/L2/L3 evidence boundaries.
- Documented storage operations: `explicit --db > VOYAGER_DB > VOYAGER_HOME/index.db > ~/.voyager/index.db`; `VOYAGER_HOME` moves only sessionFlow's own data, not provider source directories. `voyager db storage [--json] [--deep] [--budget-ms]` and `voyager stats --storage` report read-only size/space diagnostics with `observed` / `estimated` / `unavailable` / `unsupported` / `not_checked` states; the time budget is best-effort, not a hard real-time guarantee. `voyager db backup` uses SQLite's online backup API for a consistent snapshot.
- A per-database watcher advisory lock (`<db>.watch.lock`), failure backoff with reset on success, and `DB_FULL` mapping for a full disk; the lock records a running watcher, not scan health.
- Opt-in Codex-only diff write (`VOYAGER_INCREMENTAL_CODEX=1`, default off): complete parsing plus identity-checked event diff writes, no new schema, with automatic full-rebuild fallback on truncation, rotation, overwrite or history mismatch. Other providers are unchanged.

### Fixed

- Checkpoint listing now breaks timestamp ties by insertion order (`rowid`), so a checkpoint written in the same clock tick as its predecessor is still the latest one deterministically.

- A DSH session file cut inside a zstd frame is reported as an error instead of being indexed as a session with no events. DSH appends one complete frame per flush and writes the `session` row first, so the previous reader returned the rows decoded so far for a cut file, and the next scan replaced the indexed events with nothing and stamped a fresh fingerprint. An unclosed frame now fails the parse, which keeps the damaged-source guarantee of `docs/SCAN_CONSISTENCY.md` (case 7): the session is skipped, the old fingerprint stays and the next scan retries.
- An OpenCode turn that failed is now indexed. When a turn fails, OpenCode keeps an assistant message that carries `data.error` and has no content parts (observed on a real 1.19.6 build whose provider was unreachable). The adapter read parts only, so that message left no trace and a continuation could not see that the last turn had not finished. It now emits one `error` event per failed message (`provider_system`, bounded to 500 characters), and none at all when the error object carries no text. Healthy turns, tool calls and tool results are unchanged.
- Maintained install commands name the `sessionflow` distribution. Modern pip rejects `voyager[all] @ git+…` because the built metadata name is `sessionflow` ("inconsistent name"), then falls through to the unrelated PyPI `voyager`. A docs test forbids the wrong distribution name in maintained direct-URL install commands.
- Checkpoint notes are no longer silently omitted from Full/Tiered/Delta bundles. `render_bundle_section()` now preserves them with provenance while keeping them outside the authoritative Current Task State.
- Planner previews and `handoff_thread()` now select one canonical transport. Automatic mode never predicts an opt-in transcript write, explicit strategies do not silently fall back, and `provider_write` / `pending_attach` predictions describe the execution that would follow.
- Hook verification is fail-safe: lone-surrogate or wrongly decoded cwd values cannot crash a SessionStart handler before it emits context, and evidence writes never disable the real hook. All startup handlers record `CONTEXT_EMITTED` only after a successful write.
- Codex surface classification uses the concrete producer/originator, not `source=vscode`, and `voyager resume` re-derives each row's contract at read time. `SOURCE_MISSING` sessions refuse native resume without rewriting retained rows.
- Maintained docs and generated bootstrap text no longer claim a DSH native resume path; provider-aware startup guidance allows read-only retrieval on agents without an injection hook. Documented command examples match the parser and `switch` launch targets remain exactly `claude`, `codex` and `grok`.

## [1.8.1] — 2026-12-11

### Added

- Final Python distribution identity: `sessionflow` on PyPI, while the import
  package and CLI remain `voyager`. The canonical contract is in
  `docs/distribution.md`.
- Trusted Publishing workflow using GitHub Actions OIDC and
  `pypa/gh-action-pypi-publish@release/v1`, with separate `testpypi` and `pypi`
  environments. No long-lived PyPI token is stored.
- Distribution-contract tests and release consistency checks for metadata,
  entry points, install family, name-conflict avoidance and artifact identity.

### Changed

- Version metadata is resolved without looking up the occupied `voyager`
  distribution name. `--version` and `voyager integration-info --json` keep
  reporting the correct Core version.
- `docs/pypi-checklist.md` now documents Trusted Publishing instead of API
  tokens, and `docs/distribution.md` defines the safe first-use path.

### Compatibility

- Packaging and onboarding only. No Continuity Engine, Store schema, Bridge
  schema, provider, CLI command, session ID or Plugin tool change.
- Plugin v1.4.1 remains compatible; Bridge schema remains `1`.
- The GitHub `v1.8.0` tag and assets remain immutable. This version is a new
  artifact identity, not a re-publication of `v1.8.0`.

## [1.8.0] — 2026-12-11

### Added

- Explainable / Capability-aware Continuation Planning. `switch`, `continue` and `handoff` can now produce a read-only plan before any work is performed, showing the selected action, context mode, reason codes, warnings and expected side effects.
- `--plan` and `--plan --json` on `switch`, `continue` and `handoff`. Preview mode never scans providers, writes the Store, acquires a lease, attaches pending state, writes a bundle or transcript, writes to a provider, or launches an agent.
- `--strategy auto|native-resume|transcript|bundle` on those commands. An explicit action is a hard intent: when its gates fail, the command refuses with an actionable reason instead of silently changing transport.
- Normalized additive plan fields on handoff results: requested and effective action, context mode, fallback reason, plan reason code, planner warnings and a deterministic plan fingerprint.

### Improved

- Automatic planning prefers native resume, then transcript, then bundle, while concrete session capability and adapter/writer contracts remain hard gates. Provider-wide declarations or low verification evidence cannot enable a missing capability.
- Capability matrix evidence is reported as warnings only. It never overrides a real executable capability and never silently demotes one.
- `--delta` remains a context mode, not an action. Delta availability and frontier fallback keep the v1.7.0 contract; an unavailable frontier falls back to full continuation with `requested_context_mode`, `effective_context_mode` and `fallback_reason`.

### Compatibility

- No Store schema change, no Bridge schema change and no DB migration. Bridge schema remains `1`; no Bridge op was added, removed or renamed.
- Plugin v1.4.1 remains the recommended companion and keeps its seven tools. No Plugin release, MCP tool or VS Code UI change is part of this release.
- No CLI command, provider identity, session ID or existing JSON field was removed. New plan fields are additive and can be ignored by older consumers.

## [1.7.0] — 2026-12-09

### Added

- WorkThread checkpoints and structured current task state. A checkpoint records the goal, decisions, constraints, TODO, blockers, last verification, files and notes that are true now, independently of how much prior history exists.
- `voyager thread checkpoint` for explicit checkpoint creation and `voyager thread status` for read-only current-state inspection.
- Checkpoint-aware Continuation Bundles: the latest checkpoint's Goal and Current Task State are compiled before historical evidence.
- Checkpoint-based Delta Continuation with an immutable canonical frontier stored additively on the checkpoint.
- `--delta` for `voyager continue`, `voyager switch` and `voyager handoff`; full continuation remains the default.

### Improved

- Compact bundles retain checkpoint constraints and blockers under tight budgets.
- Delta mode excludes checkpoint-covered history and includes only canonical new evidence after the frontier.
- Canonical frontier ordering by session membership and event identity avoids event loss at equal or out-of-order timestamps.
- Delta events retain session, sequence and digest provenance; no-checkpoint and legacy-checkpoint cases fall back to full continuation with an explicit reason.

### Compatibility

- Store changes are additive: existing `checkpoints` rows gain `state_json`, `through_ts` and `frontier_json`; sessions, events, threads and thread memberships are not rewritten. Old databases remain readable and are migrated on the first required write.
- Bridge schema remains `1`. Plugin v1.4.1 remains compatible; the seven-tool surface is unchanged.
- No CLI command, provider identity, session ID or JSON field was removed; no destructive migration or new delivery cursor was introduced.

## [1.6.4] — 2026-12-07

### Added

- Codex sessions now carry additive `raw_metadata.surface` and `surface_evidence` describing the observed producer shape (CLI/exec, VS Code, app/IDE, unlabeled rollout, unknown). Provider identity (`codex`), session IDs and the Store schema are unchanged; these fields are observed-producer metadata, not capability claims or a new provider split.

### Fixed

- Codex native resume is now surface-scoped. Only an explicit CLI producer receives `can_resume=true` and `resume_cmd="codex resume <id>"`; exec, VS Code, app, unlabeled rollout, unknown surfaces and producer conflicts stay non-resumable. Rescanning an existing index clears stale `resume_cmd` values by writing SQL NULL, and API / `show` readers observe the cleared value.
- App/IDE thread-store sessions record the surface from the catalog/state field that actually produced them, instead of assuming a single rollout shape for every Codex surface.

### Compatibility

- No Store schema change, no Bridge schema change and no DB migration. The Bridge schema remains version `1`; no CLI command, positional argument or JSON field was removed.
- Plugin v1.4.1 remains the recommended companion and needs no upgrade.

## [1.6.3] — 2026-12-01

### Fixed

- `--json` failures now emit a structured envelope (`ok:false`, `error`, `error_code`, optional `details`) instead of stderr-only text or a bare `error` string, so tools can read machine-readable failure codes. The `error` field stays a string and the existing `SystemExit` contract is preserved.
- Read-only and locked index databases now fail with `DB_READ_ONLY` / `DB_LOCKED` and an actionable message in both human and JSON mode, instead of leaking a Python traceback.
- A live unexpired WorkThread lease is now refused even for the same holder/provider unless `--steal` is given, so two concurrent `continue`/`switch` requests cannot both succeed and overwrite each other's pending attach.
- JSON handoff failures (refused / invalid / error) now exit non-zero, and `voyager switch` accepts `--json` like the other handoff commands.

### Compatibility

- No Store schema change, no Bridge schema change and no DB migration. The Bridge schema remains version `1`; the JSON error fields are additive.
- Plugin v1.4.1 is recommended, but Plugin v1.4.0 remains functionally compatible: it keeps the `CLI_FAILED` classification and only loses the structured failure detail on read-only / locked / lease-conflict paths.

## [1.6.2] — 2026-11-29

### Fixed

- Pending WorkThread attaches are now consumed atomically with their pending records. A crash between attaching a session and resolving its pending row can no longer leave an unrecoverable open pending entry until TTL expiry.
- Tight continuation budgets now retain explicit user constraints from prior sessions in the high-priority goal section, instead of relying on ranked evidence that is trimmed first.
- A malformed or NUL-containing JSON-lines bridge request is returned as a JSON error instead of terminating the long-lived bridge process; one bad request no longer poisons later requests.
- `voyager doctor` now performs a read-only schema preflight before any `Store` migration can run. Missing tables, missing columns and orphan events are reported as blocking diagnostics, while a missing index remains a normal diagnostic state and does not truncate the rest of the report.

### Compatibility

- No Store schema change, no Bridge schema change and no DB migration. The Bridge schema remains version `1`.
- Plugin v1.4.0 remains compatible; no Plugin upgrade is required.

## [1.6.1] — 2026-11-26

### Added

- A privacy-safe public continuity-proof demo under `examples/continuity-proof/`. It ships a synthetic prior session, deterministic setup/verifier scripts and a real Core CLI continuation generator; no credentials, real history, provider login or GUI is involved. The small scenario is explicit about its oracle boundary and is not presented as a statistical benchmark.
- A canonical verification matrix, a safe manual Native Resume procedure and a privacy-safe causal continuity fixture/verifier. The matrix separates historical live, R16-only, BLOCKED and NOT VERIFIED claims; no production behaviour, schema, Bridge op or release state changed.

### Changed

- The README first screen now leads with the cross-agent continuity value proposition, a concrete problem statement, a compact Mermaid mental model, the bounded R17 controlled result and a clear verification boundary. Privacy wording distinguishes sessionFlow itself from the agent/provider you launch.
- Contract tests now pin ambiguous WorkThread previews to expose `thread_ambiguous`, every candidate and an explicit default reason while carrying neither `selected_thread` nor `thread`; an explicit `--thread` still returns `selected_thread` and `thread_requested`. This documents the existing JSON contract only: no field, Bridge op or schema version changed, and no new user capability was added.

### Fixed

- A failed Continuation Bundle write no longer leaves a WorkThread leased to a handoff that never happened. Both failures to create the output directory and failures from the atomic writer now release the single-writer lease, clear the returned token and record no pending attach, so the next legal handoff is not refused. Regression tests cover mkdir failure, atomic write failure and a successful retry without `thread unlock --steal`.
- `voyager demo --db PATH` now honours the global database override on either side of the subcommand. The demo seeds exactly the requested index and prints commands pointing at it, instead of silently writing the default `demo.db` under the real home directory.

## [1.6.0] — 2026-11-22

### Added

- **`voyager preview` is a read-only Handoff Preview.** It compiles the same bundle `continue` would hand off, in memory, from the existing `continue_context` / `thread_detail` API ops. It takes no lease, writes no bundle file, records no pending attach and launches nothing. With more than one active WorkThread it lists every candidate and labels the shown one a default instead of silently choosing it; `--json` exposes the same fields for tools. Tests cover the ambiguous case, explicit `--thread` and byte-identical index files before and after preview. No new Core API, Bridge op, Store/Bridge schema change or second handoff engine.

- **The Level 2 agent benchmark now has independent synthetic tasks.** `build_task()` selects from T1 (`calc.add()`), T2 (`textutil.normalize()`) and T3 (`ledger.total()`); each task owns its repo files, visible test, hidden acceptance test, hidden-answer key, session text and decoy thread. The CLI exposes `--task` and defaults to T1, so the historical `0/46/47/550` and `0/46/47/372` context measurements reproduce exactly. T2/T3 build green starting repos and fail their own hidden tests before any agent runs; T2 also passes the same three-mode/four-baseline DRY-RUN layout. The gate suite grew from 19 to 25 checks. No model, paid call, real session or live completion rate is involved. Runner isolation was separately probed and remains BLOCKED: `docs/audits/2026-11-20-runner-isolation-gate.md`.

- **A Level 2 Agent Continuation Effectiveness harness is in the repo** (`scripts/agent_continuity_benchmark.py`, tests in `tests/test_agent_continuity_benchmark.py`). It extends PR #64's context-preparation benchmark with a real synthetic software task whose requirement lives only in prior-agent sessions: four equal-budget context variants, a pluggable agent runner, and an independent HIDDEN acceptance test the incoming agent never sees. DRY-RUN (default) executes the task/context/evaluator for real and marks every agent-outcome metric `LIVE_MODEL_NOT_VERIFIED` — no model, no paid call, no invented completion rate. Quality gates prove the starting repo is green, the hidden test fails on it, and a mutation that reveals the answer turns two gates red. This v1 entry is superseded by the v2 fairness correction below: the original `--runner` was not safely isolated and is now disabled. Report: `docs/audits/2026-11-20-agent-continuity-benchmark.md`. Level 1 scorer, Store/Bridge schema and shipped behaviour untouched.

- **A reproducible, synthetic continuity benchmark is now in the repo** (`scripts/continuity_benchmark.py`, tests in `tests/test_continuity_benchmark.py`). It promotes the one-off A–H experiment into a caller-supplied temp dir with no developer-machine paths, no LLM and no real session data: six declared metrics, four baselines plus an equal-budget pass, an independent hold-out scenario I, and structured JSON output that records the Core commit. The published 0/17/11/24 required-hit totals are exactly reproducible. Quality gates mutate the answer key / evidence / noise and assert the score moves; a forced-full-marks mutation turns three of them red. Reports: `docs/audits/2026-11-19-reproducible-continuity-benchmark.md` and the command-relevance ADR `docs/audits/2026-11-19-context-intelligence-experiment.md`. No Store/Bridge schema or product ranking change.

- **`voyager merge --repo <path>` names the repository of a NEW WorkThread** (Q1-C2, ADR `docs/audits/2026-11-q1-c2-explicit-repo.md`). Without the flag the first usable session row still supplies repo_root. With it, a newly created thread uses the explicit path, so reversing the session order no longer changes the repo label. Reusing an existing thread NEVER rewrites its repo_root: a differing --repo is reported as a warning (JSON: `repo_warning`; human: stderr) and changing an existing thread's repository is a separate decision not implemented in this release. `repo_source` is `explicit` (new thread + --repo), `derived` (new thread, first usable row) or `existing` (reused thread); equivalent path spellings of the same repo are compared with the strict `same_repo` rule. Member set, ord, thread identity, bundle order, Store schema and the Bridge schema (version 1) are unchanged. Red/green tests cover reverse-order merges, conflicting repos, old behaviour and JSON output.


- **WorkBuddy desktop is now a read-only indexed provider.** Conversations in
  `~/.workbuddy-ai/projects/<project>/<sessionId>.jsonl` are parsed into the
  normal Session/Event model: user and assistant messages, reasoning, tool
  calls and tool results. The adapter never writes to WorkBuddy storage, never
  opens `workbuddy.db`, and declares no native resume, startup hook or
  transcript writer. Only file structure and JSON key/value types were
  inspected on a local install — no real conversation text was read — and the
  mapping tests use synthetic fixtures, so the capability cells are
  `UNIT_VERIFIED`, not `LIVE_VERIFIED`. Set `VOYAGER_WORKBUDDY_PROJECTS` to
  point at a specific projects directory. Recon details:
  `docs/audits/2026-11-workbuddy-provider-recon.md`.

- **DSH events now have a structural provenance classifier.** `user/message`
  rows are not human by role alone: DSH also writes injected context with
  `role=user`. The classifier reads `data.source.kind` and maps observed
  `user`/`client` rows to `human`, bootstrap kinds to `provider_bootstrap`,
  lifecycle/tool kinds to `provider_system`, and assistant/tool rows to
  `provider_system`; missing or novel kinds stay `UNKNOWN`. A
  `delegationDepth > 0` user row is `provider_synthetic` (synthetic-only
  evidence). No text heuristics, no model, no provider-file writes.
  Structural sample and coverage boundary:
  `docs/audits/2026-11-dsh-provenance-structure.md`.

- **VS Code UI MVP: WorkThread Selector and clearer preview caveats.** The
  existing extension scaffold now has a read-only WorkThread Selector over
  `overview` and `thread_detail` (repo, id/title, status, members, last
  activity, source state, recent sessions). The Context Composer shows the
  resolved budget, marks `SOURCE_MISSING` sessions as retained, and states
  the evidence caveats (`MATCH` is reference consistency, `UNVERIFIED`
  means no digest, preview writes nothing). No new Core API, no scan, no
  implicit write, no VSIX. Static webview tests and a real
  `bundle_preview` Git-probe test pin the boundary.

- **Doctor reports a *suspected* source migration, read-only** (Q8-R2, #31).
  Some providers derive the session id from the file path — codex rollouts from
  the trailing uuid of the filename, claude transcripts from the stem — so a
  rename looks like "the old session's source vanished" plus "a brand-new
  session appeared". The old one is retained as `SOURCE_MISSING` and never
  re-bound (D15), which is the correct contract but leaves a WorkThread that can
  never be continued, with nothing pointing at the file that is still there.
  `doctor.check_source_migration()` names such a pair as a **candidate**: same
  provider, and the retained session's event-digest sequence is a prefix of a
  live session's over at least two events (one shared event proves nothing).
  Each candidate carries `direction` (`identical` / `retained_is_prefix` /
  `live_is_prefix`), `same_repo`, and a `confidence` that is `weak` when the
  live side is the shorter one or when the two sit in different repositories —
  a copy into another project is also what a deliberate fork looks like.
  It is a diagnosis, not a repair: it opens the index with a **`mode=ro`
  connection** (no directory creation, no journal switch, no schema script, no
  migration — `Store()` would do all four), writes nothing, attaches nothing,
  and rewrites no Evidence Reference. The finding is `SUSPECTED_SOURCE_MIGRATION`
  at INFO with `READ_ONLY_DIAGNOSIS` and `auto_fixable=False`, one row per
  retained session rather than one per pair, and it is computed once per
  `doctor` run instead of once in `run()` plus once in `collect_issues()`.
  Surfaced under `source_migration` in the report dict. Guard:
  `tests/test_source_migration.py` (25 tests, one POSIX-only), including
  byte-identical index and content-digest assertions, a structural proof that no
  directory or writable `Store` is opened, and mutation-checked guards.

### Fixed

- **The Quick Start now installs the current release and lists all seven tools.** `docs/QUICKSTART.md` still pinned `v1.3.1` and described a six-tool plugin even at the `v1.5.0` tag, so a new user following it installed a core without the `evidence_verify` op and hit a broken seventh tool. All install pins now match README's `v1.5.0`; the tool table adds `sessionflow_evidence_verify`; the version-relationship note names plugin `v1.3.0`. `tests/test_docs.py` checks the pin against README and guards the seven-tool wording. No code or schema change.
- **Two Level 2 benchmark ground-truth defects are closed.** T2's requirement was self-contradictory: the goal said `normalize()` should lower-case by default, but the visible and hidden tests still expected `'Hi'`, and the hidden test only exercised `keep_case=True`, so a no-op `keep_case` parameter could pass. T2 now keeps the original visible behaviour (`normalize('  Hi ') == 'Hi'`), makes `keep_case=True` the backward-compatible default, and its hidden test requires `normalize('  Hi ', keep_case=False) == 'hi'` — a no-op parameter is rejected. T1's hidden test additionally pins the default clamp (`add(8, 9) == 10`) so a wrong default cannot pass. Separately, `evaluate_repo()` no longer feeds the pytest exit code into `classify_outcome()` as an Agent Runner code: hidden-test failure is labelled `hidden_tests_failed` with `runner_returncode: None` / `runner_status: NOT_EXECUTED`, while the pytest code is reported only as `evaluator_returncode`. Red baseline was 5 failed / 26 passed; after the fix 31 passed; four minimal mutations each turn their gate red. Level 1 results, Store/Bridge schema and product behaviour untouched.

- **The Extension Host harness now has a real npm and launch contract.** `vscode-extension/e2e/` gained a private `package.json` + lockfile pinning `@vscode/test-electron` 3.1.0, `npm run check` and `npm test`; `extensionTestsPath` now points at the `run()`-exporting `suite/index.js` module. The launcher resolves `E2E_PYTHON` to an absolute executable, applies it and the synthetic workspace through `voyager.pythonPath` / `voyager.repoPath`, and isolates `HOME`, `USERPROFILE`, `APPDATA`, `LOCALAPPDATA`, XDG and TMP for the seed, host and spawned core child. The automated host check is honestly labelled a smoke subset, not a three-workflow E2E. `tests/test_vscode_e2e_contract.py` records a 5-red/1-green baseline before the fix and passes after it; the real GUI host remains NOT VERIFIED in the sandbox. See `docs/audits/2026-11-20-extension-host-e2e-gate.md`.

- **Level 2 benchmark correctness gaps found after merge are closed.** Oracle prompts now use the WorkThread id from each baseline's own synthetic index, verified by forcing the private and baseline indexes to generate different ids; the private manifest id is never pasted into a baseline prompt that cannot resolve it. Evaluation copies are keyed by run id / mode / baseline, so repeated or concurrent comparisons no longer overwrite each other's evidence. The runner contract now states that private-path string checks are lint only (`LINT_ONLY_NOT_SECURITY_BOUNDARY`) and that live execution stays `DISABLED` (`NO_OS_SANDBOX`). `classify_outcome()` distinguishes `success`, `runner_failed`, `runner_spawn_failed`, `runner_timeout`, `evaluator_failed` and `hidden_tests_failed`; a non-zero or crashed runner can never be scored as success. `tests/test_agent_continuity_benchmark.py` grew from 15 to 19 gates; four minimal mutations each turn the corresponding gate red. No Level 1 result, Store/Bridge schema, product behaviour, live model or Release was touched.

- **The Level 2 agent benchmark no longer confuses Oracle context quality with autonomous work discovery.** The v1 harness fed `manifest.goal` and `manifest.correct_thread_id` directly to the Bundle while other baselines lacked them, kept hidden tests and the manifest in the shared workdir, and would launch an arbitrary `--runner` without a filesystem sandbox. v2 records three non-pooled modes (`oracle_conditioned`, `explicit_goal_continuation`, `realistic_work_discovery`), gives every baseline identical external information, moves grader data to a private tree, gives each baseline an independent repo/home/index, and disables live execution (`NO_OS_SANDBOX`) while exposing an inspectable runner contract. Runner errors are distinct from failed hidden tests and can never be scored as success. `tests/test_agent_continuity_benchmark.py` has 15 gates; the v1 defects were separately reproduced on `35139ec`. Level 1 results are untouched. See `docs/audits/2026-11-20-level2-fairness-correction.md`.

- **One malformed request can no longer kill the stdio API bridge.** The
  request envelope is validated before op dispatch: a non-object request, a
  non-string `op` and a non-object `params` now receive a JSON error response.
  Previously `_OPS.get(op)` ran before the exception guard, so `{"op": []}`
  raised `TypeError` and terminated `voyager api serve`; the VS Code client's
  long-lived bridge then went silent for every later request. An executable
  subprocess test sends a good request, a malformed `op`, and another good
  request, and requires all three answers. No op response shape or Bridge
  schema version changed.

- **VS Code one-click switch now honours the selected WorkThread.** The tree
  item already carried `item.threadId`, but the handler sent only
  `voyager switch <target>` and let the CLI resolve "current" again. With more
  than one active WorkThread in the repo, that could lease and continue a
  different thread from the one the user clicked. The terminal command now
  includes `--thread "<selected id>"`; the id is JSON-quoted so unexpected
  characters stay data. A node:vm regression executes the shipped
  `extension.js` with a minimal host stub and fails when the selected id is
  dropped. No new API op, no Store/Bridge schema change.

- **VS Code Selector now correlates responses by generation and thread.** The
  webview incremented `detailGeneration` but never compared it, so a late A1
  response could overwrite a newer A2 response for the *same* WorkThread, and
  a pre-Refresh response could repopulate a cleared panel. `ready`/`select`
  messages now carry an overview/detail generation, the host echoes it on
  every `overview`/`detail` response, and the webview accepts a response only
  when both generation and `thread_id` match the current selection. Responses
  with a missing correlation field and messages arriving after `dispose` are
  ignored. Executable node:vm tests cover A1->B->A2, Refresh, cross-thread
  responses, error-vs-stale-success, missing tokens and dispose; a mutation
  that removes the generation check makes them fail again. No Core API or
  Bridge schema change.

- **The VS Code stdio bridge now fails fast instead of hanging.** A spawn
  error or child `exit`/`close` rejects every pending request, clears its
  timeout handle and retires the bridge so the next call spawns a fresh child;
  `dispose` rejects pending work, kills the process and clears timers. Before
  this, a request whose child died stayed pending until the 30-second timeout
  and later calls wrote into a dead stdin. Node fault injection with a stub
  `child_process` records spawn failure, mid-request exit, recovery, dispose,
  duplicate-spawn and timer hygiene. Real Extension Host E2E remains
  `NOT VERIFIED` (Core #59).

- **WorkThread Selector no longer shows a stale thread's detail.** Every
  `detail` response from the API host now echoes the requested `thread_id`,
  and the webview applies a response only if it still belongs to the
  current selection. A late response for an older click can no longer
  overwrite a newer selection, nor can a stale success clear a newer
  error; an un-attributable response is ignored. Selecting a thread clears
  the previous detail immediately. An overview failure is now distinguished
  from an empty index: the error state no longer renders the
  "Run voyager scan first" hint. Regression is an executable out-of-order
  test that runs the shipped inline webview script in a JS sandbox.

- **Doctor no longer makes a capability state read like an installation verdict.** `summary()` and `doctor` now expose `capability_state` (the unchanged legacy `state` value), `capability_scope = continuity_capability` and `installation_state` derived only from the provider source path. For DSH, `installed: true` and `capability_state: NOT_FOUND_IN_CURRENT_AUDIT` are now shown as two separate facts; path probing and per-dimension capability states are untouched. Synthetic installation regression tests pin the distinction.

### Changed

- **The continuation bundle's headline now names the rule that chose the
  session.** `## Latest assistant conclusion` claimed recency, but the section
  is `sorted_rows[-1]` over the canonical order — the WorkThread handoff
  endpoint when the rows are thread members, and newest activity only when they
  are not. A reader who took "latest" literally would read a re-scanned old
  session as the fresher conclusion. The two rules now get different headings —
  `## Conclusion of the last session in handoff order` and `## Conclusion of the
  most recently active session` — and both keep the same keep-priority in
  `SECTION_PRIORITY`, so budget packing is unchanged. The default ordering
  algorithm, `thread_sessions.ord` and the body's "where work stopped" pointer
  are untouched: this is a naming change, pinned by contract tests that fail on
  the old heading (flat bundle, threadless bundle, tiered bundle, packing
  priority, and a truncation assertion -- same body, only the heading differs,
  and at 300 tokens the listed heading survives while an unlisted one is
  dropped).

## [1.5.0] — 2026-11-14

### Added

- **Evidence Verify API op** (`evidence_verify`), by @SunnyRad ([PR #24](https://github.com/HarryHeYu/sessionFlow/pull/24); closes [#22](https://github.com/HarryHeYu/sessionFlow/issues/22)). A thin, read-only pass-through to `evidence.verify()` over the JSON-lines API: the five verdicts — `MATCH` / `MISMATCH` / `NOT_FOUND` / `UNVERIFIABLE` / `INVALID_REFERENCE` — are returned verbatim in `result.status`, decoupled from process exit codes, so a `callOp()` client keeps every state instead of seeing them flattened into a generic failure. `MATCH` says the indexed event is the one the reference was made from — reference consistency, **not** truth. `BRIDGE_SCHEMA_VERSION` stays 1 and `integration_info().ops` grows 9→10; an older Core answers `unknown op: 'evidence_verify'` — a capability error, distinct from an evidence `NOT_FOUND` (verified live against the published v1.4.1 wheel).

### Fixed

- Machine-derived repo scope is now strict: a sibling directory's WorkThread
  (`E:/x/demo-old` while working in `E:/x/demo`) can no longer enter
  `status` / `current_work` / `continue_context` / `switch` / `continue` /
  the session-start hook / the launcher / MCP discovery through
  `same_repo_loose`'s substring rule, and a lone sibling thread is no longer
  presented as the only current thread. A typed CLI `--repo` short name
  keeps its loose matching (unchanged, pinned by a test). Found by the
  continuity review of issue #31; the ambiguity contract itself is
  unchanged.

## [1.4.1] — 2026-11-14

### Fixed

- A corrupt/unusable index now produces a one-line error pointing at
  `voyager db check` (exit 1) on **every** command that opens the store,
  instead of a raw `sqlite3.DatabaseError` traceback (`list`, `status`,
  `search`, `scan`, `continue`, `thread list`). The corrupt file itself is
  never rewritten or removed. Found by the v1.4.0 cold-start acceptance
  (#29); fixes #34.
- The read-only `thread` subcommands (`list`, `show`, `activity`,
  `summarize`, `timeline`, `stale`) no longer create an empty `index.db`
  in a fresh home: they now use the same read path as `list`/`search` and
  honour the documented "a read does not create a database" guarantee.
  Found by the v1.4.0 cold-start acceptance (#29); fixes #35. (`thread
  checkpoint list/show` still open the read-write store to run its schema
  initialisation -- same class, left as a follow-up.)
- `voyager thread checkpoint list/show/export` honour the same read
  guarantees as every other read path (the follow-up named in the entry
  above): nothing is created when no index exists, the checkpoint schema
  is initialised **in memory only**, a database predating checkpoints
  degrades to the empty answer instead of being migrated by a read, and
  persistent DDL never runs behind a read. Mutating checkpoint
  subcommands keep writing. Found during the #38–#41 merge round;
  fixes #42.
- A scan that cannot write now names the unwritable file (the index db or
  its `-wal`/`-shm` sidecars) in the summary line, and scopes the retry
  promise to "once the cause above is resolved" instead of implying an
  unconditional auto-retry. SQLite reports only "attempt to write a
  readonly database", which sent a user with a writable db and a stale
  read-only `-shm` in circles. When the mode-bit probe finds every file
  writable (root, ACLs, immutable flags can hide below the mode bits), it
  says so rather than staying silent. Read-only probes only -- nothing is
  chmodded or removed. Found by the v1.4.0 cold-start acceptance (#29);
  fixes #36 (Linux).
- The QUICKSTART §6 example now says what `-o` does on the D7
  native-resume path: when the thread's newest live session can be
  natively resumed, `continue` prints the resume command and compiles
  nothing, so `-o` is not used; `--bundle` forces the package. Found by
  the v1.4.0 cold-start acceptance (#29); fixes #37.

## [1.4.0] — 2026-11-13

### Added

- **OpenCode is an indexed agent.** Its SQLite database is read **read-only**
  (`mode=ro` + `PRAGMA query_only`), in all three shapes it ships, detected
  structurally rather than by a version string: `session_v2` + `session_part`
  (v2.2.x); `session_v2` with the message content inline in
  `session_message.data` and **no** `session_part` table (v2.0.x); and the
  pre-v2 `session` / `message` / `part` layout. A database that carries
  `session_part` always resolves to the parts shape, so a v2.2.x install is
  never mis-read as inline.
  Messages, tool calls, tool results, reasoning and provider-generated rows map
  to the same event kinds every other adapter emits. Provider-generated rows
  (`system` / `synthetic` / `compaction`) stay `meta` with
  `origin=provider_system` and are never promoted to a human instruction. A
  tool whose state is still `running` produces a call and **no** invented
  result. Events are ordered by `seq` with a deterministic tiebreak, so a
  re-scan is idempotent.
- **OpenCode's capability row in `voyager verify --matrix`.** Discovery,
  indexing, transcript import, tool events and cwd/repo discovery are
  `UNIT_VERIFIED`; native resume and every startup dimension are
  `NOT_FOUND_IN_CURRENT_AUDIT`, because the adapter implements no resume
  command, startup hook or injection path. Nothing in the row is
  `LIVE_VERIFIED`.

### Fixed

- **The release workflow rejected its own sdist, so no tag could build.** The
  distribution check asked `"scratch" in name.lower()`, which matches
  `tests/test_scratch_hygiene.py` — a legitimate file the sdist is *supposed*
  to carry. `v1.2.0`, `v1.3.0` and `v1.3.1` all failed at that step with
  `sdist carries scratch/private content: ['voyager-1.3.1/tests/
  test_scratch_hygiene.py']`. Both branches now match a **path segment**
  (`(?:^|/)scratch(?:/|$)`), so a real scratch directory is still refused and a
  filename that merely contains the word is not. The regression test executes
  the workflow's own leaked-name predicates instead of restating them, and a
  file-level mutation back to the old form turns it red.
- **An explicit `VOYAGER_OPENCODE_DB` / `OPENCODE_DB` is authoritative.** It
  used to *add* a candidate while the default data directory was still probed,
  so naming one database could still open another — including a real user
  database the operator had not asked for. An explicit override now excludes
  the default; `opencode-<channel>.db` files are only enumerated when no
  override is set.
- **Documentation that contradicted the code.** The READMEs said no real
  OpenCode install had been observed and named two shapes (it is three, and one
  real v2.0.29 install has been observed — one install, one platform), and
  `MAINTENANCE` listed eight indexed agents. Three documents — both READMEs and
  `docs/QUICKSTART.md` — plus a `MAINTENANCE` known-issue entry also claimed
  `voyager evidence verify --help` does not list the five outcomes; it does, with
  their exit codes and the `MATCH` caveat, and has since 1.3.x.

### Tests

- Directed: **36** OpenCode tests (27 for the existing shapes + 9 for the
  inline shape), on anonymised fixtures that carry no user text, path or digest.
- Full suite: **1434 passed, 6 skipped** (Windows, Python 3.13, `[all,dev]`
  installed — the same configuration the release workflow uses). The 6 skips are
  platform/environment rows, each with a stated reason; none is an OpenCode test.
- New opt-in `scripts/check_release_ready.py` pre-tag gate (12 tests): it verifies
  the tree a new tag will point at without weakening the strict, real-tag-only
  consistency check CI runs. It creates no tag and publishes nothing.
- One real install was observed (v2.0.29, byte-for-byte isolated copy):
  `probe` → `ok/v2-inline`, 8/8 sessions indexed, per-kind event counts
  identical to an independent read-only `sqlite3` oracle (user 68, text 206,
  reasoning 2053, tool call 2617, tool result 2617), and the real
  `.db` / `-wal` / `-shm` hashes plus all 20 table row counts unchanged.
  Record: `docs/audits/2026-11-opencode-v20x-real-gate.md`.

### Verified, not claimed

- The real-install gate covers **one install, one version (v2.0.29), one
  platform (Windows)**. `session_discovery` and `session_indexing` therefore
  stay `UNIT_VERIFIED`, not `LIVE_VERIFIED`.
- **Native resume is `NOT_FOUND_IN_CURRENT_AUDIT`** — the adapter implements no
  resume command, startup hook or context-injection path, and none was
  observed. Reading a session is not resuming one, and no state in the row is
  promoted to `LIVE_VERIFIED` because discovery worked on one install.
- **The Evidence `verify` API op is not in this release.** The Core side is
  still an unmerged pull request, so `evidence verify` remains CLI-only and
  `integration_info().ops` lists no `evidence_verify` op. DSH plugin **v1.2.0**
  keeps its six tools; no seventh tool is shipped or claimed.
- The README architecture illustration still shows the eight pre-OpenCode
  platforms. Regenerating it is a real layout change, not a list edit —
  `scripts/make_diagram.py` asserts that the two card columns are the same
  height, and a ninth provider card breaks that (600 vs 532 px, measured). It is
  tracked separately as [issue #27](https://github.com/HarryHeYu/sessionFlow/issues/27),
  and the prose next to the image is left consistent with the image rather than
  contradicting it.

### Compatibility

- Bridge schema stays **1**; no row, column or index change, so an existing
  index is read as-is and rolling back to 1.3.1 is safe.
- DSH plugin **v1.2.0** works unchanged (it requires schema 1).

## [1.3.1] — 2026-11-11

### Fixed

- **The `api` bridge decoded stdin in the ANSI code page, so a CJK query
  answered `count: 0`.** 1.3.1 forced UTF-8 on stdout/stderr only; on a Chinese
  Windows install Python also *decodes* stdin as cp936, so the UTF-8 request
  lines a client writes were not rejected — they were silently decoded through
  GBK, and `{"query": "会话记录"}` searched for `"浼氳瘽璁板綍"` and found nothing.
  "No such session" and "your query was corrupted in transit" are the same
  answer to the caller, which is why it survived. The setup now lives in
  `api.serve()` (the one place that reads stdin) rather than only in
  `cli.main()`, so `voyager api`, `python -m voyager.api` and
  `python -m voyager.api serve` are all covered. The confusion is easy to miss
  because a GBK *echo* of the UTF-8 bytes renders as plausible CJK
  (`gbk("浼氳瘽") == utf8("会话") == e4bc9ae8af9d`), so only `count` and the stored
  bytes are evidence — the regression test asserts `count`, never the echo.
- **`voyager api serve` — the documented command — exited 2 without serving.**
  `docs/API.md`, the CHANGELOG and `vscode-extension/extension.js` (which spawns
  `["-m", "voyager.api", "serve"]`) all use the `serve` verb, but neither parser
  ever accepted it: the child died on `unrecognized arguments: serve` before
  reading a single request, so the shipped VS Code sidebar could never have
  worked. Both parsers now accept `serve` as a no-op verb; an unknown verb is
  still a usage error.

- **DSH 0.2.1-rc.3 renamed its transcript to `session.v4.jsonl.zstd`, and the
  adapter only looked for `session.jsonl.zstd`.** Every session written after
  the rename was invisible: `scan` printed a clean total with no warning, so
  weeks of history were missing from search while looking indexed. Discovery
  now accepts both names (`session.v*.jsonl.zstd` covers later renames), and
  `scan` warns when it finds session-shaped files that no known pattern claims
  instead of silently skipping them. The parser was already format-agnostic;
  only discovery was wrong.
- **Windows wrote stdout in the ANSI code page while the DSH bridge decoded it
  as UTF-8**, so every non-ASCII title came back as U+FFFD (the index was
  fine). `voyager` and `voyager-mcp` now force UTF-8 on stdout/stderr at the
  entry point (`util.force_utf8_stdio`), with no environment variable needed.
- **Queries shorter than three characters returned nothing.** FTS5's trigram
  tokenizer indexes 3-character windows, so `voyager search 补丁` (two CJK
  characters — the common case) silently returned 0 rows and looked like "this
  word is not in the index". Short phrases now take a literal `instr()` scan
  over the same `event_fts.body` the index stores, ordered by `ts` (never
  `rowid`), with a new `idx_events_ts` index. Measured on 469k events: 2 ms
  when the phrase occurs, ~0.44 s when it does not (a full scan is the only
  way to prove absence), versus 0 rows before.
- **Grok on Windows stays in the terminal after quit, and the first
  watcher popped extra consoles.** Grok 1.0.70 restores the console, prints
  the resume footer, and then blocks inside `ExitProcess`. The quit log line
  is not always flushed, so a log-only watcher never reaped it, and launching
  that watcher with `python.exe` opened a visible command window. The Windows
  launcher now runs Grok in the same console and reaps it once the TUI has
  been active and the console stays cooked with only the children that were
  already there (the MCP servers), once the visible window is the quit
  screen (`Resume this session with:` and no composer), or once `quit.terminal_restore` /
  `pager.exited` is logged. A command that owns the terminal is left alone.
  Disable the reap with
  `VOYAGER_GROK_EXIT_WATCH=0`. The install also drops `grok.exe` next to
  `grok.cmd`; the shell runs that exe in the same console, so the quit does
  not sit inside `cmd.exe` and does not open another window. The SessionStart
  hook starts `pythonw.exe` directly (`args`, no PowerShell, no `.cmd`), so
  a windowless hook host no longer allocates a console for it.
  `~/.voyager/bin` has to precede the real `grok.exe` on `PATH` or this
  launcher is not the process the shell waits on.

### Tests

- **Two `test_scan_streaming.py` concurrency cases hard-coded
  `E:/code/voyager` into child `sys.path`**, so they failed with
  `ModuleNotFoundError` on any machine without that exact path (reported as
  [issue #20](https://github.com/HarryHeYu/sessionFlow/issues/20)). They now
  derive `REPO_ROOT` from `__file__` and pass it to children via `PYTHONPATH`,
  matching `tests/test_scan_crash.py`. No product code changed.

## [1.3.0] — 2026-10-20

> Headline: **a continuation reference you can actually check.** A bundle stated
> which session a claim came from and stopped there; now it names the event, and
> `voyager evidence verify` answers whether that event is still the one it was
> recorded from.

### Added

- `voyager evidence verify <session> <seq> [digest]` — checks an Evidence
  Reference against the index and answers with one of five separated outcomes:
  `MATCH` (0), `MISMATCH` (1), `NOT_FOUND` (2), `UNVERIFIABLE` (3),
  `INVALID_REFERENCE` (4). `--json` emits a stable object. Read-only: no lease,
  no scan, no bundle, no migration.
- Source-metadata check. The scanner has recorded `mtime` and `size` per source
  since forever and nothing read them back; `evidence verify` now stats the file
  once and reports the comparison, so "the index still matches" is no longer
  offered as "the original is intact". Both signals are reported individually and
  hedged — mtime+size equality is not byte equality, in either direction.
- `voyager show` prints `#seq/digest` on every event line, so a reference cited by
  a bundle resolves through the CLI without the reader comparing two windows by
  eye.
- Handoff context packages carry the reference on the claim they hand over. It was
  being dropped at the last step — the artifact the next agent actually receives —
  which would have made the whole reference chain decorative on the most common
  path a user takes.
- `tests/iso_guard.py` and `tests/test_isolation_guard.py`: a fail-closed guard.
  Any path a test hands to a scan, reader or writer is refused if it resolves into
  real agent data — including a missing leaf, a `..`, mixed separators, a Windows
  casing difference, and a symlink planted in a temp directory. Discovery
  variables are judged on the data directories they *derive*, because
  `HOME=<profile>` is only dangerous through `$HOME/.codex`.
- `tests/test_import_time_isolation.py`: controls import order in a subprocess,
  which an in-process test cannot do. It proves `PATH_GLOBALS` covers *every*
  adapter's import-time path global, so an adapter that grows a new one fails the
  build rather than silently reading the developer's sessions.

### Fixed

- **The fingerprint was not canonical.** With a `|`-delimited join,
  `content="a|b", command="c"` and `content="a", command="b|c"` serialised to the
  same string and therefore produced the *same* fingerprint — a changed event
  reading as unchanged, the one direction this mechanism must not fail in. A pipe
  is ordinary text in shell commands and JSON payloads, so this is not
  theoretical. The serialisation is now canonical JSON and the algorithm is named
  (`FINGERPRINT_ALGORITHM = "sha256-8hex-json-v1"`) so a future change can be
  recognised rather than silently mismatching.
- `voyager continue --out` dropped the evidence reference from the claim it wrote.
- Three cross-platform defects in tests written for the isolation work: a
  hardcoded `\` used as a path separator (a separator on Windows, an ordinary
  filename character on POSIX, so `..` never collapsed and seven Linux jobs went
  red), a case-insensitivity assertion that is a Windows-only property, and a
  subprocess environment built by hand — without `SYSTEMROOT`, a Windows child
  `python.exe` dies with `_Py_HashRandomization_Init`, which reports as an
  assertion failure rather than an isolation one.

### Verified, not claimed

- **v1.2.0 → main upgrade: 23/23.** The index is written by the *released v1.2.0
  code* extracted from the tag, then read by the current tree. No row and no
  schema object changes. A v1.2.0-era bundle carries no fingerprint, so `evidence
  verify` answers `UNVERIFIABLE` and offers the digest to adopt rather than
  inventing one.
- **The evidence journey: 23/23.** Compile → locate with `show` → verify → rewrite
  the history → re-scan → the same reference reports `MISMATCH`. An exit code that
  flips 1 → 0 with the output text unchanged is caught, which is the change most
  likely to turn a recorded failure into a claimed success.

## [1.2.0] — 2026-10-19

> Headline: **a read no longer writes, and the page can finally show you what it
> was going to send.** Two themes. First, the surfaces stopped claiming things
> that were not true: a bundle now carries the exit status of the command it
> quotes, a handoff refuses to say "nothing to switch" when there are two
> threads, and a read against a missing index no longer creates one and answers
> "no matches". Second, continuity became something you can *look at* before you
> act on it — a local page that shows the exact context a next agent would
> receive, which sessions it came from, and why that scope was chosen.

### Added

- **Evidence-aware continuation.** A tool result's exit code is joined to the
  command that produced it by call id, so a failed command can no longer sit in
  a bundle looking exactly like a successful one. A claim an assistant made is
  labelled as a claim rather than as a verified fact.
- **Multi-session repo scope.** With no WorkThread, the repo fallback compiles
  from the newest bounded set of sessions instead of a single one, and reports
  `selection_scope` / `selection_reason` / `scope_ambiguous` /
  `excluded_session_count` so a recency default is visible as a default.
- **Dashboard continuation preview.** One read-only `continue_context` per shown
  WorkThread, rendered with the selected sessions, the context budget, the bundle
  and the exact `voyager continue --thread <id>` to run. No lease, no pending
  attach, no bundle written.
- **Dashboard session explorer.** Every session in scope opens to its whole
  conversation: tool calls with their exit codes, origin, source state, and the
  WorkThread it belongs to. Empty sessions are reachable too.
- **`thread_id` on `voyager_continue` / `voyager_context`.** The MCP surfaces
  could tell a caller to pick a thread but gave them no way to; `voyager_switch`
  already had it.
- **Browser-level verification.** A real-browser smoke test (Edge/Chromium,
  `--dump-dom`, no framework) covering filtering, session navigation, the
  ambiguity statement, the preview, and hostile-content escaping. It probes the
  browser first and skips cleanly where headless cannot start.

### Changed

- A read against a path with no index returns empty results **without creating
  the database** (`store.open_read`). `scan` still creates.
- `voyager_switch` names the candidate WorkThreads and asks for `thread_id`
  instead of reporting "no active WorkThread" for a repo that has several.
- `voyager_continue` falls back to the same repo-scope selection the CLI and the
  JSON API use, rather than answering "nothing to continue" where the CLI
  produced a bundle.
- The READMEs pin `8d36757` and state plainly that `main` is ahead of v1.1.0.

### Fixed

- Reading a missing index created a stray empty database and answered
  "0 results", which reads as "you have no data".
- The dashboard's session view was a 60-turn summary with no tool calls, no exit
  codes and no way to open a session.
- **A bundle did not say when its evidence could no longer be re-checked.** A
  session whose transcript had rotated away (`SOURCE_MISSING`) looked exactly
  like one still on disk, so an unreachable claim read as a re-checkable one.
  Provenance now states the source state inline. Provenance remains
  session-level: a claim can be traced to the session that produced it, not yet
  to the specific event.

### Known limitations

- **Native resume is not verified end to end.** The adapters know each
  platform's resume command; no real cross-agent resume has been run.
- Model-driven tool selection in DSH is **not verified** — that needs a paid
  model, which these rounds deliberately avoid.
- The dashboard filter searches only the snapshot on the page, not the whole
  index. Whole-index search is `voyager search`.
- `--version` reports the version in the metadata; a working copy that still has
  a stale `*.egg-info/` from an earlier build will report that instead.

## [1.1.0] — 2026-10-11

> Headline: **the continuation bundle no longer lets a clock decide what the
> work was.** Three things that had been conflated are now separate — the
> thread's handoff order, the most recent activity, and the goal-conditioned
> conclusion — and a repository with more than one active WorkThread is reported
> as ambiguous instead of silently resolved. The other theme is that several
> surfaces stopped *saying things that were not true*: a capability matrix
> promising a resume the adapter denies, a status line reporting "no thread"
> where there were two, and a README whose install commands installed the wrong
> project.

### Added
- **One canonical session order (D20, #15).** `continuity.canonical_session_order()`
  is the single source of the order every renderer uses: members of a WorkThread
  follow `thread_sessions.ord` (the persisted handoff sequence, which a re-scan
  cannot change), rows outside a thread fall back to a total order over
  `(started_at, updated_at, id)` so equal timestamps still sort the same way on
  every run. The headline is the last row in that order, and it says which rule
  chose it. When the clock and the handoff order disagree the bundle **states**
  the disagreement, naming the most recently active session and saying that
  activity time is not evidence of correctness.
- **One resolver for "which WorkThread is this repo's work?" (#17).**
  `auto.resolve_work_thread()` now backs the session-start hook, the MCP surface,
  `api.current_work`, `api.continue_context` and the CLI. More than one active
  thread yields `status: "ambiguous"` plus every candidate (newest first by
  `(updated_at, id)`, capped at 20 with an explicit truncation flag); the newest
  is still returned, as a **default**, and every caller labels it as one.
  Naming a `thread_id` is honoured — including one from another repo, flagged
  `thread_out_of_scope` — and a `thread_id` that does not exist is reported
  rather than quietly replaced. `voyager continue` / `voyager switch` refuse with
  exit 2 and print the candidates. Additive: bridge schema stays v1.
- **`voyager doctor` explains every capability, not just startup continuity.**
  Each provider now carries `capability_reasons`, one entry per dimension, taken
  verbatim from the same resolver `voyager verify --matrix` reads, so the two
  cannot disagree. ZCode's `native_resume` reads: *"the zcode adapter sets
  can_resume=False; declared SUPPORTED (desktop resume is documented)"*.
- **ZCode source probing distinguishes absent from unreadable.**
  `probe_zcode_db()` classifies a path as absent / ok / unreadable / not-a-zcode
  database, and the scan treats "present but unusable" as still-on-disk.
- **Signal words are matched on boundaries.** The per-session assistant
  selection no longer treats `optional` as `option` or `have nothing` as
  `have not`; the boundary is ASCII word characters only, so CJK text adjacent
  to a keyword still matches (a `\b` regex would miss `选项option`).
- Tests: `tests/test_continuity_ordering.py` (18), `tests/test_thread_ambiguity.py`
  (26), `tests/test_capability_truth.py` (12), `tests/test_budget_evidence_first.py`
  (5), `tests/test_capability_consistency.py` (6), `tests/test_zcode_unreadable.py`
  (12), `tests/test_signal_boundary.py` (5). Suite now collects 1092.

### Fixed
- **A capability matrix that promised what the adapter denies.** It declared
  ZCode's `native_resume` as SUPPORTED while `zcode.py` sets `can_resume =
  False`, so `voyager verify --matrix` told users a resume path existed. The
  adapter is now the authority for that dimension.
- **Budget packing kept the unverified and dropped the verifiable.** Under
  pressure the keep-order put an assistant's self-report above the repository
  snapshot, files, commands and errors. Evidence now outranks assertion, and
  packing no longer reorders the bundle when it trims it.
- **`_priority_of` prefix matching** let `## Goal` capture
  `## Goal-ranked evidence`, silently giving the evidence section the goal's
  keep-priority.
- **A continuation bundle kept only each session's last assistant message**
  (#14), so a session whose final turn was a progress note lost the proposals
  and open items it had raised earlier.
- **"Current verified state" was not verified.** The section held the newest
  session's last assistant message; it is now `## Latest assistant conclusion`,
  read as what was said rather than as fact, and the older-session section no
  longer marks anything "superseded".
- **A corrupt, locked or permission-denied ZCode database was treated as a
  vanished source**, marking every one of that provider's sessions
  `SOURCE_MISSING`. Unreadable is not absent; history is retained and the reason
  is reported.
- **A checkpoint id could collide.** Ids came from `time.time()`, whose Windows
  resolution is ~15.6 ms, so two checkpoints created in the same tick failed on
  a UNIQUE constraint.
- **The Codex SessionStart relay hardcoded `C:\Python314\python.exe`** and
  transcoded its payload through the console code page, so a non-ASCII repo path
  or a machine without that interpreter broke the hook. The interpreter is
  resolved at run time and the payload is forwarded as bytes.
- **`voyager status` reported `NO_THREAD` for a repo with two threads**, because
  ambiguity also leaves `continuity_available` False; the MCP tools said "no
  active WorkThread" in the same situation, and Grok's rule writer reported
  `no_thread`. All three now report the ambiguity.
- **`current_work(thread_id=<missing>)` returned another thread's bundle**
  alongside `thread_not_found`. It now reports and stops.
- **`merge` attached sessions by iterating a set**, so `thread_sessions.ord` —
  and therefore the merged order and its headline — varied between processes.
- **The README's install commands did not work**, and one of them installed the
  wrong project: `voyager` on PyPI is an unrelated nearest-neighbour library.
  The test counts were stale by a third of the suite.
- `launcher.py` now passes the WorkThread through to the bundle compiler, and
  the capability drift guard covers it.

### Added
- **Architecture hygiene + roadmap completion** (O6, DECISIONS D19).
  Consolidated helpers that had been copy-pasted and then **silently drifted**:
  `_same_repo` existed in five places with two behaviours (strict path-suffix in
  `startup`; substring-tolerant in `api`/`auto`/`cli`) and `_fmt_ts` in four with
  two formats.  They now live in one stdlib-only module, `voyager/util.py`, with
  the variants **named**: `same_repo` (strict) / `same_repo_loose` (substring),
  and `fmt_ts` / `fmt_ts_seconds`.  Behaviour is unchanged — each call site uses
  the variant it already had, but the difference is now visible instead of
  hidden in a copy.
  Added a scoped pre-compile scan: `handoff` / `merge` now refresh only the
  providers they can read (the named sessions' providers, plus every member
  provider of their WorkThread), falling back to a full scan whenever that set
  cannot be proven — a brand-new session, an ambiguous prefix, or a store error.
  Scoping can only narrow which providers are walked; it can never miss a source
  the command would otherwise have refreshed.
  Removed the dead duplicate CLI `python -m voyager.capability_matrix` (no entry
  point, no test, superseded by `voyager verify [--matrix]`).
  Truth-up of `docs/POST-1.0.md` / `docs/ROADMAP.md`: the VS Code timeline view
  and one-click switch had shipped but were still listed as pending (#8).
  New tests: `tests/test_util.py` (7) and `tests/test_scan_scope.py` (7); the
  former guards against a helper copy ever coming back.

- **Provider Live Verification Closure** (O5, DECISIONS D18).  Closed the gap
  between "code supports it" and "this machine saw it work" by making the
  `verification_events` evidence table the **sole** source of runtime
  verification state.  Removed the `ZERO_TOUCH_OBSERVED` hardcoded set and all
  log-file grepping from `capability_matrix.collect_evidence()`.  Providers
  now report `UNIT_VERIFIED` when the evidence table has no rows for them —
  the honest answer ("code exists, not yet observed here").
  `verification_harness.query_status()` now shows three layers:
  `declared_state` (raw ceiling from `DECLARED`), `observed_state` (from
  evidence table), `effective_state` (weaker of the two, capped at
  `UNIT_VERIFIED` when no evidence).
  `doctor.check_verification()` now consumes `verification_harness` (not
  `capability_matrix`), surfacing `chains`, `evidence_count`, `best_chain`,
  `last_live_event`, and `blocked_reason` per provider.
  Wired `codex_session_start.py` and `grok_native.session_start()` to
  `begin_hook` / `note_result` (same pattern as claude/zcode/cursor/kiro/
  antigravity).
  New CLI flags: `voyager verify --all` (all providers), `--matrix` (full
  provider-by-dimension matrix).
  State machine promotion requires a complete, ordered correlation chain:
  `HOOK_TRIGGERED → CONTEXT_DELIVERED → NATIVE_SESSION_ID_OBSERVED →
  ATTACH_RESOLVED`, all in the same chain, same session id.  No
  cross-chain or cross-session evidence combines.

- **Doctor canonical issue model + safe self-healing** (O4, DECISIONS D17).
  `voyager doctor` now classifies every finding into a canonical `Issue` with
  `code`, `severity` (`info`/`warning`/`critical`), `category`, `message`,
  `evidence`, `suggested_action`, `auto_fixable`, and `repair_kind`
  (`READ_ONLY_DIAGNOSIS` / `SAFE_DERIVED_REPAIR` / `USER_DECISION_REQUIRED` /
  `EXTERNAL_PROVIDER_ISSUE`).
  New checks: `check_leases` (expired leases are `USER_DECISION_REQUIRED`),
  `check_pending` (stale and archived-orphan pending records),
  `check_verification` (declared vs observed vs effective per provider — a
  provider that has not naturally triggered is informational, not a fault),
  upgraded `check_cache` (stale entries are `SAFE_DERIVED_REPAIR` when the
  canonical source is intact).
  `voyager doctor --fix` runs *only* `SAFE_DERIVED_REPAIR` (currently: clearing
  stale cache entries). `--dry-run` shows the plan without executing. `--fix --json`
  emits machine-readable results. Plain `doctor` is always read-only.
  Mutation-tested: `USER_DECISION_REQUIRED` issues (leases, pending, retained
  history, ambiguity) survive `--fix` byte-identical. O1 performance debts are
  reported, not fixed (O4.13).

- **WorkThread Timeline — one model, every surface** (O3, DECISIONS D16).
  `voyager thread timeline <id> [--json] [--limit N] [--kind …] [--provider P]
  [--live-only|--retained-only]` prints the lifecycle of one WorkThread, and the
  dashboard, the VS Code webview and the stdio API op `thread_timeline` all
  consume the *same* function (`voyager.timeline.build_thread_timeline`). There
  is deliberately one aggregation: three would drift, and the drift would be
  invisible.
  Events come only from canonical columns that already carry a time
  (`threads.created_at`, `thread_sessions.attached_at`,
  `thread_pending.created_at`, `checkpoints.created_at`,
  `sessions.source_missing_since`) plus a small append-only `thread_events` log
  for the facts that have no other timestamped home — status transitions and a
  source coming back. Assistant prose is never scanned: "this sentence looks
  like a milestone" is a guess, and a timeline that guesses is worse than a
  short one. `BLOCKER_RESOLVED` appears only when a later checkpoint records the
  blocker as a milestone; a blocker merely disappearing is not evidence.
  Timestamps order the display and nothing else — they never settle a
  WorkThread ambiguity or establish authority (D13/D14).
  The timeline reads only thread-scoped rows and never touches `events`: it is a
  lifecycle view, not a transcript dump (60 sessions / 6,000 events still costs
  a fixed handful of queries, pinned by a regression).
- **Retained history is first-class in the timeline** (O3.3): a rotated source
  reads "Provider source disappeared — history retained locally" and a return
  reads "Provider source restored — session reconciled", marked with a
  `retained · source unavailable` tag. The vocabulary is a contract: the
  dashboard and the timeline are tested never to say "deleted" or "lost".
- **VS Code: `Voyager: Open WorkThread Timeline`** — a webview built on the same
  safe base as the Context Composer (one self-contained document, nonce CSP, no
  CDN, no framework) with provider / event-type / live-retained filters, plus
  copy buttons for the session id and the canonical switch command. It never
  switches by itself: the handoff engine is the one place that decides who may
  write a WorkThread, so the view hands over a command instead of growing a
  second switch path.
- **Dashboard: a WorkThread timeline panel** with the same three filters, still
  one self-contained page with no server, no CDN and no network requests.

- **Source rotation no longer deletes history** (`SOURCE_MISSING`, DECISIONS D15).
  When every source file of a session has vanished from disk, `voyager` used to
  `DELETE` the session, its events, its file rows and its FTS rows. But the
  provider file is already gone at that point, so the index held the only
  normalized copy — a provider rotating its own storage (Codex rolling old
  rollouts, `~/.claude/projects` cleared, ZCode/Cursor swapping a database)
  permanently erased history the user never asked to remove. "The source is
  missing" was being read as "the user wants it deleted".
  Sessions are now **retained** and marked `source_state='SOURCE_MISSING'`:
  events, files and FTS rows are kept, so search, timeline, thread summaries and
  checkpoint references still work, while automatic continuity, native-resume
  candidates and live source health exclude them. Only **all** sources missing
  marks a session — one surviving source keeps it `LIVE` — and re-ingesting the
  same native session id reconciles back to one `LIVE` row with the marker
  cleared. There is no automatic purge. `voyager doctor` reports the retained
  count, the affected providers, the oldest missing source and the approximate
  retained size as **non-blocking**, escalating to a warning only when an active
  WorkThread has no live member left. `api.overview`, `api.thread_detail` and
  the thread brief carry `source_state` so a UI can mark `[source missing]`
  rather than hide the row. Migration is additive (`ALTER TABLE ADD COLUMN`);
  existing rows keep NULL, which reads as `LIVE`.
  Every continuity path obeys the rule, not just the startup one: the handoff
  engine (`resolve_handoff_source` → `live_thread_members`) compiles from live
  members only, a retained session is never offered for native resume even when
  it is named explicitly, `discover_continuity`'s "latest holder" ignores it, and
  `continue --thread` refuses with a reason when every member is retained.
  `voyager list` and `voyager show` mark it, so it cannot be mistaken for a
  session that is still resumable.

- **`docs/PERF_O1.md`** — performance forensics on the scan and read paths,
  with the counters spelled out, including two that had been lying: `commit()`
  cannot see `store.replace_session`'s `BEGIN` (so the transaction count read
  as 2 for 10,000 sessions until a `BEGIN` counter was added), and `q` counts
  `Store.q()` reads rather than statements. Records the 1M-event `scan_force`
  as `ENVIRONMENT_LIMITED` — peak RSS 2.97 GB, then evicted to a 60 MB working
  set with no write progress for 12 minutes — and keeps four distinct debts
  apart: `SCAN_BATCH_TRANSACTION_OPTIMIZATION` (measured: 10,000 transactions
  for 10,000 sessions), `STARTUP_GIT_SUBPROCESS_AMPLIFICATION` (10,000
  `git_info` calls collapsed to 3 spawns by the per-cwd cache, so it scales
  with workspaces, not sessions), `OVERVIEW_RECENT_SESSIONS_N1`, and
  `SCAN_MATERIALISE_ALL_BEFORE_WRITE`. It also explains why the reported
  "incremental 93 s > forced 61 s" was a measurement artifact — the old harness
  timed two scans for `scan_inc` — and why `246.3 s → 66.4 s` may not be quoted
  as a speedup ratio.
- **VS Code Context Composer** (roadmap Phase 7 / issue #8, the remaining half).
  `Voyager: Open Context Composer` — also the `＋` on the WorkThreads view title
  — opens a webview with a checkbox session picker scoped to the configured
  repo, a goal input, a budget selector, a live Continuation Bundle preview
  with the token estimate (and the dropped/trimmed section names when a budget
  bites), and two copy buttons: the rendered Markdown, or the equivalent
  `voyager handoff <id> --goal "…" --budget … --to <agent>` /
  `voyager merge <ids> …` command. It **never launches**: `bundle_preview`
  writes nothing, and the lease flow (D13) is what decides who may write a
  WorkThread, so starting an agent from a webview would route around the one
  safety property the core actually guarantees. The document is one
  self-contained file behind a nonce-based CSP (no CDN, no network, no
  external asset), and every session field — titles come from agent
  transcripts and are untrusted — is written with `textContent`, never as
  markup.
- **`tests/test_vscode_extension.py`** — the extension is a scaffold CI cannot
  execute, so this guards the parts a human would otherwise have to check by
  hand: that `package.json` only points at files that exist, that every
  contributed command has a handler, that the webview document is
  self-contained and its nonce reaches both the CSP and the script tag, that
  nothing assigns untrusted text via `innerHTML`, and that the embedded script
  still parses (the document is built from a JS template literal, so a stray
  backtick silently truncates it).

- **`voyager doctor`** — one command that answers "is this healthy, and why not":
  store/schema, per-provider source paths, hook registration and config validity,
  the last observed trigger, pending attaches, active WorkThreads, ambiguity,
  context format, provider budgets, provenance coverage, cache age and the known
  debts, each classified blocking / external / non-blocking. It reads the same
  canonical capability matrix as the README, so the two cannot disagree.
- **`voyager verify [provider] [--json]`** — declared vs observed vs effective
  state per provider, derived from an **append-only** `verification_events` table.
  Strictly read-only: it opens the database `mode=ro`, issues no DDL, and cannot
  manufacture the evidence it reports. Evidence is grouped per correlation chain
  (never per provider), so a hook in one session and a resolution in another can
  never combine into a zero-touch claim.
- **`voyager db check | backup | repair | compact [--json]`** — a database
  surface with its semantics spelled out. `check` and `repair` are read-only
  (`repair` prints a plan); `repair --apply` executes only `SAFE_DERIVED_REPAIR`
  steps (FTS rebuild, which is derived from `events` and therefore deterministic);
  `VACUUM` is `MAINTENANCE` and lives only in `compact`. Backups use SQLite's
  online backup API — a `shutil.copy2` of a WAL database is not a backup — into a
  temporary file that is verified, then atomically renamed, then described by
  metadata. A CRITICAL integrity finding is never offered as an automatic repair.
- **`voyager integrate status --deep`** — every capability dimension for every
  provider, each with the evidence behind it.

- **ZCode native SessionStart integration**: `voyager/integrations/zcode_session_start.py`
  speaks ZCode's documented hook contract (`hooks.events.SessionStart` in
  `~/.zcode/cli/config.json`, with the Claude-compatible envelope on stdout).
  Thin by design — the shared `startup_continuity` core does the work — and
  fail-open. Configured on this machine and driven end to end with a real
  payload; UNIT_VERIFIED until the provider itself is observed firing it.
- **Kiro hook integration**: `voyager/integrations/kiro_session_start.py`. Kiro's
  command action adds the hook's **stdout to the agent's context**, so the
  handler writes the tiered-v1 document as plain text rather than filling a JSON
  envelope. Kiro runs command hooks in the project root, and its hooks are
  project-scoped (`.kiro/hooks/*.json`), so installing is a per-project choice.
- **Antigravity hook integration**:
  `voyager/integrations/antigravity_session_start.py`. Antigravity has **no
  session-start event**; `PreInvocation` fires before every model call, so the
  handler injects exactly once (`invocationNum` 0) through
  `injectSteps[].ephemeralMessage` — the only channel that reaches the
  conversation. Configured globally at `~/.gemini/config/hooks.json`.
- **Cursor native `sessionStart` integration**:
  `voyager/integrations/cursor_session_start.py`, plus a correction to
  `voyager/integrations/cursor.py`, which had been writing an invented schema to
  a file Cursor never reads. Cursor differs from the other providers in two ways
  that fail silently: `sessionStart` carries **no `cwd`** (the repository comes
  from `workspace_roots` or `CURSOR_PROJECT_DIR`) and its stdout is a **top-level
  `additional_context`**, not the `hookSpecificOutput` envelope. The installer now
  writes `~/.cursor/hooks.json` with `version: 1` and the real per-hook fields
  (`command`, `type`, `timeout`), idempotently and preserving unrelated hooks.
- **Codex native SessionStart integration (G3-B → zero-touch)**: real nested
  `~/.codex/hooks.json` registration plus a fail-open handler that normalizes
  the native stdin payload and emits `hookSpecificOutput.additionalContext`
  before the first turn; install/remove/verify is idempotent and preserves
  user hooks.
- **Zero-touch continuation across providers**: a normally launched Codex
  session in the same repo continues the current WorkThread on a bare `继续`
  with no Voyager command — `CODEX_ZERO_TOUCH_CROSS_AGENT_CONTINUITY = PASS`
  (live-verified 2026-09-28), alongside the earlier Claude (2026-09-24) and
  Grok (2026-09-25) legs.
- **`tiered-v1` bounded context**: L0 Thread State + Runtime State + one
  retrieval hint + a bounded L1, with the format riding in the cache key so a
  flat document is never served for a tiered request.
- **Provenance origin model**: `events.origin` distinguishes who *produced* an
  event from the surface `role` — `human`, `provider_bootstrap`,
  `provider_system`, `hook_injection`, `provider_synthetic` — with DB `NULL`
  meaning unknown and a deterministic, offline, NULL-only enrichment pass
  (`voyager provenance coverage` / `enrich`).
- **Session banding**: `STRONG / WEAK / UNKNOWN / BOOTSTRAP_ONLY` derived from
  provenance, with the invariant that `unknown` is never read as "confirmed no
  human work".
- **Non-evicting STRONG-first L1 scheduler**: WEAK/UNKNOWN reserves may use
  spare budget but must never evict STRONG content that fits.
- **Windows hidden relay and background subprocess suppression** for the
  SessionStart handler and adapter git subprocesses.
- **Cache invalidation on effective membership changes**: the thread row is
  re-read after the attach/pending phase and a `member_count` fingerprint is
  persisted, so a member lost to pruning also invalidates the bundle.

### Known limitations
- External Codex runtime UX issue: the managed `app-server` daemon launches
  `git` through ConPTY, which can surface Windows Terminal windows; window-level
  attribution places this outside Voyager/sessionFlow.
- ZCode and Cursor are configured and their handlers are exercised end to end
  with real payloads, but a provider-fired run has not been observed on this
  machine yet, so they are reported as UNIT_VERIFIED rather than LIVE_VERIFIED.
- DSH exposes no native startup surface and stays wrapper-only.

### Fixed
- **The hook payload now stays inside each provider's cap.** Codex caps the
  injected string at 10,000 characters and elides the middle of anything longer,
  which for tiered-v1 removed the newest L1 turns; the handler had no cap at all.
  The window is now built inside the provider's budget (`l1_hard_max` rides
  through `startup_continuity` → `get_continuation_context` and into the cache
  key) and a shared `voyager.integrations.hook_payload` module — used by all four
  handlers, with the Claude handler aliasing it so the caps cannot drift — caps
  and spills the full bundle to `~/.voyager/context/` rather than `%TEMP%`.
  Measured on the live thread: 8,247 characters delivered, no elision, no spill,
  every STRONG session present (`CODEX_SESSIONSTART_CONTEXT_TRUNCATION`).
- **L1 fairness under a tight budget.** Measured starvation: a 16 KB window gave
  the zcode session 17 turns while an 8.9 KB window gave it zero. Every STRONG
  session now contributes its own newest turn first, in canonical session order,
  before any session gets a second one (`L1_STRONG_FAIRNESS`).
- **Non-ASCII hook `cwd`** is resolved from Codex's own rollout `session_meta`
  (`canonical_cwd_from_rollout`, honouring `CODEX_HOME`) instead of trusting a
  payload the console encoding may have mangled; no encoding guessing, and a
  missing `cwd` yields `None` (`CODEX_NON_ASCII_HOOK_CWD_ENCODING`).
- **One representation of "not classified"**: `new_event` folds the classifier's
  UNKNOWN sentinel to `NULL`, so `origin IS NOT NULL` keeps meaning "classified"
  (`PROVENANCE_LITERAL_UNKNOWN_NORMALIZATION`).
- `_save_context_cache` gained the `l1_hard_max` parameter its body already
  referenced; the resulting `NameError` had been swallowed by its own fail-open
  handler, which silently broke every cache write.
- **Codex native SessionStart integration (G3-B)**: added the real nested
  `~/.codex/hooks.json` registration, a fail-open handler that normalizes the
  native stdin payload and emits `hookSpecificOutput.additionalContext`, and
  idempotent install/remove/verify behavior that preserves user hooks. The
  handler passes the native session id into the shared pending-attach path and
  injects the shared `tiered-v1` continuation context before the first turn.
- **A native `SessionStart` could never auto-attach (dead end)** —
  `startup_continuity()` reported `attach_status="pending_resolve"` from the
  "native session not yet indexed" branch but wrote nothing at all.
  `resolve_pending_attaches()` only walks *open pending rows*, and the sole other
  production writer was the explicit switch flow — so the state the primitive
  reported was unreachable, and a natively started session was never attached to
  its WorkThread. That is precisely the zero-manual-command path the whole design
  exists for. The branch now records the intent through the existing
  `pending_record()` API (`thread_pending` gains a `native_session_id` column, DDL
  plus additive migration); the resolver narrows to the named session when the
  pending carries one and keeps the uniqueness rule for switch-created pendings,
  which do not. No second mechanism and no fake session row — the flow stays
  "native id known → pending → scanner indexes the real session → resolver
  attaches it". Six regression tests in `tests/test_auto.py` cover the chain,
  mutation-verified against both halves of the fix.
- **Native `SessionStart` hook registration (RC6)** — `ClaudeIntegration.install()`
  emitted an invented *flat* schema (`hooks.SessionStart[] = {command, ...}`) that
  Claude Code does not read, and the CLI's `integrate install` never called it at
  all. `install()` now writes the real nested shape
  (`hooks.SessionStart[].hooks[]` with `{"type": "command", "command": …,
  "timeout": 120}` and a `matcher` selecting the source), upgrades any legacy flat
  entry in place, preserves unrelated settings, and backs the file up first.
  Added `hook_command()`, `remove()` and a `verify()` that rejects the legacy shape.
- **`voyager integrate` lifecycle (RC7)** — `integrate remove` raised
  `AttributeError: 'NoneType' object has no attribute 'json'` for *every* provider;
  `remove` now accepts `--json` like the other subcommands. `install` / `status` /
  `remove` now agree on the same hook state, and `status` prints the hook result.
- **`integrate install` and `integrate status` disagreed on `startup_status`** —
  the two code paths keyed off *different* fields (install off
  `has_startup_hook`, status off `mcp_enabled`), so a machine with Codex MCP
  registered got `N` from `integrate install codex` and `A` from
  `integrate status` for the very same state. Both now share one rule.
- **A re-run of `integrate install` forgot an already-registered MCP server** —
  the MCP status was only set to `registered` on the branch that had just
  performed the registration, so idempotent re-runs downgraded the reported
  startup status.
- **`_check_mcp_support()` ignored its `home` argument** and read `Path.home()`
  instead, so every `--home`-scoped run silently inspected — and reported on —
  the real user profile rather than the directory it was pointed at.
- **`--home` leaked into the real profile through the provider CLI** — both
  `_register_claude_mcp()` and `_install_claude_bootstrap()` shelled out to
  `claude mcp add`, which has no `--home` of its own and writes wherever the
  provider is configured to look. So `voyager integrate install claude --home
  <scratch>` could mutate the real `~/.claude` *and* spawn a provider process as
  a side effect of a config write. The CLI is now consulted only when `home`
  really is the real profile; otherwise the file is written directly. This also
  makes the test suite side-effect free on machines where the provider CLI is on
  `PATH`.
- **Spawning a `.cmd`/`.bat` provider shim raised an uncaught `OSError`** —
  `claude` is commonly installed as `claude.CMD` on Windows, which
  `CreateProcess` cannot execute directly (WinError 193). Only
  `FileNotFoundError` and `TimeoutExpired` were caught, so the registration step
  would abort instead of falling back to writing the config. `OSError` is now
  caught too.
- **The bootstrap files Voyager writes into a user's profile carried retracted
  claims and a retired command** — the Codex bootstrap said
  `Status: STARTUP_ASSISTED`, the Grok and DSH ones said `BEST_EFFORT`, and the
  Codex one told the reader to run `voyager integrate codex` (an argparse error,
  since `integrate` requires a subcommand). These are user-visible files, not
  internal notes, so they now use the `Y`/`H`/`A`/`N` legend and the correct
  `voyager integrate install <provider>` form.
- **SessionStart handler protocol** — the handler now emits a protocol-valid
  `hookSpecificOutput.additionalContext` payload and exits `0`; the context cap is
  measured in **UTF-16 code units** (Claude Code is JavaScript, so `len()` in
  Python undercounts non-BMP characters), truncation walks character by character,
  and the reported size is measured *before* truncation.
- **Context bundle did not survive the hook boundary** — the compiled bundle was
  cached in process memory, which is useless when every hook invocation is a fresh
  process. It is now persisted in the SQLite `meta` table, keyed by
  `ctx_cache:<thread>:<provider>:<budget>`, with hardening against
  `NaN`/`Infinity`/`OverflowError` inputs that previously passed `float()` and
  silently froze the cache.
- **`GrokIntegration.verify()`** — unguarded `stat()` on a possibly-missing
  launcher, plus a POSIX execute-bit check that can never pass on Windows
  (`chmod(0o755)` leaves `st_mode == 0o100666` there). The execute-bit requirement
  is now applied only on POSIX.
- **Capability/method shadowing** — six integration classes set
  `self.capabilities = None` while also defining a `capabilities()` method, so the
  instance attribute silently shadowed the method. Renamed to `_capabilities`.
- **`has_session_start_hook` hardcoded `False` for Claude** in
  `voyager/integrations/capabilities.py` and left stale after the integration
  shipped; it now reflects real detection (`config_valid` / `hook_invoked` are
  tracked separately from the platform ceiling).
- **A Unicode assertion that never executed** — `"\u4e00" <= ord(c)` compared a
  string to an int and would have raised had it ever run; corrected to a range
  check. It had been silently masked.
- **`voyager integrate status` legend** did not mention the new `H` state.
- **`--home`, `--db`, `--output` and `--cwd` did not expand `~`** — the CLI built
  `Path(args.home)` straight from argv, so the `~` stayed literal and the result
  was a *relative* path. `voyager integrate install grok --home ~` therefore
  wrote its launcher to `./~/.voyager/bin/grok` inside the current working
  directory instead of `$HOME/.voyager/bin`; a stray `~/` directory in this
  repo's root is that artefact. Expansion now happens once, at the argv
  boundary (`_expand_path_args`), because these values are consumed in three
  different modules (`cli`, `integrations.hook`, `launcher`) and "convert it at
  every call site" is precisely the convention that was missed.
- **Environment-supplied directories did not expand `~` either** — the same
  defect one layer down. `VOYAGER_HOME_OVERRIDE` (which redirects the
  transcript writers), `VOYAGER_LOG_DIR`, `VOYAGER_CONTEXT_DIR`,
  `VOYAGER_ZCODE_DB` and ZCode's `HOME` lookup were all read as
  `Path(os.environ.get(...))`, so a value like `~` became a *relative* path.
  For the writers that is the identical failure to the one above: the session
  file is written to `./~/.codex/sessions/...` inside the working directory.
  All five sites now expand.
- **The `--e2e` probe accepted an exit code as proof the hook fired** —
  `scripts/verify_claude_sessionstart.py` is the check that is supposed to settle
  whether Claude Code really invokes the `SessionStart` hook, and its docstring
  called it "the authoritative end-to-end probe". But it only asserted that
  `claude --init-only` exited `0`, which proves Claude started and quit — not
  that the hook ran. It now reads the hook's own trace log
  (`~/.voyager/logs/provider-hooks.jsonl`) and requires a `SessionStart_parsed`
  record whose `session_id` is not the synthetic one its own check 4 uses;
  "hook ran but got no stdin" is reported separately from "hook never ran".
  Freshness is judged from each record's `ts`, not its file offset, because
  `_append_jsonl()` trims the log to its last ~200 KB past 1 MB — an offset could
  otherwise shift mid-probe and drop the very record being looked for.
- **That same probe could not start `claude` on Windows at all** — it resolved
  the executable with `shutil.which("claude")` and then invoked the *bare* name,
  `subprocess.run(["claude", ...])`. `subprocess` does not consult `PATHEXT` the
  way a shell does, so on a machine where `claude` is the usual `claude.CMD`
  shim — which is exactly what `which()` had just resolved — the spawn raised
  `FileNotFoundError` / WinError 2. Only `TimeoutExpired` was caught, so the run
  died with a traceback instead of a verdict. The guard and the invocation now
  agree on the path, and `OSError` is caught so a provider that refuses to start
  is reported as a failed check rather than crashing the probe.
- **`voyager resume` — and every other launch — was broken on Windows** — each
  `resume_cmd` is built as a friendly string with a bare provider name
  (`claude --resume <id>`, `codex resume <id>`, …), and that string was handed
  straight to `subprocess.call()`. On Windows these CLIs are npm `.cmd` shims,
  and `subprocess` does not consult `PATHEXT` the way a shell does, so the
  launch raised `FileNotFoundError` / WinError 2 for a CLI that
  `integrations/capabilities.py` had just located with `shutil.which()` —
  detection and launch disagreed on the same executable. `resume`,
  `continue --launch`, `handoff --launch` and `switch` now go through one
  `_launch()` helper that resolves `argv[0]` first, while the printed and
  exported command stays the readable bare form.
- **`switch` / `continue` / `handoff` / `merge` are now four dialects of one
  engine** (`continuity.handoff_thread`). Each used to carry its own copy of the
  pipeline, so the same WorkThread behaved differently depending on which
  command you typed: `continue --thread T --to X` neither took the single-writer
  lease nor recorded a pending attach (two agents could write the same thread,
  and the target's new session was never adopted by a later scan); it also
  ignored D7 and compiled a bundle even when the thread already held a
  resumable member of that provider. Two more defects surfaced on the way:
  `switch --bundle` was parsed but never handed to the engine (a silent no-op),
  and `switch <agent>` without `--thread` raised `UnboundLocalError` — the
  candidate comprehension's `t` never escapes in Python 3, so `thread=t` was
  unbound. The engine resolves any source (WorkThread, session list, or one
  session — adopting the thread that already owns it, by containment), leases,
  prefers native resume, compiles the canonical context, records the pending
  attach, warns on a dirty tree and returns `argv`; it never prints (MCP's
  JSON-RPC rides stdout), never launches, never raises for expected paths,
  never writes a provider file and never creates a WorkThread. A lease is only
  taken when work actually changes hands, and is released when the target has
  no launch path. See `docs/DECISIONS.md` D14 and
  `tests/test_handoff_convergence.py`.
- **The VS Code activity-bar icon had never existed.** `package.json` has
  pointed `contributes.viewsContainers.activitybar[].icon` at
  `media/voyager.svg` since the scaffold landed, but the `media/` directory
  was never created — so the Voyager icon in the activity bar was blank, and
  `vscode-extension/README.md` described the file as "a placeholder". The icon
  now exists, and `tests/test_vscode_extension.py` fails if `package.json`
  ever points at a missing file again.
- **The API bridge leaked an output channel per stderr chunk.** `getBridge`
  called `vscode.window.createOutputChannel("Voyager")` *inside* the
  `stderr.on("data")` handler, so a chatty child created a new channel on
  every write. One channel is now created for the bridge's lifetime and
  registered as a disposable.

### Added
- **`tests/test_switch.py`: Claude → Grok cross-provider continuity, end to end.**
  The two halves were already covered but never joined: one test proved `switch`
  writes a pending attach, and `tests/test_auto.py` proved a pending can be
  resolved by a later scan. That is the same gap the native-start bug lived in —
  both halves sound, the chain unproven. This one drives it: switch to Grok, the
  Grok session appears on disk afterwards, the next scan attaches it to the
  *same* WorkThread and closes the pending. Mutation-verified against both
  halves (removing the switch's pending record, and removing the resolver call
  from the scan, each turn the test red).
- **`tests/test_claude_session_start_hook.py`: the native-start chain, end to end.**
  Claude Code firing `SessionStart` is the one part of the live verification that
  cannot run in this environment, but every step below it is real code and is now
  driven with real code: hook stdin `{session_id}` → a pending attach record → the
  Claude adapter indexing the transcript → `resolve_pending_attaches` matching by
  identity → the session becoming a WorkThread member.
  The identity match rests on a relation between two *independent* channels — the
  `session_id` the hook reads from stdin, and the adapter's `native_id` (the
  transcript's filename stem) — with a third channel, the `sessionId` written
  *inside* the transcript, deciding whether the test can actually tell them apart.
  The cases keep those three distinct instead of writing one literal into all
  three: the positive case fires the hook with the value that also names the file
  (so it resolves) while the in-file id deliberately differs — an adapter that
  read the wrong field would index `claude:<in-file id>` and resolve nothing —
  and a **negative regression** starts a native session and then offers the
  resolver a *different* session that satisfies every other heuristic (same
  provider, same repo, newer than the pending, unique candidate) and asserts it is
  **not** attached. Mutation-verified: bypassing the identity filter turns the
  negative test red, and drifting the adapter's `native_id` off the stem turns the
  positive one red.
- `H` startup status: **native hook registered**. Only `Y` claims that a provider
  fires the hook by itself, and nothing claims `Y` — the letter is derived from
  static capability and configuration, with no persisted live-evidence state
  behind it. (On 2026-09-24 Claude Code was separately observed firing the hook
  live; the letter still reads `H`.)
- `tests/test_claude_session_start_hook.py` (33 tests) — output protocol, payload
  cap, UTF-16 length accounting, spill file, logging, log rotation, isolation.
- `tests/test_context_cache.py` (39 tests) — cache helpers, hostile input,
  end-to-end persistence, static guards.
- `scripts/verify_claude_sessionstart.py` — end-to-end hook verifier that fails
  loudly instead of passing on skips. It now accepts `--home`, so the whole
  install → settings.json → shell → hook-JSON chain can be exercised against a
  scratch profile instead of only the real one. (`--home` deliberately does not
  scope the `--e2e` probe, which always reads the real profile.)
- `tests/test_cli.py` — regression tests pinning the lifecycle invariants above:
  install/status must agree per provider, the `Y`/`H`/`A`/`N` legend must hold,
  an already-registered MCP must report registered, `install` must thread `home`
  into MCP detection, `_check_mcp_support` must honour its `home` argument, and
  a scratch-home install must not spawn a provider CLI. Each was checked against
  the pre-fix code and confirmed to fail there.
- Note on test design: the first version of the "already registered" test passed
  against the buggy code because the home leak made it take the *registration*
  branch, which looks like success while the branch under test was never
  reached. It is now a spy plus a stub, and the environment-independent
  failure mode is pinned.
- `tests/test_workflows.py` — a static guard that the SessionStart verifier keeps
  its `--home` flag and its `settings_path(home)` signature, so the chain stays
  reproducible against a scratch profile.
- `.gitignore` entry for `.workbuddy-ai/` (agent-local memory, not product code).

### Removed
- Five repo-root scripts that shadowed or duplicated real tests:
  `test_claude_sessionstart.py`, `test_discovery_scan_chain.py`,
  `test_full_grok_continuity.py`, `test_grok_wrapper.py`,
  `test_grok_wrapper_windows.py`. Coverage was promoted into `tests/` or was
  already redundant; `claude_continuity_verdict.md` records each one. Note that
  `test_claude_sessionstart.py` *encoded the retracted conclusion* — it declared
  `SESSION_START_ZERO_TOUCH` if any settings key merely contained the substring
  `hook`.
- Two more one-off scripts, on the same grounds:
  - `verify_zcode_fix.py` (repo root) — script-style, top-level code, zero
    `def test_`, so pytest never collected it and CI never ran it. Two of its
    three cases existed nowhere else and are now real tests in
    `tests/test_zcode.py`; the third was already covered. It also *could not
    have passed*: it asserted `_open_ro(corrupt) is None`, but
    `sqlite3.connect()` is lazy and hands back a connection without reading the
    file — the rejection actually happens in `_validate_zcode_schema`.
  - `scripts/patch_writers.py` — a self-described "one-off" that had already
    been applied. Inert, because its guard short-circuits, but actively
    misleading: it would re-insert the *unexpanded*
    `Path(os.environ.get("VOYAGER_HOME_OVERRIDE", home))` line fixed above.

### Deferred (explicit follow-up — do not start on the current line)
Recorded so the findings are not lost while implementation stays frozen.

- **`get_git_snapshot()` git probe timeout** — four git calls, `timeout=2` each.
  On timeout the exception is swallowed and the snapshot silently reports
  `dirty_count=0`, so the dirty-tree warning disappears (this is what turns
  `test_switch_warns_on_dirty_repo` red under full-suite load). The trigger was
  observed in this sandbox: process startup overhead made a single
  `git status --short` cost ~1.3 s, which exposed a timeout-sensitive test path.
  **That is environment-specific evidence, not representative of normal local git
  latency** — on a normal machine git takes ~20–100 ms, i.e. 20–100× headroom, and
  the issue does not appear. Raising the timeout to 20 s was **observed** to clear
  the failure on a single full run; that is not a claim that the suite is green.
  Not applied because it trades a flake for up to 80 s of added latency (vs 8 s)
  in the SessionStart hook path when git genuinely hangs — a product decision,
  not a mechanical one.
- **`skill.py`: two bare `claude mcp add` calls** — same defect class as the
  `_launch()` fix, where `shutil.which()` resolves the `.CMD` shim that a
  bare-name `subprocess` call cannot spawn (WinError 193). Neither site does that
  resolution today, and both swallow `OSError`, so on Windows the registration
  silently degrades to writing the config file instead of failing loudly.
  Two further differences from the MCP-server registration path, both unchecked:
  the call at `skill.py:322` omits the `--` separator before the command (so
  `-m` is left for the provider CLI to parse as one of its own flags), and
  neither call passes `--scope user`. Fix with the same executable-resolution
  principle, plus real-home / scratch-home regression tests.
- **Test isolation: the scan test reads the developer's real `~/.grok/sessions`** —
  `test_scan_indexes_the_session_and_resolves_the_pending` passes
  `providers=["grok"]` to `run_scan` without redirecting the Grok adapter's
  `SESSIONS_DIR`, so the scan walks the real Grok history. It does not affect the
  assertion (the pending under test belongs to `claude`), but it makes the test
  depend on the machine. Redirect `SESSIONS_DIR` the way the Claude tests redirect
  `PROJECTS_DIR`.
- **WAL: ~236 MB uncheckpointed** — `index.db-wal` stays large with no python
  process running. Candidate mechanism is `cmd_watch`'s long-lived connection
  plus a second writer connection; **not asserted**.
- **FTS: migrate `event_fts` to `content='events'`** — the index is not
  external-content, so event text is stored twice: measured `event_fts_data`
  ≈ 408 MB (the full-text index, which an external-content migration does **not**
  shrink) and `event_fts_content` ≈ 67 MB (the duplicate copy, which it does).
  The migration's saving is the ~67 MB content table, not the whole FTS index —
  a ~448 MB figure for the saving is wrong.
- **WorkThread cache invalidation keys off a wall-clock timestamp (correctness,
  P1/P2)** — `thread_attach` calls `thread_touch`, so every thread mutation stamps
  `threads.updated_at = time.time()`, and the context cache is invalidated only
  when `thread_updated > last_compiled_at` (`startup.py`). When a mutation and the
  compile it follows share one clock tick, the member set has changed but the
  cache is still considered valid, so a bundle missing the new member is served
  silently. Narrow — the window is one clock tick, and a human-driven attach plus
  continue is far slower than any real clock granularity — but real, and a test
  pins the intended behaviour
  (`test_context_cache.py::TestStartupContinuityCaching::test_attaching_another_member_invalidates_the_cache`,
  which fails under a deliberately coarse clock).
  **Not fixed by flipping `>` to `>=`**: that would recompile on every call even
  when nothing changed. The direction is to stop using wall-clock time as a
  version number — record a monotonic `source_revision` on compile, bump the
  thread's revision on every mutation, and treat the cache as valid only when
  `current_revision == source_revision`.
  Priority to be set after live acceptance; no production change now.

### Notes
- Test suite, current collection: `546` — the provider-hook work added the bulk of it
  (`374` before): three for Grok's zero-touch chain, one pinning `run_scan`
  re-entrancy, two for Grok's reported capability, one for Claude's stale
  `native_session_id_at_start`, and five for the L0 thread state.
- Sandbox gate, measured here with the delete-guard shim dropped:
  `386 collected → 383 passed, 2 skipped, 1 deselected, 0 failed`. The deselected
  node is `tests/test_switch.py::test_switch_warns_on_dirty_repo`; it fails in
  this sandbox because `get_git_snapshot()`'s 2 s per-call budget sits below the
  ~1.4 s process-startup cost here, and it fails identically on a pristine `HEAD`
  tree, so it is an environment effect rather than a regression. A full-dev
  pass/skip figure for a normal machine is **not** claimed here — that needs a
  local `python -m pytest tests\ -q`.
- Simulated core-only (`python scripts/run_tests_core_only.py`):
  `386 collected → 368 passed, 18 skipped, 0 failed` (measured).
- The two environments skip for different reasons, and the numbers are not
  interchangeable. The 2 full-dev skips are **data-dependent**:
  `tests/test_unicode_preservation.py` reads the default local index and skips
  when it holds no Chinese-titled session (`:33`) or no sessions at all
  (`:103`). Core-only adds 16 **dependency-gated** skips (`mcp`, `zstandard`,
  `PIL`). Neither class is a platform gate.
- `SESSIONSTART_TRIGGER_LIVE_VERIFIED` is now **true**, observed on 2026-09-24:
  the provider's own `session_id` reached the hook, the transcript was discovered
  and indexed, and the native session attached itself to WorkThread
  `thr_0854d50b88` with no Voyager command. The CLI prints `H` for Claude, and
  for Grok once its native hook is installed, because no persisted live-evidence
  state exists for it to read.
- **Zero-Touch Final Acceptance is CLOSED (2026-09-25).** The cross-provider leg
  ran live: a fresh private sentinel written only in Claude session
  `6452817d-d82d-4c97-9507-e02bf3b3f1fd` was recovered by a normally launched
  Grok session (`01a0d890-6803-7710-ab08-068c8420db1f`) together with the prior
  task state, and that native session attached itself to the same WorkThread with
  no manual scan. `CONTEXT_INJECTION_LIVE_VERIFIED`,
  `CROSS_PROVIDER_INVISIBLE_CONTINUITY` and `FULL_CONTINUITY_LIVE_VERIFIED` are
  all **true**. The Grok path is Grok's own two native surfaces — a
  `SessionStart` hook that records the pending attach with `GROK_SESSION_ID`, and
  `$GROK_HOME/rules/` for the continuation context — not the launcher shim, which
  only takes effect when `~/.voyager/bin` precedes the real binary on `PATH`.
  Session ids, the state-transition evidence, and the attribution caveat (that
  "no manual scan ran" is an operator record rather than something the index can
  prove) are in
  [`grok_continuity_verdict.md`](docs/archive/root-reports-2026-09/grok_continuity_verdict.md#final-acceptance--closed-2026-09-25).

## [1.0.0-rc2] — 2026-10-06

Release candidate focused on first-time-user experience and open-source
plumbing. No core-semantics changes: bridge schema stays v1; verification,
timeline and doctor models untouched.

### Added
- `voyager demo`: a synthetic 4-agent / 1-WorkThread index at
  `~/.voyager/demo.db` (separate from the real index) so the product can
  be explored with zero agents installed; every command the verb suggests
  is regression-tested
- README: dual-path Quick Start (Fast Demo / Real Usage), product
  screenshots and a typed-terminal demo GIF — all generated from the
  synthetic demo (`scripts/make_screenshots.py`, `scripts/make_demo_gif.py`)
- docs: use cases, public architecture page
- CI: windows matrix widened to Python 3.10-3.13; release workflow creates
  a GitHub Release from `v*` tags (notes from docs/releases/<tag>.md,
  test-gated, rc tags marked pre-release)
- community: issue templates, PR template, contributing guide with the
  O1-O6 architecture rules, security policy, code of conduct

### Documentation
- Chinese README synchronized with the RC1 product workflow: 10-second
  positioning, dual-path Quick Start (Fast Demo / Real Usage, commands
  identical to the English README), synthetic screenshots + demo GIF
  embedded (no real user data), feature list covering doctor /
  verification / DSH integration

### Packaging
- Verified PyPI build metadata: authors field, `voyager.integrations`
  subpackage + relay `.ps1` in the wheel (the session-start hooks were
  missing from a wheel install), README references converted to absolute
  URLs so the PyPI page renders
- Wheel/sdist validated: `twine check` PASSED, clean-venv install smoke
  (`voyager demo` works from the wheel), no tests/user data in artifacts
- TestPyPI dry-run checklist at docs/pypi-checklist.md (token held by the
  maintainer; nothing uploaded)

### Fixed
- README Quick Start no longer suggests a non-existent `--preview` flag
- stale dev test counts

## [1.0.0-rc1] — 2026-10-06

Release candidate. Scope: performance evidence, retention, canonical
timeline, doctor safety, verification truth, packaging.

### Added
- O1: benchmark harness over the real store and synthetic 10k/100k-session
  corpora; git-probe and scan-path subprocess merges; documented, kept debts
- O2: a vanished provider source no longer deletes history —
  ACTIVE_SOURCE / SOURCE_MISSING / ARCHIVED_CANONICAL lifecycle, retention
  keeps events/files/FTS searchable, explicit archive, E-drive scratch
  policy (opt-in via VOYAGER_SCRATCH_ROOT)
- O3: one canonical WorkThread timeline (derived vs persisted facts,
  provenance per event, deterministic same-second ordering, SOURCE_ARCHIVED,
  pending-attach resolution), consumed by CLI/API/dashboard/webview
- O4: canonical doctor Issue model (severity x repair_kind), read-only
  guarantees, explicit SAFE_FIXERS allowlist, transactional + idempotent
  repairs with dry-run, FTS/archive/ambiguity diagnostics
- O5: evidence-only verification (HOOK/PREPARED/EMITTED split, transport
  truth for stdout providers and grok's rules-file transport, fail-closed
  correlation chains), cross-surface state convergence
- O6.5: dsh-sessionflow consumer closure (thin-adapter audit, bridge
  schema v1 unchanged)

### Fixed
- prune per-source updates clear the SQLite variable limit at six-figure
  source counts
- retention exclusion honored on every continuity path; live-state filters
  no longer treat archived sessions as live

## [0.3.0] — 2026-09-19

> Continuity Engine core milestone. All roadmap phases
> (1 → 1b → 2 → 3 → 4 → 5 → 6 → 7) landed; issue #8 is partially shipped
> (API/bridge/scaffold), issue #10 stays open (codex/grok writers shipped,
> claude/dsh gated). Post-1.0 backlog: docs/POST-1.0.md.

- **Local API + VS Code extension scaffold (roadmap Phase 7, issue #8)** —
  `voyager/api.py` is a thin JSON-able client surface over the same core
  (overview / thread_detail / sessions / bundle_preview — read-only, no
  direct SQLite in callers), served as stdio JSON-lines via
  `voyager api serve`. Contract tests include a real subprocess
  round-trip. `vscode-extension/` is a scaffold client: overview output
  channel, WorkThreads tree view, and a bundle-preview flow that renders
  the bundle with its token estimate; the Context Composer webview is
  pending. Launch stays in the CLI on purpose (lease-aware UX later).

- **`voyager switch <agent>` (roadmap Phase 6, issue #7)** — one command to
  continue the active WorkThread in another agent. Flow: incremental scan →
  thread resolution (--thread > --repo > cwd) → D13 lease (live foreign
  holders refuse and are named; stale take over; --steal is explicit and
  audited; same-provider transfers freely) → git dirty warning (never
  stash/reset) → same-provider native resume (D7 priority) XOR
  Continuation Bundle (goal/budget applied) → launch. Launch failure
  releases the lease (no dangling holder); the target agent's new session
  id is unknowable at launch, so a pending attach is recorded
  (`thread show` lists it; `thread attach <new-id>` resolves it — never
  fabricated). --no-launch prints the plan. Contract tests cover every
  error path (11 tests).

- **Phase 2 deferred items closed (issue #3)** — MCP
  `voyager_thread_list/show/attach/close` tools (thin wrappers over the
  Store API) and deterministic `continue --repo` resolution: the newest
  active WorkThread for that repo is picked loudly and only its members
  are compiled; no match falls back to the newest session. Multi-signal
  auto-clustering is re-scoped as a later enhancement under #3 — explicit
  threads are the product semantics. False-positive regression tests:
  same-repo sessions from another thread are never swallowed.

- **Voyager Skill (roadmap Phase 5, issue #6)** — `voyager skill install`
  copies a routing SKILL.md into the skill dirs of known agents (Codex
  `~/.codex/skills`, Claude Code `~/.claude/skills`, Grok `~/.grok/skills`).
  The skill is pure natural-language routing (when to brief/search/show/
  continue/handoff/merge, and explicit NEVERs: no full-export dumps, no
  provider session writes, no lease bypass). First install succeeds,
  repeats are idempotent, user-modified targets are refused without
  --force (backed up and overwritten with it), not-installed agents are
  skipped without fabricating directories, unknown agents get a manual
  path. Provider session dirs are never touched (test-asserted).

- **Context Budget (roadmap Phase 4, issue #5)** — `--budget
  compact|balanced|full|auto|Nk|<int>` on `handoff`, `merge` and
  `continue`. Ranking (Phase 3) runs first, then deterministic packing
  keeps sections by priority (goal > current state > ranked evidence >
  prior conclusions > failures > files > commands > conversation); the
  Evidence & Provenance header always survives and every drop/trim is
  named in a trailing "## Budget notes" section. Token estimate is
  chars/4 (no tokenizer dep); the CLI prints the estimate. No `--budget`
  = byte-identical output. Shared pipeline across single-session and
  multi-session paths.

- **Goal-conditioned extraction (roadmap Phase 3, issue #4 / D10)** —
  `--goal` now ranks evidence on `handoff`, `merge`, `continue --repo`
  and `continue --thread` through ONE shared deterministic pipeline
  (`voyager/ranker.py`): CandidateFact extraction (failure-biased,
  provenance-bound `session#seq`) + lexicon-boosted lexical ranking
  (goal coverage, path/command overlap, direct hits, recency,
  fact-type priority). With `--goal`, bundles gain a "Goal-ranked
  evidence" section and Files/Commands shrink to top-fact artifacts;
  without it, output is byte-compatible with pre-Phase-3. CI facts
  rank above README/UI for goal "fix CI" and reverse for "improve
  README" (contrast-tested). No LLM, no network, no new core deps.

- **Single-writer thread lease (roadmap Phase 2b, issue #11 / D13)** —
  `thread_leases` table with additive migration; atomic acquire via
  SQLite `BEGIN IMMEDIATE` (a live lease blocks the second writer and
  names its holder; an expired one never blocks — expiry = heartbeat
  >120s stale OR holder pid gone, probed cross-platform); token-bound
  renew/release; explicit `--steal`, with every grant/steal/release
  appended to an audit log (`~/.voyager/leases.log`); CLI: `voyager
  thread unlock [--steal]` and a lease line in `voyager thread show`;
  `voyager watch` doubles as the lease heartbeat (renews live pids,
  shortens its sleep to ≤30s while a lease is held). Consumers of the
  lock — `voyager switch` (#7) and transcript writers (#10) — stay
  gated behind it.
- **Continuity Engine Phase 1: `voyager merge` & multi-session context synthesis** (`voyager/continuity.py`):
  - Synthesize $N$ sessions across agents into a coherent Continuation Bundle (`voyager merge <s1> <s2> ...`).
  - Chronological overlay: newest session's "where work stopped" is active state; older proposals are cataloged under **Prior assistant conclusions (may be superseded)** with source IDs and timestamps.
  - Automatic deduplication of touched files, executed commands, and non-zero exit errors.
  - Live git snapshot at bundle time (branch, HEAD commit, dirty file status).
  - `voyager continue --from <s1,s2,...>` to pick up work across multiple sessions.
  - Global bundle storage in `~/.voyager/bundles/` by default, avoiding working tree leftovers.
  - Added `voyager_merge` tool to the MCP server (`voyager/mcp_server.py`).
  - Direct `pytest` runner support via `pythonpath = ["."]` in `pyproject.toml`.
- **Continuity Engine roadmap** (`docs/ROADMAP.md`, `docs/ROADMAP.zh-CN.md`):
  the next product jump is compiling many sessions across agents into the
  context the next agent needs — not a TUI-first viewer. Phases: multi-session
  merge → WorkThread → `--goal` → Context Budget → Skill → `switch` →
  VS Code sidebar last. Decision records D9 / D10 in `docs/DECISIONS.md`.
- **Test suite + CI** — the project went from one test file to a full regression matrix:
  per-adapter regression tests for all 8 platforms against synthetic
  fixtures (`tests/fixtures/`, no real session data), plus store, export,
  handoff, CLI and MCP tests. `.github/workflows/test.yml` runs them on
  Python 3.10–3.13 (Linux) and 3.10/3.13 (Windows), and a core-only job
  proves the CLI works with no optional dependencies. README badges added.
  **Real-provider dogfood tests**: Codex/Claude startup discovery tested
  via `voyager-zero-touch-test/` — confirmed neither invokes `voyager_startup`
  automatically at session start → classification: STARTUP_ASSISTED.
  ⚠️ **Retracted — see the Unreleased section.** The *observation* (nothing fired)
  was real; the *attribution* was not. The cause was Voyager's own installer
  writing an invented hook schema and never being called by `integrate install`,
  not a platform limitation. Do not cite this entry as evidence about provider
  capability.
- `scripts/run_tests_core_only.py` — runs the suite with `mcp` and
  `zstandard` blocked, i.e. exactly what `pip install voyager` gives you.
- **Test count**: Suite grew from 188 → 208 tests (added integration tests for
  MCP registration + idempotent removal). Core-only mode verified: all optional
  dependencies properly gated.
- CI failures are now self-describing: the test steps write `pytest.log` and,
  on failure, `scripts/ci_report_failures.py` emits the failing tests as GitHub
  **annotations** (`::error title=pytest::`) — readable from the checks API and
  the UI without a token, unlike job logs.
- `tests/test_workflows.py` — dependency-free guards for the CI plumbing
  itself: every `python - <<'PY'` heredoc must terminate at column 0 of the
  step script, the matrix must still cover Python 3.10–3.13 plus Windows, and
  the failure-annotation reporter must stay wired up. (The heredoc guard exists
  because an indented terminator made bash swallow a whole step: exit code 2,
  pytest never ran, nothing to see.)
- **Architecture diagram** (`docs/screenshots/architecture.png`, drawn by
  `scripts/make_diagram.py`): 8 agents / 8 formats → one index → the six
  ways to use it. Embedded at the top of both READMEs.

- **Index freshness (roadmap Phase 1b)** — `continue` / `handoff` / `merge`
  run an incremental scan before reading sessions and print a freshness
  line (`freshness: scanned in 0.4s, 2 source(s) changed`);
  `VOYAGER_NO_SYNC=1` skips it (tests, offline inspection).

- **WorkThreads (roadmap #3, Phase 2a)** — task-centric continuity: threads +
  thread_sessions tables (additive migration; existing index.db upgrades in
  place), `voyager thread list/show/create/attach/close`, `merge A B C`
  now also yields/updates a thread with exactly that member set, and
  `continue --thread <id>` recompiles from members. Bare `voyager
  continue` is task-centric: cwd -> repo -> active thread -> newest member
  (native resume, or compile + handoff). Membership is explicit-only —
  same-repo sessions are never auto-swallowed; closing a thread keeps its
  sessions.

### Fixed
- `--db` was only accepted *before* the subcommand (`voyager --db X stats`);
  `voyager stats --db X` died with an argparse usage error. It is now
  accepted on either side.
- **Test-suite isolation** — the autouse fixture in `tests/conftest.py`
  redirects *everything* a test could reach by accident: a pathless `Store()`,
  the working directory, and **every adapter's storage globals plus the
  `HOME`/`USERPROFILE`/`APPDATA` fallbacks**, all pointed at a non-existent
  directory. A test that forgets `patch_paths` now discovers nothing and fails
  loudly instead of reading — or overwriting — real agent data
  (`tests/test_adapters.py` asserts that for all 8 adapters,
  `tests/test_cli.py` asserts the guard itself). Verified: a full run leaves
  `~/.voyager/index.db` and the agent session files byte-identical, and the
  suite passes with an empty `HOME`/`APPDATA` (the CI condition).
- **A test really did destroy real data, and only CI noticed**:
  `test_dsh_corrupt_zstd_is_reported` never redirected the DSH adapter, so on a
  machine with DSH sessions it took the first *real*
  `~/.dsh/sessions/*/session.jsonl.zstd` and wrote `b"NOT-ZSTD"` over it; on CI
  (no DSH data) it failed with `IndexError` instead — which is how it surfaced,
  as 6 red matrix jobs. The session (`dsh:session-a459ebf4…`, 111 events /
  12 messages / 56 tool calls) was rebuilt from the index — intact provider rows
  reused verbatim, the 32 oversized rows rebuilt from the normalized columns,
  plus synthetic `session` / `session/title` / `request/context` rows —
  validated by re-parsing (identical title/model/counts) and re-indexed cleanly.
  The test now redirects its adapter like every other adapter test.
- **Test-suite safety net** (earlier, same class): an argparse default in the
  `--db` plumbing could make a CLI test fall back to `~/.voyager/index.db` —
  the CLI then scanned the fixture paths and pruned the real index's sessions
  of that provider (it happened once, to this project's own index; the data was
  restored by re-running `voyager scan`, which is the point of a derived
  index).
- **Packaging**: the MCP dependency was undeclared, so a fresh
  `pip install -e .` + `python -m voyager.mcp_server` died with
  `ModuleNotFoundError: No module named 'mcp'`. Added `[mcp]`, `[all]` and
  `[dev]` extras, and the server now prints the exact install command
  instead of a bare traceback. The `voyager-mcp` console script mentioned
  in the docs now actually exists (`[project.scripts]`).
- `voyager search` treated `-`, `:` and quotes as FTS5 operators
  (`voyager search "pytest -q"` errored with `no such column: q`); queries
  are now passed as one quoted phrase, so any user text is a substring
  search.
- Antigravity adapter: tool calls were dropped because the printable-run
  scanner hard-coded a 16-char minimum while the tool step asked for
  4-char runs (`run_command`, `toolu_…` ids never matched). Short strings
  are now extracted as documented.
- Antigravity adapter: only `https://` remotes were detected; scp-style
  `git@host:org/repo.git` URLs in the init payload are now recognized too.

### Changed
- **Architecture diagram re-laid out** (`scripts/make_diagram.py`): the three
  columns are now a real grid — left/right card stacks have the same width
  (368px) and the same height (532px), both outer margins are 56px, the two
  column gaps are equal (88px), and the `Voyager Index` box (416px wide, its
  lines centred) sits exactly on the canvas centre line, vertically centred on
  the stacks. Title, subtitle and footer lines are centred instead of
  left-aligned, the column headings share one row, and the vertical bus lines
  are plain lines again (the old version drew arrowheads on them, which read as
  a stray downward arrow). Canvas is 1440×880 and every box is sized against a
  worst-case monospace advance (0.62em), so the picture holds with Consolas,
  DejaVu Sans Mono or Menlo — the old middle box overflowed its text area by
  32px. A vector version, `docs/screenshots/architecture.svg`, comes out of the
  same layout, and `tests/test_diagram.py` guards the invariants (`pillow` moved
  into the `dev` extra so CI checks it too).
- Install docs lead with an isolated CLI install (`pipx install
  "voyager[all] @ git+…"`) instead of the developer-only `pip install -e .`.
- `CONTRIBUTING.md` documents the fixture-based test workflow and the rule
  that a new adapter ships with its fixture + test.
- Packaging metadata for the eventual PyPI page: `readme`, `keywords`,
  `classifiers`, `[project.urls]`, and the version now matches the CHANGELOG
  (it still said 0.1.0 while the 0.2.0 section was already released).

### Planned
- **PyPI release** (`pipx install voyager` / `pip install voyager[all]`):
  the install docs already show the final three-line flow; publishing needs
  `python -m build` + `twine upload` under the maintainer's account (the
  wheel builds clean: `voyager-0.2.0-py3-none-any.whl`).
- **GitHub repository metadata**: topics are still empty — set them with
  `gh repo edit HarryHeYu/sessionFlow --add-topic ai,coding-agent,ai-agent,codex,claude-code,cursor,developer-tools,cli,mcp,sqlite,local-first,python`
  (or via the web UI). Homepage is unset as well.

## [0.2.0] — 2026-09-13

### Added
- **Cross-agent handoff** — `voyager handoff <id> --to claude|codex|grok`
  distills a session into a self-contained Context Package (goal,
  instructions, files, commands, errors, where the work stopped) and seeds
  a new session in the target agent; `--launch` starts it immediately.
  Non-launchable targets still get the package file.
- **`voyager continue [id]`** — one command to pick work back up: native
  resume for codex/claude/dsh/grok, automatic handoff package for the rest.
  Select the newest session, or by `--repo` / `--platform` / id prefix.
- **`voyager brief`** — compact digest of the last N hours of activity
  across all providers, designed to be read by an agent in one shot
  (`--hours`, `--repo`, `--limit`).
- **`voyager watch`** — keep the index current automatically; re-scans on a
  fixed interval, tolerates locked databases.
- **Four new adapters** — Grok CLI, Cursor (`state.vscdb`), Kiro IDE,
  Antigravity (experimental heuristic protobuf decode). Voyager now covers
  8 platforms.
- Global-instruction snippet for Codex (`AGENTS.md`) and Claude Code
  (`CLAUDE.md`) so agents discover voyager by default.

- **Docs** — `docs/API.md` (CLI + Python reference), `docs/FAQ.md`,
  real-output screenshots (`docs/screenshots/`), and a screenshot
  generator (`scripts/make_screenshot.py`).

- **MCP server** (`voyager-mcp` / `python -m voyager.mcp_server`) — exposes
  `voyager_brief/search/list/show/handoff` as native MCP tools; tested with
  Codex (`config.toml`), Claude Code (`claude mcp add`) and Cursor
  (`mcp.json`), so agents can query other agents' sessions without shell.

### Fixed
- Prune is now source-aware: sessions seeded without a source row are
  never auto-pruned, and a session is dropped only when ALL of its source
  files vanish from disk (previously an unrelated scan could wipe
  manually-seeded sessions).
- Prune could delete sessions of a multi-session artifact (one SQLite DB →
  N sessions) because `sources` was keyed per path; source bookkeeping is
  now `(provider, path, sid)`.
- `voyager show` crashed on sessions with file-history snapshots.
- Claude parallel tool calls: only the first `tool_result` block was kept;
  exit code 0 was swallowed by an `or`.
- Cursor/Antigravity: several type-coercion crashes on real data.

### Changed
- Documentation rewritten (EN + 简体中文), no roadmap jargon; platform
  capability table covers all 8 providers.
- Raw/content/FTS payloads are tiered (8KB / 600KB / 600B) — full data
  always remains at the provider source.

## [0.1.0] — 2026-09-13

### Added
- Initial release: adapters for Codex (rollout JSONL, continuation
  grouping), Claude Code (JSONL + file-history version chain), ZCode
  (SQLite), DSH (zstd JSONL).
- CLI: `scan / list / show / search / repo / export / resume / files /
  diff / stats`.
- SQLite + FTS5(trigram) index; idempotent incremental scans; raw and
  normalized events stored side by side.
- MIT license, English + Chinese README, platform reconnaissance doc.
