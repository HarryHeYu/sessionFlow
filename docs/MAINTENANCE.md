# Maintenance Guide — sessionFlow v1.9.0

Post-release reference. Nothing here starts new development; it records what is
known, what is supported, and what a maintainer should check.

---

## Known Issues

| # | Issue | Impact | Status |
|---|---|---|---|
| 1 | **No automatic fact-checking.** Nothing decides whether a historical agent claim is correct. | A reader can locate and check evidence; they cannot delegate the judgement. | By design. Not a bug. |
| 2 | **The fingerprint is not a signature.** 8 hex of SHA-256, compared pairwise. | Detects accidental drift; a forger who rewrites a transcript can recompute it. | By design. Stated in every output path. |
| 3 | **No source content hashing.** Only `mtime` + `size` are compared. | A `touch` reads as "possibly changed"; an edit preserving size reads as "unchanged". | Deferred (cost: full re-read of every provider file per scan). |
| 4 | **`(session, seq)` does not survive an edit in the middle of a transcript.** | The seq still resolves — to a different event. | Mitigated: the fingerprint reports MISMATCH instead of silently re-pointing. |
| 5 | **Unicode is not normalised** in the fingerprint. | NFC vs NFD spellings of the same text hash differently. | Deferred: normalising ties the digest to a Unicode DB version, and a false MISMATCH is the safe direction. |
| 6 | ~~`evidence verify` is CLI-only.~~ **Resolved in v1.5.0**: the Core API op `evidence_verify` is the machine surface (`callOp()` path); the CLI keeps `--json`. Still open: the MCP wrapper and the plugin's seventh tool (`sessionflow_evidence_verify`, ships with plugin v1.3.0 against this release). | See PR #24; the row is kept so the number stays stable for existing references. | API op landed in v1.5.0 (PR #24); MCP tool tracked for a later release. |
| 7 | **Dashboard search is snapshot-scoped.** | The page filters what it rendered; whole-index search is `voyager search`. | By design (static HTML, no server). |
| 8 | **Browser verification runs locally, not in CI.** | CI jobs skip where a browser cannot start, with a stated reason. | `CI_BROWSER_NOT_VERIFIED` — declared, not hidden. |
| 9 | **SQLite concurrent-index flake.** | Rare failure in `test_concurrent_creation_of_a_fresh_index`. | **INCONCLUSIVE**: not reproduced in bounded re-runs (40 fresh-index pairs, 160 child processes). Deliberately not masked with sleeps or unbounded retries. |
| 10 | **Native resume is unverified** end to end on every provider. | The command is built and wired; no resume has been observed succeeding. | `NOT_VERIFIED` — never claimed as working. Verifying it needs a paid provider session and writes into a real environment. |
| 11 | **Model-driven tool selection has no repeatable end-to-end suite.** | It has been *observed* in recorded real-model runs — 3/3 when the prompt names the agent or asks "what was I working on", 1/3 on a bare "continue" — but that is one model, one fixture, three attempts. | `OBSERVED, NOT REPEATABLE`. Contract tests cover the seven tools for plugin v1.3.0 (six older tools plus `sessionflow_evidence_verify`); they do not cover the model choosing them. Do not quote a success rate. |
| 12 | **`voyager evidence verify --help` did not list the five outcomes or the exit codes.** | A user writing a script had to read the README (or trigger each state) to learn them. | **FIXED.** The help lists all five outcomes, their exit codes and the `MATCH` caveat. The row is kept so the number stays stable for existing references. |
| 13 | **DSH provenance real-index coverage remains unverified.** | The structural DSH classifier is implemented and fixture-verified, but no authorized full real-index Adapter → Store → Enrich → Coverage acceptance has been performed. A synthetic 100% result or an observed source-kind enumeration is not store-level real-index coverage. | **IMPLEMENTED / UNIT+FIXTURE VERIFIED; REAL-INDEX NOT VERIFIED.** `voyager/provenance.py` now has `dsh_origin(...)` and `CLASSIFIERS["dsh"]`, using structural fields such as `data.source.kind` (not text heuristics). Implemented and verified: structural classification, synthetic tests, adapter fixture integration and observed real `source.kind` enumeration. Full real-index Adapter → Store → Enrich → Coverage acceptance remains **NOT VERIFIED** because no authorized isolated real-index copy was available. The grok case remains tracked as `GROK_MESSAGE_PROVENANCE_COVERAGE`. |
| 14 | **`NOT_FOUND_IN_CURRENT_AUDIT` reads as "provider not installed".** | It is the declared state of the five machine-dependent *startup* dimensions, and `verify` reports their strongest value as the provider's `declared`. DSH has no native startup surface, so a machine with 46 indexed DSH sessions still shows `NOT_FOUND_IN_CURRENT_AUDIT` while `session_discovery` is `LIVE_VERIFIED`. | **FIXED on main after v1.5.0**: `summary()` and `doctor` now expose `capability_state` (legacy `state` value, still `NOT_FOUND` for DSH), `capability_scope = continuity_capability`, and `installation_state` (`INSTALLED` / `NOT_INSTALLED`) derived only from the source path. Per-dimension capability states and path probing are unchanged. |

## Supported Platforms

| | |
|---|---|
| Python | 3.10 – 3.13 (CI covers all four on both OS families) |
| OS | Windows, Linux, macOS. Core CI has **PARTIAL** macOS coverage: package/install smoke on py3.13 is green; the full pytest matrix is not present on macOS. |
| Agents indexed | Codex, Claude Code, DSH, Grok CLI, ZCode, Kiro, Cursor, Antigravity, OpenCode, WorkBuddy |
| Distribution | GitHub tag install (`@v1.11.1`). **Not on PyPI** — the name `voyager` there is an unrelated library. |

## Compatibility Matrix

| Core | Plugin | Bridge schema | Notes |
|---|---|---|---|
| v1.11.1 | v1.5.0 | 1 | **current released pairing** (tag `v1.11.1`); plugin v1.5.0 has seven tools; minor release with read-only project discovery, shared timeline with cursor pagination and stable event identity, WorkBuddy MCP configuration correctness, read-only SQLite handle lifecycle fixes, history-fidelity and injected-record isolation, backward-compatible Bridge additive ops, cross-platform path-identity hardening and the **experimental** OpenCode official native session import (real CLI verified only; `REAL_HOST_VERIFIED` remains `0` for every host); additive Store schema only; Bridge schema unchanged; Plugin v1.5.0 remains functionally compatible |
| v1.11.0 | v1.5.0 | 1 | tagged but **not released**: the immutable tag exists but its Release workflow failed at suite verification, so no Release or artifacts were published; product content identical to v1.11.1, which supersedes it (see [releases/v1.11.0.md](releases/v1.11.0.md)) |
| v1.10.0 | v1.5.0 | 1 | previous released pairing (tag `v1.10.0`); plugin v1.5.0 has seven tools; minor release with desktop host integration (Codex Desktop, WorkBuddy Desktop MCP-assisted, Antigravity), persistent project identity with opt-in default project thread, receiver-scoped delivery and cross-platform identity hardening; additive Store schema migration; Bridge schema unchanged; Plugin v1.5.0 remains functionally compatible |
| v1.9.0 | v1.5.0 | 1 | previous released pairing (tag `v1.9.0`); plugin v1.5.0 has seven tools; minor release with thread-scoped search, optional delta continuation on the read operations, param-level capability tokens and strict context authority (an ambiguous request returns no default continuation), storage operations and two adapter fixes; no Store schema change; Bridge schema unchanged; Plugin v1.4.1 remains functionally compatible |
| v1.8.1 | v1.4.1 | 1 | previous released pairing (tag `v1.8.1`); plugin v1.4.1 has seven tools; minor release with Explainable / Capability-aware Continuation Planning, read-only `--plan` and explicit `--strategy`; no Store schema change; Bridge schema unchanged; Plugin v1.4.0 remains functionally compatible |
| v1.7.0 | v1.4.1 | 1 | previous released pairing (tag `v1.7.0`); plugin v1.4.1 has seven tools; minor release with WorkThread checkpoints, structured current state and checkpoint-based Delta Continuation; additive Store migration (`state_json`, `through_ts`, `frontier_json`); Bridge schema unchanged; Plugin v1.4.0 remains functionally compatible |
| v1.6.4 | v1.4.1 | 1 | previous released pairing (tag `v1.6.4`); plugin v1.4.1 has seven tools; backward-compatible patch with additive Codex surface metadata and surface-scoped native resume; no Store/Bridge schema change; Plugin v1.4.0 remains functionally compatible |
| v1.6.3 | v1.4.1 | 1 | previous released pairing (tag `v1.6.3`); plugin v1.4.1 has seven tools; backward-compatible patch with structured JSON CLI errors, clear read-only/locked DB failures, same-holder lease hardening and `switch --json`; no Store/Bridge schema change; Plugin v1.4.0 remains functionally compatible |
| v1.6.2 | v1.4.0 | 1 | previous released pairing (tag `v1.6.2`); plugin v1.4.0 has seven tools; backward-compatible patch with atomic pending attaches, tight-budget constraint retention, bridge NUL survival and read-only doctor schema preflight; no Store/Bridge schema change; Plugin v1.4.0 needs no upgrade |
| v1.6.1 | v1.4.0 | 1 | previous released pairing (tag `v1.6.1`); plugin v1.4.0 has seven tools; backward-compatible patch with failed-handoff lease cleanup and `demo --db` isolation; no Store/Bridge schema change; Plugin v1.4.0 needs no upgrade |
| v1.6.0 | v1.4.0 | 1 | previous released pairing (tag `v1.6.0`); plugin v1.4.0 has seven tools; additive `merge --repo`, read-only `preview`, WorkBuddy provider and VS Code Selector; no Store/Bridge schema change |
| v1.5.0 | v1.3.0 | 1 | previous stable pairing (Core release 2026-11-14; plugin release 2026-11-15); seventh tool `sessionflow_evidence_verify` ships in plugin v1.3.0 through the additive Core `evidence_verify` op; bridge schema unchanged |
| v1.5.0 | v1.2.0 | 1 | historical pairing after Core v1.5.0 before plugin v1.3.0; six tools, no seventh tool; index and bridge schema unchanged |
| v1.4.1 | v1.2.0 | 1 | released 2026-11-14 (patch); plugin v1.2.0 needs no upgrade — no new op, no schema change |
| v1.4.0 | v1.2.0 | 1 | released 2026-11-13; plugin v1.2.0 needs no upgrade — no new op, no seventh tool |
| v1.3.1 | v1.2.0 | 1 | still supported; index readable by v1.4.0 with no migration |
| v1.3.0 | v1.2.0 | 1 | still supported; index readable by v1.3.1 with no migration |
| v1.2.0 | v1.1.0 | 1 | still supported; index readable by v1.3.1 with no migration |
| v1.1.0 | v1.1.0 | 1 | upgrade path verified: no row and no schema object changes |

Current plugin contract: `dsh-sessionflow` v1.5.0 exposes **seven** `sessionflow_*` tools; bridge schema is still 1. Indexing/continuation and native resume are separate capabilities; no native resume is claimed as LIVE_VERIFIED.

**Published release:** Core `v1.11.1` / Plugin `v1.5.0` /
Bridge schema `1`. Install pins name the immutable `v1.11.1` tag. Store schema
has no destructive migration (shared-timeline and sidebar additions are
additive); Plugin v1.5.0 remains functionally compatible. The release adds
read-only project discovery, shared timeline with cursor pagination and stable
event identity, WorkBuddy MCP configuration correctness, read-only SQLite
handle lifecycle fixes, history-fidelity and injected-record isolation,
backward-compatible Bridge additive ops, cross-platform path-identity
hardening, and the **experimental** OpenCode official native session import
(real CLI verified only; GUI/TUI, click-to-resume, model consumption and
new-history reflow are `NOT VERIFIED`; `REAL_HOST_VERIFIED` remains `0` for
every host). The Chinese VS Code panel and Dashboard are optional auxiliary
surfaces, not the core continuation entry. Codex `thread/inject_items` is a
source-level candidate only and is not implemented. Real desktop host
consumption is still `NOT VERIFIED`. See [DESKTOP_HOSTS.md](DESKTOP_HOSTS.md),
[ROADMAP.md](ROADMAP.md) and [releases/v1.11.1.md](releases/v1.11.1.md).

### Upgrade and rollback limits (v1.11.1)

- Opening a v1.10.0 index with v1.11.1 reads it in place; additions from
  R46.1/R47.1 are additive and no existing row is rewritten or deleted.
- **Do not run old and new Writers against the same database.** A v1.10.0
  Writer does not know the new additive tables; stop old CLI, hook, MCP,
  watcher and plugin Writers first.
- **In-place downgrade after using shared-timeline or sidebar features is not
  guaranteed to preserve business semantics.** Prefer restoring a consistent
  pre-upgrade backup.
- **Large-index migration performance is not verified.** Rehearse on a copy
  first.

### Upgrade and rollback limits (v1.10.0)

- Opening a v1.9.0 index with v1.10.0 applies the additive migration in place;
  existing rows are preserved and no row is rewritten or deleted.
- **Do not run old and new Writers against the same database.** A v1.9.0 Writer
  does not understand the new tables and columns; its writes are structurally
  compatible but semantically divergent (threads written by the old Writer
  carry `project_id=NULL` and are counted differently by project-level
  continuity). Stop old CLI, hook, MCP, watcher and plugin Writers first.
- **In-place downgrade after using project-level continuity is not guaranteed
  to preserve business semantics.** v1.9.0 can open the database, but it ignores
  `project_id` / `origin` and treats a default project thread as an ordinary
  active thread, changing ambiguity counts and `continue --plan` results. The
  R41.2 rollback rehearsal covered a small synthetic index only and is not a
  general guarantee for arbitrary newer-version state.
- **Prefer restoring a consistent pre-upgrade backup.** A backup restore
  returns to the snapshot point and loses state created during the upgrade
  window (new projects/aliases, default project threads, pending attaches, new
  sessions and events).
- **Large-index migration performance is not verified.** No real-world 10+ GB
  index upgrade was performed; rehearse on a copy first.

Bundle compatibility: v1.2.0 bundles are readable by v1.3.1. They carry no
fingerprint, so `evidence verify` answers `UNVERIFIABLE` and offers the digest to
adopt. v1.3.1 never invents a fingerprint for a legacy reference.

## Maintenance Checklist

Run before tagging any future release:

```sh
# PY must be an interpreter that HAS pytest — the base interpreter does not.
# A venv works: python -m venv .venv && .venv/bin/python -m pip install -e ".[all,dev]"
PY=/path/to/venv/bin/python
# Scratch on the repository's drive, never the OS temp directory: on
# Windows a literal /tmp resolves against the current drive and leaves junk.
SCRATCH=/path/to/scratch

# 1. version and changelog agree
grep -m1 '^version' pyproject.toml
grep -m1 '^## \[' CHANGELOG.md

# 2. clean tree, in sync
git status --short && git rev-parse --short HEAD origin/main

# 3. full suite (one run at a time — concurrent runs contend on the shared index)
PYTHONPATH= PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest tests/ -q \
    --basetemp="$SCRATCH/pytest-$(date +%s)"

# 4. plugin
cd /e/code/dsh-sessionflow && npm test

# 5. build and install from the artefact, not the worktree
cd /e/code/voyager
python -m build --wheel --sdist --outdir "$SCRATCH/dist"
# then: clean venv, pip install the wheel, `voyager --version` must match

# 6. upgrade path: build an index with the PREVIOUS tag, read it with this one
git archive <previous-tag> | tar -x -C "$SCRATCH/prev"
# write synthetic rows with it, then read/verify with the current tree
```

`PYTHONPATH=` matters on machines with a delete-guard shim injected through
`PYTHONPATH`: with it in place, bulk `unlink()` raises and tests fail for a reason
that has nothing to do with the code.

Core 1.9.0 is **tagged and published** as `v1.9.0`; the published install commands below pin that immutable tag. The steps that follow describe how a *future* release is prepared from a candidate branch — they are the maintained procedure, not a statement that 1.9.0 is unpublished.

Release mechanics — the `release` workflow is **automatic**:

`on: push: tags: v*` runs `.github/workflows/release.yml`. It checks out the
exact tag, **refuses the release when the tag's commit has no completed `tests`
(push) run with every job green**, runs the full suite, builds wheel + sdist,
runs `twine check` and the distribution check, creates the Release as a
**draft**, attaches both assets and then **publishes** it
(`gh release edit --draft=false --latest` for a stable tag). There is no manual
approval step and no hand-written `gh release create`. PyPI publishing is NOT
part of the workflow. **Pushing a tag publishes publicly — verify the tag tree
before you push it.**

1. Bump `pyproject.toml` **and** the CHANGELOG heading together; add
   `docs/releases/vX.Y.Z.md` and the compatibility-matrix row. Update every
   maintained install pin, README "current release" row and any version-bound
   test or CI assertion **in the same commit**. That final release commit is
   the only tree the tag will ever point at.
2. Commit the final release commit and push **main alone**
   (`git push <remote> main`). **Never push the tag with the commit** — a tag
   pushed before its commit's CI has finished publishes an unverified tree
   (this exact mistake made the `v1.11.0` tag un-releasable).
3. Wait for that commit's **entire** required CI matrix to finish
   (py3.10–3.13 Linux/Windows, macOS smoke, core-only, mutation gates,
   distribution contract, install acceptance, build/isolated install, DSH
   contract, docs/privacy checks). Record the Run ID and verify the run's
   head SHA equals the pushed commit SHA. Any required job failure stops the
   release: fix minimally, make a NEW final commit, and start over at step 2.
   Ancestor, merge-commit, branch or simulated CI results never substitute
   for the final commit's own run.
4. Confirm the target tag exists nowhere: not locally (`git tag -l vX.Y.Z`),
   not on the real remote (`git ls-remote --tags <remote> vX.Y.Z`).
5. Run the pre-tag gate with the CI-first preconditions, naming the real
   remote explicitly:

   ```sh
   python scripts/check_release_ready.py --version X.Y.Z --repo . \
       --plugin-root ../dsh-sessionflow \
       --remote <real-remote> \
       --expect-commit <full sha of the final release commit> \
       --require-green-ci
   ```

   The gate simulates the post-tag consistency state, proves remote `main`
   points at exactly the expected commit, and queries the GitHub API for a
   completed `tests` (push) run with every job green on that commit. Both new
   checks fail closed.
6. Create the annotated tag and push **the tag alone**:
   `git tag -a vX.Y.Z -m "..."` then `git push <remote> vX.Y.Z`. The tag tree
   carries the correct vX.Y.Z install instructions, the strict consistency
   check passes against the now-existing tag, and the release workflow's own
   CI precondition re-verifies the same run.
7. Watch the `release` workflow run to completion, then verify the notes and
   both assets before announcing. Re-running is safe once a Release is
   published (it is left untouched), but the first run is a full public
   publish. The artefacts come from the tag tree, never the worktree.
8. Download the published wheel and sdist and accept them outside the source
   tree (SHA-256, `twine check`, isolated install, CLI smoke) before treating
   the release as done.

**Why the ordering matters.** A tag cannot be moved. The retired procedure
("push the commit and the tag together in one command") made the tag exist
before the commit's CI could run, so one stale docs assertion released nothing
but still burned an immutable public tag — that is exactly what happened to
`v1.11.0`, whose Release failed at suite verification and whose tag must now
be superseded by a patch tag instead of moved. The CI-first procedure exists
so that the only tree a tag can point at is one the full required matrix has
already passed. `check_consistency.py` accepts a single coherent
*release-in-preparation* state (pyproject == CHANGELOG newest == release notes
== every install pin, strictly newer than the newest existing tag) precisely
so the final commit can sit on main with its pins ahead of the tag while CI
runs; every other mismatch still requires a real tag. The pre-tag gate's
`--expect-commit` / `--require-green-ci` and release.yml's own precondition
are the two enforcement points — neither can be skipped by editing one line.

Never: move or delete a published tag, edit a published release's assets, or
`--force` push.

## Bug Report / Feature Request

The GitHub issue forms are the templates — do not paste a second copy here, and do
not add a parallel set of files:

- [`.github/ISSUE_TEMPLATE/bug_report.yml`](../.github/ISSUE_TEMPLATE/bug_report.yml)
- [`.github/ISSUE_TEMPLATE/feature_request.yml`](../.github/ISSUE_TEMPLATE/feature_request.yml)

Two things the bug form asks for that are specific to this project:

```sh
voyager --version
voyager doctor          # paste the "blocking" section if any
```

`doctor` prints the store path — redact what you consider private. **Never paste
real session content**; use `voyager demo` or synthetic text.

If the report is about evidence, also include:

- the reference as printed (e.g. `seq 3 · #c5009a39`)
- `voyager evidence verify <session> <seq> <digest>` and its exit code
- whether `voyager show <session>` shows the same `#seq/digest`

## Shortest path from zero

Two stages, because the second one reads the user's own history. Do not merge
them into one `&&` chain — `scan`, `dashboard` and `continue` are not the same
kind of operation and `continue` is a write.

```sh
# --- stage 1: synthetic only, nothing real is opened ---
pipx install "sessionflow[all] @ git+https://github.com/HarryHeYu/sessionFlow.git@v1.11.1"
voyager --version        # must print 1.11.1
voyager demo             # seeds ~/.voyager/demo.db, separate from the real index
voyager --db ~/.voyager/demo.db search "authentication"
voyager --db ~/.voyager/demo.db show codex:demo-auth-01
voyager --db ~/.voyager/demo.db dashboard --out ~/.voyager/demo.html
voyager --db ~/.voyager/demo.db evidence verify codex:demo-auth-01 1 2198ad71

# --- stage 2: the user's own history, after they say so ---
voyager scan --platform codex            # one agent first; drop --platform for all
voyager thread list                      # read-only
voyager thread summarize <thread>        # read-only preview of the task
voyager continue --thread <thread> --no-launch -o ./handoff-<thread>.md
```

`continue` refreshes the index (a scan), takes the WorkThread lease and writes a
package; `handoff`/`continue` put `handoff-*.md` in the **current directory**,
`merge` writes under `~/.voyager/bundles/`. The demo's sessions show
`[source missing]` because their transcript files were never written to disk —
expected, and the same label real retained history gets after a rotation. One
consequence worth knowing before writing a demo script: **`continue --thread`
refuses on the demo** (`has no live member sessions`), because continuity only
runs on live members; continue a session id there instead.

`voyager doctor` **exits 1 before the first `scan`**, with `index database not
found; run voyager scan`. That is the command working — it reports the missing
index rather than pretending the install is healthy.

## Roadmap

The public roadmap is organised by product delivery, desktop host integration,
real usage and long-term maintenance: [ROADMAP.md](ROADMAP.md)
([中文](ROADMAP.zh-CN.md)). The historical internal-phase list is archived at
[archive/roadmap-legacy-continuity-engine.md](archive/roadmap-legacy-continuity-engine.md).

Open maintenance topics beyond the published v1.11.1 release:

1. **Dashboard whole-history search.** Today the page filters its snapshot. Real
   search needs either a generated search index or a small read-only localhost
   service — a design decision, not a patch.
2. **Optional dsh-memory interoperability.** The boundary is already written
   down (evidence reference / extracted claim / retention consent / reviewer
   identity / verification verdict, kept separate). What is missing is an
   adapter, and a reason to build one.
3. **Native resume in a real environment.** The code path exists; verifying it
   needs a paid provider session. Until then it stays `NOT_VERIFIED`.
4. **Real desktop host consumption.** The v1.10.0 release adds Codex Desktop,
   WorkBuddy Desktop and Antigravity configuration and delivery hardening, but
   real host/model consumption remains `NOT VERIFIED` until users complete the
   natural acceptance steps in [DESKTOP_HOSTS.md](DESKTOP_HOSTS.md).

## What this release deliberately does not do

- No automatic truth judgement of historical claims.
- No cryptographic attestation.
- No continuous hashing of every provider file.
- No long-term memory system.
- No LLM-based task identification.
- No new dashboard architecture.
- No paid-model E2E.
