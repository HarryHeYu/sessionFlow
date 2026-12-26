# Delta Continuation & Incremental Handoff

> Stop resending history the checkpoint already knows; send the current state and only what changed after it.

This document is the product contract for R27. It was written before the
implementation and is the authority for what R27 is allowed to change.

Delta Continuation is **checkpoint-based incremental work context**. It is not a
summary diff, not transcript truncation, and not a new memory system.

## 1. Product model

| Concept | Definition |
|---|---|
| Session | One provider conversation, normalized into canonical `Session` / `Event` rows. |
| WorkThread | One task across multiple sessions and providers. It owns membership, goal and lifecycle. |
| Checkpoint | An explicit current-state snapshot plus a known history frontier. |
| Delta | Canonical new evidence after that frontier. |
| Delta Continuation | Checkpoint current state + delta + fresh runtime state. |

The product equation is:

```text
Latest Checkpoint
+
Changes after checkpoint
+
Fresh runtime state
=
Delta Continuation Bundle
```

The problem R27 solves is repeated full-history recompilation:

```text
Codex -> Claude -> DSH -> Codex
```

Without delta, stable decisions, constraints and older evidence are resent on
every handoff. With delta, the stable task truth stays in the checkpoint, and
the next agent receives only the current state plus indexed changes after the
checkpoint.

## 2. What Delta is not

A delta must never be defined as:

- the last N messages;
- a timestamp cutoff alone;
- a `git diff` alone;
- an LLM summary;
- a string diff of two bundles;
- a diff of provider-native transcript files.

The canonical delta source is the indexed Store:

```text
Session / Event / WorkThread state
```

Git may contribute supplemental working-state evidence, but it is not the
authority for conversation or decision changes.

## 3. What Delta is

A delta is the set of canonical evidence rows after a checkpoint's immutable
frontier:

- new events in sessions already belonging to the WorkThread;
- all relevant events from sessions attached after the checkpoint;
- new thread-level evidence where the Store has canonical ordering for it;
- no event bodies already covered by the checkpoint frontier;
- no invented provenance.

Every delta event keeps its existing provenance: session, seq and digest (or
the current equivalent bundle provenance fields). Compact rendering may drop
low-priority metadata under budget, but it may not silently relabel or fabricate
event origin.

## 4. Frontier correctness guard

R26 records `through_ts` as a watermark. R27 does **not** assume that a wall-clock
cutoff is sufficient.

Naive selector, forbidden as the only boundary:

```sql
WHERE e.ts > checkpoint.through_ts
```

Counterexamples that make timestamp-only selection unsafe:

- two events with identical timestamps;
- an event indexed later with `ts == through_ts`;
- coarse provider timestamp precision;
- canonical order based on `seq` / `id` rather than timestamp;
- an event after the checkpoint with a smaller timestamp due to provider clock
  or indexing order.

R27 therefore introduces a canonical frontier. If a legacy checkpoint has only
`through_ts` and no strong frontier, it is not treated as equivalent.

### Frontier representation

The canonical frontier is stored as additive JSON on the checkpoint:

```text
checkpoints.frontier_json
```

Version 1 shape:

```json
{
  "version": 1,
  "sessions": {
    "<canonical-session-id>": {
      "max_seq": 42,
      "max_event_id": "..."
    }
  },
  "thread_events": {
    "max_id": 18,
    "max_ts": 1765000000.0
  }
}
```

`thread_events.max_ts` is recorded for humans; `max_id` is the append-only
boundary used for correctness. The invariant is that the frontier records an
immutable ordered boundary, not a timestamp:

```text
(session_id, seq, event_id)
```

For a member session already present at checkpoint creation, delta includes
events whose canonical order is after the recorded boundary. For a session that
was not a member at checkpoint creation, all of its relevant events belong to
the delta.

### Frontier requirements

A frontier must be:

- deterministic;
- immutable once the checkpoint is created;
- canonical-order aware;
- independent of wall-clock uniqueness;
- able to determine before / after;
- able to represent multiple member sessions;
- able to handle sessions attached after checkpoint creation.

A frontier is computed from the canonical Store at checkpoint creation. It is
not guessed backwards from prose, session titles or provider-native files.

## 5. Backward compatibility and fallback

Existing full continuation remains the default:

```text
context_mode = full
```

R27 introduces explicit delta mode via `--delta`. It does not change the default
for existing users or callers.

### No checkpoint

```text
voyager continue --delta
```

with no checkpoint must not produce an empty bundle. It falls back to full:

```text
Delta unavailable: no checkpoint; using full continuation.
```

The result must expose:

```json
{
  "requested_context_mode": "delta",
  "effective_context_mode": "full",
  "fallback_reason": "no_checkpoint"
}
```

### Legacy checkpoint without frontier

A checkpoint that has `through_ts` but no canonical `frontier_json` is treated
as:

```text
delta_available = false
fallback_reason = legacy_checkpoint_without_frontier
```

It falls back to full unless a future contract can prove deterministic frontier
reconstruction. R27 does not reconstruct or guess.

### Zero new events

A valid frontier with zero new canonical events is not a fallback. The bundle
contains:

```text
Goal
Current Task State
No indexed events since checkpoint
Fresh runtime state
```

## 6. CLI surface

Initial explicit surfaces:

```bash
voyager continue --delta
voyager switch codex --delta
voyager handoff <source> --to codex --delta
```

All entry points continue to call the existing unified handoff engine:

```text
continuity.handoff_thread()
```

or the current D14 engine. There is no second handoff engine:

```text
NO handoff_delta_v2()
NO switch_delta()
NO continue_delta()
```

The only representation switch is additive:

```text
context_mode: full | delta
```

`voyager merge --delta` is intentionally not added. Merge defines or combines
context scope; it does not naturally mean "continue from the latest checkpoint".
The engine may accept `context_mode` internally, but each caller decides whether
the option is exposed.

## 7. Delta bundle structure

A delta bundle keeps the checkpoint ahead of new evidence:

```markdown
## Goal

...

## Current Task State

Checkpoint: chk_...
...

## Changes Since Checkpoint

### New Sessions
...

### New Decisions/Evidence
...

### Commands and Results
...

### Files
...

## Runtime State

...
```

Human-readable bundles must state:

```text
Context mode: delta
Base checkpoint: chk_...
```

JSON results include additive fields such as:

```json
{
  "context_mode": "delta",
  "base_checkpoint_id": "...",
  "delta_available": true
}
```

Exact field names follow the existing result contract where one already exists.

## 8. Current-state authority

Checkpoint state remains authoritative for explicit current truth:

- goal;
- decisions;
- constraints;
- TODO;
- blockers;
- last verification;
- files;
- notes.

Delta is new evidence, not an automatic semantic overwrite.

Example:

```text
Checkpoint decision: Bridge schema stays 1
Delta evidence: assistant said "Maybe change schema to 2"
```

The system must not rewrite the current decision to schema 2. It shows the later
statement as new evidence. Only a new explicit checkpoint or explicit command
may change current state.

No automatic semantic reconciliation, inference or LLM refinement is part of
R27.

## 9. Budget behavior

Delta's purpose is reducing repeated context, not merely shortening strings.
In a fixture with a long pre-checkpoint history and few new events:

```text
delta excludes all pre-frontier event bodies
delta includes checkpoint state + new events + fresh runtime state
```

Recommended priority order in delta mode:

```text
0 Goal
1 Current Task State
2 explicit constraints / blockers
3 fresh runtime state
4 delta events
5 optional supporting metadata
```

With `--budget compact --delta`, these must survive before delta evidence is
trimmed:

```text
Goal
Current Task State
explicit constraints
blockers
```

Delta mode must not carry large pre-checkpoint historical evidence bands.

## 10. Runtime state

A checkpoint is a snapshot, not a claim that runtime state is frozen. Delta
bundles still re-read lightweight runtime state:

- lease;
- pending attach;
- latest target / session metadata;
- current git state where the existing engine already provides it.

New sessions attached after checkpoint creation must appear in delta even when
they were absent from the frontier.

## 11. Git supplement

If the checkpoint records a valid HEAD and git history is reachable, a delta
bundle may show:

```text
commits/files changed since checkpoint HEAD
```

Git failures are fail-soft. Git is never the sole delta authority:

```text
git unchanged -> therefore no delta
```

is forbidden, because conversation and decisions can change without code
changes.

## 12. API, Bridge, Plugin and UI impact

Core result contracts may gain additive fields:

```text
requested_context_mode
effective_context_mode
checkpoint_id
delta_event_count
fallback_reason
```

Raw frontier internals are not public API.

Bridge schema remains `1` unless an explicitly justified additive field is
required. The Plugin does not consume delta in R27. No new DSH tool, MCP tool,
VS Code UI, PyPI work or version bump is part of R27.

The engine contract is not CLI-only; a future Context Composer can offer Full
and Delta without a rewrite.

## 13. Lifecycle boundaries

R27 does **not**:

- automatically create a checkpoint after handoff;
- introduce a delivery cursor;
- use the last handoff as a delta baseline;
- change evidence verify semantics;
- change digest format or size;
- change checkpoint append-only semantics;
- expand closed-thread or ambiguous-thread contracts.

The delta baseline is always the latest explicit checkpoint. A handoff success
does not prove that new evidence has been confirmed as current state.

## 14. Example

```bash
voyager thread checkpoint auth-refactor \
  --constraint "Bridge schema stays 1" \
  --todo "Run Windows regression"

# more work happens...

voyager continue --thread auth-refactor --delta

voyager switch codex --thread auth-refactor --delta
```

Expected explanation:

```text
Base checkpoint: chk_...
New evidence: 14 events across 2 sessions
Context mode: delta
```

## 15. Release position

R26 and R27 are one product capability pair:

```text
R26 = new structured WorkThread state model
R27 = new incremental continuation mode
```

Together they ship as Core `v1.7.0`. README names `v1.7.0` as the current
release and includes checkpoint and delta functionality.

## 16. Product language

Use precise language:

> Delta continuation removes checkpoint-covered canonical history and carries only explicit current state plus new indexed evidence.

Do not claim:

- perfect context compression;
- automatic memory;
- semantic understanding;
- LLM-quality summarization.

## 17. Explicit non-goals for R27

- No `voyager merge --delta`.
- No automatic checkpoint after handoff.
- No delivery cursor.
- No last-handoff baseline.
- No LLM refinement.
- No provider-native transcript diff.
- No Bridge schema break.
- No Plugin, MCP or VS Code feature.
- No version bump, tag, Release or HelloGitHub change.
- No R28 Capability-aware Switch Planner.
