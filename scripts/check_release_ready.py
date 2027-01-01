#!/usr/bin/env python3
"""Pre-tag release gate: verify the tree a NEW tag will point at.

Why this exists
---------------

``check_consistency.py`` requires every install pin and the README "current
release" row to name a tag that already exists. That is correct for CI, but it
leaves a hole at the exact moment a version is cut: if the tag is created from
a tree whose README still says ``@v1.3.1``, the published source tells users to
install the previous version. Nothing in ``release.yml`` catches that — it only
compares ``pyproject`` to the tag, and a tag cannot be moved afterwards.

This gate answers one question without weakening the default check:

    "If v<version> existed right now, would this tree be a valid release?"

It does that by injecting the pending version into the tag list passed to
``check_consistency.check()`` — the same injection the checker's own unit tests
use — and then adding the assertions the default check cannot make, because it
has no notion of a *pending* release. ``check_consistency.py`` itself is NOT
modified; CI still runs the strict, real-tag-only form.

What this tool never does
-------------------------

* It never creates, moves or pushes a tag.
* It never creates or publishes a Release, and it never builds an artefact.
* It refuses to run when the tag already exists locally or on the selected
  remote (``--remote``, default ``origin``), and when the remote state cannot
  be determined (unknown is not "absent").
* It never relaxes ``check_consistency.py``: a pre-tag run of *this* tool is
  not a substitute for the post-tag strict check in CI.

CI-first tagging (the maintained procedure since the v1.11.0 incident)
----------------------------------------------------------------------

The final release commit is pushed to main ALONE and must finish its full CI
before the tag exists. Before cutting the tag, run this gate with::

    --expect-commit <full sha of the release commit> --require-green-ci \
    --remote <the real GitHub remote>

It then proves (both fail-closed): remote ``main`` points at exactly that
commit, and that commit has a completed ``tests`` (push) workflow run whose
every job concluded ``success``. No simulated, ancestor or merge-commit CI
result substitutes for the real one.

Exit code 0 means the tree is ready to be tagged, NOT that the version is
released.

Usage:
    python scripts/check_release_ready.py --version 1.4.0 \
        [--repo .] [--plugin-root ../dsh-sessionflow]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]

_spec = importlib.util.spec_from_file_location(
    "check_consistency", ROOT / "scripts" / "check_consistency.py")
cc = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(cc)


class Gate:
    def __init__(self) -> None:
        self.lines: List[str] = []
        self.failures = 0

    def ok(self, what: str, detail: str = "") -> None:
        self.lines.append("OK   %-46s %s" % (what, detail))

    def fail(self, what: str, detail: str) -> None:
        self.failures += 1
        self.lines.append("FAIL %-46s %s" % (what, detail))

    def skip(self, what: str, detail: str = "") -> None:
        """Visible but not a pass: the check was not requested."""
        self.lines.append("SKIP %-46s %s" % (what, detail))

    def report(self) -> int:
        print("\n".join(self.lines))
        if self.failures:
            print("\n%d pre-tag check(s) failed — DO NOT TAG" % self.failures)
            return 1
        print("\npre-tag gate passed — this did NOT create or publish anything")
        return 0


def all_install_pins(root: Path, checker=cc) -> dict:
    """Every pinned version in maintained docs, by filename (never a sample)."""
    out = {}
    for name in ("README.md", "README.zh-CN.md", "docs/QUICKSTART.md"):
        path = root / name
        if not path.exists():
            continue
        text = checker._read(path)
        pins = set(checker.INSTALL_PIN.findall(text))
        pins.update(checker.PYPI_PIN.findall(text))
        out[name] = pins
    return out


_GITHUB_URL = re.compile(
    r"^(?:https://github\.com/|git@github\.com:)([^/]+/[^/.]+?)(?:\.git)?/?$")


def _repo_slug_of_url(url: str) -> Optional[str]:
    m = _GITHUB_URL.match(url.strip())
    return m.group(1) if m else None


def _repo_slug(root: Path, remote: str) -> Optional[str]:
    """owner/repo for a github.com remote, or None (fail-closed)."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "remote", "get-url", remote],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return _repo_slug_of_url(out.stdout)


def _remote_main_head(root: Path, remote: str) -> Optional[str]:
    """The commit remote ``main`` points at, or None when it cannot be proven."""
    ref = "refs/heads/main"
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "ls-remote", remote, ref],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    for line in out.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 2 and parts[1] == ref:
            return parts[0] or None
    return None


_API_HEADERS = {
    "Accept": "application/vnd.github+json",
    "User-Agent": "check_release_ready",
}


def _green_tests_run(slug: str, sha: str) -> Optional[Tuple[int, str]]:
    """(run_id, html_url) of a completed ``tests`` (push) run for ``sha`` with
    every job green, or None when that cannot be proven.

    Fail-closed by design: a network error, an API change or an empty job list
    all read as None, and the caller refuses to tag on None.
    """
    runs_url = ("https://api.github.com/repos/%s/actions/runs"
                "?head_sha=%s&per_page=100" % (slug, sha))
    try:
        req = urllib.request.Request(runs_url, headers=_API_HEADERS)
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for run in data.get("workflow_runs", []):
            if (run.get("name") == "tests" and run.get("event") == "push"
                    and run.get("head_sha") == sha
                    and run.get("status") == "completed"
                    and run.get("conclusion") == "success"):
                jobs_url = run.get("jobs_url") or (
                    "https://api.github.com/repos/%s/actions/runs/%s/jobs"
                    % (slug, run["id"]))
                sep = "&" if "?" in jobs_url else "?"
                req2 = urllib.request.Request(
                    jobs_url + "%sper_page=100" % sep, headers=_API_HEADERS)
                with urllib.request.urlopen(req2, timeout=30) as resp2:
                    jdata = json.loads(resp2.read().decode("utf-8"))
                jobs = jdata.get("jobs", [])
                if jobs and all(j.get("conclusion") == "success" for j in jobs):
                    return (run["id"], run.get("html_url") or "")
        return None
    except Exception:
        return None


def run(root: Path, version: str, plugin_root: Optional[Path] = None,
        checker=cc, gate: Optional[Gate] = None,
        remote: str = "origin", expect_commit: Optional[str] = None,
        require_green_ci: bool = False) -> Gate:
    """Run every pre-tag assertion. ``checker`` is injectable for unit tests."""
    g = gate or Gate()

    # --- 1. the version we are about to tag is the version being built ------
    actual = checker.pyproject_version(root)
    if actual == version:
        g.ok("pyproject version", version)
    else:
        g.fail("pyproject version", "%r != requested %r" % (actual, version))

    headings = checker.changelog_versions(root)
    if headings and headings[0] == version:
        g.ok("CHANGELOG newest heading", version)
    else:
        g.fail("CHANGELOG newest heading",
               "%r != %r" % (headings[0] if headings else None, version))

    notes = root / "docs" / "releases" / ("v%s.md" % version)
    if notes.is_file():
        g.ok("release notes for v%s" % version, str(notes.name))
    else:
        g.fail("release notes for v%s" % version, "missing %s" % notes.name)

    # --- 2. the published source must tell users to install THIS version ---
    for name, pattern in (("README.md", cc.README_EN_CURRENT),
                          ("README.zh-CN.md", cc.README_ZH_CURRENT)):
        m = pattern.search(cc._read(root / name))
        if m and m.group(1) == version:
            g.ok("%s current release" % name, "v%s" % version)
        else:
            g.fail("%s current release" % name,
                   "%r != v%s" % (m.group(1) if m else None, version))

    pins = all_install_pins(root, checker)
    for name, found in pins.items():
        if found == {version}:
            g.ok("install pins in %s" % name, "v%s" % version)
        else:
            g.fail("install pins in %s" % name,
                   "expected only v%s, got %s" % (version, sorted(found) or "none"))

    # --- 3. the tag must not exist; unknown is a hard failure ---------------
    local = checker.git_tags(root)
    if local is None:
        g.fail("local tags readable", "git tag --list failed")
    elif version in local:
        g.fail("local tag v%s is unused" % version, "already exists locally")
    else:
        g.ok("local tag v%s is unused" % version, "not present")

    state = checker._remote_tag_state(root, version, remote=remote)
    if state == "absent":
        g.ok("remote tag v%s is unused" % version, "not on %s" % remote)
    elif state == "present":
        g.fail("remote tag v%s is unused" % version, "already on %s" % remote)
    else:
        g.fail("remote tag v%s is unused" % version,
               "ls-remote failed; unknown is not 'absent'")

    # --- 3b. CI-first tagging preconditions ---------------------------------
    #
    # The tag may only be cut when the expected release commit is really on
    # remote main AND that exact commit has a completed 'tests' workflow run
    # with every job green. Both checks fail closed: an unresolvable remote
    # or an API problem is a refusal, never a pass. (The wrong-remote trap is
    # real: this worktree's `origin` once pointed at a stale local path, so
    # the tag check silently queried the wrong repository — --remote makes
    # the target explicit.)
    if expect_commit:
        head = _remote_main_head(root, remote)
        if head is None:
            g.fail("remote main matches the expected commit",
                   "ls-remote failed on %r; unknown is not a match" % remote)
        elif head.lower() != expect_commit.lower():
            g.fail("remote main matches the expected commit",
                   "%s != %s" % (head, expect_commit))
        else:
            g.ok("remote main matches the expected commit", head[:12])
    else:
        g.skip("remote main matches the expected commit",
               "--expect-commit not given")

    if require_green_ci:
        if not expect_commit:
            g.fail("green CI precondition",
                   "--require-green-ci needs --expect-commit")
        else:
            slug = _repo_slug(root, remote)
            if slug is None:
                g.fail("green CI precondition",
                       "remote %r is not a github.com checkout" % remote)
            else:
                found = _green_tests_run(slug, expect_commit)
                if found is None:
                    g.fail("green CI precondition",
                           "no completed 'tests' (push) run with every job "
                           "green for %s" % expect_commit[:12])
                else:
                    g.ok("green CI precondition",
                         "run %s — all jobs green" % found[0])
    else:
        g.skip("green CI precondition", "--require-green-ci not given")

    # --- 4. simulate the post-tag consistency check, without changing CI ---
    simulated = sorted(set(local or []) | {version})
    r = checker.check(root, plugin_root=plugin_root, tags=simulated,
                      online=False, require_plugin=plugin_root is not None)
    hard = [line for line in r.lines if line.startswith("FAIL")]
    if hard or r.exit_code(strict=True) != 0:
        g.fail("post-tag consistency (simulated)",
               "; ".join(hard) or "unresolved critical check")
    else:
        g.ok("post-tag consistency (simulated)",
             "%d checks with v%s treated as present" % (len(r.lines), version))

    return g


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--version", required=True,
                    help="the version about to be tagged, e.g. 1.4.0")
    ap.add_argument("--repo", default=".", help="core repository root")
    ap.add_argument("--plugin-root", default=None,
                    help="plugin checkout, to verify the bridge schema")
    ap.add_argument("--remote", default="origin",
                    help="git remote the tag state and main head are checked "
                         "against (default: origin; make this explicit when "
                         "origin is not the real GitHub remote)")
    ap.add_argument("--expect-commit", default=None,
                    help="full SHA that remote main must point at before the "
                         "tag may be cut (the CI-verified release commit)")
    ap.add_argument("--require-green-ci", action="store_true",
                    help="query the GitHub API and refuse unless the expected "
                         "commit has a completed 'tests' (push) run with every "
                         "job green")
    args = ap.parse_args(argv)

    root = Path(args.repo).resolve()
    plugin = Path(args.plugin_root).resolve() if args.plugin_root else None
    print("PRE-TAG GATE for v%s — simulation only, no tag/Release is created\n"
          % args.version)
    return run(root, args.version, plugin_root=plugin,
               remote=args.remote, expect_commit=args.expect_commit,
               require_green_ci=args.require_green_ci).report()


if __name__ == "__main__":
    raise SystemExit(main())
