#!/usr/bin/env python3
"""R26 mutation gate for WorkThread checkpoint guarantees.

Each mutation is applied to a disposable source copy. The targeted pytest
regression must fail; a passing test means the guard did not catch the defect.

Safety properties:

* the repository checkout is never modified;
* no real user database, provider home or network endpoint is used;
* source copies live in a temporary directory that is removed on exit;
* ``R26_MUTATION_TMPDIR`` can redirect that directory for hosts that need it;
* ``R26_MUTATION_REPORT_DIR`` optionally retains per-mutation logs.

Usage::

    python scripts/check_r26_mutations.py
    python scripts/check_r26_mutations.py --check-anchors

Exit 0 means every mutation was caught by its regression test.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Tuple

REPO = Path(__file__).resolve().parents[1]

# (relative path, old text, new text, number of occurrences to replace)
Replacement = Tuple[str, str, str, int]

MUTATIONS: List[Dict[str, object]] = [
    {
        "name": "M1",
        "description": "latest checkpoint selector returns the oldest row",
        "replacements": [
            ("voyager/checkpoint.py",
             'query += " ORDER BY created_at DESC, rowid DESC, id DESC LIMIT ?"',
             'query += " ORDER BY created_at ASC, rowid ASC, id ASC LIMIT ?"', 1),
            ("voyager/checkpoint_state.py",
             'ORDER BY created_at DESC, id DESC LIMIT 1',
             'ORDER BY created_at ASC, id ASC LIMIT 1', 1),
        ],
        "test": "tests/test_workthread_state.py::"
                "test_t2_multiple_checkpoints_are_append_only_and_latest_wins",
    },
    {
        "name": "M2",
        "description": "Continuation Bundle ignores the latest checkpoint",
        "replacements": [
            ("voyager/continuity.py",
             '        cp_section = render_bundle_section(checkpoint_state, "explicit",\n'
             '                                           live_head=live_head).strip()',
             '        cp_section = ""  # MUTATION', 2),
            ("voyager/continuity.py",
             '            cp_section = render_bundle_section(cp_state, cp_id, cp_meta,\n'
             '                                               live_head=live_head).strip()',
             '            cp_section = ""  # MUTATION', 2),
        ],
        "test": "tests/test_workthread_state.py::"
                "test_t6_bundle_starts_with_current_task_state",
    },
    {
        "name": "M3",
        "description": "compact budget drops the explicit current state band",
        "replacements": [
            ("voyager/budget.py",
             '    "## Current Task State",\n',
             '', 1),
        ],
        "test": "tests/test_workthread_state.py::"
                "test_t7_compact_budget_keeps_explicit_constraint",
    },
    {
        "name": "M4",
        "description": "new checkpoint overwrites an older checkpoint",
        "replacements": [
            ("voyager/checkpoint.py",
             'checkpoint_id = f"chk_{thread_id}:{now}:{uuid.uuid4().hex[:8]}"',
             'checkpoint_id = f"chk_{thread_id}:static"  # MUTATION', 1),
            ("voyager/checkpoint.py",
             'INSERT INTO checkpoints (id, thread_id, goal, phase, milestones_json,',
             'INSERT OR REPLACE INTO checkpoints '
             '(id, thread_id, goal, phase, milestones_json,', 1),
        ],
        "test": "tests/test_workthread_state.py::"
                "test_t2_multiple_checkpoints_are_append_only_and_latest_wins",
    },
    {
        "name": "M5",
        "description": "last verification prefers an older PASS over newer FAIL",
        "replacements": [
            ("voyager/checkpoint_state.py",
             'ORDER BY e.ts DESC, e.id DESC',
             'ORDER BY e.ts ASC, e.id ASC', 1),
        ],
        "test": "tests/test_workthread_state.py::"
                "test_v4_newest_fail_beats_older_pass",
    },
    {
        "name": "M6",
        "description": "additive migration mutates existing thread data",
        "replacements": [
            ("voyager/checkpoint.py",
             '    Called only from write paths: a read must never run persistent DDL (#42).\n'
             '    """\n'
             '    add_checkpoint_schema(store.con)\n',
             '    Called only from write paths: a read must never run persistent DDL (#42).\n'
             '    """\n'
             '    store.con.execute("UPDATE threads SET goal=\'MUTATED\'")\n'
             '    add_checkpoint_schema(store.con)\n', 1),
        ],
        "test": "tests/test_workthread_state.py::"
                "test_t8_additive_migration_preserves_old_rows",
    },
]

IGNORED = {".git", "__pycache__", ".pytest_cache", ".venv", "node_modules",
           "dist", "build", "*.egg-info"}


def _ignore(_dir: str, names: List[str]) -> set:
    return {name for name in names if name in IGNORED
            or name.endswith(".egg-info")}


def _path(rel: str) -> Path:
    return REPO / rel


def _normalized(text: str) -> str:
    return text.replace("\r\n", "\n")


def _check_anchor(path: Path, old: str, count: int) -> None:
    if not path.exists():
        raise RuntimeError("anchor file missing: {0}".format(path))
    text = _normalized(path.read_text(encoding="utf-8", errors="replace"))
    found = text.count(old)
    if found < count:
        raise RuntimeError("anchor missing in {0}: {1!r} (found {2}, need {3})"
                           .format(path.relative_to(REPO), old[:100], found,
                                   count))


def check_anchors() -> None:
    for mutation in MUTATIONS:
        for rel, old, _new, count in mutation["replacements"]:  # type: ignore[index]
            _check_anchor(_path(rel), old, count)
        test = _path(str(mutation["test"]).split("::", 1)[0])
        if not test.exists():
            raise RuntimeError("regression file missing: {0}".format(test))
    print("R26 MUTATION ANCHORS: OK")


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
             report_dir: Path | None) -> bool:
    name = str(mutation["name"])
    dst = dst_root / name
    shutil.copytree(REPO, dst, ignore=_ignore)
    _apply_mutations(dst, mutation)

    env = dict(os.environ)
    env["PYTHONPATH"] = str(dst)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    # No host-specific journal/temp workaround is injected. If a developer
    # needs one, VOYAGER_SCRATCH_ROOT is the repository's existing opt-in.

    proc = subprocess.run(
        [sys.executable, "-m", "pytest", str(mutation["test"]),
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

    report_env = os.environ.get("R26_MUTATION_REPORT_DIR")
    report_dir = Path(report_env) if report_env else None
    failures: List[str] = []
    with tempfile.TemporaryDirectory(
            prefix="voyager-r26-mutation-",
            dir=os.environ.get("R26_MUTATION_TMPDIR") or None) as scratch:
        root = Path(scratch)
        for mutation in MUTATIONS:
            try:
                ok = _run_one(root, mutation, report_dir)
            except Exception as exc:  # runner error is a gate failure
                ok = False
                print("{0} RUNNER_ERROR — {1!r}".format(
                    mutation["name"], exc), flush=True)
            if not ok:
                failures.append(str(mutation["name"]))

    if failures:
        print("R26 MUTATIONS: FAIL ({0})".format(", ".join(failures)))
        return 1
    print("R26 MUTATIONS: PASS (M1-M6 all FAILED_AS_EXPECTED)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
