"""Documentation and semantics guards.

Fast, deterministic, no network and no model.  Four things are checked:

1. every relative markdown link resolves;
2. ``docs/INDEX.md`` lists every document, and every link in it resolves;
3. the vocabulary and the lifecycle states named in the glossary still exist in
   the code, so a rename cannot land in one place only;
4. no install instruction that would fetch the *wrong* project from PyPI has
   been reintroduced into a code block.

Deliberately **not** checked: prose wording, sentence style, or whether a
document "sounds" consistent.  A linter that guesses at natural language reports
false positives, and a check people learn to ignore is worse than no check.
"""

from __future__ import annotations

import json
import os
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: Directories that are not this repository's documentation.
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".workbuddy-ai", "exports",
             "dist", "build", ".pytest_cache", ".venv", "dsh-sessionflow"}

#: Link targets that are not files in this repository.
REMOTE = ("http://", "https://", "mailto:", "#")

#: ``[text](target)`` and ``[text](<target>)``, with an optional title.
LINK = re.compile(r"\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")

FENCE = re.compile(r"^```")


def _is_skipped(path: Path) -> bool:
    return any(part in SKIP_DIRS for part in path.parts)


def markdown_files() -> list[Path]:
    """Every tracked-looking markdown file in the repository."""
    out = []
    for p in ROOT.rglob("*.md"):
        if _is_skipped(p.relative_to(ROOT)):
            continue
        out.append(p)
    return sorted(out)


def repository_docs() -> list[Path]:
    """Markdown that belongs in the index: the root files and ``docs/*.md``.

    Deliberately one level deep.  ``docs/releases/`` and ``docs/archive/`` are
    listed by directory in the index rather than file by file, because they are
    histories: enumerating every release note there would make adding one a
    two-file change for no reader benefit.
    """
    out = []
    for p in markdown_files():
        rel = p.relative_to(ROOT)
        if len(rel.parts) == 1 or (rel.parts[0] == "docs" and len(rel.parts) == 2):
            out.append(p)
    return sorted(out)


def links_in(path: Path) -> list[str]:
    return LINK.findall(path.read_text(encoding="utf-8", errors="ignore"))


class TestLinks(unittest.TestCase):
    """A broken relative link is a defect in the document, not a style choice."""

    def test_every_relative_link_resolves(self):
        broken = []
        for md in markdown_files():
            for target in links_in(md):
                if target.startswith(REMOTE):
                    continue
                target = target.split("#", 1)[0]          # drop any fragment
                if not target:
                    continue
                resolved = (md.parent / target).resolve()
                if not resolved.exists():
                    broken.append(
                        "%s -> %s" % (md.relative_to(ROOT), target))
        self.assertEqual(
            broken, [],
            "these relative links do not resolve:\n  " + "\n  ".join(broken))

    def test_no_markdown_uses_a_backslash_path(self):
        """Windows separators in a link work locally and break on GitHub."""
        bad = []
        for md in markdown_files():
            for target in links_in(md):
                if target.startswith(REMOTE):
                    continue
                if "\\" in target:
                    bad.append("%s -> %s" % (md.relative_to(ROOT), target))
        self.assertEqual(bad, [], "use forward slashes in links:\n  " + "\n  ".join(bad))


class TestIndex(unittest.TestCase):
    """The index is only useful if it is complete."""

    INDEX = ROOT / "docs" / "INDEX.md"

    def test_index_exists(self):
        self.assertTrue(self.INDEX.exists(), "docs/INDEX.md is missing")

    def test_index_lists_every_document(self):
        text = self.INDEX.read_text(encoding="utf-8")
        missing = []
        for md in repository_docs():
            if md == self.INDEX:
                continue
            if md.name not in text:
                missing.append(str(md.relative_to(ROOT)))
        self.assertEqual(
            missing, [],
            "these documents are not listed in docs/INDEX.md:\n  " + "\n  ".join(missing))

    def test_index_links_resolve(self):
        broken = []
        for target in links_in(self.INDEX):
            if target.startswith(REMOTE):
                continue
            target = target.split("#", 1)[0]
            if target and not (self.INDEX.parent / target).resolve().exists():
                broken.append(target)
        self.assertEqual(broken, [], "docs/INDEX.md links that do not resolve: %s" % broken)

    def test_no_new_phase_reports_at_the_top_level(self):
        """Round reports belong in docs/releases/ or docs/archive/, never in docs/.

        The root and docs/ accumulated sixteen of them before P7 and P8 moved
        them; this is the guard that stops the pile rebuilding.
        """
        pattern = re.compile(r"(SUMMARY|STATUS|PROGRESS|COMPLETION|FINAL_REPORT|"
                             r"VERIFICATION_STATE|CHECKPOINT)", re.IGNORECASE)
        offenders = []
        for md in repository_docs():
            rel = md.relative_to(ROOT)
            if rel.parts[0] == "archive":
                continue
            if pattern.search(md.name):
                offenders.append(str(rel))
        self.assertEqual(
            offenders, [],
            "phase reports belong in docs/releases/ or docs/archive/: %s" % offenders)


class TestVocabulary(unittest.TestCase):
    """The glossary names things; the code has to still use those names."""

    GLOSSARY = ROOT / "docs" / "GLOSSARY.md"
    CONCEPT_MODEL = ROOT / "docs" / "CONCEPT_MODEL.md"

    #: Every term the glossary is required to define.
    REQUIRED_TERMS = [
        "Agent / Provider", "Session", "Native Session ID", "Source", "Event",
        "WorkThread", "Context", "Continuation Bundle", "Handoff", "Switch",
        "Merge", "Native Resume", "Source Missing", "Archived Canonical",
        "Provenance", "Lease", "Checkpoint",
    ]

    def test_reference_documents_exist(self):
        for p in (self.GLOSSARY, self.CONCEPT_MODEL):
            self.assertTrue(p.exists(), "%s is missing" % p.name)

    def test_every_required_term_is_defined(self):
        text = self.GLOSSARY.read_text(encoding="utf-8")
        missing = [t for t in self.REQUIRED_TERMS if t not in text]
        self.assertEqual(missing, [], "docs/GLOSSARY.md does not define: %s" % missing)

    def test_the_four_confusable_distinctions_are_stated(self):
        text = self.GLOSSARY.read_text(encoding="utf-8")
        for left, right in (("Context Handoff", "Native Resume"),
                            ("Source Missing", "Deleted Session"),
                            ("Assistant Conclusion", "Verified Fact"),
                            ("WorkThread", "Single Session")):
            self.assertTrue(left in text,
                            "the %s distinction is not stated" % left)
            self.assertTrue(right in text,
                            "the %s / %s distinction is not stated" % (left, right))

    def test_lifecycle_states_match_the_schema(self):
        """The three canonical states, as the schema comment defines them."""
        store = (ROOT / "voyager" / "store.py").read_text(encoding="utf-8")
        for state in ("ACTIVE_SOURCE", "SOURCE_MISSING", "ARCHIVED_CANONICAL"):
            self.assertTrue(state in store,
                            "%s is named in the docs but not in the schema" % state)
        for doc in (self.GLOSSARY, self.CONCEPT_MODEL):
            text = doc.read_text(encoding="utf-8")
            for state in ("ACTIVE_SOURCE", "SOURCE_MISSING", "ARCHIVED_CANONICAL"):
                self.assertTrue(state in text,
                                "%s does not mention the %s state" % (doc.name, state))

    def test_thread_resolution_statuses_match_the_code(self):
        auto = (ROOT / "voyager" / "auto.py").read_text(encoding="utf-8")
        for status in ('"no_thread"', '"success"', '"ambiguous"'):
            self.assertTrue(status in auto,
                            "%s is no longer a resolver status" % status)
        text = self.GLOSSARY.read_text(encoding="utf-8")
        self.assertTrue("ambiguous" in text,
                        "the glossary must warn that 'ambiguous' is not 'no_thread'")

    def test_public_error_codes_still_exist(self):
        """The core-side codes the docs and the plugin rely on.

        The plugin's own codes (``VOYAGER_NOT_FOUND``, ``INCOMPATIBLE``,
        ``TIMEOUT``, ``BAD_JSON``, ``CLI_FAILED``) live in the dsh-sessionflow
        repository and are not this suite's to check.
        """
        package = "\n".join(
            p.read_text(encoding="utf-8", errors="ignore")
            for p in (ROOT / "voyager").rglob("*.py"))
        for code in ("thread_not_found", "thread_out_of_scope", "not_found",
                     "SOURCE_MISSING", "ARCHIVED_CANONICAL"):
            self.assertTrue(code in package,
                            "public error code or state %s disappeared" % code)

    def test_capability_levels_match_the_matrix(self):
        matrix = (ROOT / "voyager" / "capability_matrix.py").read_text(encoding="utf-8")
        for level in ("NOT_FOUND_IN_CURRENT_AUDIT", "SUPPORTED", "CONFIGURED",
                      "UNIT_VERIFIED", "LIVE_VERIFIED", "ZERO_TOUCH_LIVE_VERIFIED"):
            self.assertTrue(level in matrix,
                            "%s is not in the capability matrix" % level)
            self.assertTrue(level in self.CONCEPT_MODEL.read_text(encoding="utf-8"),
                            "%s is not in docs/CONCEPT_MODEL.md" % level)


class TestInstallInstructions(unittest.TestCase):
    """PyPI has an unrelated package called ``voyager``.

    Installing it by bare name gives the wrong project, so the only correct
    instruction names this repository.  Prose may *warn* about the bare form —
    the checks below look only inside fenced code blocks, where a command is
    meant to be run rather than read.
    """

    BARE = re.compile(r"^\s*(?:pip|pipx|python -m pip)\s+install\s+"
                      r"[\"']?voyager(?!\s*\[?[a-z,]*\]?\s*@|\s*@)")

    def _code_blocks(self, path: Path):
        inside, buffer, opened = False, [], 0
        for i, line in enumerate(path.read_text(encoding="utf-8",
                                                errors="ignore").splitlines(), 1):
            if FENCE.match(line):
                if not inside:
                    opened = i
                inside = not inside
                continue
            if inside:
                buffer.append((i, line))
        return buffer

    def test_no_bare_pypi_install_in_a_code_block(self):
        """Maintained documents only.

        A frozen release note records what was true on the day it shipped, and
        editing one to satisfy a linter would be rewriting history.  The check
        exists to stop a *current* install instruction from sending someone to
        the wrong project.
        """
        offenders = []
        for md in repository_docs():
            for lineno, line in self._code_blocks(md):
                if self.BARE.match(line):
                    offenders.append("%s:%d  %s" % (md.relative_to(ROOT), lineno,
                                                    line.strip()))
        self.assertEqual(
            offenders, [],
            "a bare `pip install voyager` fetches an unrelated PyPI project; "
            "use `sessionflow @ git+https://github.com/HarryHeYu/sessionFlow.git`:\n  "
            + "\n  ".join(offenders))

    DIRECT_URL = re.compile(
        r"(?:pip|pipx|python -m pip)\s+install\s+[\"']?voyager"
        r"(?:\s*\[[a-z,]+\])?\s*@\s*git\+")

    def test_direct_url_install_uses_the_distribution_name(self):
        """Since v1.8.1 the distribution is `sessionflow`, not `voyager`.

        `pip install "voyager[all] @ git+…"` worked on old pip only because the
        name mismatch was a warning; modern pip (verified on 26.1.2) discards
        the requirement: "expected 'voyager', but metadata has 'sessionflow'"
        and then falls through to the unrelated PyPI `voyager`.  Maintained
        documents must name the distribution (`sessionflow[...] @ git+…`);
        historical release notes are excluded by `repository_docs()`.

        Every line is checked, not only fenced code blocks: the install table
        at the top of the README also carries a copyable command.
        """
        offenders = []
        for md in repository_docs():
            for lineno, line in enumerate(
                    md.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if self.DIRECT_URL.search(line):
                    offenders.append("%s:%d  %s" % (md.relative_to(ROOT), lineno,
                                                    line.strip()))
        self.assertEqual(
            offenders, [],
            "a direct-URL install must name the `sessionflow` distribution "
            "(`sessionflow[all] @ git+…`); naming `voyager` fails on modern pip:\n  "
            + "\n  ".join(offenders))

    def test_the_install_hint_points_at_the_repository(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertTrue("github.com/HarryHeYu/sessionFlow" in readme,
                        "README no longer points at the repository for install")
        quickstart = (ROOT / "docs" / "QUICKSTART.md").read_text(encoding="utf-8")
        self.assertTrue("github.com/HarryHeYu/sessionFlow" in quickstart,
                        "QUICKSTART no longer points at the repository for install")

    def test_quickstart_install_pins_the_current_release(self):
        """A new user copies the pin from either page; they must agree.

        v1.5.0 shipped with the Quickstart still saying v1.3.1.  A reader who
        followed it installed an older core (no ``evidence_verify`` op) and
        hit a seventh-tool failure with no explanation.  Release notes are
        frozen history; this is a *maintained* guide, so its pin tracks README.
        """
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        current = re.search(r"Current release.*?tag/v(\d+\.\d+\.\d+)", readme)
        self.assertIsNotNone(current, "README must name the current release tag")
        quickstart = (ROOT / "docs" / "QUICKSTART.md").read_text(encoding="utf-8")
        pins = set(re.findall(r"sessionFlow\.git@v(\d+\.\d+\.\d+)", quickstart))
        self.assertEqual(pins, {current.group(1)},
                         "QUICKSTART install pin must match README's current release")
        # The maintained pairing is plugin v1.3.0, which has seven tools; the
        # seventh (evidence_verify) is exactly why the pin above is v1.5.0.
        self.assertIn("seven tools", quickstart.lower(),
                      "QUICKSTART must describe the seven-tool plugin")
        self.assertIn("sessionflow_evidence_verify", quickstart,
                      "QUICKSTART must list the seventh tool")


class TestAgentSkill(unittest.TestCase):
    """The CI skill must be discoverable and well-formed.

    `.agents/skills/<name>/SKILL.md` is the vendor-neutral Agent Skills layout:
    an agent scanning for skills looks for a directory named after the skill
    containing a file named exactly `SKILL.md`, with `name` and `description` in
    YAML frontmatter.  Get any of those wrong and the skill is simply not found
    -- silently, because nothing errors when a directory does not match.

    Verified against the reference implementation: `skills_ref.validate()`
    returns an empty list for this skill.  That package is not a test
    dependency, so the checks below re-implement the structural part rather than
    requiring it; if it happens to be installed the real validator runs too.
    """

    SKILL_DIR = ROOT / ".agents" / "skills" / "sessionflow-ci"
    SKILL = SKILL_DIR / "SKILL.md"

    def test_the_skill_is_where_an_agent_looks_for_it(self):
        self.assertTrue(self.SKILL.exists(), "%s is missing" % self.SKILL)
        self.assertEqual(self.SKILL.name, "SKILL.md")
        self.assertEqual(self.SKILL_DIR.name, "sessionflow-ci")

    def test_the_frontmatter_declares_a_name_and_a_description(self):
        text = self.SKILL.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"), "the skill has no YAML frontmatter")
        front = text.split("---", 2)[1]
        name = re.search(r"^name:\s*(\S+)\s*$", front, re.M)
        self.assertIsNotNone(name, "the frontmatter has no `name:`")
        self.assertEqual(name.group(1), self.SKILL_DIR.name,
                         "`name` must match the directory or discovery fails")
        desc = re.search(r"^description:\s*\S", front, re.M)
        self.assertIsNotNone(desc, "the frontmatter has no `description:`")

    def test_the_project_points_at_the_skill(self):
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn(".agents/skills/sessionflow-ci/SKILL.md", agents,
                      "AGENTS.md does not reference the CI skill")
        index = (ROOT / "docs" / "INDEX.md").read_text(encoding="utf-8")
        self.assertIn("sessionflow-ci", index,
                      "docs/INDEX.md does not list the CI skill")

    def test_it_names_the_commands_that_actually_run(self):
        """A skill that tells an agent to run the wrong thing is worse than none."""
        text = self.SKILL.read_text(encoding="utf-8")
        for command in ("python -m pytest tests/", "npm run build", "npm test",
                        "npm pack --dry-run", "gh run watch"):
            self.assertIn(command, text,
                          "the CI skill does not mention `%s`" % command)

    def test_the_reference_validator_agrees_when_it_is_available(self):
        try:
            from skills_ref import validate
        except ImportError:
            self.skipTest("skills-ref is not installed; structural checks above still ran")
        self.assertEqual(validate(self.SKILL_DIR), [],
                         "the reference Agent Skills validator rejected the skill")



class TestChangelogStructure(unittest.TestCase):
    """A CHANGELOG that repeats a same-level heading splits one release in two.

    This happened for real: two `## [Unreleased]` sections were added by two
    separate PRs (#47 and #48), and nothing noticed, because a duplicated
    heading is still valid markdown and still renders. A reader skimming for
    "what is unreleased" saw one of them.
    """

    CHANGELOG = ROOT / "CHANGELOG.md"

    def headings(self):
        text = self.CHANGELOG.read_text(encoding="utf-8")
        return re.findall(r"^##\s+\[([^\]]+)\]", text, re.M)

    def test_no_release_heading_appears_twice(self):
        seen = self.headings()
        self.assertTrue(seen, "the CHANGELOG has no `## [version]` headings at all")
        dupes = sorted({h for h in seen if seen.count(h) > 1})
        self.assertEqual(
            dupes, [],
            "these headings appear more than once at the same level: %s — "
            "merge them into one section instead of appending a second"
            % ", ".join(dupes))

    def test_there_is_at_most_one_unreleased_section(self):
        unreleased = [h for h in self.headings() if h.lower() == "unreleased"]
        self.assertLessEqual(len(unreleased), 1,
                             "the CHANGELOG has %d `[Unreleased]` sections"
                             % len(unreleased))

    def test_unreleased_is_the_first_heading(self):
        """Newest first: an Unreleased block after a release reads as history."""
        seen = self.headings()
        if any(h.lower() == "unreleased" for h in seen):
            self.assertEqual(seen[0].lower(), "unreleased",
                             "`[Unreleased]` is not the first release heading")

    def test_the_unreleased_subsections_use_the_keep_a_changelog_names(self):
        """Only the unreleased block: older releases are history, not ours to rewrite."""
        text = self.CHANGELOG.read_text(encoding="utf-8")
        start = text.find("## [Unreleased]")
        if start == -1:
            self.skipTest("there is no `[Unreleased]` section to check")
        nxt = re.search(r"^## \[", text[start + 1:], re.M)
        block = text[start:start + 1 + nxt.start()] if nxt else text[start:]
        allowed = {"Added", "Changed", "Deprecated", "Removed", "Fixed", "Security"}
        found = set(re.findall(r"^###\s+(.+)$", block, re.M))
        unknown = sorted(found - allowed)
        self.assertEqual(unknown, [],
                         "non-standard subsection headings in [Unreleased]: %s"
                         % ", ".join(unknown))


class TestMaintenanceGuide(unittest.TestCase):
    """The maintained compatibility matrix must name the current pairing.

    Historical rows are deliberately kept: a released pair does not stop being
    supported when a newer plugin ships. Only the first row is a claim about
    today.
    """

    GUIDE = ROOT / "docs" / "MAINTENANCE.md"

    def rows(self):
        text = self.GUIDE.read_text(encoding="utf-8")
        start = text.index("## Compatibility Matrix")
        end = text.find("\n## ", start + 1)
        section = text[start:end if end != -1 else len(text)]
        rows = []
        for line in section.splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) >= 4 and re.fullmatch(r"v\d+\.\d+\.\d+", cells[0]):
                rows.append(cells)
        return rows

    def test_first_row_is_the_released_pairing(self):
        rows = self.rows()
        self.assertTrue(rows, "no compatibility rows found in MAINTENANCE.md")
        self.assertEqual(
            rows[0][:3], ["v1.9.0", "v1.5.0", "1"],
            "the first compatibility row must name the current released pairing")
        self.assertIn(
            "seven", rows[0][3].lower(),
            "the current row must state that plugin v1.5.0 has seven tools")

    def test_historical_pairings_are_still_listed(self):
        pairs = {(row[0], row[1]) for row in self.rows()}
        historical = [
            ("v1.5.0", "v1.2.0"),
            ("v1.4.1", "v1.2.0"),
            ("v1.4.0", "v1.2.0"),
            ("v1.3.1", "v1.2.0"),
        ]
        missing = [pair for pair in historical if pair not in pairs]
        self.assertEqual(missing, [], "historical compatibility rows were removed")

    def test_header_names_the_published_release(self):
        """The install command must name a tag that actually exists."""
        published = self.rows()[0][0][1:]
        en = (ROOT / "README.md").read_text(encoding="utf-8")
        zh = (ROOT / "README.zh-CN.md").read_text(encoding="utf-8")
        for text, marker in ((en, "Current release"), (zh, "当前版本")):
            line = next((l for l in text.splitlines() if marker in l), "")
            found = re.search(r"releases/tag/v(\d+\.\d+\.\d+)", line)
            self.assertIsNotNone(found, "current-release row must link a tag")
            self.assertEqual(found.group(1), published,
                             "README must not advertise an untagged candidate")
        for text in (en, zh):
            pins = set(re.findall(r"sessionFlow\.git@v(\d+\.\d+\.\d+)", text))
            self.assertEqual(pins, {published},
                             "install pins must use the published release")

    def test_indexing_and_native_resume_are_not_conflated(self):
        text = self.GUIDE.read_text(encoding="utf-8")
        self.assertIn(
            "no native resume is claimed as LIVE_VERIFIED", text,
            "MAINTENANCE must keep indexing and native resume capability separate")

    def test_supported_agent_list_includes_workbuddy(self):
        text = self.GUIDE.read_text(encoding="utf-8")
        self.assertIn("WorkBuddy", text,
                      "the tenth read-only provider is missing from the guide")

    def test_the_seven_tool_contract_is_not_called_six(self):
        text = self.GUIDE.read_text(encoding="utf-8")
        self.assertNotIn("Contract tests cover the six tools", text,
                         "the historical six-tool contract claim is still current")

    def test_dsh_provenance_row_is_self_consistent(self):
        text = self.GUIDE.read_text(encoding="utf-8")
        row = next((line for line in text.splitlines()
                    if line.startswith("| 13 |")), "")
        self.assertIn("DSH provenance real-index coverage remains unverified", row)
        self.assertNotIn("Provenance classification covers only", row)
        self.assertNotIn("CLASSIFIERS has no entry for dsh", row)
        self.assertNotIn("DSH provenance complete", row)
        for token in ("dsh_origin(...)", 'CLASSIFIERS["dsh"]',
                      "structural classification", "synthetic tests",
                      "adapter fixture integration", "source.kind",
                      "Adapter → Store → Enrich → Coverage", "NOT VERIFIED"):
            self.assertIn(token, row, "maintenance #13 lost: %s" % token)

    def test_macos_ci_is_partial_not_absent(self):
        text = self.GUIDE.read_text(encoding="utf-8")
        row = next((line for line in text.splitlines()
                    if line.startswith("| OS |")), "")
        self.assertIn("PARTIAL", row)
        self.assertIn("package/install smoke on py3.13", row)
        self.assertIn("full pytest matrix is not present on macOS", row)
        self.assertNotIn("**not in CI**", row)

class TestCoreV190ReleaseCandidate(unittest.TestCase):
    """V190: the candidate tree must tell one coherent 1.9.0 story.

    These checks deliberately stay true in both states of the two-phase
    release: before the tag the maintained pins still name v1.8.1, and after
    the final pin patch they name v1.9.0. They pin the facts that must not
    drift while the release is being prepared.
    """

    VERSION = "1.9.0"
    PREVIOUS = "1.8.1"

    def test_package_version_is_the_candidate(self):
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        found = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
        self.assertIsNotNone(found, "pyproject.toml has no [project] version")
        self.assertEqual(found.group(1), self.VERSION)

    def test_changelog_has_exactly_one_candidate_heading(self):
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        headings = re.findall(r"^## \[([^\]]+)\]", text, re.M)
        self.assertEqual(
            headings.count(self.VERSION), 1,
            "1.9.0 must appear as exactly one CHANGELOG section")
        released = [h for h in headings if h.lower() != "unreleased"]
        self.assertTrue(released, "no released heading in CHANGELOG")
        self.assertEqual(released[0], self.VERSION,
                         "the newest released section must be 1.9.0")

    def test_release_notes_name_the_candidate_and_its_boundaries(self):
        notes = ROOT / "docs" / "releases" / ("v%s.md" % self.VERSION)
        self.assertTrue(notes.is_file(), "%s is missing" % notes.name)
        text = notes.read_text(encoding="utf-8")
        for phrase in (
            "# Release v1.9.0",
            "returns no default continuation",
            "It is a minor release with **one behaviour change on",
            "Bridge schema remains `1`",
            "Plugin v1.5.0",
            "Not verified:",
            "Nothing is redacted",
        ):
            self.assertIn(phrase, text, "release notes lost: %s" % phrase)

    def test_maintained_pins_and_compatibility_row_agree(self):
        guide = (ROOT / "docs" / "MAINTENANCE.md").read_text(encoding="utf-8")
        section = guide.split("## Compatibility Matrix", 1)[1].split("\n## ", 1)[0]
        published = None
        for line in section.splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) >= 3 and re.fullmatch(r"v\d+\.\d+\.\d+", cells[0]):
                published = cells[0][1:]
                break
        self.assertIn(published, {self.PREVIOUS, self.VERSION},
                      "the first compatibility row must name prep or final pin")
        pins = set()
        for name in ("README.md", "README.zh-CN.md", "docs/QUICKSTART.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            pins.update(re.findall(r"sessionFlow\.git@v(\d+\.\d+\.\d+)", text))
        self.assertEqual(pins, {published},
                         "all maintained install pins must agree with the "
                         "compatibility matrix")
        if published == self.VERSION:
            self.assertIn("| v1.9.0 | v1.5.0 | 1 |", guide)
        else:
            self.assertIn("| v1.8.1 | v1.4.1 | 1 |", guide)

    def test_bridge_schema_is_still_one(self):
        core = (ROOT / "voyager" / "api.py").read_text(encoding="utf-8")
        self.assertIn("BRIDGE_SCHEMA_VERSION = 1", core)
        plugin_root = Path(os.environ.get(
            "VOYAGER_PLUGIN_ROOT", str(ROOT.parent / "dsh-sessionflow")))
        bridge = plugin_root / "src" / "bridge.ts"
        if bridge.is_file():
            self.assertIn("REQUIRED_SCHEMA_VERSION = 1",
                          bridge.read_text(encoding="utf-8"))

    def test_surface_is_metadata_not_a_store_column(self):
        store = (ROOT / "voyager" / "store.py").read_text(encoding="utf-8")
        match = re.search(r"CREATE TABLE IF NOT EXISTS sessions \((.*?)\)",
                          store, re.S | re.I)
        self.assertIsNotNone(match, "the sessions table definition changed shape")
        schema = match.group(1)
        self.assertIn("raw_metadata_json", schema)
        self.assertIsNone(re.search(r"^\s*surface\b", schema, re.M),
                          "surface must not become a Store column")


class TestReliabilityEightQuestionClosure(unittest.TestCase):
    """Core #31 acceptance is a registered note, not a pile of issue comments.

    The check is intentionally structural: every question must exist, every
    question must carry the seven required fields, and the two claims most
    likely to be over-sold (Native Resume and Extension Host) must remain
    explicitly unverified.
    """

    NOTE = ROOT / "docs" / "audits" / "2026-12-reliability-eight-question-closure.md"
    FIELDS = (
        "User-visible problem",
        "Minimal reproduction",
        "Current behaviour",
        "Target behaviour",
        "Risk / compatibility",
        "Test method",
        "Acceptance",
    )

    def _text(self):
        return self.NOTE.read_text(encoding="utf-8")

    def _sections(self, text):
        matches = list(re.finditer(r"^## (Q[1-8])\s+—", text, re.M))
        sections = {}
        for idx, match in enumerate(matches):
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            sections.setdefault(match.group(1), text[match.end():end])
        return sections

    def test_note_exists_and_registers_all_eight_questions(self):
        self.assertTrue(self.NOTE.exists(), "%s is missing" % self.NOTE.name)
        sections = self._sections(self._text())
        self.assertEqual(
            sorted(sections), ["Q%d" % n for n in range(1, 9)],
            "the closure note must carry exactly Q1 through Q8")

    def test_every_question_has_the_seven_required_fields(self):
        sections = self._sections(self._text())
        missing = []
        for question, body in sections.items():
            for field in self.FIELDS:
                if field not in body:
                    missing.append("%s: %s" % (question, field))
        self.assertEqual(missing, [], "missing required fields: %s" % missing)

    def test_existing_deep_records_are_referenced_for_q1_q5_q8(self):
        sections = self._sections(self._text())
        for question in ("Q1", "Q5", "Q8"):
            self.assertIn("Existing deep record", sections[question],
                          "%s must point at its earlier detailed record" % question)

    def test_q4_keeps_the_trust_boundary(self):
        sections = self._sections(self._text())
        self.assertIn("MATCH != truth", sections["Q4"],
                      "Q4 must not be weakened into a fact-checking claim")
        for state in ("MATCH", "MISMATCH", "NOT_FOUND", "UNVERIFIABLE",
                      "INVALID_REFERENCE"):
            self.assertIn(state, sections["Q4"],
                          "Q4 lost evidence status %s" % state)

    def test_q6_does_not_claim_extension_host_verification(self):
        sections = self._sections(self._text())
        self.assertIn("Core #59", sections["Q6"])
        self.assertIn("NOT VERIFIED", sections["Q6"])

    def test_native_resume_and_extension_host_are_not_promoted(self):
        text = self._text()
        forbidden = (
            "Native Resume is VERIFIED",
            "Native Resume VERIFIED",
            "Native Resume LIVE_VERIFIED",
            "real Extension Host E2E verified",
            "Extension Host verified",
        )
        found = [phrase for phrase in forbidden if phrase in text]
        self.assertEqual(found, [],
                         "the closure note over-states verification: %s" % found)


class TestCodexSurfaceEvidenceScope(unittest.TestCase):
    """R23B: 'Codex' must stay surface-scoped in docs and capability notes."""

    PATHS = {
        "audit": ROOT / "docs" / "audits" / "2026-12-codex-surface-identity.md",
        "concept": ROOT / "docs" / "CONCEPT_MODEL.md",
        "matrix": ROOT / "docs" / "verification-matrix.md",
        "capability": ROOT / "voyager" / "capability_matrix.py",
    }

    @classmethod
    def setUpClass(cls):
        raw = os.environ.get("VOYAGER_R23B_DOC_OVERRIDES", "")
        cls.overrides = json.loads(raw) if raw else {}

    def _text(self, key):
        path = Path(self.overrides.get(key, self.PATHS[key]))
        return path.read_text(encoding="utf-8")

    def test_audit_doc_exists_and_is_registered(self):
        self.assertTrue(self.PATHS["audit"].exists(),
                        "%s is missing" % self.PATHS["audit"].name)
        index = (ROOT / "docs" / "INDEX.md").read_text(encoding="utf-8")
        self.assertIn("audits/2026-12-codex-surface-identity.md", index)

    def test_audit_keeps_the_chatgpt_catalog_boundary(self):
        text = self._text("audit")
        self.assertIn("CHATGPT CLOUD METADATA OBSERVED BY CODEX ADAPTER", text)
        self.assertIn("BUT NOT IMPORTED AS CHATGPT TURNS", text)
        self.assertIn("CODEX CORE SUPPORT IS REAL", text)
        self.assertIn("SURFACE IDENTITY IS UNDER-SPECIFIED", text)
        self.assertIn("JYY/JYY1 REVIEW FRAME", text)

    def test_concept_model_does_not_claim_one_rollout_shape_for_all_surfaces(self):
        text = self._text("concept")
        self.assertIn("app/IDE thread items", text)
        self.assertNotIn(
            "| `codex` | Codex (CLI / VSCode / Desktop) | rollout JSONL under",
            text,
            "CONCEPT_MODEL regressed to rollout-only for every Codex surface")

    def test_verification_matrix_is_surface_scoped(self):
        text = self._text("matrix")
        self.assertIn("Codex CLI only", text)
        self.assertNotIn(
            "| Claude Code / Grok / Codex startup hook zero-touch",
            text,
            "the matrix must not generalise a CLI run to every Codex surface")

    def test_capability_notes_name_the_cli_surface(self):
        text = self._text("capability")
        self.assertIn("Codex CLI hooks.json SessionStart", text)
        self.assertIn("bare 继续 resumed the WorkThread in Codex CLI", text)
        self.assertNotIn(
            '"2026-09-28: bare 继续 resumed the WorkThread"',
            text,
            "an unqualified zero-touch note overstates the observed surface")


class TestCodexSurfaceConsumerVisibility(unittest.TestCase):
    """R23D: surface visibility is audited, not propagated by symmetry."""

    AUDIT = ROOT / "docs" / "audits" / "2026-12-codex-surface-consumer-visibility.md"

    def test_audit_doc_exists_and_is_registered(self):
        self.assertTrue(self.AUDIT.exists(), "%s is missing" % self.AUDIT.name)
        index = (ROOT / "docs" / "INDEX.md").read_text(encoding="utf-8")
        self.assertIn("audits/2026-12-codex-surface-consumer-visibility.md", index)

    def test_audit_states_minimum_necessary_visibility(self):
        text = self.AUDIT.read_text(encoding="utf-8")
        for phrase in (
            "JYY/JYY1 CONSUMER-BOUNDARY REVIEW",
            "MINIMUM NECESSARY VISIBILITY",
            "NO CONTRACT EXPANSION NEEDED",
            "KEEP SURFACE HIDDEN FROM MCP",
            "DO NOT CHANGE BRIDGE SCHEMA",
            "RESUME SURFACE CONTRACT UNKNOWN",
            "Core #96",
        ):
            self.assertIn(phrase, text)


if __name__ == "__main__":
    unittest.main()
