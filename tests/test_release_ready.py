"""The pre-tag gate must fail on every way a tag tree can mislead a user.

No git repository, no network and no real tag are involved: the tag helpers are
monkeypatched, exactly as ``test_consistency.py`` injects its tag list.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "check_release_ready", ROOT / "scripts" / "check_release_ready.py")
rr = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(rr)

VERSION = "1.4.0"


def make_tree(tmp_path, *, version=VERSION, pin=VERSION, extra_pin=None,
              changelog=VERSION, current=VERSION, notes=True):
    root = tmp_path / "core"
    (root / "docs" / "releases").mkdir(parents=True)
    (root / ".github" / "workflows").mkdir(parents=True)
    (root / "pyproject.toml").write_text(
        '[project]\nname = "sessionflow"\nversion = "%s"\n' % version,
        encoding="utf-8")
    (root / "CHANGELOG.md").write_text(
        "## [%s] — 2026-11-13\n\n## [1.3.1] — 2026-11-11\n" % changelog,
        encoding="utf-8")
    pins = ['pipx install "voyager @ git+https://github.com/HarryHeYu/'
            'sessionFlow.git@v%s"' % pin]
    if extra_pin:
        pins.append('pip install "voyager @ git+https://github.com/'
                    'HarryHeYu/sessionFlow.git@v%s"' % extra_pin)
    for name, label in (("README.md", "**Current release**"),
                        ("README.zh-CN.md", "**当前版本**")):
        (root / name).write_text(
            "| %s | [v%s](https://github.com/o/r/releases/tag/v%s) |\n%s\n"
            % (label, current, current, "\n".join(pins)), encoding="utf-8")
    (root / "docs" / "QUICKSTART.md").write_text(
        "\n".join(pins) + "\n", encoding="utf-8")
    (root / "docs" / "distribution.md").write_text(
        "# Distribution contract\n\n"
        "| Python distribution | `sessionflow` |\n"
        "| Python import package | `voyager` |\n"
        "| CLI executable | `voyager` |\n"
        "| Local state directory | `~/.voyager` |\n",
        encoding="utf-8")
    (root / ".github" / "workflows" / "test.yml").write_text(
        "env:\n  EXPECTED_DISTRIBUTION_NAME: sessionflow\n", encoding="utf-8")
    if notes:
        (root / "docs" / "releases" / ("v%s.md" % version)).write_text(
            "# notes\n\nDistribution: sessionflow\n", encoding="utf-8")
    plugin = tmp_path / "plugin"
    (plugin / "src").mkdir(parents=True)
    (plugin / "src" / "bridge.ts").write_text(
        "export const REQUIRED_SCHEMA_VERSION = 1;\n", encoding="utf-8")
    return root, plugin


def prepare(monkeypatch, *, local=None, remote="absent"):
    monkeypatch.setattr(rr.cc, "git_tags",
                        lambda root: ["1.2.0", "1.3.0", "1.3.1"] if local is None else local)
    _state = remote
    monkeypatch.setattr(rr.cc, "_remote_tag_state",
                        lambda root, v, remote="origin", **_kw: _state)    # `check_consistency.check()` probes the tree for the bridge schema; a
    # synthetic tree has no runnable CLI, so answer the same way CI would.
    monkeypatch.setattr(rr.cc, "_integration_info_schema", lambda root: 1)


def failures(gate):
    return [line for line in gate.lines if line.startswith("FAIL")]


def test_a_coherent_tree_passes(tmp_path, monkeypatch):
    root, plugin = make_tree(tmp_path)
    prepare(monkeypatch)
    gate = rr.run(root, VERSION, plugin_root=plugin)
    assert failures(gate) == [], gate.lines
    assert gate.report() == 0


def test_the_default_strict_check_still_requires_a_coherent_release(tmp_path, monkeypatch):
    """The gate must not have weakened CI: a tree whose README row names the
    pending version but whose install pins still name the previous tag is not
    a coherent release-in-preparation, and the strict default check stays red.
    """
    root, plugin = make_tree(tmp_path, pin="1.3.1")
    prepare(monkeypatch)
    r = rr.cc.check(root, plugin_root=plugin,
                    tags=["1.2.0", "1.3.0", "1.3.1"], online=False,
                    require_plugin=True)
    assert r.exit_code(strict=True) == 1
    assert any("install pins" in line for line in r.lines if line.startswith("FAIL"))


def test_stale_pin_fails(tmp_path, monkeypatch):
    """The exact bug this gate exists for: the tag tree says install 1.3.1."""
    root, plugin = make_tree(tmp_path, pin="1.3.1")
    prepare(monkeypatch)
    assert any("install pins" in line for line in failures(rr.run(root, VERSION, plugin_root=plugin)))


def test_mixed_pins_fail(tmp_path, monkeypatch):
    root, plugin = make_tree(tmp_path, extra_pin="1.3.1")
    prepare(monkeypatch)
    assert any("install pins" in line for line in failures(rr.run(root, VERSION, plugin_root=plugin)))


def test_current_release_row_lagging_fails(tmp_path, monkeypatch):
    root, plugin = make_tree(tmp_path, current="1.3.1")
    prepare(monkeypatch)
    assert any("current release" in line for line in failures(rr.run(root, VERSION, plugin_root=plugin)))


def test_pyproject_mismatch_fails(tmp_path, monkeypatch):
    root, plugin = make_tree(tmp_path, version="1.3.1")
    prepare(monkeypatch)
    assert any("pyproject version" in line for line in failures(rr.run(root, VERSION, plugin_root=plugin)))


def test_changelog_mismatch_fails(tmp_path, monkeypatch):
    root, plugin = make_tree(tmp_path, changelog="1.3.1")
    prepare(monkeypatch)
    assert any("CHANGELOG" in line for line in failures(rr.run(root, VERSION, plugin_root=plugin)))


def test_missing_release_notes_fails(tmp_path, monkeypatch):
    root, plugin = make_tree(tmp_path, notes=False)
    prepare(monkeypatch)
    assert any("release notes" in line for line in failures(rr.run(root, VERSION, plugin_root=plugin)))


def test_existing_local_tag_fails(tmp_path, monkeypatch):
    root, plugin = make_tree(tmp_path)
    prepare(monkeypatch, local=["1.3.1", VERSION])
    assert any("local tag" in line for line in failures(rr.run(root, VERSION, plugin_root=plugin)))


def test_existing_remote_tag_fails(tmp_path, monkeypatch):
    root, plugin = make_tree(tmp_path)
    prepare(monkeypatch, remote="present")
    assert any("remote tag" in line for line in failures(rr.run(root, VERSION, plugin_root=plugin)))


def test_unknown_remote_state_fails_closed(tmp_path, monkeypatch):
    root, plugin = make_tree(tmp_path)
    prepare(monkeypatch, remote="unknown")
    assert any("ls-remote failed" in line for line in failures(rr.run(root, VERSION, plugin_root=plugin)))


def test_unreadable_local_tags_fail_closed(tmp_path, monkeypatch):
    root, plugin = make_tree(tmp_path)
    prepare(monkeypatch, local=None)
    monkeypatch.setattr(rr.cc, "git_tags", lambda root: None)
    assert any("local tags readable" in line for line in failures(rr.run(root, VERSION, plugin_root=plugin)))


# --- CI-first tagging: expected commit and green-CI precondition ------------

SHA_A = "a" * 40
SHA_B = "b" * 40


def test_remote_main_mismatch_fails(tmp_path, monkeypatch):
    """The tag may only be cut after the expected commit is really on remote
    main — a stale local view must not count."""
    root, plugin = make_tree(tmp_path)
    prepare(monkeypatch)
    monkeypatch.setattr(rr, "_remote_main_head", lambda root, remote: SHA_A)
    gate = rr.run(root, VERSION, plugin_root=plugin, expect_commit=SHA_B,
                  require_green_ci=False)
    assert any("remote main" in line for line in failures(gate))


def test_remote_main_match_passes(tmp_path, monkeypatch):
    root, plugin = make_tree(tmp_path)
    prepare(monkeypatch)
    monkeypatch.setattr(rr, "_remote_main_head", lambda root, remote: SHA_A)
    gate = rr.run(root, VERSION, plugin_root=plugin, expect_commit=SHA_A)
    assert not any("remote main" in line for line in failures(gate)), gate.lines


def test_remote_main_unknown_fails_closed(tmp_path, monkeypatch):
    root, plugin = make_tree(tmp_path)
    prepare(monkeypatch)
    monkeypatch.setattr(rr, "_remote_main_head", lambda root, remote: None)
    gate = rr.run(root, VERSION, plugin_root=plugin, expect_commit=SHA_A)
    assert any("ls-remote failed" in line for line in failures(gate))


def test_green_ci_requires_expect_commit(tmp_path, monkeypatch):
    root, plugin = make_tree(tmp_path)
    prepare(monkeypatch)
    gate = rr.run(root, VERSION, plugin_root=plugin, require_green_ci=True)
    assert any("green CI" in line for line in failures(gate))


def test_green_ci_fails_without_a_green_run(tmp_path, monkeypatch):
    root, plugin = make_tree(tmp_path)
    prepare(monkeypatch)
    monkeypatch.setattr(rr, "_remote_main_head", lambda root, remote: SHA_A)
    monkeypatch.setattr(rr, "_repo_slug", lambda root, remote: "o/r")
    monkeypatch.setattr(rr, "_green_tests_run", lambda slug, sha: None)
    gate = rr.run(root, VERSION, plugin_root=plugin, expect_commit=SHA_A,
                  require_green_ci=True)
    assert any("green CI" in line for line in failures(gate))


def test_green_ci_passes_with_a_green_run(tmp_path, monkeypatch):
    root, plugin = make_tree(tmp_path)
    prepare(monkeypatch)
    monkeypatch.setattr(rr, "_remote_main_head", lambda root, remote: SHA_A)
    monkeypatch.setattr(rr, "_repo_slug", lambda root, remote: "o/r")
    monkeypatch.setattr(rr, "_green_tests_run",
                        lambda slug, sha: (12345, "https://ci/run/12345"))
    gate = rr.run(root, VERSION, plugin_root=plugin, expect_commit=SHA_A,
                  require_green_ci=True)
    assert not any("green CI" in line for line in failures(gate)), gate.lines


def test_repo_slug_accepts_github_urls():
    assert rr._repo_slug_of_url("https://github.com/o/r.git") == "o/r"
    assert rr._repo_slug_of_url("https://github.com/o/r") == "o/r"
    assert rr._repo_slug_of_url("git@github.com:o/r.git") == "o/r"


def test_repo_slug_rejects_non_github_urls():
    assert rr._repo_slug_of_url("E:/some/local/path") is None
    assert rr._repo_slug_of_url("https://gitlab.com/o/r.git") is None
