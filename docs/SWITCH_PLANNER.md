# Capability-aware Switch Planner

**Status:** maintained contract. R28 feature; not a release by itself.

The Planner is a **decision layer**, not a second handoff engine. It answers one
question before any action is taken:

> What should sessionFlow try to do, why is that path valid, and what side
> effects would occur?

`continuity.handoff_thread()` remains the single execution engine. The Planner
produces a normalized `SwitchPlan`; the execution layer consumes that decision
and still owns lease, pending, bundle/transcript writing and launch.

```text
CLI intent + indexed state
        ↓
plan_continuation(...)   (pure decision, no writes, no scan, no launch)
        ↓
continuity.handoff_thread()   (the only execution engine)
        ↓
result with additive plan fields
```

---

## 1. Vocabulary

### Action vocabulary

The `action` layer answers *how work is transferred*. It is closed:

```text
native-resume
transcript
bundle
refused
```

`auto` is only a legal **requested** action. An effective/plan action is never
`auto` or `refused` unless that is the actual decision.

Do not add synonyms such as `resume`, `native`, `package` or `delta-bundle` to
the action enum. `package` remains a presentation `style` inside the bundle
action.

### Context-mode vocabulary

The context layer answers *what a bundle contains*. It is independent of action:

```text
full
delta
```

`full` stays the default. `delta` stays opt-in. `--strategy bundle --delta` is
the explicit spelling of a delta bundle; there is no `delta-bundle` action.

### Plan version

```text
plan_version = 1
```

This version is for additive evolution of the normalized plan only. It is not
the Bridge schema, Store schema, context format version or release version.

---

## 2. Explicit intent versus context mode

These two request classes have different fallback semantics.

### Action intent

A user may explicitly request an action:

```text
--strategy native-resume
--strategy transcript
--strategy bundle
```

If an explicit action cannot be honoured, the Planner must refuse. It must not
silently switch transport.

```text
requested_action = native-resume
hard condition fails
→ effective_action = refused
→ refusal_reason = native_resume_unavailable
```

The same rule applies to transcript: no writer, no valid WorkThread, or no
valid source representation means `refused`, never an implicit bundle.

### Context mode

`--delta` is a context-mode request under the `bundle` action. R27 already
defines its fallback contract:

```text
requested_context_mode = delta
effective_context_mode = full
fallback_reason = no_checkpoint | legacy_checkpoint_without_frontier
```

The action stays `bundle`. Only the context mode changes. This is the only
normal fallback that may change an explicit request.

---

## 3. Automatic strategy selection

When no explicit action is requested:

```text
requested_action = auto
```

The Planner may choose the first eligible action:

```text
1. native resume
2. transcript
3. bundle
```

This order is a preference, not a promise. Each step has hard gates. A zero
result for native resume and transcript falls back to `bundle` **only in auto
mode**.

An explicit `bundle` request always suppresses native resume, even when a live
resumable candidate exists.

---

## 4. Hard gates

Hard gates decide whether an action is possible. The Planner never overrides
them with optimism from documentation or evidence state.

### Thread and target

```text
thread resolution must be unambiguous
an explicit missing thread must not fall back to another thread
target adapter/launch contract must exist where required
budget must be valid
Store reads must succeed
```

### Native resume

All must hold:

```text
concrete session candidate exists
can_resume is true for that session
resume_cmd / argv is valid
source is live where the current contract requires it
target provider matches the candidate
```

A provider-level declaration never makes every session resumable. Concrete
session capability wins. A surface conflict matters only when the adapter turns
it into no `resume_cmd`.

### Transcript

All must hold:

```text
writer capability exists
target writer implementation exists
source representation is valid
a WorkThread exists
```

`SUPPORTED` in the capability matrix does not prove a writer implementation.

### Bundle and delta

```text
bundle is the general transfer action
delta requires the existing R27 checkpoint/frontier availability logic
```

The Planner must reuse the R27 delta availability engine; it must not invent a
second frontier checker.

### Lease

The Planner may report:

```text
lease_required
lease_available
current_holder
would_conflict
steal_requested
```

A live conflicting lease blocks the plan unless `--steal` is explicit and the
existing Engine contract allows it. Preview never acquires or releases a lease.

---

## 5. Capability is not verification evidence

The Planner separates two questions:

```text
Capability: can the product perform this action by contract?
Evidence:   how strongly has it been observed on this machine?
```

Hard capability sources:

```text
concrete member/session state
adapter.can_resume / resume_cmd
writer_supported / writer implementation
target launch contract
```

Soft evidence sources:

```text
capability_matrix evidence level
LIVE_VERIFIED vs UNIT_VERIFIED
surface observation confidence
known environment verification gaps
```

Soft evidence produces warnings only. It must not disable a code-supported
action, and it must not promote an unavailable action.

`MATCH` is not truth. `surface_conflict` is an observation. Only when the
adapter refuses to build a command does it become a hard gate.

---

## 6. Normalized plan

The internal type model is a frozen dataclass or TypedDict with explicit fields.
At API boundaries it may be converted to a plain dict.

```json
{
  "plan_version": 1,
  "thread_id": "thr_...",
  "target_provider": "codex",
  "requested_action": "auto",
  "effective_action": "bundle",
  "requested_context_mode": "full",
  "effective_context_mode": "full",
  "reason_code": "no_resumable_session",
  "session_id": "codex:...",
  "scan_required": true,
  "scan_scope": "codex",
  "lease_required": true,
  "lease_available": true,
  "lease_conflict": false,
  "steal_requested": false,
  "launch_supported": true,
  "launch_argv_preview": ["codex"],
  "pending_attach_would_be_written": true,
  "provider_write": false,
  "fallback_reason": null,
  "refusal_reason": null,
  "warnings": [],
  "side_effects": {
    "scan": true,
    "lease_write": true,
    "pending_attach_write": true,
    "bundle_write": true,
    "transcript_write": false,
    "provider_write": false,
    "launch": true
  },
  "fingerprint": "sha256-8hex-json-v1"
}
```

`launch_argv_preview` is structured argv, not a shell string.

### Side-effect model

The plan must distinguish local index writes from provider-native writes. A
transcript writer may write a provider store; that is reported as
`provider_write: true`. Bundle writing, lease writing and pending attach are
sessionFlow-local writes and are reported separately.

---

## 7. Fingerprint and staleness

The fingerprint is a state identity for decision inputs, not a cryptographic
signature. It must be deterministic under canonical serialization.

Include only decision-relevant inputs:

```text
thread id
member/session identities
resume capability
writer capability
checkpoint / frontier identity
lease state
target
requested action and context mode
reason codes that alter the decision
```

Exclude:

```text
human-rendered warning text
JSON whitespace
dict insertion order
timestamps unrelated to the decision
```

Same decision inputs produce the same fingerprint. A change that can alter the
action, mode or side effects produces a different fingerprint.

R28 preview is advisory: execution recomputes from current state. The plan is
not persisted and there is no `STALE_PLAN` command path in this version. If a
future version accepts a preview as execution input, it must compare
fingerprints and refuse with `STALE_PLAN` on mismatch.

---

## 8. Stable codes

Reason codes are stable machine-facing identifiers:

```text
native_resume_available
no_resumable_session
transcript_writer_available
transcript_unavailable
bundle_fallback
explicit_bundle_selected
delta_frontier_available
delta_fallback
lease_conflict
explicit_action_unavailable
thread_ambiguous
thread_not_found
no_live_members
invalid_budget
```

Warning codes are also stable:

```text
NOT_LIVE_VERIFIED
SURFACE_EVIDENCE_LIMITED
INDEX_MAY_BE_STALE
PROVIDER_WRITE_REQUIRED
NO_LAUNCH_PATH
SOURCE_MISSING
```

Human text is rendered from these codes. Warning text must never change action,
context mode or side effects.

---

## 9. Read-only preview

CLI syntax:

```bash
voyager switch codex --thread T --plan
voyager switch codex --thread T --plan --json
voyager continue --thread T --plan
voyager handoff <id> --to codex --plan
```

`--plan` performs no mutation:

```text
no provider scan
no Store write
no lease acquire/release
no pending attach write
no bundle file write
no transcript write
no provider write
no launch
no resume
no git mutation
```

It may read the current local index and capability/config state. If freshness
is unknown it emits `INDEX_MAY_BE_STALE`; it must never scan to become fresh.

Human output must answer:

```text
WHAT will happen?
WHY?
WHAT will be read or written?
WILL anything launch?
WHAT warnings exist?
```

---

## 10. Execution result fields

Existing fields are unchanged. Additive fields on CLI/engine results:

```text
plan_version
requested_action
effective_action
plan_fingerprint
planner_warnings
plan_reason_code
```

R27 fields remain authoritative for context mode:

```text
requested_context_mode
effective_context_mode
delta_available
fallback_reason
```

No field is renamed or removed.

---

## 11. Boundaries

### Store

No schema change. Plans are not persisted. There is no `plans` table.

### Bridge and Plugin

`BRIDGE_SCHEMA_VERSION` stays `1`. No new operation and no new Plugin tool.
Plugin v1.4.1 remains unchanged. Core CLI JSON may add the fields above because
old consumers ignore unknown fields. The Agent-facing JSON ops `current_work`
and `continue_context` now carry the same canonical `SwitchPlan.as_dict()`
projection under `plan`, plus a lightweight `checkpoint_summary` on
`current_work`; the projection is computed once in Core with `preview=True` and
is never recomputed in MCP, the bridge adapter or the Plugin.

### MCP and VS Code

No new MCP tool and no UI change in R28. The normalized plan is UI-independent
so a future Context Composer can consume it without another planner.

### Out of scope

```text
LLM preference
cost optimization
latency prediction
model quality ranking
auto clustering
filesystem watcher
PyPI / VSIX work
provider-native writes except an explicitly planned transcript strategy
```

---

## 12. Compatibility invariant

The Planner must preserve current defaults for existing fixtures:

```text
voyager continue
voyager switch
voyager handoff
```

Given the same indexed state and no new explicit intent, the effective action
and context mode must match pre-R28 behavior unless a real bug is being fixed
and the change is called out in tests and the final report.
