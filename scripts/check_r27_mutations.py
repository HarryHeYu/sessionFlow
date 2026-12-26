#!/usr/bin/env python3
"""R27 mutation gate for checkpoint-based Delta Continuation.

Each mutation is applied to a disposable source copy. The targeted pytest
regression must fail; a passing test means the guard did not catch the defect.

Safety properties:

* the repository checkout is never modified;
* no real user database, provider home or network endpoint is used;
* source copies live in a temporary directory that is removed on exit;
* ``R27_MUTATION_TMPDIR`` can redirect that directory for hosts that need it;
* ``R27_MUTATION_REPORT_DIR`` optionally retains per-mutation logs.

Usage::

    python scripts/check_r27_mutations.py
    python scripts/check_r27_mutations.py --check-anchors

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
from typing import Dict, List, Optional, Sequence, Tuple

REPO = Path(__file__).resolve().parents[1]

# (relative path, old text, new text, number of occurrences to replace)
Replacement = Tuple[str, str, str, int]

MUTATIONS: List[Dict[str, object]] = [
    {
        "name": "M1",
        "description": "timestamp cutoff replaces the canonical frontier",
        "replacements": [
            ("voyager/delta.py",
             "            if _event_key(ev) > cut:\n",
             "            if float(ev.get(\"ts\") or 0) > 1000.0:  # MUTATION\n", 1),
        ],
        "tests": [
            "tests/test_delta_continuation.py::"
            "test_d4_same_timestamp_boundary_is_not_lost",
            "tests/test_delta_continuation.py::"
            "test_d5_out_of_order_timestamp_after_frontier_is_not_lost",
        ],
    },
    {
        "name": "M2",
        "description": "delta accidentally includes pre-frontier events",
        "replacements": [
            ("voyager/delta.py",
             "            if _event_key(ev) > cut:\n",
             "            if True:  # MUTATION\n", 1),
        ],
        "tests": [
            "tests/test_delta_continuation.py::"
            "test_d1_delta_contains_only_events_after_frontier",
        ],
    },
    {
        "name": "M3",
        "description": "newly attached session is ignored",
        "replacements": [
            ("voyager/delta.py",
             "        if boundary is None:\n"
             "            out.extend(rows)\n"
             "            continue\n",
             "        if boundary is None:\n"
             "            continue  # MUTATION\n", 1),
        ],
        "tests": [
            "tests/test_delta_continuation.py::"
            "test_d3_new_session_after_checkpoint_contributes_all_events",
        ],
    },
    {
        "name": "M4",
        "description": "no checkpoint silently returns an empty delta",
        "replacements": [
            ("voyager/delta.py",
             "    if not cid or state is None:\n"
             "        return info\n",
             "    if not cid or state is None:\n"
             "        info.update({\"available\": True, \"fallback_reason\": None})\n"
             "        return info  # MUTATION\n", 1),
        ],
        "tests": [
            "tests/test_delta_continuation.py::"
            "test_d2_no_checkpoint_requests_delta_and_gets_full_fallback",
        ],
    },
    {
        "name": "M5",
        "description": "compact delta drops the explicit current-state band",
        "replacements": [
            ("voyager/budget.py",
             '    "## Current Task State",\n',
             '    "## Changes Since Checkpoint",\n', 1),
        ],
        "tests": [
            "tests/test_delta_continuation.py::"
            "test_d6_compact_delta_keeps_explicit_constraint",
        ],
    },
    {
        "name": "M6",
        "description": "latest checkpoint selector returns the oldest row",
        "replacements": [
            ("voyager/checkpoint_state.py",
             "ORDER BY created_at DESC, id DESC LIMIT 1",
             "ORDER BY created_at ASC, id ASC LIMIT 1", 1),
        ],
        "tests": [
            "tests/test_delta_continuation.py::"
            "test_d12_delta_uses_latest_checkpoint_not_oldest",
        ],
    },
    {
        "name": "M7",
        "description": "delta mode loses event provenance",
        "replacements": [
            ("voyager/delta.py",
             "    ref = event_ref(ev)\n",
             "    ref = \"\"  # MUTATION\n", 1),
        ],
        "tests": [
            "tests/test_delta_continuation.py::"
            "test_d8_delta_events_keep_provenance",
        ],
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
        for test in mutation["tests"]:  # type: ignore[union-attr]
            test_path = _path(str(test).split("::", 1)[0])
            if not test_path.exists():
                raise RuntimeError("regression file missing: {0}".format(test_path))
    print("R27 MUTATION ANCHORS: OK")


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
    env.pop("R27_MUTATION_REPORT_DIR", None)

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

    report_env = os.environ.get("R27_MUTATION_REPORT_DIR")
    report_dir = Path(report_env) if report_env else None
    failures: List[str] = []
    with tempfile.TemporaryDirectory(
            prefix="voyager-r27-mutation-",
            dir=os.environ.get("R27_MUTATION_TMPDIR") or None) as scratch:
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
        print("R27 MUTATIONS: FAIL ({0})".format(", ".join(failures)))
        return 1
    print("R27 MUTATIONS: PASS (M1-M7 all FAILED_AS_EXPECTED)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
