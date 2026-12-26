#!/usr/bin/env python3
"""R31 Core mutation gate for Codex <-> DSH bidirectional continuity.

Every mutation is applied to a disposable source copy; the worktree is never
modified. The matching regression must fail. Scratch and reports stay under
R31_MUTATION_TMPDIR / R31_MUTATION_REPORT_DIR (both default to the E: scratch
area). No directory is deleted by this script.

Usage::

    python scripts/check_r31_mutations.py
    python scripts/check_r31_mutations.py --check-anchors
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
L1 = "tests/test_r31_bidirectional_continuity.py::"

MUTATIONS: List[Dict[str, object]] = [
    {
        "name": "M1",
        "description": "DSH adapter loses its provider-qualified session identity",
        "replacements": [(
            "voyager/adapters/dsh.py",
            '        session["id"] = f"dsh:{native}"\n',
            '        session["id"] = native  # MUTATION\n',
            1,
        )],
        "tests": [L1 + "test_l1_codex_a_to_dsh_b_to_codex_c_same_thread"],
    },
    {
        "name": "M2",
        "description": "pending attach ignores native session identity",
        "replacements": [(
            "voyager/auto.py",
            '            if expected_native and s["native_id"] != expected_native:\n',
            '            if False and expected_native and s["native_id"] != expected_native:  # MUTATION\n',
            1,
        )],
        "tests": [L1 + "test_l1_native_identity_mismatch_is_not_attached"],
    },
    {
        "name": "M3",
        "description": "two pendings may claim the same new session",
        "replacements": [(
            "voyager/auto.py",
            '        cands = [c for c in cands\n'
            '                 if len(claims.get(c["id"], [])) == 1]\n',
            '        cands = list(cands)  # MUTATION\n',
            1,
        )],
        "tests": [L1 + "test_l1_two_pending_same_repo_are_ambiguous_not_guessed"],
    },
    {
        "name": "M4",
        "description": "ambiguous pending is left open without a verdict",
        "replacements": [(
            "voyager/auto.py",
            '            store.pending_mark(pend["rid"], "ambiguous")\n',
            '            pass  # MUTATION\n',
            1,
        )],
        "tests": [L1 + "test_l1_multiple_candidates_are_ambiguous_and_marked"],
    },
    {
        "name": "M5",
        "description": "attach succeeds but the pending row is not resolved atomically",
        "replacements": [(
            "voyager/auto.py",
            '            if not store.thread_attach_resolve_pending(\n'
            '                    pend["thread_id"], c["id"], pend["rid"]):\n',
            '            if not store.thread_attach(\n'
            '                    pend["thread_id"], c["id"]):  # MUTATION\n',
            1,
        )],
        "tests": [L1 + "test_l1_codex_a_to_dsh_b_to_codex_c_same_thread"],
    },
    {
        "name": "M6",
        "description": "delta frontier drops sessions attached after the checkpoint",
        "replacements": [(
            "voyager/delta.py",
            '        if boundary is None:\n'
            '            out.extend(rows)\n'
            '            continue\n',
            '        if boundary is None:\n'
            '            continue  # MUTATION\n',
            1,
        )],
        "tests": [L1 + "test_l1_codex_a_to_dsh_b_to_codex_c_same_thread"],
    },
    {
        "name": "M7",
        "description": "delta frontier skips new events in a known session",
        "replacements": [(
            "voyager/delta.py",
            '            if _event_key(ev) > cut:\n'
            '                out.append(ev)\n',
            '            if False and _event_key(ev) > cut:  # MUTATION\n'
            '                out.append(ev)\n',
            1,
        )],
        "tests": ["tests/test_delta_continuation.py::test_d1_delta_contains_only_events_after_frontier"],
    },
    {
        "name": "M8",
        "description": "continue_context(delta=True) plans delta but delivers full",
        "replacements": [(
            "voyager/api.py",
            '    if delta_info is not None and delta_info["available"]:\n'
            '        thread = store.thread_get(delta_thread_id) or delta_thread_id\n',
            '    if False and delta_info is not None and delta_info["available"]:  # MUTATION\n'
            '        thread = store.thread_get(delta_thread_id) or delta_thread_id\n',
            1,
        )],
        "tests": [L1 + "test_l1_codex_a_to_dsh_b_to_codex_c_same_thread"],
    },
    {
        "name": "M9",
        "description": "delta fallback claims success even with no checkpoint",
        "replacements": [(
            "voyager/api.py",
            '            delta_meta["effective_context_mode"] = "full"\n',
            '            delta_meta["effective_context_mode"] = "delta"  # MUTATION\n',
            1,
        )],
        "tests": [L1 + "test_l1_delta_without_checkpoint_degrades_observably"],
    },
    {
        "name": "M10",
        "description": "ambiguous WorkThread is silently selected",
        "replacements": [(
            "voyager/api.py",
            '            out["thread_ambiguous"] = True\n',
            '            pass  # MUTATION\n',
            1,
        )],
        "tests": [L1 + "test_l1_wrong_workthread_is_reported_not_silently_selected"],
    },
    {
        "name": "M11",
        "description": "lease conflict still records a pending handoff",
        "replacements": [(
            "voyager/continuity.py",
            '            res["error_code"] = "LEASE_HELD"\n',
            '            res["error_code"] = "IGNORED"  # MUTATION\n',
            1,
        )],
        "tests": [L1 + "test_l1_lease_conflict_does_not_record_pending"],
    },
    {
        "name": "M12",
        "description": "planner and execution choose different actions",
        "replacements": [(
            "voyager/continuity.py",
            '    if plan.effective_action == "native-resume":\n',
            '    if False and plan.effective_action == "native-resume":  # MUTATION\n',
            1,
        )],
        "tests": [
            "tests/test_r301_continuity_truth.py::"
            "test_c2_plan_and_execution_choose_the_same_action"
            "[codex_auto_resumable]",
        ],
    },
    {
        "name": "M13",
        "description": "SOURCE_MISSING sessions become resumable again",
        "replacements": [(
            "voyager/continuity.py",
            '        if not is_live(row):\n'
            '            return False, None, "source_missing"\n',
            '        if False:  # MUTATION\n'
            '            return False, None, "source_missing"\n',
            1,
        )],
        "tests": ["tests/test_r301_provider_truth.py::test_r1_a_missing_source_is_not_resumable"],
    },
    {
        "name": "M14",
        "description": "bridge schema version drifts from 1",
        "replacements": [(
            "voyager/api.py",
            'BRIDGE_SCHEMA_VERSION = 1\n',
            'BRIDGE_SCHEMA_VERSION = 2  # MUTATION\n',
            1,
        )],
        "tests": ["tests/test_r30_continuation_surface.py::test_t7_bridge_schema_and_old_fields_are_unchanged"],
    },
    {
        "name": "M15",
        "description": "current_work returns no context after a successful tool invocation",
        "replacements": [(
            "voyager/api.py",
            '            out["continuation"] = bundle_preview(\n'
            '                db, session_refs=refs, goal=goal or (thread["goal"] if thread else None),\n'
            '                budget=budget, target=target,\n'
            '                thread_id=(thread["id"] if thread else None), delta=delta)\n',
            '            out["continuation"] = {"bundle": "", "estimated_tokens": 0}  # MUTATION\n',
            1,
        )],
        "tests": [L1 + "test_l1_codex_a_to_dsh_b_to_codex_c_same_thread"],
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
    print("R31 CORE MUTATION ANCHORS: OK")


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


def _run_one(root: Path, mutation: Dict[str, object], report_dir: Optional[Path]) -> bool:
    name = str(mutation["name"])
    dst = root / name
    shutil.copytree(REPO, dst, ignore=_ignore)
    _apply(dst, mutation)
    tmp = Path(os.environ.get("R31_MUTATION_TMPDIR", str(REPO.parent / "tmp")))
    tmp.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(dst)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    env["VOYAGER_NO_SYNC"] = "1"
    env["TMPDIR"] = env["TMP"] = env["TEMP"] = str(tmp)
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", *mutation["tests"],  # type: ignore[misc]
         "-q", "-rf", "--tb=short", "-p", "no:cacheprovider"],
        cwd=str(dst), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=900,
    )
    output = proc.stdout + "\n" + proc.stderr
    caught = (proc.returncode != 0 and "failed" in output.lower()
              and "no tests ran" not in output.lower()
              and "ERROR tests/" not in output)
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

    report_env = os.environ.get("R31_MUTATION_REPORT_DIR")
    report_dir = Path(report_env) if report_env else None
    tmp_root = Path(os.environ.get("R31_MUTATION_TMPDIR", str(REPO.parent / "tmp")))
    tmp_root.mkdir(parents=True, exist_ok=True)
    root = tmp_root / "mutation-run-{0}-{1}".format(int(time.time()), os.getpid())
    root.mkdir(parents=True, exist_ok=True)
    failures: List[str] = []
    for mutation in MUTATIONS:
        try:
            ok = _run_one(root, mutation, report_dir)
        except Exception as exc:
            ok = False
            print("{0} RUNNER_ERROR — {1!r}".format(mutation["name"], exc), flush=True)
        if not ok:
            failures.append(str(mutation["name"]))
    if failures:
        print("R31 CORE MUTATIONS: FAIL ({0})".format(", ".join(failures)))
        return 1
    print("R31 CORE MUTATIONS: PASS (M1-M15 all FAILED_AS_EXPECTED)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
