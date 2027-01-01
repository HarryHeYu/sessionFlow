"""R29 distribution identity and Trusted Publishing contract.

These tests protect the boundaries that are easiest to blur during packaging:

- PyPI distribution name is not the import package or CLI;
- the occupied PyPI name `voyager` is never used for version lookup or install;
- workflow publishing is OIDC Trusted Publishing, not a long-lived token;
- the same artifact identity is checked before upload.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def test_pyproject_declares_the_final_distribution_identity():
    pyproject = read("pyproject.toml")
    assert re.search(r'^name\s*=\s*"sessionflow"\s*$', pyproject, re.MULTILINE)
    assert re.search(r'^version\s*=\s*"\d+\.\d+\.\d+"\s*$', pyproject, re.MULTILINE)
    assert re.search(r'^voyager\s*=\s*"voyager\.cli:main"\s*$',
                     pyproject, re.MULTILINE)
    assert re.search(r'^voyager-mcp\s*=\s*"voyager\.mcp_server:main"\s*$',
                     pyproject, re.MULTILINE)
    assert re.search(r'^packages\s*=\s*\["voyager",', pyproject, re.MULTILINE)


def test_every_voyager_subpackage_is_included_in_wheel_and_sdist():
    """R49: a new subpackage omitted from [tool.setuptools].packages is not
    packaged, yet ``voyager.api`` imports it unconditionally at import time."""
    pyproject = read("pyproject.toml")
    match = re.search(r'^packages\s*=\s*\[(.*?)\]', pyproject, re.MULTILINE | re.DOTALL)
    assert match, "pyproject.toml has no [tool.setuptools] packages list"
    listed = set(re.findall(r'"([^"]+)"', match.group(1)))
    found = set()
    for init in (ROOT / "voyager").rglob("__init__.py"):
        parts = init.parent.relative_to(ROOT).parts
        found.add(".".join(parts))
    assert found <= listed, "unpackaged voyager subpackages: %s" % sorted(found - listed)
    assert "voyager.host_adapters" in listed


def test_import_package_cli_and_local_state_are_not_renamed():
    contract = read("docs/distribution.md")
    for label, value in (
        ("Python distribution", "sessionflow"),
        ("Python import package", "voyager"),
        ("CLI executable", "voyager"),
        ("Local state directory", "~/.voyager"),
        ("Bridge schema", "1"),
    ):
        assert label in contract
        assert value in contract


def test_version_lookup_does_not_trust_the_occupied_voyager_name():
    from voyager import _version

    assert _version.DIST_NAMES[0] == "sessionflow"
    assert "voyager" in _version.DIST_NAMES

    api = read("voyager/api.py")
    assert not re.search(r'version\(\s*["\']voyager["\']\s*\)', api)
    assert "get_version()" in api


def test_trusted_publishing_workflow_uses_oidc_without_long_lived_tokens():
    workflow = read(".github/workflows/publish.yml")
    assert "workflow_dispatch:" in workflow
    assert "environment:" in workflow
    assert "id-token: write" in workflow
    assert "contents: read" in workflow
    assert "pypa/gh-action-pypi-publish@release/v1" in workflow
    assert "repository-url: https://test.pypi.org/legacy/" in workflow
    assert "https://pypi.org/p/sessionflow" in workflow
    for forbidden in ("TWINE_PASSWORD", "PYPI_API_TOKEN", "password:"):
        assert forbidden not in workflow

    checklist = read("docs/pypi-checklist.md")
    assert "Trusted Publishing" in checklist
    assert "long-lived" in checklist


def test_publish_job_uploads_existing_github_release_artifacts():
    workflow = read(".github/workflows/publish.yml")
    assert "gh release download" in workflow
    assert "dist/*" in workflow
    assert "twine check" in workflow
    assert "console script voyager is missing" in workflow
    assert "import package missing from top_level" in workflow
    assert "wheel RECORD is missing" in workflow


def test_testpypi_and_pypi_are_separate_environments():
    contract = read("docs/distribution.md")
    assert "| TestPyPI | `testpypi` |" in contract
    assert "| PyPI | `pypi` |" in contract
    checklist = read("docs/pypi-checklist.md")
    assert "TestPyPI and PyPI are separate" in checklist


def test_consistency_contract_is_wired_into_ci():
    workflow = read(".github/workflows/test.yml")
    assert "EXPECTED_DISTRIBUTION_NAME: sessionflow" in workflow
    assert "distribution-contract:" in workflow
    assert "tests/test_r29_distribution.py" in workflow
    assert "python -m twine check" in workflow

    checker = read("scripts/check_consistency.py")
    assert 'EXPECTED_DISTRIBUTION_NAME = "sessionflow"' in checker
    assert "PYPI_PIN" in checker
    assert "install family agreement" in checker


def test_maintained_install_family_is_unambiguous():
    readme = read("README.md")
    quickstart = read("docs/QUICKSTART.md")
    for text in (readme, quickstart):
        assert "sessionFlow.git@v1.10.0" in text
    # The bare PyPI name belongs to an unrelated project.
    for path in ("README.md", "README.zh-CN.md", "docs/QUICKSTART.md"):
        text = read(path)
        assert not re.search(
            r"^\s*(?:pip|pipx|python -m pip)\s+install\s+"
            r"[\"']?voyager(?!\s*\[?[a-z,]*\]?\s*@|\s*@)",
            text,
            re.MULTILINE,
        )


def test_release_notes_and_changelog_classify_a_patch():
    notes = read("docs/releases/v1.8.1.md")
    assert "Distribution & First-use Experience" in notes
    assert "not change the Continuity Engine" in notes
    changelog = read("CHANGELOG.md")
    assert "## [1.8.1] — 2026-12-11" in changelog
    assert "## [1.8.0] — 2026-12-11" in changelog


def test_first_use_does_not_scan_real_history():
    notes = read("docs/releases/v1.8.1.md")
    contract = read("docs/distribution.md")
    sequence = ("voyager --version", "voyager demo", "voyager doctor")
    for command in sequence:
        assert command in notes
        assert command in contract
    assert "does not read real provider" in contract
    assert "explicitly runs `scan`" in contract
