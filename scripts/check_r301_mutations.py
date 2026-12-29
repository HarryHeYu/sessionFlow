#!/usr/bin/env python3
"""R30.1 Core mutation gate for continuity truth contracts.

Each mutation is applied to a disposable source copy. The targeted regression
must fail. The repository checkout is never modified. Temp and report dirs can
be redirected with R301_MUTATION_TMPDIR / R301_MUTATION_REPORT_DIR.

Usage::

    python scripts/check_r301_mutations.py
    python scripts/check_r301_mutations.py --check-anchors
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
        "description": "planner auto reselects transcript instead of bundle",
        "replacements": [(
            "voyager/planner.py",
            '    return "bundle", "bundle_fallback", None\n',
            '    return "transcript", "MUTATION", None\n',
            1,
        )],
        "tests": [
            "tests/test_r301_continuity_truth.py::"
            "test_c1_auto_never_plans_a_provider_write_it_does_not_do",
        ],
    },
    {
        "name": "M2",
        "description": "execution ignores the canonical plan action",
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
        "name": "M3",
        "description": "provider-write / pending-attach prediction is hardcoded false",
        "replacements": [(
            "voyager/planner.py",
            "        pending_attach_would_be_written=would.pending_attach_write,\n"
            "        provider_write=would.provider_write,\n",
            "        pending_attach_would_be_written=False,  # MUTATION\n"
            "        provider_write=False,  # MUTATION\n",
            1,
        )],
        "tests": [
            "tests/test_r301_continuity_truth.py::"
            "test_c2_plan_and_execution_choose_the_same_action"
            "[codex_auto_not_resumable]",
        ],
    },
    {
        "name": "M4",
        "description": "evidence writer can crash the real hook again",
        "replacements": [
            (
                "voyager/verification_harness.py",
                "        if target is not None:\n"
                "            _remember_chain(cid, target)\n"
                "        return cid\n"
                "    except Exception:\n"
                "        return None\n",
                "        if target is not None:\n"
                "            _remember_chain(cid, target)\n"
                "        return cid\n"
                "    except Exception:\n"
                "        raise  # MUTATION\n",
                1,
            ),
            (
                "voyager/integrations/antigravity_session_start.py",
                "    try:\n"
                "        correlation_id = begin_hook(PROVIDER, cwd=payload[\"cwd\"],\n"
                "                                    native_session_id=session_id, store=store)\n"
                "    except Exception:\n"
                "        correlation_id = None\n",
                "    correlation_id = begin_hook(PROVIDER, cwd=payload[\"cwd\"],\n"
                "                                native_session_id=session_id, store=store)  # MUTATION\n",
                1,
            ),
        ],
        "tests": [
            "tests/test_r301_continuity_truth.py::"
            "test_h4_the_evidence_store_failing_does_not_block_the_hook",
        ],
    },
    {
        "name": "M5",
        "description": "surrogate path repair is removed",
        "replacements": [(
            "voyager/verification_harness.py",
            '    return text.encode("utf-8", "surrogatepass")\n',
            '    return text.encode("utf-8")  # MUTATION\n',
            1,
        )],
        "tests": [
            "tests/test_r301_continuity_truth.py::"
            "test_h2_the_hook_fired_fact_survives_a_surrogate_path",
        ],
    },
    {
        "name": "M6",
        "description": "Codex classifies surface from source=vscode again",
        "replacements": [(
            "voyager/adapters/codex.py",
            "    if originator is not None:\n"
            "        surface = _PRODUCER_SURFACES.get(str(originator).strip().lower())\n"
            "        return surface or \"unknown\", \"session_meta.originator\"\n"
            "    if source is not None:\n",
            "    if source is not None:  # MUTATION\n"
            "        return (_launch_family(source) or \"unknown\"), \"session_meta.source\"\n"
            "    if originator is not None:\n"
            "        surface = _PRODUCER_SURFACES.get(str(originator).strip().lower())\n"
            "        return surface or \"unknown\", \"session_meta.originator\"\n",
            1,
        )],
        "tests": [
            "tests/test_r301_provider_truth.py::"
            "test_s1_surface_follows_the_client_not_the_launch_context",
        ],
    },
    {
        "name": "M7",
        "description": "SOURCE_MISSING rows are allowed to resume again",
        "replacements": [(
            "voyager/continuity.py",
            "        if not is_live(row):\n"
            "            return False, None, \"source_missing\"\n",
            "        if False:  # MUTATION\n"
            "            return False, None, \"source_missing\"\n",
            1,
        )],
        "tests": [
            "tests/test_r301_provider_truth.py::"
            "test_r1_a_missing_source_is_not_resumable",
        ],
    },
    {
        "name": "M8",
        "description": "DSH native resume claim reappears in demo data",
        "replacements": [(
            "voyager/demo.py",
            '    "grok": ("grok -r", {}),\n}\n',
            '    "grok": ("grok -r", {}),\n'
            '    "dsh": ("dsh --resume", {}),  # MUTATION\n}\n',
            1,
        )],
        "tests": [
            "tests/test_r301_docs_truth.py::"
            "test_d1_no_maintained_claim_gives_dsh_a_native_resume",
        ],
    },
    {
        "name": "M9",
        "description": "generic SKILL assumes every provider has hook injection",
        "replacements": [(
            "voyager/skill.py",
            '    if PROVIDER_CONFIG[provider]["has_startup_hook"]:\n',
            "    if True:  # MUTATION\n",
            1,
        )],
        "tests": [
            "tests/test_r301_docs_truth.py::"
            "test_d6_startup_guidance_is_provider_aware",
        ],
    },
    {
        "name": "M10",
        "description": "an indexed provider is promoted to a switch launch target",
        "replacements": [(
            "voyager/continuity.py",
            "PROMPT_TARGETS = {\n"
            "    \"claude\": \"claude\",\n"
            "    \"codex\": \"codex\",\n"
            "    \"grok\": \"grok\",\n"
            "}\n",
            "PROMPT_TARGETS = {\n"
            "    \"claude\": \"claude\",\n"
            "    \"codex\": \"codex\",\n"
            "    \"grok\": \"grok\",\n"
            "    \"dsh\": \"dsh\",  # MUTATION\n"
            "}\n",
            1,
        )],
        "tests": [
            "tests/test_r301_docs_truth.py::"
            "test_d3_switch_launch_targets_are_exactly_three",
        ],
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
    print("R30.1 CORE MUTATION ANCHORS: OK")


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
    tmp = Path(os.environ.get("R301_MUTATION_TMPDIR", str(REPO.parent / "tmp")))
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
        encoding="utf-8", errors="replace", timeout=600,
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
    report_env = os.environ.get("R301_MUTATION_REPORT_DIR")
    report_dir = Path(report_env) if report_env else None
    tmp_root = Path(os.environ.get("R301_MUTATION_TMPDIR", str(REPO.parent / "tmp")))
    tmp_root.mkdir(parents=True, exist_ok=True)
    failures: List[str] = []
    with tempfile.TemporaryDirectory(prefix="voyager-r301-mutation-", dir=str(tmp_root)) as scratch:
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
        print("R30.1 CORE MUTATIONS: FAIL ({0})".format(", ".join(failures)))
        return 1
    print("R30.1 CORE MUTATIONS: PASS (M1-M10 all FAILED_AS_EXPECTED)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
