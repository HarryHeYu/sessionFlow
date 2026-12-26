# WorkThread Checkpoint & Structured Current State

> History tells us what happened.
> A checkpoint tells the next agent what remains true now.

This document is the product contract for R26. It was written before the
implementation and is the authority for what R26 is allowed to change.

## 1. Product model

| Concept | Definition |
|---|---|
| Session | One provider conversation, normalized into canonical `Session` / `Event` rows. |
| WorkThread | One task across multiple sessions and providers. It owns membership, goal and lifecycle. |
| Checkpoint | An explicit, immutable snapshot of the current task state at one point in time. |

A WorkThread without a checkpoint is still a history collection: it says which
sessions belong to the task. A WorkThread with a checkpoint also says what is
currently true.

A checkpoint is **not**:

- LLM memory;
- a chat summary;
- hidden personalization;
- provider-native state;
- automatic truth.

It is:

- local to the Voyager index;
- inspectable;
- deterministic where derived;
- explicit where user-authored;
- WorkThread-scoped;
- versioned and history-preserving.

The core promise is deliberately narrow:

```text
Event history != Current state
```

History may contain `Decision: use schema 2` followed later by
`Decision: keep Bridge schema 1`. The checkpoint must express the surviving
state (`Bridge schema remains 1`), not present both claims as equally current.

## 2. Design constraints

1. **Deterministic first.** Core derives state from indexed events, git state
   and explicit user flags only. No network, no LLM, no hidden model inference
   (D10).
2. **Explicit state is explicit.** The compiler may not decide which sentence
   is a decision, which blocker is resolved, or which TODO is complete.
3. **Append-only.** A checkpoint is immutable after creation. Corrections
   create a new checkpoint; old checkpoints remain inspectable.
4. **Small and stable.** A checkpoint is a few KB of current state, not a
   pre-generated Continuation Bundle and not a second copy of session history.
5. **Provenance is never faked.** Derived items keep event/session references.
   Explicit items are marked `explicit`; they never invent `seq` or `digest`.
6. **Backward compatible.** Existing indexes open and migrate additively.
   Nothing in the migration deletes or rewrites sessions, events, threads or
   old checkpoints.

## 3. Structured state model

The canonical state body has eight dimensions:

```text
GOAL
DECISIONS
CONSTRAINTS
TODO
BLOCKERS
LAST VERIFICATION
FILES
NOTES
```

| Field | Meaning | Default source |
|---|---|---|
| `goal` | What the task is currently trying to finish. | WorkThread goal; `--goal` overrides this checkpoint only. |
| `decisions` | Currently valid technical decisions. | Explicit `--decision`; deterministic event extraction may add provenance-bearing items. |
| `constraints` | Rules the next agent must obey. | Explicit `--constraint`. Highest retention priority. |
| `todo` | Open actions at this checkpoint. | Explicit `--todo`; never auto-closed by keyword matching. |
| `blockers` | Conditions preventing progress. | Explicit `--blocker`. |
| `last_verification` | Most recent meaningful verification. | Deterministic scan of recent thread events. |
| `files` | Relevant files, with reliable classification only. | Deterministic from indexed file events and git state. |
| `notes` | Explicit supplementary state; rendered separately with provenance, never promoted into current decisions. | Explicit `--note`. |

Every item is stored as a structure, not a bare string:

```json
{
  "text": "Keep Bridge schema at 1",
  "source": "explicit",
  "source_session_id": null,
  "source_event_id": null,
  "source_event_seq": null,
  "source_digest": null
}
```

Derived items fill the source fields from the event that produced them.
Explicit items leave them `null`. The UI and bundle renderers must say
`explicit checkpoint state` for explicit items.

### Goal semantics

- If the WorkThread has a goal, a new checkpoint carries it by default.
- `--goal` changes only the checkpoint's `state_json.goal`.
- It does **not** update `threads.goal`. A separate explicit thread command is
  required for canonical thread mutation.

### TODO semantics

A TODO is open at the checkpoint where it is written. It is not closed because
a later chat contains `done`, `fixed` or similar words. If a later checkpoint
omits it, the current state simply no longer claims it is open.

### Constraint semantics

Explicit constraints are safety-critical. They stay in the highest-priority
bundle band and must survive compact budgets before older evidence.

## 4. Checkpoint identity and watermark

Each checkpoint has:

- `id`: immutable, unique, generated at creation;
- `thread_id`: owning WorkThread;
- `created_at`: creation time;
- `state_json`: the structured current state;
- `through_ts`: the high-water mark covered by this state.

`through_ts` is computed deterministically as the newest timestamp among the
thread's member sessions, their events, and thread lifecycle events at creation
time. It is a **human-facing watermark**, not a safe selector.

R27 proved that equal timestamps, coarse provider clocks and canonical
`(seq, id)` ordering make a timestamp cutoff insufficient. Delta continuation
therefore uses the immutable `frontier_json` introduced in R27; see
[DELTA_CONTINUATION.md](DELTA_CONTINUATION.md). R26 checkpoints without a frontier
remain readable and fall back to full continuation.

## 5. Chosen abstraction boundary

R26 reuses the existing append-only `checkpoints` table as the abstraction
boundary. It does not create a second store and does not smuggle state into
`raw_metadata`, session titles or loose JSON files.

The table is extended additively:

- `state_json TEXT` — normalized structured current state;
- `through_ts REAL` — coverage watermark;
- existing columns remain readable and unchanged.

The migration is additive and guarded: existing rows keep their old values,
and old databases gain the new columns on open. No destructive migration is
permitted. The `meta.schema` marker remains an informational counter, not a
breaking version gate.

| Schema fact | R26 value |
|---|---|
| Old schema version | v1.6.4 Store schema: `checkpoints` exists without `state_json` / `through_ts`. No integer Store schema version is incremented. |
| New schema version | Same Store schema version; `meta.schema` remains informational and unchanged. Only the two additive columns are new. |
| Migration path | `init_checkpoint_schema()` runs on write paths only: `CREATE TABLE IF NOT EXISTS`, then `ALTER TABLE checkpoints ADD COLUMN` for each missing R26 column. It is idempotent and commits in place. |
| New columns | `checkpoints.state_json TEXT`, `checkpoints.through_ts REAL`. No new table and no new index. |
| Foreign key | `checkpoints.thread_id -> threads(id)` is unchanged; no cascade and no automatic deletion. Old sessions, events and WorkThreads are untouched. |
| Open v1.6.4 DB | The first checkpoint write adds the columns automatically; reads keep working before that write. |

A checkpoint row is immutable. The existing `update` command remains
append-only: it reads the prior checkpoint, applies the explicit change in
memory, and inserts a **new** checkpoint.

## 6. Automatic derived state

`voyager thread checkpoint <thread>` with no explicit flags must still create a
useful snapshot. It deterministically collects:

- thread identity and canonical goal;
- member sessions in WorkThread handoff order;
- latest member activity as evidence only;
- current lease and pending attach state;
- recent relevant files and commands from indexed events;
- last meaningful verification command, exit code and session;
- git state when the thread repo is known.

If a field cannot be derived reliably, it is omitted or reported `unknown`.
The compiler never guesses.

### Last verification

A conservative finder recognizes a small command family:

```text
pytest, ctest, npm test, cargo test, go test, make test, lint
```

Classification:

```text
exit code == 0        -> PASS
exit code != 0        -> FAIL
recognized, no result -> UNKNOWN
nothing recognized    -> UNKNOWN
```

The newest recognized result wins, even when an older result passed. stdout
containing `passed` never overrides a non-zero exit code.

### Files

File state distinguishes only reliable categories:

- `mentioned` — path appears in indexed events;
- `touched` — path appears in a file-write event;
- `git_changed` — path appears in `git status` for the thread repo.

A mentioned file is never reported as modified without evidence.

### Git state

If the repo can be determined, the checkpoint may record branch, HEAD, dirty
status, modified files and untracked count. Git probe failure is fail-soft: a
missing repo, detached HEAD or absent git binary never fails checkpoint
creation.

## 7. CLI contract

```bash
voyager thread checkpoint <thread> \
  --goal "Finish refresh-token hardening" \
  --decision "Keep token rotation" \
  --constraint "Do not change public API" \
  --todo "Add refresh-token replay test" \
  --blocker "Need stable DSH snapshot" \
  --note "Release only after full suite"

voyager thread status <thread>
voyager thread status <thread> --json
voyager thread checkpoint <thread> --json
```

- `checkpoint` is a write.
- `status` is a read and must not scan providers or acquire a lease.
- All explicit flags are repeatable.
- `checkpoint` uses the current index. It does not run a provider scan; R26
  does not add `--refresh`.
- Existing subcommands (`create`, `list`, `show`, `update`, `export`, `restore`)
  remain available.

The status output contains:

```text
THREAD
GOAL

DECISIONS
CONSTRAINTS
TODO
BLOCKERS

LAST VERIFICATION

FILES

RUNTIME
  lease
  pending attach
  latest provider/session

CHECKPOINT
  id
  created_at
  through
```

With no checkpoint, `status` succeeds and prints:

```text
No checkpoint yet.
Run:
voyager thread checkpoint <id>
```

Runtime state is still shown.

## 8. WorkThread lifecycle

Existing `active` / `closed` semantics do not change. R26 does not add
`planned`, `blocked`, `done` or `archived` states beyond existing lifecycle
commands.

- Reading `status` for a closed thread is allowed.
- Creating a checkpoint for a closed thread is allowed: a checkpoint is a
  statement of current state, not a lifecycle transition.
- Invalid or ambiguous thread prefixes fail loudly with `thread_not_found`
  semantics; no silent fallback.

## 9. Timeline and API

Checkpoint creation is derived into one compact `CHECKPOINT_CREATED` lifecycle
event by the canonical thread timeline, with timestamp, checkpoint id and counts
only. No duplicate `thread_events` row is written:

```text
Checkpoint created — 2 decisions, 3 TODO, 1 blocker
```

The full checkpoint body is not copied into the timeline.

Core API gains an additive `thread_status` projection equivalent to the CLI
status response. Existing thread detail responses are not broken.

Bridge schema remains `1`. Plugin tools remain seven. No MCP, VS Code or Plugin
UI change is part of R26.

## 10. Continuation Bundle integration

The newest checkpoint is consumed before older evidence:

```text
Checkpoint current state
> fresh runtime state
> recent session evidence
> older history
```

Every bundle with a checkpoint keeps `## Goal` first and places the checkpoint
section immediately after it, before ranked evidence and older history:

```markdown
## Goal
...

## Current Task State

Checkpoint: cp-...

Goal:
...

Decisions:
...

Constraints:
...

Open TODO:
...

Blockers:
...

Last Verification:
...
```

This section appears before bulk history evidence. Provenance is retained:
derived items cite their source event; explicit items say `explicit checkpoint
state`. When budget is tight, checkpoint constraints, blockers and goal stay in
a top-priority band.

When `state["notes"]` is non-empty, a separate provenance-bound section follows
`## Current Task State`:

```markdown
## State Notes

Historical notes; not current decisions or verified facts unless restated in
Current Task State above.

- <note text> [source: <session> seq <n>]
- <note text> [UNVERIFIED: missing provenance]
```

The notes section is shared by Full, Tiered and Delta. It never moves notes
into Current Task State; explicit notes show `explicit checkpoint note`, sourced
notes show their session/seq, missing provenance stays `UNVERIFIED`, and long
notes are bounded to 300 characters per rendered line with an explicit
truncation marker. `## State Notes` is included in the budget keep-order and
any trimming is named in `## Budget notes`. With no notes, no section is
emitted. See [EVIDENCE_AUTHORITY.md](EVIDENCE_AUTHORITY.md) for the R34-B
contract and non-claims.

## 11. Example

```text
WorkThread: auth-refactor

Goal
----
Finish refresh-token hardening.

Decisions
---------
- Rotation stays enabled.                 (explicit checkpoint state)
- Bridge schema remains 1.                 (explicit checkpoint state)

Constraints
-----------
- Do not change public session IDs.        (explicit checkpoint state)

TODO
----
- Add replay regression.
- Run full suite.

Blockers
--------
None.

Last verification
-----------------
pytest tests/test_auth.py -q
18 passed
PASS
source: codex:abc123 event 42

Files
-----
M voyager/auth.py
A tests/test_auth_replay.py
```

## 12. Limits, privacy and operations

- Per explicit item: 2,000 characters.
- Total checkpoint state body: 32 KiB.
- Over-limit input fails with an explicit message; it is never silently
  truncated into a misleading current state.
- Checkpoints live in the local SQLite index. They may contain code, project
  and task context. sessionFlow does not upload them. No telemetry or network
  code is added.
- `voyager doctor` understands the checkpoint table: table presence, required
  columns and orphan sanity. Missing checkpoints are not an error on an old
  index that has not used the feature.
- Checkpoints are part of the SQLite index and therefore survive normal index
  backup/export. No separate checkpoint export is required for backup.

## 13. Explicit non-goals for R26

- No R27 delta continuation.
- No automatic clustering or thread lifecycle expansion.
- No LLM refinement.
- No filesystem watcher.
- No Bridge schema bump.
- No eighth Plugin tool.
- No VS Code UI.
- No version bump, tag, Release or HelloGitHub change.
