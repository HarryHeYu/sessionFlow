# PyPI publishing checklist

This checklist is for the R29 distribution contract in
[distribution.md](distribution.md). It uses **Trusted Publishing (OIDC)**; it
does not create, store or recommend long-lived API tokens.

## Identity to publish

```text
distribution: sessionflow
version:      1.8.1
import:       voyager
CLI:          voyager
local state:  ~/.voyager
bridge:       1
```

Never publish `voyager` as the distribution name. That PyPI project belongs to
an unrelated Spotify nearest-neighbour search library.

## One-time account setup — owner interaction only

TestPyPI and PyPI are separate services and need separate configuration.

For each service:

1. Sign in with the account that owns the project / pending publisher.
2. Go to **Publishing** (account-level for a pending publisher, project-level
   once the project exists).
3. Add a GitHub Actions Trusted Publisher with:
   ```text
   Owner:      HarryHeYu
   Repository: sessionFlow
   Workflow:   publish.yml
   Environment: testpypi     (TestPyPI)
              or pypi        (PyPI)
   Project name: sessionflow
   ```
4. Keep GitHub environments `testpypi` and `pypi` protected; no manual approval
   is assumed by the Agent.

A pending publisher does not reserve the project name until first use.

## Agent-complete gates before any upload

- distribution metadata, README rendering and classifiers approved;
- `python -m build` succeeds;
- `twine check dist/*` passes;
- wheel METADATA / entry_points / top_level / RECORD inspected;
- clean wheel install and clean sdist install pass;
- `voyager --version`, `voyager demo` and `voyager doctor` pass;
- all extras install under `sessionflow`;
- Core CI and Plugin compatibility gates pass;
- GitHub Release for the candidate tag exists and contains the artifacts;
- TestPyPI upload and clean install pass before production upload.

## Dispatch a publish

Use `.github/workflows/publish.yml`:

```text
target: testpypi | pypi
tag:    exact vX.Y.Z tag
```

The workflow downloads the GitHub Release assets, verifies version and metadata,
then uploads those same files with:

```yaml
permissions:
  id-token: write
  contents: read
```

```yaml
uses: pypa/gh-action-pypi-publish@release/v1
```

No `password`, `TWINE_PASSWORD`, or long-lived token is used.

## TestPyPI clean install

Use a new environment. Dependencies may still come from production PyPI:

```sh
python -m pip install \
  --index-url https://test.pypi.org/simple/ \
  --extra-index-url https://pypi.org/simple \
  "sessionflow[all]==1.8.1"

voyager --version
voyager demo
voyager doctor
```

Record the exact version and artifact digests.

## Production verification

After the production workflow succeeds:

```sh
python -m pip index versions sessionflow
python -m pip install "sessionflow[all]==1.8.1"

voyager --version
voyager demo
voyager doctor
```

Verify:

- `https://pypi.org/pypi/sessionflow/json` reports the expected version;
- wheel and sdist SHA-256 equal the GitHub Release assets;
- attestation / provenance shows the expected repository, workflow, environment
  and tag;
- console script is `voyager`, not `sessionflow`.

## Rollback

PyPI files are immutable. If a production upload is wrong, do not delete or
overwrite it. Publish a new patch version, pin the previous good version, and
update the maintained docs.
