# Evidence, Fallback & Authority Boundaries (R34-B)

Status: maintained contract for the limited R34-B production hardening.

R34-B adopts only three evidence-backed components from R34-A. It does **not**
implement the full Evidence-aware State-first Continuity (ESFC) method, does
not change the default Continuation Compiler, and does not claim real-model
token savings or task-success improvements.

## 1. Provenance-bound checkpoint notes

`voyager.checkpoint_state.render_bundle_section()` now renders checkpoint
`state["notes"]` in a separate `## State Notes` section after `## Current Task
State`. The same renderer is shared by Full, Tiered and Delta bundles.

- Every note carries provenance: explicit notes say `source: explicit
  checkpoint note`; sourced notes show `source: <session> seq <n>` (or event
  id); notes without provenance say `UNVERIFIED: missing provenance`.
- Notes are **not** current decisions, constraints, blockers, or verified facts
  unless the structured Current Task State says so. The section heading states
  this explicitly.
- Note text is whitespace-normalized and bounded to 300 characters per rendered
  line with an explicit `[note truncated]` marker; the section is included in
  the existing budget keep-order after Current Task State, and budget trimming
  is reported in `## Budget notes`.
- A checkpoint with no notes produces no `## State Notes` section, so existing
  no-notes and legacy-checkpoint bundles keep their previous shape.
- The implementation does not copy R33-P0 phrase/keyword rules, does not render
  raw Render-All-Notes, and does not infer failure/obsolete status from natural
  language. Full failure-status selection remains deferred.
- Agent self-report notes remain notes; they do not override explicit user
  constraints, and notes from another WorkThread are never selected.

## 2. Explicit fallback contract

The existing planner remains the single owner of `requested_context_mode`,
`effective_context_mode`, `fallback_reason`, `refusal_reason` and delta
metadata. R34-B adds one additive fact: `checkpoint_available` on the canonical
`plan` projection.

- `checkpoint_available` is `true` when the resolved WorkThread has a readable
  checkpoint, `false` when it does not (or the request has no thread scope), and
  `null` for an ambiguous/invalid thread where no authoritative thread is
  selected.
- A normal Full request is not a fallback. With no checkpoint it still uses the
  existing Flat/Full compiler and does not fabricate a Current Task State.
- A Delta request without a checkpoint or with a legacy checkpoint without a
  frontier falls back to Full and reports `effective_context_mode: "full"` plus
  the existing reason (`no_checkpoint` /
  `legacy_checkpoint_without_frontier`).
- Invalid thread, ambiguous thread and other planner refusals are refusals, not
  fallbacks. No default thread is substituted.
- Delta generation never asserts model consumption. No delivery-acknowledgement
  protocol was added and no frontier was rewritten.
- No Store schema, Bridge schema, default strategy or Ranker behavior changed.

## 3. Agent-facing ambiguity refusal

Core keeps its documented read-only preview behavior:

- `current_work` omits `continuation` when a repo has several active
  WorkThreads and reports `thread_ambiguous`, candidates, default reason and a
  refused plan;
- `continue_context` still compiles its documented read-only preview, but
  carries the same ambiguity/refusal metadata.

The DSH Plugin is the strict Agent-facing boundary. When an actionable request
is ambiguous and no explicit `thread_id`/`session_id` was supplied:

- `sessionflow_continue` returns `context_authority: "DISAMBIGUATION"` with
  candidates, default reason and the canonical refused plan; it returns no
  `bundle`, no `preview_bundle`, and none of the withheld bundle metadata;
- `sessionflow_current_work` returns `context_authority: "DISAMBIGUATION"` with
  repo/has_thread, candidates, default reason and plan; it drops
  `continuation`, `checkpoint_summary`, the default `thread`, `members`,
  `lease`, `scope` and `session`;
- explicit `thread_id` or `session_id` keeps the normal bundle path;
- an invalid explicit selector remains an error and never falls back;
- no Store write, lease, pending attach, provider session selection or other
  side effect is added by refusal.

This is a structured output and exposure boundary, not proof that a model will
always obey the refusal text. Explicit Preview surfaces (Core API, stdio
Bridge, CLI preview) remain available and are not upgraded to actionable
context.

## 4. Compatibility and boundaries

- Bridge schema stays `1`; the Plugin still registers exactly seven tools; no
  required parameter was added; no Store/checkpoint schema change was made.
- The default Full/Tiered/Delta compilers, Ranker, Search and provider
  capability boundaries are retained.
- The Plugin ambiguous response is an intentional contract change: old
  consumers reading `preview_bundle` on that path will no longer find it.
  Explicit and unambiguous responses are unchanged.
- Old Core + new Plugin works when the Core supplies `thread_ambiguous` and
  candidates; old Plugin + new Core remains compatible but is not hardened
  because the old Plugin lacks the strict projection.
- R32-A.1 candidates remain frozen and are not modified by R34-B.

## 5. Evidence boundary and non-claims

- R34-A's single frozen Holdout did not pass the strict J2 Critical Fact Recall
  gate for full ESFC (P2 CR = 0.9333 < 0.95); full ESFC is not adopted.
- R34-A's character reductions are deterministic `chars/4` estimates, not
  measured model-token savings, and are not claimed as production gains.
- The limited components are supported by deterministic regression/replay
  evidence; no real model consumed context in R34-B.
- L3 remains `NOT VERIFIED`; cross-Agent real-model bidirectional continuation,
  model compliance with refusal, and all Provider automatic continuity remain
  outside this round's verified claims.
