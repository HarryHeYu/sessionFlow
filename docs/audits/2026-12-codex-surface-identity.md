# Codex surface identity and provider boundary audit

Date: 2026-12-05
Status: audit artifact. No schema, Bridge or provider split is proposed here.
Implementation note: R23C adds additive `raw_metadata.surface` and
`surface_evidence`; see [2026-12-codex-surface-metadata.md](2026-12-codex-surface-metadata.md).
Scope: current Core main `f7177e1e992464bece500a8658bb0dcda69177db` / tree `3140c648ff183a1b942ea3d0475da6c67165426e`.

## JYY/JYY1 REVIEW FRAME

This audit intentionally separates:

```text
intent ≠ specification ≠ implementation
program/system = state machine
observation over speculation
find the exact abstraction boundary
minimum runnable example
when model conflicts with machine, inspect source/spec
evidence provenance matters
same-source repetition is not independent evidence
actively search for counterexamples
make each hypothesis falsifiable
a passing check proves only what that check observes
state scope/boundary with every conclusion
```

Consequences for this audit:

- "Codex" is a user-facing name, not one storage shape or one capability scope.
- A capability is recorded only for the surface whose run produced the evidence.
- The 2026-09-28 zero-touch run is one dated Codex CLI observation, even when repeated in three documents.
- Passing app-store tests prove app-store ingestion, not Desktop, Cloud or Remote parity.

## Surface taxonomy

Audit labels only; no public provider split is performed.

| Surface | Candidate storage | Expected identity | Indexing status |
|---|---|---|---|
| Codex CLI | `~/.codex/sessions/.../rollout-*.jsonl` | codex-cli | Real; rollout discovery and parse |
| Codex IDE / VS Code | `thread_history_*.sqlite`, `state_*.sqlite`, `sqlite/codex-dev.db` | codex-ide | Real; app-store item mapping |
| Codex desktop Codex mode | app/thread store, no distinct local enum observed | codex-desktop | App-store path may cover it, but not distinctly verified |
| Codex remote / cloud | cloud task workspace; local catalog metadata only | codex-remote / codex-cloud | No turn-level indexing observed |
| ordinary ChatGPT Chat | Chat/Work catalog metadata | chatgpt-chat | Metadata seen by Codex adapter; no turns imported |

## C1–C6 answers

- **C1 — Codex CLI local sessions discovered/indexed?** Yes. Rollout discovery and parsing are real and surface-scoped to CLI/exec.
- **C2 — Codex IDE / VS Code local sessions discovered/indexed?** Yes. They are indexed from `thread_history_*.sqlite`, not from rollouts.
- **C3 — Codex Desktop local sessions discovered/indexed?** Not distinctly verified. The app-store path may cover desktop-owned threads, but no explicit desktop source label or desktop-only test exists.
- **C4 — Codex remote/cloud tasks local representation?** No turn-level representation was found or indexed. Only catalog metadata is visible.
- **C5 — ordinary ChatGPT Chat conversations seen by the Codex adapter?** Yes, as `source_kind=chatgpt` metadata rows.
- **C6 — metadata only or wrong turns under `provider=codex`?** Metadata only in the observed no-local-items case. `test_a_cloud_thread_is_not_invented` pins the no-fake-turns boundary.

```text
CHATGPT CLOUD METADATA OBSERVED BY CODEX ADAPTER
BUT NOT IMPORTED AS CHATGPT TURNS
```

This remains a provider-boundary smell, not a demonstrated misclassification.

## Spec / implementation drift

`voyager/adapters/codex.py` already documents and implements two shapes:

1. CLI/exec rollouts under `~/.codex/sessions`;
2. app/IDE thread items in `thread_history_*.sqlite`, with metadata from `state_*.sqlite` and `sqlite/codex-dev.db`.

But older documentation still says:

- CLI / VSCode / Desktop all use rollout JSONL;
- `SOURCE_PATHS["codex"]` is only `~/.codex/sessions`;
- the Codex discovery note is just `rollout JSONL`.

Classification:

```text
SPEC / IMPLEMENTATION DRIFT
```

## Capability evidence scope

The dated `ZERO_TOUCH_LIVE_VERIFIED` result is surface-scoped:

```text
LIVE_VERIFIED on Codex CLI
```

It does **not** establish that IDE, Desktop, Remote, Cloud or ordinary ChatGPT Chat are zero-touch verified. The same applies to `codex resume`: `CodexAdapter.can_resume = True` describes the CLI resume command.

## Product terminology boundary

Keep these separate:

- authentication identity: signing in with a ChatGPT account;
- product surface: Chat, Work, Codex;
- Codex client: CLI, IDE extension, desktop Codex, cloud task;
- conversation history: what each surface actually stores;
- provider classification: `provider=codex` in sessionFlow.

Shared login does not imply shared Chat and Codex history. Official OpenAI product pages are summarized as `EXTERNAL PRODUCT FACT` in the R23B scratch report; they are not repository implementation evidence.

## Provider split decision

`provider=codex` is coarser than source surface, but splitting public providers now would affect session IDs, Store queries, CLI filters, saved filters, WorkThread membership, provenance, verification matrix, Plugin and Bridge compatibility.

Preferred model:

```text
provider = "codex"
surface = "cli" | "vscode" | "desktop" | "remote" | "cloud"
```

or reuse existing `Session.agent` / `raw_metadata` if sufficient. No schema change is made in this audit.

## Verdict

```text
CODEX CORE SUPPORT IS REAL,
BUT SURFACE IDENTITY IS UNDER-SPECIFIED
```
