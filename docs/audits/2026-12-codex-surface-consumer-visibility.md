# Codex surface consumer visibility and contract necessity

Date: 2026-12-06
Status: audit artifact. No production, Store, Bridge, MCP, Plugin, UI or release change.
Baseline: Core `e2dbe13dd6e05ac82c6d1a3a87971c26059b1ab7` / tree `a282ff5b73cd58a67f878dffca8d23dfc49cd4f9`; Plugin `667b573994b8d108970b2aebddc2b64eb1856cfc` / tree `3b32bd7974f9762d519a9a1154387361087f24f3`.

## JYY/JYY1 CONSUMER-BOUNDARY REVIEW

```text
state ownership
intent != specification != implementation
observation over speculation
architecture = data flow + ownership
special values propagate along dependencies
minimum runnable reproduction

a passing check only proves the observed layer
evidence must remain surface-scoped
actively seek counterexamples
do not turn implementation availability into consumer necessity
independent consumer requirements must be independently evidenced
```

The state is owned by `CodexAdapter` and persisted as provider-native `raw_metadata_json`. The audit follows readers and projections instead of treating implementation availability as a reason to propagate the field.

Canonical meaning is unchanged from R23C:

```text
raw_metadata.surface = observed producer shape
```

It is not capability, event provenance, resume capability, UI mode, or authentication identity.

## Goal

```text
MINIMUM NECESSARY VISIBILITY
```

The question is where surface information should stop, not how widely it can be copied.

## Data-flow summary

| Boundary | Visibility | Decision basis |
|---|---|---|
| CodexAdapter → `Session.raw_metadata` | PRESENT | adapter writes `surface`, `surface_evidence` and sometimes `surface_conflict` |
| `Session.raw_metadata` → Store | PRESENT | serialized as `raw_metadata_json`, no truncation |
| CLI human `list` / `show` | DROPPED | no raw metadata projection |
| CLI `list --json` / `show --json` | PRESENT only as encoded `raw_metadata_json` | requires consumer-side `json.loads`; no parsed field |
| `export --format json` | PARSED | `session.raw_metadata.surface` is losslessly exported |
| `export --format md` | DROPPED | static transcript projection has no raw metadata |
| Local API `sessions()` | PARSED | `_row()` decodes `raw_metadata_json` |
| Local API `overview()` / `thread_detail()` | DROPPED | tight projections omit surface |
| `thread_timeline` | NOT USED | zero `raw_metadata` / `surface` references; task lifecycle semantic |
| Continuation Bundle / handoff / merge / switch | NOT USED | zero `raw_metadata` references in continuity/ranker/handoff |
| MCP tools | DROPPED / encoded-only exception | formatter tools omit metadata; `_row()` drop is dead code; `voyager_current` may include encoded `raw_metadata_json` in `latest_session` |
| Plugin `sessionflow_*` | NOT USED | no production surface references or branching |
| VS Code Selector / Timeline / Composer | NOT USED | no surface references; Composer ignores `raw_metadata` from `sessions[]` |

Synthetic probes confirmed parsed API/export visibility and encoded-only CLI JSON visibility. No real provider data was used.

## Consumer necessity decision

| Consumer | Sees surface now? | Correctness need? | Decision |
|---|---|---:|---|
| CLI human list/show | no | no | KEEP_HIDDEN |
| CLI list/show `--json` | encoded only | no | ALREADY_AVAILABLE |
| JSON export | parsed | no | ALREADY_AVAILABLE |
| Markdown export | no | no | KEEP_HIDDEN |
| Local API `sessions()` | parsed | no | ALREADY_AVAILABLE |
| API `overview()` / `thread_detail()` | no | no | KEEP_HIDDEN |
| `thread_timeline` | no | no | KEEP_HIDDEN |
| Continuation Bundle | no | no | KEEP_HIDDEN |
| MCP list/show/search/current | no / encoded JSON only | no | KEEP_HIDDEN |
| Plugin / Bridge | no | no | KEEP_HIDDEN |
| VS Code Selector / Timeline / Composer | no | no | KEEP_HIDDEN |

No current consumer satisfies the falsifiable necessity rule:

```text
no wrong action
no wrong resume
no wrong capability claim
no wrong routing
no wrong verification interpretation
no existing UI contract promising surface identity
no existing caller branching on surface
```

Therefore:

```text
NO CONTRACT EXPANSION NEEDED
```

## MCP privacy boundary

Provider-native metadata can contain implementation details, paths, provider-specific values and internal identifiers. MCP search/read/handoff/merge flows do not make surface-sensitive actions.

```text
KEEP SURFACE HIDDEN FROM MCP
```

Do not expose all `raw_metadata` in MCP. If a future real requirement appears, expose only a normalized `surface` field at that boundary.

## Bridge boundary

`BRIDGE_SCHEMA_VERSION = 1` is documented to bump when an op request or response shape changes, while distribution docs say additive changes never bump. Exact-key tests also pin some response shapes. No current consumer need justifies entering that compatibility question.

```text
DO NOT CHANGE BRIDGE SCHEMA
```

## Plugin and UI boundary

```text
PLUGIN SURFACE REQUIREMENT = NONE
UI SURFACE REQUIREMENT = NONE
```

The seven DSH plugin tools have no surface parameter, branch or response need. VS Code Selector, Timeline and Composer consume provider/lifecycle/source-state fields; no resume button, capability badge or surface identity contract is present. Real Extension Host verification remains out of scope and Core #59 remains BLOCKED.

## Counterexamples

- `vscode` and `rollout` sessions produce identical decision-consumer behavior; only diagnostic export/API differs.
- `surface=unknown` is preserved and does not hide a session or force a CLI assumption.
- Old rows without the key continue to work; no migration or backfill.
- `surface_conflict` is preserved for diagnostics and is not silently resolved by any consumer.

## Residual: Native Resume evidence gap

Current Codex rollout sessions can be marked `can_resume=True` with `resume_cmd="codex resume <native>"` even when their observed surface is explicitly `vscode`. No resume code branches on surface. R23B live evidence was Codex CLI only. This is classified as:

```text
RESUME SURFACE CONTRACT UNKNOWN
```

Core #96 tracks this focused evidence/contract residual. It is not a proven runtime failure and was not changed in R23D. It also records the capability-granularity residual: provider-level capability state cannot by itself express surface-scoped evidence. Do not split the provider to address it.

## Transient DB flake

The earlier single readonly-DB full-suite failure remains `TRANSIENT / INCONCLUSIVE`: isolated retry passed, full rerun passed, and both PR and post-merge CI passed. No bug was opened for it.

## Final decision

```text
R23D CONSUMER VISIBILITY AUDITED
NO CONTRACT EXPANSION NEEDED
NO RELEASE
```

No production code, Store schema, Bridge schema, MCP output, Plugin tool, UI projection or release artifact changed.
