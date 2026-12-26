"""R30.1 — Maintained claim truth.

The audit found claims that outlived their code: DSH native resume, a
``handoff --from`` example the parser never accepted, a generic startup SKILL
that disabled retrieval on providers without a hook, and "supported" used for
both an indexed-only agent and a zero-touch agent.

These are cheap text/parser contracts. They pin maintained documentation and
generated bootstrap text to the current capability truth without touching
historical release notes or audits.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from voyager.continuity import PROMPT_TARGETS
from voyager.demo import _DEMO_RESUME
from voyager.skill import startup_guidance

REPO = Path(__file__).resolve().parents[1]

MAINTAINED = [
    "README.md",
    "README.zh-CN.md",
    "docs/API.md",
    "docs/CAPABILITY_LEVELS.md",
    "docs/CONCEPT_MODEL.md",
    "docs/DOGFOOD.md",
    "docs/SWITCH_PLANNER.md",
    "docs/verification-matrix.md",
    "voyager/SKILL.md",
    "voyager/skill.py",
    "voyager/demo.py",
    "voyager/integrations/capabilities.py",
]

FALSE_DSH_RESUME = [
    re.compile(r"native resume for[^\n]*\bdsh\b", re.I),
    re.compile(r"session resume:\s*dsh\b", re.I),
    re.compile(r"\bdsh\s+--resume\s+<", re.I),
]


def _text(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8")


def test_d1_no_maintained_claim_gives_dsh_a_native_resume():
    offenders = []
    for rel in MAINTAINED:
        text = _text(rel)
        for pattern in FALSE_DSH_RESUME:
            if pattern.search(text):
                offenders.append((rel, pattern.pattern))
    assert not offenders, offenders
    assert "dsh" not in _DEMO_RESUME, _DEMO_RESUME


def test_d2_handoff_has_no_from_flag_in_maintained_commands():
    from voyager.cli import build_parser

    offenders = []
    for rel in MAINTAINED:
        for match in re.finditer(r"voyager\s+handoff[^\n`]*--from[^\n`]*", _text(rel), re.I):
            offenders.append((rel, match.group(0)))
    assert not offenders, offenders

    with pytest.raises(SystemExit):
        build_parser().parse_args(["handoff", "claude", "--from", "codex"])


def test_d3_switch_launch_targets_are_exactly_three():
    assert set(PROMPT_TARGETS) == {"claude", "codex", "grok"}
    levels = _text("docs/CAPABILITY_LEVELS.md")
    for target in PROMPT_TARGETS:
        assert target in levels
    assert "accepts **only** the three launch targets" in levels
    assert "Every indexed provider is still a `--to` target" in levels
    readme = _text("README.md")
    assert "Launch targets are exactly three" in readme


def test_d4_capability_taxonomy_separates_mechanism_from_verification():
    levels = _text("docs/CAPABILITY_LEVELS.md")
    for rung in ("INDEXED", "WORKTHREAD-CAPABLE", "BUNDLE-CAPABLE",
                 "TARGET-DELIVERABLE", "AUTO-ATTACH-CAPABLE",
                 "ZERO-TOUCH / E2E VERIFIED"):
        assert rung in levels
    assert "Rung 6 is different in kind" in levels
    assert "does not say any target received one" in levels
    assert "Verification level" in levels
    assert "ZERO_TOUCH_LIVE_VERIFIED" in levels
    assert "Native resume is not a rung" in levels


DOCUMENTED_COMMANDS = [
    ["list"],
    ["show", "codex:demo"],
    ["search", "authentication"],
    ["resume", "codex:demo"],
    ["handoff", "codex:demo", "--to", "codex"],
    ["continue", "codex:demo"],
    ["continue", "--from", "a,b", "--to", "claude"],
    ["switch", "codex"],
    ["thread", "list"],
    ["brief"],
    ["doctor"],
    ["verify", "codex"],
]


def test_d5_documented_command_examples_match_the_parser():
    from voyager.cli import build_parser

    for argv in DOCUMENTED_COMMANDS:
        parser = build_parser()
        parsed = parser.parse_args(argv)
        assert hasattr(parsed, "func"), argv


README_RETRIEVAL = [
    "voyager status",
    "voyager preview",
    "voyager search",
    "voyager show",
    "voyager brief",
]


def test_d6_startup_guidance_is_provider_aware():
    skill = _text("voyager/SKILL.md")
    assert "The block is there" in skill
    assert "The block is not there" in skill
    for command in README_RETRIEVAL:
        assert command in skill
    for op in ("current_work", "continue_context", "search", "recent", "session"):
        assert op in skill

    dsh = startup_guidance("dsh")
    assert "Nothing is injected" in dsh
    assert "voyager search" in dsh
    assert "sessionflow_continue" not in dsh  # generated CLI bootstrap, not plugin docs
    for op in ("current_work", "continue_context", "search", "recent", "session"):
        assert op in dsh

    codex = startup_guidance("codex")
    assert "If that block is present" in codex
    assert "If it is absent" in codex
    for op in ("current_work", "continue_context", "search", "recent", "session"):
        assert op in codex
