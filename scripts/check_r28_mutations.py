#!/usr/bin/env python3
"""R28 mutation gate for Capability-aware Switch Planner.

Each mutation is applied to a disposable source copy. The targeted pytest
regression must fail. The repository checkout is never modified, and the
temporary copy can be redirected with R28_MUTATION_TMPDIR.

Usage::

    python scripts/check_r28_mutations.py
    python scripts/check_r28_mutations.py --check-anchors
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parents[1]
Replacement = Tuple[str, str, str, int]

MUTATIONS: List[Dict[str, object]] = [
    {
        "name": "M1",
        "description": "explicit unavailable resume silently becomes bundle",
        "replacements": [
            ("voyager/planner.py",
             '        return "refused", "", "native_resume_unavailable"\n',
             '        return "bundle", "bundle_fallback", None  # MUTATION\n', 1),
        ],
        "tests": [
            "tests/test_switch_planner.py::test_p4_explicit_resume_unavailable_refuses_not_bundle",
            "tests/test_switch_planner.py::test_f1_explicit_resume_never_bundles",
        ],
    },
    {
        "name": "M2",
        "description": "low evidence level hard-blocks a legal action",
        "replacements": [
            ("voyager/planner.py",
             "        effective_action, reason_code, refusal_reason = selection\n",
             "        effective_action, reason_code, refusal_reason = selection\n"
             "        if facts.evidence_level and facts.evidence_level not in LIVE_EVIDENCE_STATES:\n"
             "            refusal_reason = \"not_live_verified\"  # MUTATION\n", 1),
        ],
        "tests": [
            "tests/test_switch_planner.py::test_p17_low_evidence_keeps_action_and_emits_warning",
        ],
    },
    {
        "name": "M3",
        "description": "provider-wide evidence overrides concrete session capability",
        "replacements": [
            # The automatic branch of the one transport selection: without a
            # concrete resumable member there is no native resume, whatever a
            # provider-wide declaration or evidence level says.
            ("voyager/planner.py",
             "    if has_resume_candidate:\n"
             "        return \"native-resume\", \"native_resume_available\", None\n"
             "    return \"bundle\", \"bundle_fallback\", None\n",
             "    if True:  # MUTATION\n"
             "        return \"native-resume\", \"native_resume_available\", None\n"
             "    return \"bundle\", \"bundle_fallback\", None\n", 1),
        ],
        "tests": [
            "tests/test_switch_planner.py::test_p19_provider_declaration_does_not_override_session_false",
        ],
    },
    {
        "name": "M4",
        "description": "preview acquires leases by treating plan as execution",
        "replacements": [
            ("voyager/cli.py",
             "        preview=True,\n",
             "        preview=False,  # MUTATION\n", 1),
        ],
        "tests": [
            "tests/test_switch_planner.py::test_p10_p16_plan_json_is_normalized",
        ],
    },
    {
        "name": "M5",
        "description": "read-only plan helpfully scans providers",
        "replacements": [
            ("voyager/cli.py",
             "    store = Store(args.db)\n"
             "    if not getattr(args, \"plan\", False):\n"
             "        _ensure_fresh(args, store)\n",
             "    store = Store(args.db)\n"
             "    if True:  # MUTATION\n"
             "        _ensure_fresh(args, store)\n", 1),
        ],
        "tests": [
            "tests/test_switch_planner.py::test_p10_p16_plan_mode_has_no_side_effects",
        ],
    },
    {
        "name": "M6",
        "description": "delta fallback changes the transfer action",
        "replacements": [
            ("voyager/planner.py",
             "                else:\n"
             "                    effective_mode = \"full\"\n"
             "                    fallback_reason = facts.delta_fallback_reason or \"no_checkpoint\"\n",
             "                else:\n"
             "                    effective_action = \"refused\"  # MUTATION\n"
             "                    fallback_reason = facts.delta_fallback_reason or \"no_checkpoint\"\n", 1),
        ],
        "tests": [
            "tests/test_switch_planner.py::test_p9_delta_fallback_does_not_change_action",
        ],
    },
    {
        "name": "M7",
        "description": "explicit bundle is overridden by native resume",
        "replacements": [
            ("voyager/planner.py",
             "    if requested == \"bundle\":\n"
             "        return \"bundle\", \"explicit_bundle_selected\", None\n",
             "    if requested == \"bundle\":\n"
             "        return \"native-resume\", \"native_resume_available\", None  # MUTATION\n", 1),
        ],
        "tests": [
            "tests/test_switch_planner.py::test_p6_explicit_bundle_suppresses_native_resume",
            "tests/test_switch_planner.py::test_f3_explicit_bundle_never_native_resumes",
        ],
    },
    {
        "name": "M8",
        "description": "fingerprint includes warning prose",
        "replacements": [
            ("voyager/planner.py",
             "    fp = _fingerprint(\n"
             "        plan_version=PLAN_VERSION,\n",
             "    fp = _fingerprint(\n"
             "        warning_text=tuple(w.message for w in warnings),  # MUTATION\n"
             "        plan_version=PLAN_VERSION,\n", 1),
        ],
        "tests": [
            "tests/test_switch_planner.py::test_p23_warning_prose_does_not_change_fingerprint",
        ],
    },
    {
        "name": "M9",
        "description": "decision-relevant resume eligibility is excluded from fingerprint",
        "replacements": [
            ("voyager/planner.py",
             "        resume_candidate_id=(facts.resume_candidate or {}).get(\"id\"),\n",
             "        resume_candidate_id=None,  # MUTATION\n", 1),
            ("voyager/planner.py",
             "        resume_capable=bool(facts.resume_candidate),\n",
             "        resume_capable=True,  # MUTATION\n", 1),
            ("voyager/planner.py",
             "        resume_cmd_present=bool((facts.resume_candidate or {}).get(\"resume_cmd\")),\n",
             "        resume_cmd_present=True,  # MUTATION\n", 1),
            ("voyager/planner.py",
             "        effective_action=effective_action,\n",
             "        effective_action=\"fixed\",  # MUTATION\n", 1),
            ("voyager/planner.py",
             "        reason_code=reason_code,\n",
             "        reason_code=\"fixed\",  # MUTATION\n", 1),
        ],
        "tests": [
            "tests/test_switch_planner.py::test_p24_resume_eligibility_change_changes_fingerprint",
        ],
    },
    {
        "name": "M10",
        "description": "planner says bundle but execution takes native resume",
        "replacements": [
            ("voyager/cli.py",
             "        force_bundle=force_bundle,\n",
             "        force_bundle=False,  # MUTATION\n", 1),
            # R30.1: the engine executes the plan's action and has no gate of
            # its own, so the mutation is "engine ignores the plan".
            ("voyager/continuity.py",
             "    if plan.effective_action == \"native-resume\":\n",
             "    if resumable:  # MUTATION\n", 1),
        ],
        "tests": [
            "tests/test_switch_planner.py::test_m10_execution_matches_planner_for_explicit_bundle",
        ],
    },
]

IGNORED = {".git", "__pycache__", ".pytest_cache", ".venv", "node_modules",
           "dist", "build", "*.egg-info"}


def _ignore(_dir: str, names: List[str]) -> set:
    return {name for name in names if name in IGNORED
            or name.endswith(".egg-info")}


def _normalized(text: str) -> str:
    return text.replace("\r\n", "\n")


def _check_anchor(path: Path, old: str, count: int) -> None:
    if not path.exists():
        raise RuntimeError("anchor file missing: {0}".format(path))
    text = _normalized(path.read_text(encoding="utf-8", errors="replace"))
    found = text.count(old)
    if found < count:
        raise RuntimeError("anchor missing in {0}: {1!r} (found {2}, need {3})"
                           .format(path.relative_to(REPO), old[:120], found, count))


def check_anchors() -> None:
    for mutation in MUTATIONS:
        for rel, old, _new, count in mutation["replacements"]:  # type: ignore[index]
            _check_anchor(REPO / rel, old, count)
        for test in mutation["tests"]:  # type: ignore[union-attr]
            test_path = REPO / str(test).split("::", 1)[0]
            if not test_path.exists():
                raise RuntimeError("regression file missing: {0}".format(test_path))
    print("R28 MUTATION ANCHORS: OK")


def _apply_mutations(dst: Path, mutation: Dict[str, object]) -> None:
    for rel, old, new, count in mutation["replacements"]:  # type: ignore[index]
        path = dst / rel
        raw = path.read_bytes()
        text = raw.decode("utf-8")
        normalized = _normalized(text)
        if normalized.count(old) < count:
            raise RuntimeError("anchor missing in copied {0}".format(rel))
        updated = normalized.replace(old, new, count)
        if "\r\n" in text:
            updated = updated.replace("\n", "\r\n")
        path.write_bytes(updated.encode("utf-8"))


def _run_one(dst_root: Path, mutation: Dict[str, object],
             report_dir: Optional[Path]) -> bool:
    name = str(mutation["name"])
    dst = dst_root / name
    shutil.copytree(REPO, dst, ignore=_ignore)
    _apply_mutations(dst, mutation)

    env = dict(os.environ)
    env["PYTHONPATH"] = str(dst)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    env["VOYAGER_NO_SYNC"] = "1"
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", *mutation["tests"],  # type: ignore[misc]
         "-q", "-rf", "--tb=short"],
        cwd=str(dst), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=600,
    )
    output = proc.stdout + "\n" + proc.stderr
    lowered = output.lower()
    caught = (proc.returncode != 0 and "failed" in lowered
              and "no tests ran" not in lowered)
    if report_dir is not None:
        report_dir.mkdir(parents=True, exist_ok=True)
        (report_dir / (name + ".log")).write_text(
            output + "\nRC={0}\nCAUGHT={1}\n".format(proc.returncode, caught),
            encoding="utf-8")
    if caught:
        print("{0} FAILED_AS_EXPECTED — {1}".format(
            name, mutation["description"]), flush=True)
        return True
    print("{0} NOT_CAUGHT — {1}".format(name, mutation["description"]),
          flush=True)
    if report_dir is None:
        sys.stdout.write(output[-4000:])
        sys.stdout.flush()
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-anchors", action="store_true",
                        help="verify mutation anchors without running tests")
    args = parser.parse_args()
    check_anchors()
    if args.check_anchors:
        return 0

    report_env = os.environ.get("R28_MUTATION_REPORT_DIR")
    report_dir = Path(report_env) if report_env else None
    failures: List[str] = []
    with tempfile.TemporaryDirectory(
            prefix="voyager-r28-mutation-",
            dir=os.environ.get("R28_MUTATION_TMPDIR") or None) as scratch:
        root = Path(scratch)
        for mutation in MUTATIONS:
            try:
                ok = _run_one(root, mutation, report_dir)
            except Exception as exc:
                ok = False
                print("{0} RUNNER_ERROR — {1!r}".format(
                    mutation["name"], exc), flush=True)
            if not ok:
                failures.append(str(mutation["name"]))

    if failures:
        print("R28 MUTATIONS: FAIL ({0})".format(", ".join(failures)))
        return 1
    print("R28 MUTATIONS: PASS (M1-M10 all FAILED_AS_EXPECTED)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
