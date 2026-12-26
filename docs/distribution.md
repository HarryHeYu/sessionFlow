# Distribution contract

This is the canonical contract for how sessionFlow is named, installed and
published. It deliberately separates names that are easy to conflate.

Status: **candidate implementation ready; production PyPI publication is not
complete.** Until the production upload succeeds, the maintained install path
remains the immutable GitHub tag documented in `README.md`.

## Identity

| Concept | Value | Notes |
|---|---|---|
| Repository | `sessionFlow` | GitHub identity: `HarryHeYu/sessionFlow` |
| Python distribution | `sessionflow` | PyPI / pip / pipx install target |
| Python import package | `voyager` | `import voyager` — unchanged |
| CLI executable | `voyager` | `voyager --version`, `voyager demo` — unchanged |
| Secondary CLI | `voyager-mcp` | unchanged |
| Local state directory | `~/.voyager` | unchanged; DB schema unchanged |
| Release version | `1.9.0` | minor release on `v1.8.1`: thread-scoped search, delta on the read operations, strict context authority, storage operations, two adapter fixes |
| Bridge schema | `1` | unchanged |
| Provider IDs / session IDs | unchanged | unchanged |

`sessionflow` (distribution), `voyager` (import/CLI) and `sessionFlow`
(repository) are three intentional names for three different things.

## Name decision

The PyPI distribution name `voyager` is occupied by Spotify's unrelated
approximate-nearest-neighbour search library. It cannot be sessionFlow's
install name. No takeover, typosquatting or misleading near-name is attempted.

Checked candidates on 2026-12-11:

1. **`sessionflow`** — selected. Matches the GitHub project identity, is short,
   easy to type, unambiguous, and tied to neither a provider nor DSH.
2. `sessionflow-cli` — available fallback; adds a redundant suffix.
3. `voyager-sessionflow` — available fallback; longer and keeps a conflicting
   token.

`session-flow`, `session_flow` and `session.flow` normalize to the same PEP 503
name `session-flow`; they are one candidate, not three. `sessionflow` is a
different canonical name.

## Runtime identity is not renamed

Changing `project.name` does not rename anything the user runs or imports:

```python
import voyager
```

```sh
voyager --version
voyager demo
voyager doctor
```

The Store schema, Bridge schema, provider IDs, session IDs and
`~/.voyager` local state are unchanged.

Version lookup must not use `importlib.metadata.version("voyager")`. That can
read the unrelated PyPI project when both are installed. `voyager._version`
owns the answer by locating the installed `voyager/_version.py`, with declared
distribution-name fallbacks ordered `sessionflow` then legacy `voyager`.

## Install paths

### Current maintained path

Until production PyPI publication:

```sh
pipx install "sessionflow[all] @ git+https://github.com/HarryHeYu/sessionFlow.git@v1.9.0"
python -m pip install "sessionflow[all] @ git+https://github.com/HarryHeYu/sessionFlow.git@v1.9.0"
```

A bare `pip install voyager` is never a sessionFlow install instruction.

### After production publication

The first-screen command becomes:

```sh
pipx install "sessionflow[all]"
```

or:

```sh
python -m pip install "sessionflow[all]"
```

The console script stays `voyager`; `voyager --version` continues to report the
Core version.

### Legacy Git install

The immutable tag install remains a supported fallback and reproducible legacy
path for at least one release cycle after PyPI publication:

```sh
pipx install "sessionflow[all] @ git+https://github.com/HarryHeYu/sessionFlow.git@v1.9.0"
```

GitHub Release wheel/sdist assets remain published. PyPI and GitHub Release are
complementary channels, not replacements.

## Extras

The same extras remain available under the new distribution name:

```text
sessionflow[dsh]
sessionflow[mcp]
sessionflow[all]
sessionflow[dev]
```

`sessionflow[all]` is the recommended first install.

## Upgrade and migration

For a PyPI install:

```sh
pipx upgrade sessionflow
```

No separate `voyager upgrade` command is introduced; the package manager owns
upgrades.

For an existing VCS `pipx` install, use the actual verified migration after
production publication. Do not switch to PyPI by guessing an in-place rename.

## Publishing model

Publishing uses GitHub Actions OIDC Trusted Publishing. No long-lived PyPI API
token is stored in the repository, shell history or workflow secrets.

The publishing workflow is `.github/workflows/publish.yml`. Its dispatch inputs
choose `testpypi` or `pypi` and the exact release tag. It downloads the already
created GitHub Release artifacts, checks them, and uploads those **same files**
through `pypa/gh-action-pypi-publish@release/v1`.

Required job permissions are minimal:

```yaml
permissions:
  id-token: write
  contents: read
```

TestPyPI and PyPI are separate systems. Their Trusted Publishers, accounts and
environments are configured separately:

| Target | Environment | Repository | Workflow | Project |
|---|---|---|---|---|
| TestPyPI | `testpypi` | `HarryHeYu/sessionFlow` | `publish.yml` | `sessionflow` |
| PyPI | `pypi` | `HarryHeYu/sessionFlow` | `publish.yml` | `sessionflow` |

For a project that does not yet exist, use the account-level **pending
publisher** flow. A pending publisher does not reserve the name until first
use.

Production upload occurs only after TestPyPI upload, clean install, metadata
approval, Trusted Publisher configuration and all CI gates pass.

## Artifact identity and provenance

Release flow:

```text
tag → CI → build once → GitHub Release assets → publish the same assets to PyPI
```

The wheel and sdist SHA-256 values uploaded to PyPI must equal the GitHub
Release asset values. If a platform constraint ever prevents byte identity, the
difference must be recorded rather than hidden.

Trusted Publishing provides short-lived credentials and PyPI attestation /
provenance support. The recorded identity is the publisher repository, workflow,
environment, commit/tag and project. No provenance is hand-written.

## First-use path

Installation does not scan anything. The safe first-use order is:

```sh
voyager --version
voyager demo
voyager doctor
# only then, explicitly:
voyager scan
```

`voyager demo` uses a synthetic index and does not read real provider
directories. Real history is read only after the user explicitly runs `scan`.

sessionFlow is local-first: no account, no telemetry and no Core network
service. A chosen AI agent or DSH model provider has its own separate boundary.

## CI contract

CI asserts:

- `project.name == sessionflow`;
- console scripts remain `voyager` and `voyager-mcp`;
- import package remains `voyager`;
- maintained docs never recommend bare `pip install voyager`;
- README, QUICKSTART and the consistency checker agree on the install family;
- build, `twine check`, metadata inspection and clean installs pass.

The Bridge schema remains `1`; the Plugin remains version `v1.4.1` with seven
tools.
