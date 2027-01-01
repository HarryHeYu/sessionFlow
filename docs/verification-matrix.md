# Canonical verification matrix

This page is the canonical source for verification claims in Core. Other
documents may describe a feature, but they must not silently upgrade a claim
beyond the boundary recorded here. A claim is always tied to its evidence date
and evidence class; "historical live verified" is not the same as "re-verified
in the current round", and "BLOCKED in one round" is not the same as "never
verified anywhere".

## Evidence classes

| Class | Meaning |
|---|---|
| `UNIT` | hermetic test; no real host behaviour |
| `INTEGRATION` | real components in a synthetic/isolated environment |
| `LIVE-HISTORICAL` | real host/model/session evidence from a dated past run |
| `LIVE-R16` | real process or real Agent evidence from the 2026-11-24 R16 round |
| `LIVE-R17` | real evidence from the 2026-11-25 R17 round |
| `INSTALL-ONLY` | install/discovery succeeded; launch, activation or model use did not |
| `BLOCKED` | environment, credential or user constraint stopped the experiment |
| `NOT VERIFIED` | no sufficient evidence; implementation existence does not promote it |

## Capability matrix

| Capability | Highest defensible claim | Evidence class | Boundary |
|---|---|---|---|
| Local multi-provider index and cross-agent timeline | LIVE VERIFIED (historical) | `LIVE-HISTORICAL` + `UNIT` | Historical live index evidence exists. R17 did not re-run a real user index. |
| WorkThread / merge / continue work continuity | LIVE-R16 VERIFIED | `INTEGRATION` + `LIVE-R16` | Real Core CLI and real WorkBuddy subagent A→B and A+B→C. Not cross-vendor native provider E2E. |
| Ambiguous WorkThread write safety | LIVE-R16 VERIFIED for Core CLI/API; DSH Agent path BLOCKED | `INTEGRATION` + `LIVE-R16` + `BLOCKED` | Ambiguous preview has `thread_ambiguous` and candidates, no `selected_thread`; ambiguous continue exits 2 with no side effects. |
| Claude Code / Grok CLI / Codex CLI startup hook zero-touch | LIVE VERIFIED (2026-09-24/25/28) | `LIVE-HISTORICAL` + `SURFACE-SCOPED` | Dated historical runs. Codex evidence is for **Codex CLI only** (`~/.codex/hooks.json`, bare `继续`); it is not evidence for IDE, Desktop, Remote, Cloud or ordinary ChatGPT Chat. The CLI static letter remains `H`; that is a state-expression design, not a refutation. |
| ZCode / Cursor / Kiro startup hook | ZCode: UNIT VERIFIED declared; one provider-fired chain in the evidence table (2026-12-12). Cursor / Kiro: UNIT VERIFIED; live provider firing NOT VERIFIED | `UNIT` + one dated evidence-table reading | Handlers driven with a real payload. For ZCode, `voyager verify zcode --json` on the verification machine reported `observed: ZERO_TOUCH_LIVE_VERIFIED` (one complete chain, 2026-12-12); it was read from the table, not re-run or written up, and the declared ceiling is unchanged. No provider-fired run is claimed for Cursor or Kiro. |
| Evidence Verify five-state API | VERIFIED (historical) | `INTEGRATION` + `LIVE-HISTORICAL` | `MATCH` is reference consistency, not claim truth. |
| Native Resume | NOT VERIFIED end to end | `NOT VERIFIED` + `BLOCKED` | Commands exist in adapters/help. R16 and R17 did not run authenticated sessions. See [native resume manual verification](native-resume-manual-verification.md). |
| VSIX package and isolated install | LIVE-R16 VERIFIED | `LIVE-R16` + `INSTALL-ONLY` | `@vscode/vsce` package and isolated `code --install-extension` succeeded. |
| Extension Host activation / selector | PARTIAL (R16), full E2E NOT VERIFIED | `PARTIAL` / `BLOCKED` | Real host observation reached the Voyager icon, WorkThreads tree and selector iframe; full case matrix and internal UI interaction were not completed. GUI was stopped at the user's request. |
| One-click switch | Implemented; real UI E2E NOT VERIFIED | `BLOCKED` | No real click and resulting thread ID were captured. |
| Reproducible continuity benchmarks | UNIT/INTEGRATION VERIFIED; live model completion NOT VERIFIED | `UNIT` + `INTEGRATION` | Harnesses are research tools. No live model completion rate is claimed. |
| Causal continuity with hidden information | LIVE-R17 VERIFIED for E1/E2; E3 partial | `LIVE-R17` | Three falsifiable tasks with CONTROL/SESSIONFLOW. CONTROL 0/3, sessionFlow 2/3 complete. See [causal continuity benchmark](causal-continuity-benchmark.md). |
| DSH native resume | NOT CLAIMED — no resume command exists to verify | `NOT VERIFIED` (and not pursued) | The adapter sets `can_resume = False`; `--resume` needs a `--profile` that no session records. `voyager resume` refuses a DSH session. This is a contract, not a gap: `tests/test_r301_docs_truth.py` fails if any maintained document claims otherwise. |
| Per-session resume contract (source present, Codex surface) | UNIT VERIFIED (R30.1) | `UNIT` | `voyager resume`, `show`, `list --json`, `search --json`, the bridge, MCP, export and the planner all derive the answer from `continuity.concrete_resume` at read time. No native resume was run. |
| Planner / execution consistency | UNIT VERIFIED (R30.1) | `UNIT` | For the same indexed state, the plan's `effective_action` is what `handoff_thread()` executes, and `--plan` predicts the pending attach and provider write execution performs. Pinned by `tests/test_r301_continuity_truth.py`. |
| Hook evidence fails safe | UNIT VERIFIED (R30.1) | `UNIT` | A lone-surrogate or non-UTF-8 cwd no longer crashes a session-start handler before injection, and a failed evidence write never blocks it. Verified with synthetic payloads and an isolated CJK workspace path. |
| Antigravity startup hook | UNIT VERIFIED; live continuity NOT VERIFIED | `UNIT` | Handler covered by tests. On the verification machine the evidence table holds many `HOOK_TRIGGERED` chains and **no** recorded emission as of 2026-12-12. R30.1 fixed a crash and a missing evidence call in that handler; no live Antigravity run has been observed since, and none is claimed. |

| R31 Full/Delta engineering integration | INTEGRATION VERIFIED | `INTEGRATION` + `UNIT` | R31 bidirectional continuation engineering; no live model completion claim. |
| R32 / R37 / R39 isolated DSH `sdk-minimal` runtime | INTEGRATION VERIFIED (7/7 tools registered, 10/10 and 12/12 calls, no model) | `INTEGRATION` | Isolated host, no model provider; tool registration and non-model contract calls only, not model-visible input. |
| R34 authority refusal / Provenance-bound State Notes | UNIT + INTEGRATION VERIFIED | `UNIT` + `INTEGRATION` | DISAMBIGUATION refusal and provenance-bound notes; no live model claim. |
| R35 capability-gated delta / thread_id | UNIT + INTEGRATION VERIFIED | `UNIT` + `INTEGRATION` | Capability gating on the seven-tool surface; no live model claim. |
| R38 storage reliability | INTEGRATION + UNIT VERIFIED | `INTEGRATION` + `UNIT` | WAL / low-disk / 102 MiB synthetic DB / diagnostics; see `r38-delivery/runtime-acceptance.md`. |
| R38-Delivery installed artifact acceptance | INSTALL VERIFIED + L2 INTEGRATION (7/7, 10/10) | `INSTALL-ONLY` + `INTEGRATION` | Installed `dsh-sessionflow-1.5.0.tgz` on isolated DSH `sdk-minimal` host; no model. |
| R39 real-task benchmark & L1/L2 delivery | UNIT/INTEGRATION VERIFIED (delivery only); L3 NOT VERIFIED | `UNIT` + `INTEGRATION` | 28 tasks / 22 families, B0–B7, real tokenizer; no model effect claim. |
| Desktop host integration (v1.10.0 candidate): Codex Desktop, WorkBuddy Desktop, Antigravity | UNIT + INTEGRATION VERIFIED; real host consumption NOT VERIFIED | `UNIT` + `INTEGRATION` | Isolated HOME/DB, synthetic provider histories and Mock Hosts. Codex shared-directory bind guard and eight-state diagnosis, on-demand MCP fallback; WorkBuddy MCP-assisted config/Skill with non-guessing attach; Antigravity legacy compatibility, atomic frontier rollback and unconfirmed-frontier Full Context recovery. `CONTEXT_EMITTED` is stdout emission, never a host ACK. See [DESKTOP_HOSTS.md](DESKTOP_HOSTS.md). |
| Shared history (v1.11.0): project discovery, shared timeline, event identity, optional Chinese sidebar | UNIT + INTEGRATION VERIFIED; GUI/TUI and model continuation NOT VERIFIED | `UNIT` + `INTEGRATION` | Isolated synthetic SQLite fixtures; duplicate `seq` preserved; cursor pagination and project isolation tested; cross-platform path-identity hardening with POSIX case/backslash preservation and Windows-origin recognition (R50-C). Import-copy dedupe is provenance-gated by the existing official-import record (R50-A); unconfirmed sessions keep every turn. The VS Code panel and Dashboard are optional auxiliary surfaces. |
| OpenCode experimental native import (R47.3-A, OpenCode 2.0.29 standalone) | REAL CLI / REAL LIST QUERY VERIFIED; `REAL_HOST_VERIFIED` = 0 | `REAL_CLI` + `REAL_LIST_QUERY` + `DET_ON_REAL_EXPORT` | Authorised isolated non-model run, 15/15 steps twice: official `session import/export/list/delete`, conflict rollback, 1,000-turn fidelity, project isolation, concurrent-import attribution, lease/pending binding. **Not verified:** GUI/TUI display, click-to-resume, model context consumption, automatic new-history reflow. Layered evidence never adds up to `REAL_HOST_VERIFIED`. See `docs/r473/acceptance/evidence/run2-acceptance-result.json` and `docs/r472/capability-matrix.md`. |

## Evidence-table reading (2026-12-12)

The rows above are dated records. The other source is `voyager verify
<provider> --json` on the machine you are on: *declared* (what the code
supports), *observed* (what this machine's append-only `verification_events`
table holds) and *effective* (the weaker of the two). The two can disagree
without either being wrong. On the project's verification machine, on
2026-12-12:

| Provider | Declared | Observed | Effective | Why it differs from the record |
|---|---|---|---|---|
| Claude Code | `ZERO_TOUCH_LIVE_VERIFIED` | `UNIT_VERIFIED` | `UNIT_VERIFIED` | The 2026-09-24 run predates the evidence table; the table holds five later chains, none with a recorded emission |
| Codex CLI | `ZERO_TOUCH_LIVE_VERIFIED` | `LIVE_VERIFIED` | `LIVE_VERIFIED` | No complete zero-touch chain in the table; the 2026-09-28 run is a written record |
| Grok CLI | `ZERO_TOUCH_LIVE_VERIFIED` | `LIVE_VERIFIED` | `LIVE_VERIFIED` | Same shape as Codex |
| ZCode | `UNIT_VERIFIED` | `ZERO_TOUCH_LIVE_VERIFIED` | `UNIT_VERIFIED` | One complete provider-fired chain in the table; the declared ceiling is what caps it |
| Antigravity | `UNIT_VERIFIED` | `UNIT_VERIFIED` | `UNIT_VERIFIED` | Hook triggered many times, no recorded emission |
| Cursor, Kiro, DSH | `UNIT_VERIFIED` / `NOT_FOUND_IN_CURRENT_AUDIT` | none | as declared | No chains in the table |

This table is a reading, not a verification: it reports what the instrument
said on one date. R30.1 changed the evidence wiring in the Claude, Antigravity,
Cursor and Kiro handlers, so readings for those providers before 2026-12-12 and
after it are not comparable.

## Rules when editing other documents

1. Keep historical dates when quoting historical live evidence.
2. Do not turn `BLOCKED THIS RUN` into global `NOT VERIFIED` when dated historical evidence exists.
3. Do not turn implementation existence or unit tests into `LIVE VERIFIED`.
4. Do not turn R16-only evidence into a current public claim without its `LIVE-R16` label.
5. When this matrix and a feature document disagree, update the feature document.
6. Quote the source you read. A dated record and a `voyager verify` reading are
   different sources; name the machine reading as a reading, with its date, and
   never merge the two into a higher claim.
7. An observation in the evidence table does not raise what the code declares.
   Promoting a declared cell is a separate decision that needs a written
   record; until then the effective state stays where the declaration is.
