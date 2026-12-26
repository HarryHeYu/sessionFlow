# R22.1 — Eight-question reliability design closure

Date: 2026-12-04  
Owner: Core issue #31  
Status: design-record acceptance closure; **no new product capability, no release**

This note is the single registered closure record required by Core #31. It
consolidates the existing deep records for Q1, Q5 and Q8 and supplies the
previously missing seven-field records for Q2, Q3, Q4, Q6 and Q7. It describes
the behaviour on Core main `c5f44efedb9e525e4a8a70ecbbc32705b1e120ad`; it does
not define a new protocol and it does not change a shipped contract.

Verification vocabulary follows `docs/verification-matrix.md`. In particular,
`INTEGRATION_TESTED` is not `LIVE_VERIFIED`, a skipped test is not a passing
test, and synthetic evidence is not real-provider evidence.

---

## Q1 — Several historical sessions → one WorkThread

**Existing deep record:** Core #31 comment “Q1 update — WorkThread Merge
Semantics”, `docs/audits/2026-11-q1-c2-explicit-repo.md`, PR #47, PR #55 and
PR #58.

**1. User-visible problem:** “I have several historical sessions from one repo;
I want them to become one continuous line of work without inventing a new
thread or losing the order.”

**2. Minimal reproduction:** `python -m pytest tests/test_thread_merge.py tests/test_continuity.py -q`; for the explicit-repo variant, run `voyager merge <id-a> <id-b> --repo <repo> -o <tmp>/bundle.md` against a synthetic index.

**3. Current behaviour:** An exact member set identifies one WorkThread;
re-merging the same set reuses it, keeps `ord` stable and only moves
`updated_at`. The bundle headline names the rule that selected the newest
session (Q1-C1). `merge --repo` is additive: it sets `repo_root` only when a
**new** thread is created; reuse warns and never rewrites an existing root
(Q1-C2).

**4. Target behaviour:** The current contract. No automatic session deletion,
no new thread identity for an existing member set, and no silent root rewrite.

**5. Risk / compatibility:** No Store schema, Bridge schema, tool-surface or
bundle-format break. `repo_root` handling was the only compatibility-sensitive
part and is explicitly opt-in. Persisting a confirmed link (`relink`) is a
separate identity decision and is deliberately **DEFERRED / OUT OF SCOPE** for
#31 closure.

**6. Test method:** `tests/test_thread_merge.py`; `tests/test_continuity.py`;
Q1-C2 red/green cases in PR #58.

**7. Acceptance:** Targeted tests pass; the same member set never creates a
second thread; explicit `--repo` affects only new threads; `relink` is not
implemented or implied.

---

## Q2 — Hand work from one agent to another

**1. User-visible problem:** “I stopped work in agent A; agent B should be able
to continue from a faithful package without two agents believing they own the
same thread.”

**2. Minimal reproduction:**
`python -m pytest tests/test_handoff.py tests/test_handoff_convergence.py -q`.

**3. Current behaviour:** `voyager handoff <session> --to <target> -o <path>`
writes a context package through the atomic bundle writer. The engine is
`continuity.handoff_thread()`; `switch`, `continue`, `merge` and the DSH bridge
are thin adapters. No target process is spawned unless launch is explicitly
requested; an unsupported target still leaves the package for manual paste and
exits non-zero. For a threaded session the handoff takes the single-writer
lease and records pending attach. A failed write or unsupported path releases
the lease (R14 #78). `handoff` never creates a WorkThread.

**4. Target behaviour:** Keep the package as an export of context. A
cross-agent continuation is a handoff/merge/pending-attach flow, **not** provider
native resume. Native Resume remains `NOT VERIFIED` end-to-end and is not
implied by a handoff package.

**5. Risk / compatibility:** No Bridge schema change and no new tool. The CLI
output is stable; the lease/pending state is additive and token-protected, and
failure paths release it. Ambiguity is not guessed: an explicit session/thread
is required, and the single resolver reports `ambiguous` rather than silently
choosing a candidate.

**6. Test method:** `tests/test_handoff.py` covers package sections, argv,
path-safe names, unsupported targets and unknown sessions.
`tests/test_handoff_convergence.py` covers lease + pending, foreign-lease
refusal, no WorkThread creation, export-not-resume, engine muteness and error
values.

**7. Acceptance:** Both files pass; a threaded handoff takes and releases a
lease on failure; no target index or provider file is written by the test path;
no claim of Native Resume verification is added.

---

## Q3 — Long-session context compression / retention

**1. User-visible problem:** “My context budget is tiny; do not drop the user's
explicit constraints or pretend that trimming history means deleting it.”

**2. Minimal reproduction:**
`python -m pytest tests/test_budget.py tests/test_r20_budget_constraints.py -q`.

**3. Current behaviour:** `voyager.budget.apply_budget()` is deterministic.
`compact` / `balanced` / `full` are fixed presets, `auto` is provider-aware, and
a hard budget is never exceeded by the estimate. Priority sections (Goal,
last-session conclusion, Evidence & Provenance, Budget notes) survive a tight
budget; explicit user constraints are copied into the highest-priority section
under a cap so they survive even a 300-token budget (R20/I). No-budget output
is byte-identical. Truncation is marked explicitly (`Dropped section(s):` /
`Trimmed section(s):`), never silent.

**4. Target behaviour:** Deterministic packing, explicit markers, and
constraint retention. Compression is **not** an LLM summariser, and retention
or compression is **not** deletion of historical sessions.

**5. Risk / compatibility:** Bundle format gains only existing marker sections;
Store schema, Bridge schema and provider files are unchanged. A pathologically
long explicit value is truncated with a marker rather than rewritten into a
more plausible-sounding sentence.

**6. Test method:** `tests/test_budget.py` covers presets, hard cap, section
priority, goal relevance, provenance under the tightest budget, CLI flags and
no provider writes. `tests/test_r20_budget_constraints.py` pins the explicit
constraint under a tiny budget.

**7. Acceptance:** Both files pass; the constraint string survives; no-budget
output remains byte-identical; no provider file is created or modified.

---

## Q4 — Continuation Bundle evidence traceability

**1. User-visible problem:** “The bundle cites a message as evidence; how do I
know that citation still points at the same event?”

**2. Minimal reproduction:**
`python -m pytest tests/test_bundle_write.py tests/test_evidence_verify.py -q`.

**3. Current behaviour:** A reference is `(session, seq, digest)`. The digest is
the canonical-JSON fingerprint `sha256-8hex-json-v1` from
`voyager.util.event_digest()`. `evidence verify` reports exactly five statuses:
`MATCH`, `MISMATCH`, `NOT_FOUND`, `UNVERIFIABLE`, `INVALID_REFERENCE`, with
stable exit codes 0–4. `SOURCE_MISSING` is a separate source-state marker, not
a sixth verification status; a missing original source is reported via
`source_available` and is not folded into a content match. Verification is
read-only and changes nothing.

**4. Target behaviour:** Preserve the trust boundary: **`MATCH != truth`**. A
match means “this is the event the reference was recorded from”, nothing more.
It does **not** prove that the historical claim is factually true. A forged
digest can still match a forged event; the API must not be marketed as
fact-checking.

**5. Risk / compatibility:** No Store schema, Bridge schema or bundle-format
break. Fingerprint stability is part of the public contract; a digest change
would invalidate references. The CLI machine output and exit codes are stable.

**6. Test method:** `tests/test_bundle_write.py` covers atomic writes and stable
names. `tests/test_evidence_verify.py` pins all five statuses, missing source
as a separate observation, digest stability, pipe-injection safety, stable CLI
output and `test_match_is_never_a_statement_about_truth` /
`test_a_forged_digest_still_matches_so_it_must_not_be_oversold`.

**7. Acceptance:** Both files pass; all five statuses remain distinct;
`MATCH != truth` appears in this note and in the user-facing explanation; no
verification command writes to the index or source.

---

## Q5 — Ambiguous WorkThread in one repo

**Existing deep record:** Core #31 Q5 design note, regression-design follow-up
and v1.4.1 re-probe; PR #45, PR #56 and PR #63.

**1. User-visible problem:** “There are several active WorkThreads in this
repo; which one did `continue` mean?”

**2. Minimal reproduction:**
`python -m pytest tests/test_thread_ambiguity.py tests/test_ambiguous_workthread_handlers.py -q`.

**3. Current behaviour:** Repo scope is machine-derived with strict matching.
`auto.resolve_work_thread(store, repo, thread_id)` is the single resolver;
`max(..., updated_at)` is never used. An ambiguous result returns all
candidates; write operations exit 2 rather than choosing one. `selected_thread`
appears only when the user passed an explicit `--thread` (R15 #79).

**4. Target behaviour:** Ambiguity is visible and actionable, never silently
resolved. A user can disambiguate explicitly.

**5. Risk / compatibility:** No schema change. The distinction between
`no_thread`, `success` and `ambiguous` is part of the glossary and resolver
contract.

**6. Test method:** `tests/test_thread_ambiguity.py`,
`tests/test_ambiguous_workthread_handlers.py`, resolver tests.

**7. Acceptance:** Targeted tests pass; no write path silently picks a thread;
explicit `--thread` is the only source of `selected_thread`.

---

## Q6 — State consistency after an agent switch

**1. User-visible problem:** “After I switch agents, two processes must not both
think they own the same WorkThread or replace each other's pending attach.”

**2. Minimal reproduction:**
`python -m pytest tests/test_switch.py tests/test_r21_error_semantics.py -q`.

**3. Current behaviour:** `switch` refuses a live foreign lease; `--steal` is
explicit and logged. Stale or dead-PID leases can be taken over normally.
Same-provider native-resume transfers rotate the lease token with
`steal=True`; cross-provider switch compiles a bundle and records pending
attach. A launch failure releases the lease, and provider files are never
written. `switch --json` is accepted and uses the additive JSON failure
envelope with a non-zero exit on failure.

**4. Target behaviour:** One live writer per WorkThread, explicit transfer, no
dangling lease after a failed handoff, and stable machine-readable failures.

**5. Risk / compatibility:** No Store schema or Bridge schema change. JSON is
additive: the legacy `error` string remains a string. Lease-token rotation is
intentional on steal/native-transfer.

**6. Test method:** `tests/test_switch.py` covers foreign lease, steal, stale
takeover, native/cross-provider paths, post-switch scan, launch failure, goal,
budget and dirty-repo warning. `tests/test_r21_error_semantics.py` pins
`switch --json` and the same-holder refusal.

**7. Acceptance:** Both files pass; a live lease is never implicitly
transferred; a failed launch leaves no lease; **real Extension Host E2E remains
`NOT VERIFIED` and is owned by Core #59**, not by this Q6 record.

---

## Q7 — Multi-process / concurrency safety

**1. User-visible problem:** “A background scan and a foreground command are
touching the same index; one of them must fail clearly rather than corrupt or
silently overwrite state.”

**2. Minimal reproduction:**
`python -m pytest tests/test_leases.py tests/test_concurrent_open.py tests/test_r21_error_semantics.py -q`.

**3. Current behaviour:** `thread_lease_acquire()` uses `BEGIN IMMEDIATE` so two
processes cannot slip through between read and write. One live writer is
enforced, **including two concurrent requests from the same holder**; only an
explicit `steal=True` transfers it. Expired or dead-PID leases are taken over.
If the write lock cannot be taken at all, the engine returns `DB_LOCKED`; no
bare `database is locked` traceback reaches the CLI. Opening a current index no
longer needs the write lock, while a fresh or legacy index still migrates.
`DB_READ_ONLY` and `DB_LOCKED` have stable structured JSON errors.

**4. Target behaviour:** Clear refusal, explicit takeover, no retry-forever or
sleep-based masking, and no partial state after a failed write.

**5. Risk / compatibility:** No schema change. The single-writer lease is
per WorkThread; it is not a global scan lock. The known rare
`test_concurrent_creation_of_a_fresh_index` observation remains
`INCONCLUSIVE` in `docs/MAINTENANCE.md` item 9; it is not reclassified as PASS
or FAIL by this note.

**6. Test method:** `tests/test_leases.py` pins acquisition, stale/dead-PID
takeover, token-guarded renew/release, explicit steal and unlock refusal.
`tests/test_concurrent_open.py` pins read-only opens under a held write lock.
`tests/test_r21_error_semantics.py` pins same-holder refusal, `DB_LOCKED`, and
JSON failure envelopes.

**7. Acceptance:** Targeted tests pass; no unbounded retry or sleep is added;
the residual INCONCLUSIVE flake stays recorded honestly.

---

## Q8 — Incremental source update correctness

**Existing deep record:** Core #31 Q8 risk list, Q8-R2 source-migration record
and PR #48; `docs/SCAN_CONSISTENCY.md`.

**1. User-visible problem:** “A provider file was renamed or rewritten; did the
scan silently attach the wrong session or lose retained history?”

**2. Minimal reproduction:**
`python -m pytest tests/test_scan_source_change.py tests/test_scan_consistency.py tests/test_scan_streaming.py -q`.

**3. Current behaviour:** Each session is indexed in one transaction; prune is
per provider, marks only, and never deletes. Multi-session streaming writes
with `stamp_sources=False` and stamps sources at the end of the round; failed
paths are excluded. A suspected source migration gets a read-only `mode=ro`
diagnosis with direction/confidence; scan never auto-attaches a renamed session
because a rename and a fork are indistinguishable from the index alone.

**4. Target behaviour:** Retained sessions stay retained with `SOURCE_MISSING`
or the appropriate state; no automatic identity rewrite; no partial stamp.

**5. Risk / compatibility:** No Store schema, Bridge schema or fingerprint
change. Content-derived references remain stable, and `MATCH != truth` remains
true.

**6. Test method:** `tests/test_scan_source_change.py`,
`tests/test_scan_consistency.py`, `tests/test_scan_streaming.py`.

**7. Acceptance:** Targeted tests pass; no source is deleted; no `relink`-like
identity claim is persisted.

---

## Q1–Q8 reconciliation matrix

| Question | Design record | Implementation | Tests | Verification | Residual |
|---|---|---|---|---|---|
| Q1 merge semantics | This note + #31 Q1 comment + `2026-11-q1-c2-explicit-repo.md` | `merge --repo` PR #58; C1 PR #47 | `test_thread_merge.py`, `test_continuity.py` | UNIT / synthetic bundle | `relink` deliberately deferred |
| Q2 handoff | This note (seven fields) | single `handoff_thread()` engine; lease/pending; atomic package | `test_handoff.py`, `test_handoff_convergence.py` | UNIT / synthetic CLI | Native Resume still NOT VERIFIED |
| Q3 budget / retention | This note (seven fields) | deterministic `apply_budget`; constraint retention | `test_budget.py`, `test_r20_budget_constraints.py` | UNIT / synthetic bundle | No LLM summariser claim |
| Q4 evidence traceability | This note (seven fields) | five states; `sha256-8hex-json-v1` | `test_bundle_write.py`, `test_evidence_verify.py` | UNIT / CLI synthetic | `MATCH != truth` is mandatory |
| Q5 ambiguity | This note + #31 Q5 comments | strict repo scope; single resolver | `test_thread_ambiguity.py`, handler tests | UNIT / synthetic CLI | none for this closure |
| Q6 switch consistency | This note (seven fields) | lease refusal/steal; JSON failures | `test_switch.py`, `test_r21_error_semantics.py` | UNIT / synthetic CLI | Extension Host owned by #59 |
| Q7 concurrency | This note (seven fields) | `BEGIN IMMEDIATE`; same-holder refusal; `DB_LOCKED` | `test_leases.py`, `test_concurrent_open.py`, R21 tests | UNIT / database harness | rare fresh-index flake INCONCLUSIVE |
| Q8 incremental update | This note + #31 Q8 comments + `SCAN_CONSISTENCY.md` | per-session txn; mark-only prune; read-only diagnosis | `test_scan_source_change.py`, `test_scan_consistency.py`, `test_scan_streaming.py` | UNIT / synthetic index | confirmed-link persistence deferred |

## Scope boundary

`relink` remains a separate persisted identity decision and is **not**
implemented or required for #31 closure. Core #59 owns real Extension Host
verification. Native Resume, model-driven seven-tool selection, real DSH
real-index provenance acceptance and real OpenCode installs beyond v2.0.29
remain `NOT VERIFIED` / `BLOCKED` as recorded in the authoritative status board.
