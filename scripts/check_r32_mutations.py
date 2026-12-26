#!/usr/bin/env python3
"""R32-A mutation gate for the ambiguous-current_work truth fix.

Mutations are applied to disposable source copies; the worktree is never
modified. The matching R32 regression must fail.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parents[1]
Replacement = Tuple[str, str, str, int]
TEST = "tests/test_r32_runtime_delivery_contract.py::"
MAIN = TEST + "test_ambiguous_current_work_labels_default_but_still_returns_preview"

MUTATIONS: List[Dict[str, object]] = [
    {
        "name": "M1",
        "description": "ambiguous current_work compiles a default continuation bundle",
        "replacements": [(
            "voyager/api.py",
            "        if refs and not ambiguous:\n",
            "        if refs:  # MUTATION\n",
            1,
        )],
        "tests": [MAIN],
    },
    {
        "name": "M2",
        "description": "ambiguous current_work is not passed to the planner as ambiguous",
        "replacements": [(
            "voyager/api.py",
            "            thread_ambiguous=bool(resolved.get(\"status\") == \"ambiguous\"),\n",
            "            thread_ambiguous=False,  # MUTATION\n",
            1,
        )],
        "tests": [MAIN],
    },
]


def _normalized(text: str) -> str:
    return text.replace("\r\n", "\n")


def _check_anchor(path: Path, old: str, count: int) -> None:
    if not path.exists():
        raise RuntimeError("anchor file missing: {0}".format(path))
    if _normalized(path.read_text(encoding="utf-8")).count(old) < count:
        raise RuntimeError("anchor missing {0}x in {1}".format(count, path))


def check_anchors() -> None:
    for mutation in MUTATIONS:
        for rel, old, _new, count in mutation["replacements"]:  # type: ignore[index]
            _check_anchor(REPO / rel, old, count)
    print("R32 CORE MUTATION ANCHORS: OK")


def _ignore(_dir: str, names: List[str]) -> List[str]:
    return [n for n in names
            if n in {".git", "__pycache__", ".pytest_cache", "node_modules",
                     "dist", "build"}]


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


def _run_one(root: Path, mutation: Dict[str, object]) -> bool:
    name = str(mutation["name"])
    dst = root / name
    shutil.copytree(REPO, dst, ignore=_ignore)
    _apply(dst, mutation)
    tmp = Path(os.environ.get("R32_MUTATION_TMPDIR", str(REPO.parent / "tmp")))
    tmp.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(dst)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    env["VOYAGER_NO_SYNC"] = "1"
    env["TMPDIR"] = env["TMP"] = env["TEMP"] = str(tmp)
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", *mutation["tests"],  # type: ignore[misc]
         "-q", "-rf", "--tb=short", "-p", "no:cacheprovider",
         "--basetemp", str(tmp / (name + "-basetemp"))],
        cwd=str(dst), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=900,
    )
    output = proc.stdout + "\n" + proc.stderr
    caught = (proc.returncode != 0 and "failed" in output.lower()
              and "no tests ran" not in output.lower()
              and "ERROR tests/" not in output)
    report_dir = Path(os.environ.get("R32_MUTATION_REPORT_DIR",
                                     str(REPO.parent / "mutation-reports")))
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / (name + ".log")).write_text(
        output + "\nRC={0}\nCAUGHT={1}\n".format(proc.returncode, caught),
        encoding="utf-8")
    if caught:
        print("{0} FAILED_AS_EXPECTED — {1}".format(name, mutation["description"]), flush=True)
        return True
    print("{0} NOT_CAUGHT — {1}".format(name, mutation["description"]), flush=True)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-anchors", action="store_true")
    args = parser.parse_args()
    check_anchors()
    if args.check_anchors:
        return 0
    tmp_root = Path(os.environ.get("R32_MUTATION_TMPDIR", str(REPO.parent / "tmp")))
    tmp_root.mkdir(parents=True, exist_ok=True)
    root = tmp_root / "mutation-run-{0}-{1}".format(int(time.time()), os.getpid())
    root.mkdir(parents=True, exist_ok=True)
    failures: List[str] = []
    for mutation in MUTATIONS:
        try:
            ok = _run_one(root, mutation)
        except Exception as exc:
            ok = False
            print("{0} RUNNER_ERROR — {1!r}".format(mutation["name"], exc), flush=True)
        if not ok:
            failures.append(str(mutation["name"]))
    if failures:
        print("R32 CORE MUTATIONS: FAIL ({0})".format(", ".join(failures)))
        return 1
    print("R32 CORE MUTATIONS: PASS (M1-M2 all FAILED_AS_EXPECTED)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
