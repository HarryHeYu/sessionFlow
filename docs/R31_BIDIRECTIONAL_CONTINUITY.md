# R31 — Codex ↔ DSH bidirectional continuity

**Status:** maintained. This page describes the *engineering contract* for a
Codex → DSH → Codex WorkThread chain. It does not claim a live provider ran the
chain. Evidence levels are stated separately at the end.

## Goal

One task, three distinct sessions, one WorkThread:

```text
Codex A
  → handoff bundle
  → DSH B retrieves and uses it
  → B joins the original WorkThread
  → B's new evidence returns through Adapter → Store → Bundle
  → Codex C retrieves the updated context
  → C joins the original WorkThread
```

Different providers do not share a native session format, and none is required
to. Continuity is the WorkThread plus the canonical indexed evidence, not a
converted transcript.

## A → B: DSH first retrieval

DSH has **no startup hook**. Installing the plugin only registers tools. A new
DSH session therefore does not receive context automatically.

The chain requires an explicit first model action:

1. `sessionflow_current_work` for the workspace (the default repo is the DSH
   workspace) — it answers "which WorkThread is this?", lists members and
   lease state, and carries a read-only continuation preview.
2. `sessionflow_continue` when the model wants the full context bundle, or an
   explicit `session_id` / `thread_id` when ambiguity was reported.

Distinguish these five states; none implies the next:

| State | Question |
|---|---|
| Plugin installed | Are the tools registered? |
| Tool available | Did the bridge answer `integration_info`? |
| Tool invoked | Did the model actually call one of the tools? |
| Context returned | Did the tool result contain the bundle? |
| Context used | Did the model's next action contain A's explicit constraint? |

A generated bundle file is **not** delivery. R31's L1 test models delivery with
an independent deterministic verifier over the returned tool text; it also has
a generated-but-not-retrieved control that fails the same verifier.

`voyager handoff ... --to dsh` writes the bundle, records a pending attach and
releases the WorkThread lease immediately because DSH has no direct launch
path. The CLI output says so; no native DSH resume is implied.

## B joins the WorkThread

`continuity.handoff_thread()` is still the only handoff execution engine. It
records a pending row for `(thread_id, target_provider)`. The next
`auto.resolve_pending_attaches()` pass — normally the post-scan continuity
pass — is the only resolver.

It attaches only when all of these hold:

- the indexed session's provider matches the pending target;
- the session is not already attached to any WorkThread;
- its `repo_root` / `cwd` matches the pending repo;
- it was born after the pending record, allowing a 120-second clock slack;
- a pending with `native_session_id` matches that exact native id;
- exactly one candidate claims the pending.

Ambiguity is a verdict, not a guess: two pendings claiming one session leave
the session unattached and mark both pendings `ambiguous`. Multiple active
WorkThreads in one repo are reported as `thread_ambiguous` with
`thread_candidates` and `thread_default_reason`; the `thread` field may identify
the most recently active candidate for display, but an unqualified
`current_work` does not compile a continuation preview and its plan is refused
with `refusal_reason=thread_ambiguous`. A caller must check `thread_ambiguous`
and retry with an explicit `thread_id`. A repeated scan cannot duplicate an
attach.

Native session identity is the DSH adapter's `dsh:<native-id>`. L1 deliberately
parses a synthetic DSH artifact through the real adapter; only the zstd
decompression primitive is replaced by plain UTF-8 text so the test does not
depend on an optional system package.

## B → C: evidence return and delta

New DSH evidence follows the normal path:

```text
DshAdapter.parse / scan
  → Store.replace_session
  → thread membership
  → build_continuation_bundle or build_delta_bundle
  → current_work / continue_context / handoff
```

A checkpoint frontier is canonical: sessions use `(seq, id)`, thread lifecycle
uses append-only integer ids, and `checkpoint.through_ts` is a human watermark
only. A session attached after the checkpoint contributes all of its events.

`continue_context(..., delta=True)` now compiles the same checkpoint delta
bundle that `handoff_thread(context_mode="delta")` compiles, and reports
`effective_context_mode`, `delta_available`, `delta_event_count`,
`checkpoint_id` and `fallback_reason`. Without a usable frontier it compiles
full context and says why; it never pretends a fallback was delta.

`api.current_work(..., delta=True)` uses the same compilation for its
continuation preview. The plugin continues to pass Core results through
verbatim; it does not compute a second bundle.

## C joins the WorkThread and concrete Codex surfaces

A Codex C session may join through the native-start pending path, using its
exact native id. The chain must not rely on `max(updated_at)` or on recency as
intent.

Native resume is per session, re-derived when asked:

| Surface | Resume answer | Continuation path |
|---|---|---|
| Codex terminal UI | `codex resume` when the source is live | native resume or bundle |
| Codex VS Code / Desktop | no Voyager-built native resume | bundle |
| `codex exec` | no generic native resume assumed | bundle |
| `SOURCE_MISSING` | refuse native resume | retained history + bundle |
| unknown / subagent / mismatched surface | no claim | bundle |

Provider-wide capability never overrides a concrete session's answer.

## Verification levels

| Level | Contract | R31 result |
|---|---|---|
| L1 | Synthetic, deterministic A → B → C in an isolated Store; CONTROL and NEGATIVE fail the same verifier | VERIFIED by `tests/test_r31_bidirectional_continuity.py` |
| L2 | Real DSH / Codex processes: tool registration, invocation, returned context, pending resolution, reverse delivery | NOT VERIFIED — no real provider process was started |
| L3 | Task-level model continuation with independent verifier and CONTROL / SESSIONFLOW / NEGATIVE | NOT VERIFIED / BLOCKED — requires real sessions, credentials or unavailable quota/GUI |

L1 proves the engineering chain and the deterministic guards. It is not a
statement that any model actually used the context.

## Compatibility

- Store schema unchanged.
- Bridge schema stays `1`.
- DSH plugin stays at seven tools; no eighth tool is added.
- Planner remains the only decision layer; `handoff_thread()` remains the only
  execution engine.
- No provider-native file is written; no real user configuration is touched.
- No version bump, tag, release or PyPI action is part of R31.
