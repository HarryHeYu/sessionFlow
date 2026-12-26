# Voyager Real-World Dogfood Guide

> **Correction notice (2026-09-23).** The startup classifications this document
> used to assert have been **retracted**. The old conclusion — "Claude Code
> provides no automatic session-start trigger, therefore `STARTUP_ASSISTED`" —
> was wrong *in its reasoning*. The real cause was a bug in Voyager's own
> installer: `ClaudeIntegration.install()` wrote an invented flat schema **and
> was never wired into `voyager integrate install` at all**, so nothing was ever
> registered and the absence of a trigger was self-inflicted. Both are fixed
> (see `fix(claude)` / `fix(cli)` in `CHANGELOG.md`).
>
> Claude Code now gets a **real native `SessionStart` hook** written into
> `~/.claude/settings.json`, and the provider firing it is **live-verified
> (2026-09-24)** — see *Live verification* below.
> `SESSIONSTART_TRIGGER_LIVE_VERIFIED` is now `true`. The CLI still prints `H`,
> because that letter is a static capability reading with no persisted
> live-evidence state behind it; no provider prints `Y`. Full narrative:
> [`claude_continuity_verdict.md`](archive/root-reports-2026-09/claude_continuity_verdict.md).

> **Update (2026-12-12, R30.1).** Three things in this document were stale and
> have been corrected:
>
> 1. "Voyager keeps no persisted live-evidence state" is no longer true. The
>    append-only `verification_events` table exists, and `voyager verify
>    <provider>` reports the *declared*, *observed* and *effective* state from
>    it. The `H` / `A` / `N` letter of `voyager integrate status` is still a
>    static configuration reading and still never prints `Y`.
> 2. Codex CLI has had a native `SessionStart` hook since G3-B
>    (`voyager integrate install codex` writes `~/.codex/hooks.json`), observed
>    firing on 2026-09-28. The "no native hook surface" rows were wrong.
> 3. DSH has **no native resume and no transcript writer**. The matrix below
>    used to say it had both.
>
> What each provider can be used for is now
> [CAPABILITY_LEVELS.md](CAPABILITY_LEVELS.md); dated evidence is
> [verification-matrix.md](verification-matrix.md).

**Status**: Automated tests cover all hermetic verification; real-agent end-to-end flows require manual execution with installed agents.

## Testing Boundary

### Automated Tests (full dev extras: 374 collected → 372 passed, 2 skipped)

Two environments, two different numbers — they are not interchangeable:

| Environment | Command | Result |
|---|---|---|
| Full dev extras | `python -m pytest tests/ -q` | `374 collected → 372 passed, 2 skipped, 0 failed` |
| Simulated core-only | `python scripts/run_tests_core_only.py` | `374 collected → 356 passed, 18 skipped, 0 failed` |

Almost all tests are hermetic — they build synthetic provider fixtures in a tmp
tree and never call a provider. Two are not: they read the **default local
index** and skip when it holds no suitable data. The skips fall into two
classes, and conflating them is the mistake this section exists to prevent:

- **Dependency-gated (16, core-only only)** — `mcp`, `zstandard` and `PIL` are
  absent, so `test_continuity_tools.py`, `test_mcp.py`, `test_diagram.py` and
  `test_dsh.py` skip. Installing `.[all,dev]` removes all 16, which is why the
  full dev run skips only twice.
- **Data-dependent, against the default local index (2, both environments)** —
  `tests/test_unicode_preservation.py` skips when the local index holds no
  Chinese-titled session (`:33`) or no sessions at all (`:103`). Independent of
  what is installed.

Neither class is a platform gate, and neither is a failure.

**What the hermetic tests cover:**

- `test_adapters.py` — Parse synthetic JSON/SQL for all 8 providers
- `test_*.py` — Store, continuity, budget, leases, switch, thread operations
- All tests verify correctness without touching real agent sessions

### Real-Provider Runtime Tested (Requires Installed Agents)
These flows were tested on actual Claude/Codex installations:

1. **Codex startup discovery** → **`H`** — `voyager integrate install codex` writes a native `SessionStart` hook into `~/.codex/hooks.json`, and **Codex CLI** was observed firing it (2026-09-28). That run is not evidence for the VS Code, Desktop, Remote or Cloud surfaces
2. **Claude startup discovery** → **`H`** — a real native `SessionStart` hook is written by the installer, and the provider has been **observed firing it on a live run (2026-09-24)**. The CLI letter stays `H` for the reason given under *Live verification*
3. **Provider auto-triggers Voyager at session start** → Claude Code proven 2026-09-24, Grok 2026-09-25, Codex CLI 2026-09-28: the provider's own `session_id` reached the hook, the transcript was discovered and indexed, and the session attached itself to its WorkThread with no Voyager command
4. **Target agent continuation context** — verified via explicit workflows (`switch`/`continue`); whether the model actually *uses* the injected context is still unproven (`CONTEXT_INJECTION_LIVE_VERIFIED`)

Startup legend (matches `voyager integrate status`): **`Y`** = zero-touch verified live · **`H`** = native hook registered · **`A`** = startup-assisted · **`N`** = no hook. The letter reflects **static capability and configuration only**, so it does not move when a provider is observed firing; nothing prints `Y`. Whether a provider has been observed firing is a separate, persisted fact: `voyager verify <provider>` reports the declared, observed and effective state. Claude Code's trigger *has* been observed live (2026-09-24) and it still reports `H`.

This document provides a repeatable manual verification procedure.

---

## Manual Dogfood Procedure

### Prerequisites
- Install at least two of: Codex CLI, Claude Code, Grok CLI
- Have existing session history from these agents
- Clone or navigate to a repo where you've worked with multiple agents

### Step 1: Prepare Source Session
```bash
# Note your current active session ID from one agent
cd ~/dev/my-project
voyager list --platform codex  # Example: note "codex:m0"
```

### Step 2: Create WorkThread & Execute Task A
```bash
# Make sure you have an active WorkThread for this repo
voyager thread create --repo . --goal "implement feature X"
voyager thread show <thread_id>
```

Work with Codex on the task until completion. Note the last session id.

### Step 3: Switch Agent Without Manual Handoff
```bash
# Do NOT execute: voyager handoff / voyager merge / voyager thread attach
# Just run:
voyager switch claude --no-launch
```

Expected behavior:
- Continuation bundle is compiled automatically
- Pending attach record is created (`voyager thread show` shows it)
- No manual session attachment performed

### Step 4: Start Target Agent Manually
```bash
# Launch Claude with the bundle path shown by previous command
claude "<bundle contents>"
```

Do NOT execute `voyager thread attach`. Let Voyager's auto-attach mechanism handle it.

### Step 5: Trigger Auto-Resolution
```bash
# In another terminal:
voyager watch --interval 5  # Or wait for next incremental scan
# After 10-60 seconds, check:
voyager thread show <thread_id>
```

Expected: The newly started Claude session should appear in members without manual attach.

### Step 6: Verify Context Reception
Ask Claude the same question Codex was working on:
- "What's the current state of feature X?"
- "Where did we leave off?"

If Claude references specific file paths, decisions, or errors from the Codex session → continuation context was read.

### Step 7: Chain Test (Optional)
Repeat the flow:
```bash
# From Claude → Grok
voyager switch grok --no-launch
grok "<bundle>"

# Back to Codex
voyager switch codex --no-launch
codex "<bundle>"
```

Track that WorkThread ID never changes across the chain.

---

## Verification Checklist

Mark each item as ✅ or ❌ after running:

| Check | Expected | Your Result |
|-------|----------|-------------|
| Source session recorded | Native session ID captured before switch | |
| WorkThread maintained | Same thread ID throughout chain | |
| Bundle compilation | Continuation bundle generated automatically | |
| Pending attach created | `voyager thread show` lists pending | |
| Target launch | Agent launches with bundle prompt | |
| Auto-attach resolution | New session appears in thread members within 60s | |
| No manual handoff | Never executed `voyager handoff`/`merge`/`attach` | |
| Context preservation | Target agent knows prior state/file paths | |
| Lease transfer | No orphaned lease after switch | |
| Git dirty warning | Warning appeared if uncommitted changes exist | |

---

## Known Limitations

### DSH
- **No native resume.** `--resume` needs a `--profile` that no session records, so Voyager builds no DSH resume command and `voyager resume` refuses a DSH session.
- No startup hook, no MCP registration Voyager can write, no transcript writer, and no launch path: `voyager switch dsh` is refused.
- Continuity is bundle-level. `voyager continue <id> --to dsh` writes the bundle and records the pending attach; the file is pasted into DSH by hand, or the DSH model pulls it through the plugin's tools.

### ZCode, Cursor, Kiro, Antigravity
- Not launch targets: they are `--to` targets of `continue` / `handoff`, and the bundle is pasted in by hand.
- No native resume command Voyager can build.
- A startup-hook handler exists for each, but `voyager integrate install` does not register it. Whether it has fired is what `voyager verify <provider>` reports.

### OpenCode, WorkBuddy
- Indexed read-only; bundle source and manual-paste target only. No startup hook, no native resume, no transcript writer.

---

## Provider capability

There is no matrix here on purpose. A hand-kept table was a third copy of two
sources of truth and had gone stale on Codex, Claude and DSH. Read the sources:

| Question | Source |
|---|---|
| What can this agent be used for — indexed, bundle source, `--to` target, launch, auto-attach, startup hook, native resume? | [CAPABILITY_LEVELS.md](CAPABILITY_LEVELS.md), pinned against the code by `tests/test_r301_docs_truth.py` |
| Has this provider been *seen* working, on this machine? | `voyager verify <provider>` — declared, observed and effective, from the append-only `verification_events` table |
| Which dated live runs are on record? | [verification-matrix.md](verification-matrix.md) and *Live verification* below |

### Startup-letter criteria (`voyager integrate status`)

- **`Y` (zero-touch verified live)**: defined, but never printed. The letter is a static configuration reading and cannot represent an observation.
- **`H` (hook registered)**: the installer wrote a schema-valid hook and `voyager integrate status` reports it. It says nothing about whether the provider fired — `voyager verify` does.
- **`A` (startup-assisted)**: nothing reaches Voyager on its own; a human or a skill instruction has to.
- **`N` (no hook)**: the platform exposes no session-start hook surface Voyager can register.

`claude`, `codex` and `grok` register a native `SessionStart` hook through
`voyager integrate install`; every other indexed provider returns `N`.

> Note: pytest passing is **not** evidence of live zero-touch. Hermetic tests
> use synthetic fixtures and never touch a real provider. Only an observation
> recorded in the evidence table — or a manual observation written up with its
> date — can establish the trigger, and even then the letter stays `H`.

---

## Running This Procedure

Execute manually in your own environment:

```bash
# Clone project first
git clone https://github.com/HarryHeYu/sessionFlow && cd sessionFlow

# Install dependencies
pip install -e ".[mcp]"

# Run manual procedure above
voyager --help
python -m pytest tests/ -q  # For hermetic verification
```

The **automated tests** guarantee that all core logic is correct. This manual procedure validates that real agents can actually consume the output.

---

## Closing the remaining gap

The scratch-home run verifies everything except the provider's own behaviour,
without touching your real profile:

```bash
# Point the verifier at a scratch home and let it install + run the hook.
voyager integrate install claude --home "$SCRATCH"
python scripts/verify_claude_sessionstart.py --home "$SCRATCH"
```

That checks settings.json, the matcher, path resolution, the shell invocation,
exit code, the `hookSpecificOutput` protocol, and the 10 000-char cap. It
proves the handler works **when called** — it cannot prove Claude Code *calls*
it, because that is the provider's behaviour, not ours.

The provider-behaviour half is therefore a manual observation:

```bash
# Ask Claude Code itself to run SessionStart headlessly, then inspect it.
claude --debug hooks --init-only
python scripts/verify_claude_sessionstart.py --e2e
```

The criterion: `claude --init-only` exits 0 **and** the hook's own log shows an
entry whose `session_id` is a real Claude Code session (not the synthetic
`voyager-verify-0001`) ⇒ `SESSIONSTART_TRIGGER_LIVE_VERIFIED = true`.

> Do not promote on the strength of a green test suite or a passing simulation.
> pytest uses synthetic fixtures; the scratch-home simulation uses a synthetic
> `session_id`. Neither observes the provider.

### Live verification (2026-09-24) — done

Both halves of that criterion held on a real machine, and the chain ran all the
way through:

| Step | Evidence |
|---|---|
| provider fires the hook | `SessionStart_parsed` `session_id=3ae4d2b8-83b8-488e-94bd-3c27147b9782`, `cwd=E:\code\voyager` |
| continuity runs | `thread_id=thr_0854d50b88`, `attach_status=pending_resolve`, `context_length=79886`, `context_source=fresh_compile` |
| pending persisted | `thread_pending.native_session_id=3ae4d2b8-…`, `note='native session start: awaiting index'` |
| transcript discovered | a real interactive session wrote `~/.claude/projects/E--code-voyager/08563967-36f7-48e4-bd62-ed786ccfbd53.jsonl` |
| indexed | `claude:08563967-36f7-48e4-bd62-ed786ccfbd53`, `repo_root=E:/code/voyager` |
| pending resolved | `status='resolved'`, `resolved_sid='claude:08563967-…'` |
| attached to the WorkThread | `thread_sessions` row `(thr_0854d50b88, claude:08563967-…, ord=2)` |

```text
LIFECYCLE_TRIGGER_LIVE_VERIFIED    = true
SESSION_DISCOVERY_LIVE_VERIFIED    = true
SESSION_ATTACH_LIVE_VERIFIED       = true
CONTEXT_INJECTION_LIVE_VERIFIED    = false
SESSIONSTART_TRIGGER_LIVE_VERIFIED = true
```

**`CONTEXT_INJECTION_LIVE_VERIFIED` stays `false`.** The hook emitted an
`additionalContext` payload of 9 000 chars (full bundle 79 886 chars, spilled to
`~/.voyager/context/`), but nothing here shows the *model* read and used it.
Establishing that needs the private-sentinel test: plant a marker that exists
only in the session history, then ask the agent about it without naming it.

**Why the CLI still prints `H`.** `voyager integrate status` derives the letter
from static capability and configuration, and nothing prints `Y`. The
paragraph that used to be here said Voyager keeps **no persisted live-evidence
state**. That was true on 2026-09-24 and is no longer: the append-only
`verification_events` table is that persisted record, and `voyager verify` is
how it is read — strictly read-only, so the command cannot manufacture the
evidence it reports. It was designed deliberately, which is exactly what the
original paragraph asked for; it did not come from having the CLI read
`provider-hooks.jsonl` and treat a log as a database.

**Zero-Touch Final Acceptance is CLOSED (2026-09-25).** The cross-provider leg
ran live: a private sentinel written only in Claude was recovered by a normally
launched Grok session, and that native Grok session attached itself to the same
WorkThread with no manual scan. `CONTEXT_INJECTION_LIVE_VERIFIED`,
`CROSS_PROVIDER_INVISIBLE_CONTINUITY` and `FULL_CONTINUITY_LIVE_VERIFIED` are all
**true**. Session ids and the state-transition evidence are in
[`grok_continuity_verdict.md`](archive/root-reports-2026-09/grok_continuity_verdict.md#final-acceptance--closed-2026-09-25).

---

## Summary

- **Automated verified** — current collection `386`. Sandbox gate, measured with the delete-guard shim dropped: `386 collected → 383 passed, 2 skipped, 1 deselected, 0 failed` (deselected: `tests/test_switch.py::test_switch_warns_on_dirty_repo`, an environment effect — see the changelog). Simulated core-only: `386 collected → 368 passed, 18 skipped, 0 failed`. The 2 full-dev skips are data-dependent reads of the default local index; core-only adds 16 dependency-gated skips (`mcp` / `zstandard` / `PIL`).
- **Real-provider runtime status** (dated snapshot, as of 2026-09-25 — for the
  current reading run `voyager verify <provider>`; the "no persisted
  live-evidence state" wording below was true on that date and is not anymore,
  see the 2026-12-12 notice at the top):
  * Claude Code = **`H`** (CLI letter) / **trigger live-verified** — a schema-valid native `SessionStart` hook is registered by the installer, and the provider **has been observed firing it** (2026-09-24). `SESSIONSTART_TRIGGER_LIVE_VERIFIED = true`. The letter stays `H` because the CLI has no persisted live-evidence state.
  * Codex = **`N`** on that date — no native hook surface yet. Since G3-B it is **`H`**: `voyager integrate install codex` registers the hook, and Codex CLI was observed firing it on 2026-09-28
  * Grok = **`H`** (CLI letter) / **zero-touch live-verified** — a native `SessionStart` hook records the pending attach with the `GROK_SESSION_ID` Grok provides, and `$GROK_HOME/rules/` carries the continuation context into an interactive session. The cross-provider acceptance ran on this path. The letter is `H` for the same reason Claude's is: the status command derives it from static capability and configuration, and Voyager keeps no persisted live-evidence record.
  * DSH = **`N`** — no startup hook, no native resume, no transcript writer and no launch path; continuity into DSH is bundle-level
- **Provider-limited**: ZCode desktop, Cursor/Kiro IDE-only
- **MCP registration**: Fully automated, no manual setup required
- **Zero-Touch Final Acceptance: CLOSED / PASS (2026-09-25)** — `CONTEXT_INJECTION_LIVE_VERIFIED`, `CROSS_PROVIDER_INVISIBLE_CONTINUITY` and `FULL_CONTINUITY_LIVE_VERIFIED` are **true**. No provider prints `Y`: that letter would require a persisted live-evidence record, which Voyager deliberately does not keep.

The product goal "user doesn't re-explain prior context when switching agents" now
holds **with no Voyager command at the handoff**: a private sentinel written only
in the Claude WorkThread was recovered by a normally launched Grok session
together with the prior task state, and that native Grok session attached itself
to the same WorkThread without a manual scan. Session ids and the state-transition
evidence are in
[`grok_continuity_verdict.md`](archive/root-reports-2026-09/grok_continuity_verdict.md#final-acceptance--closed-2026-09-25).
