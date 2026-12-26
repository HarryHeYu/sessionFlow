# Codex surface metadata design

Date: 2026-12-05
Status: implementation design and contract note. No Store, Bridge or provider-namespace change.
Baseline: Core `86cd6b9a26836d6798b83f05f50b1e7ca9096876` / tree `b6f435d30af0793575e2f95582d9e8bcc3c636a0`.

## JYY/JYY1 DESIGN REVIEW

```text
intent != specification != implementation
state machine and explicit state ownership
observation over speculation
minimum runnable reproduction
put assumptions into data/contracts

surface-scoped evidence
same-source evidence is not independent evidence
search for counterexamples
make claims falsifiable
do not let a passing test prove a broader statement than it observes
```

The intent is to make each emitted Codex session explain which observable producer shape created it. The implementation must not turn that intent into a schema change, a provider split or a guess about unobserved surfaces.

State ownership:

```text
producer evidence -> adapter annotation -> raw_metadata.surface
raw_metadata.surface_evidence -> why that value was chosen
```

`unknown` is an explicit state. Absence of the keys in older rows is also read as unknown; no bulk rewrite is performed.

## Representation decision

```text
OPTION B
provider = "codex"
raw_metadata["surface"] = observed surface
raw_metadata["surface_evidence"] = source field that justified it
```

`Session.agent` is not used: the current model has no `agent` field in `SESSION_FIELDS`, no `sessions.agent` column and no writer path. Adding it would require a model/schema change. `raw_metadata` already persists provider-native metadata in `raw_metadata_json` and is exposed by JSON/export reads.

No Option C: no counterexample requires a new column or migration.

## Surface vocabulary

Emitted values:

```text
cli
cli_or_exec
vscode
app
rollout
unknown
```

Reserved but not emitted in this implementation:

```text
desktop
remote
cloud
```

There is no local producer evidence that distinguishes those surfaces from `app` or catalog metadata. The adapter does not guess them.

`chatgpt` is not a surface value. A `source_kind="chatgpt"` catalog row with no local items remains metadata-only: no session, no events.

## Source-of-truth precedence

Rollout artifact:

1. explicit `session_meta.source`;
2. explicit `session_meta.originator`;
3. no explicit producer label -> `surface="rollout"`, evidence `rollout_artifact`.

A rollout file or path under `~/.codex/sessions` does not prove CLI. The shipped fixture has `originator="codex_vscode"` and `source="vscode"`. An unknown explicit label maps to `unknown`, not to a guessed surface.

App/IDE store:

1. explicit `state.threads.source`;
2. explicit `catalog.source_kind` when it is a known surface-like value;
3. local item rows with no source field -> `app`;
4. unknown/unrecognized values -> `unknown`;
5. `catalog.source_kind="chatgpt"` is non-surface metadata and cannot create a session by itself.

Duplicate content:

- rollout content outranks app-store content;
- if catalog metadata disagrees with the rollout surface, the rollout surface is preserved and `raw_metadata["surface_conflict"]` records the disagreement;
- no source silently overwrites another source's turns.

## Required design table

| Producer evidence | provider | surface/agent | confidence | Notes |
|---|---|---|---|---|
| rollout artifact with `source="vscode"` | `codex` | `vscode` | explicit | evidence `session_meta.source`; shipped fixture proves rollout is not always CLI |
| rollout artifact with `originator="codex_cli"` | `codex` | `cli` | explicit | evidence `session_meta.originator`; no path guess needed |
| rollout artifact with no producer label | `codex` | `rollout` | observed shape | evidence `rollout_artifact`; not promoted to CLI |
| rollout path outside expected root, no producer label | `codex` | `rollout` | observed shape | extension/path alone cannot prove CLI |
| `state.source="cli"` | `codex` | `cli` | explicit | evidence `state.source` |
| `state.source="vscode"` | `codex` | `vscode` | explicit | evidence `state.source` |
| `state.source="exec"` | `codex` | `cli_or_exec` | explicit, conservative | `exec` is a CLI-family producer, not Desktop |
| `state.source="new_future_surface"` | `codex` | `unknown` | unrecognized | evidence `state.source(unrecognized)`; never guessed |
| `catalog.source_kind="chatgpt"`, no local items | none emitted | none | metadata-only | no session, no events, no surface |
| local thread items with no source field | `codex` | `app` | observed shape | evidence `thread_history_artifact` |
| same native session in rollout and app store | `codex` | rollout surface | content source preserved | catalog disagreement is recorded in `surface_conflict` |

## Invariants

```text
provider remains "codex"
session.id remains codex:<native-id>
native_session_id unchanged
Store schema unchanged
migration count unchanged
Bridge schema unchanged
verification state vocabulary unchanged
capability evidence remains surface-scoped from R23B
```

## Boundaries

Session surface is not event provenance. `surface="vscode"` says where the session came from; it does not set `events.origin`. Event origin remains the provenance classifier's separate, NULL-capable state.

Capability state is not derived from surface metadata. Adding `surface` does not turn a `UNIT` observation into `LIVE_VERIFIED`, and does not widen R23B's CLI-only zero-touch evidence.

## Explicit non-claims

```text
NO proof of Desktop live operation
NO proof of Remote
NO proof of Cloud
NO ordinary ChatGPT Chat ingestion
NO Native Resume expansion
NO provider split
NO schema change
NO release
```

Older rows without `surface` remain valid. Readers must treat the absent key as unknown and must not rewrite the database.
