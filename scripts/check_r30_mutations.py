#!/usr/bin/env python3
"""R30 Core mutation gate for the additive continuation surface.

Each mutation is applied to a disposable source copy. The targeted regression
must fail. The repository checkout is never modified. Temp and report dirs can
be redirected with R30_MUTATION_TMPDIR / R30_MUTATION_REPORT_DIR.

Usage::

    python scripts/check_r30_mutations.py
    python scripts/check_r30_mutations.py --check-anchors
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

CURRENT_WORK_PLAN = '''        out["plan"] = _continuation_plan(
            store,
            thread_id=(thread["id"] if thread else None),
            sessions=refs,
            target=target,
            goal=goal,
            budget=budget,
            delta=delta,
            thread_ambiguous=bool(resolved.get("status") == "ambiguous"),
            thread_not_found=bool(resolved.get("not_found")),
        )
'''

SUMMARY_RETURN = '''    return {
        "id": checkpoint_id,
        "created_at": meta.get("created_at"),
        "through": meta.get("through"),
        "phase": meta.get("phase"),
        "goal": state.get("goal"),
        "decisions": texts("decisions"),
        "constraints": texts("constraints"),
        "todo": texts("todo"),
        "blockers": texts("blockers"),
    }
'''

MUTATIONS: List[Dict[str, object]] = [
    {
        "name": "M1",
        "description": "current_work drops the canonical plan projection",
        "replacements": [("voyager/api.py", CURRENT_WORK_PLAN,
                          '        out["plan"] = {}  # MUTATION\n', 1)],
        "tests": ["tests/test_r30_continuation_surface.py::test_t1_current_work_exposes_checkpoint_summary_and_plan"],
    },
    {
        "name": "M2",
        "description": "continue_context drops the canonical plan projection",
        "replacements": [("voyager/api.py",
                          '        out["plan"] = plan\n',
                          '        pass  # MUTATION\n', 1)],
        "tests": ["tests/test_r30_continuation_surface.py::test_t2_continue_context_exposes_canonical_plan"],
    },
    {
        "name": "M3",
        "description": "the API projection is computed as execution, not preview",
        "replacements": [("voyager/api.py",
                          '        preview=True,\n',
                          '        preview=False,  # MUTATION\n', 1)],
        "tests": ["tests/test_r30_continuation_surface.py::test_t5_plan_projection_is_preview_and_writes_nothing"],
    },
    {
        "name": "M4",
        "description": "side effects are falsely reported as possible",
        "replacements": [("voyager/planner.py",
                          '            "side_effects": self.side_effects.as_dict(),\n',
                          '            "side_effects": {k: True for k in self.side_effects.as_dict()},  # MUTATION\n', 1)],
        "tests": ["tests/test_r30_continuation_surface.py::test_t5_plan_projection_is_preview_and_writes_nothing"],
    },
    {
        "name": "M5",
        "description": "requested/effective context modes are swapped",
        "replacements": [("voyager/planner.py",
                          '            "requested_context_mode": self.requested_context_mode,\n'
                          '            "effective_context_mode": self.effective_context_mode,\n',
                          '            "requested_context_mode": self.effective_context_mode,  # MUTATION\n'
                          '            "effective_context_mode": self.requested_context_mode,\n', 1)],
        "tests": ["tests/test_r30_continuation_surface.py::test_t3_plan_keeps_requested_and_effective_fields"],
    },
    {
        "name": "M6",
        "description": "fallback reason and warnings are dropped",
        "replacements": [
            ("voyager/planner.py",
             '            "fallback_reason": self.fallback_reason,\n',
             '            "fallback_reason": None,  # MUTATION\n', 1),
            ("voyager/planner.py",
             '            "warnings": [w.as_dict() for w in self.warnings],\n',
             '            "warnings": [],  # MUTATION\n', 1),
        ],
        "tests": ["tests/test_r30_continuation_surface.py::test_t4_fallback_and_warnings_are_visible"],
    },
    {
        "name": "M7",
        "description": "bridge schema is bumped above 1",
        "replacements": [("voyager/api.py",
                          "BRIDGE_SCHEMA_VERSION = 1\n",
                          "BRIDGE_SCHEMA_VERSION = 2  # MUTATION\n", 1)],
        "tests": ["tests/test_r30_continuation_surface.py::test_t7_bridge_schema_and_old_fields_are_unchanged"],
    },
    {
        "name": "M8",
        "description": "checkpoint summary becomes a full state dump",
        "replacements": [("voyager/api.py", SUMMARY_RETURN,
                          '    return dict(state)  # MUTATION\n', 1)],
        "tests": ["tests/test_r30_continuation_surface.py::test_t6_checkpoint_summary_does_not_copy_full_state"],
    },
]


def _normalized(text: str) -> str:
    return text.replace("\r\n", "\n")


def _check_anchor(path: Path, old: str, count: int) -> None:
    if not path.exists():
        raise RuntimeError("anchor file missing: {0}".format(path))
    text = _normalized(path.read_text(encoding="utf-8"))
    if text.count(old) < count:
        raise RuntimeError("anchor missing {0}x in {1}".format(count, path))


def check_anchors() -> None:
    for mutation in MUTATIONS:
        for rel, old, _new, count in mutation["replacements"]:  # type: ignore[index]
            _check_anchor(REPO / rel, old, count)
        for test in mutation["tests"]:  # type: ignore[union-attr]
            path = REPO / str(test).split("::", 1)[0]
            if not path.exists():
                raise RuntimeError("regression file missing: {0}".format(path))
    print("R30 CORE MUTATION ANCHORS: OK")


def _ignore(_dir: str, names: List[str]) -> List[str]:
    return [n for n in names if n in {".git", "__pycache__", ".pytest_cache", "node_modules"}]


def _apply(dst: Path, mutation: Dict[str, object]) -> None:
    for rel, old, new, count in mutation["replacements"]:  # type: ignore[index]
        path = dst / rel
        raw = path.read_bytes()
        crlf = b"\r\n" in raw
        text = _normalized(raw.decode("utf-8"))
        if text.count(old) < count:
            raise RuntimeError("anchor missing in copied {0}".format(rel))
        updated = text.replace(old, new, count)
        if crlf:
            updated = updated.replace("\n", "\r\n")
        path.write_bytes(updated.encode("utf-8"))


def _run_one(root: Path, mutation: Dict[str, object], report_dir: Optional[Path]) -> bool:
    name = str(mutation["name"])
    dst = root / name
    shutil.copytree(REPO, dst, ignore=_ignore)
    _apply(dst, mutation)
    tmp = Path(os.environ.get("R30_MUTATION_TMPDIR", str(REPO.parent / "tmp")))
    tmp.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(dst)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    env["VOYAGER_NO_SYNC"] = "1"
    env["TMPDIR"] = env["TMP"] = env["TEMP"] = str(tmp)
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", *mutation["tests"],  # type: ignore[misc]
         "-q", "-rf", "--tb=short"],
        cwd=str(dst), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=600,
    )
    output = proc.stdout + "\n" + proc.stderr
    caught = proc.returncode != 0 and "failed" in output.lower() and "no tests ran" not in output.lower()
    if report_dir is not None:
        report_dir.mkdir(parents=True, exist_ok=True)
        (report_dir / (name + ".log")).write_text(
            output + "\nRC={0}\nCAUGHT={1}\n".format(proc.returncode, caught),
            encoding="utf-8")
    if caught:
        print("{0} FAILED_AS_EXPECTED — {1}".format(name, mutation["description"]), flush=True)
        return True
    print("{0} NOT_CAUGHT — {1}".format(name, mutation["description"]), flush=True)
    if report_dir is None:
        sys.stdout.write(output[-4000:])
        sys.stdout.flush()
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-anchors", action="store_true")
    args = parser.parse_args()
    check_anchors()
    if args.check_anchors:
        return 0
    report_env = os.environ.get("R30_MUTATION_REPORT_DIR")
    report_dir = Path(report_env) if report_env else None
    tmp_root = Path(os.environ.get("R30_MUTATION_TMPDIR", str(REPO.parent / "tmp")))
    tmp_root.mkdir(parents=True, exist_ok=True)
    failures: List[str] = []
    with tempfile.TemporaryDirectory(prefix="voyager-r30-mutation-", dir=str(tmp_root)) as scratch:
        root = Path(scratch)
        for mutation in MUTATIONS:
            try:
                ok = _run_one(root, mutation, report_dir)
            except Exception as exc:
                ok = False
                print("{0} RUNNER_ERROR — {1!r}".format(mutation["name"], exc), flush=True)
            if not ok:
                failures.append(str(mutation["name"]))
    if failures:
        print("R30 CORE MUTATIONS: FAIL ({0})".format(", ".join(failures)))
        return 1
    print("R30 CORE MUTATIONS: PASS (M1-M8 all FAILED_AS_EXPECTED)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
