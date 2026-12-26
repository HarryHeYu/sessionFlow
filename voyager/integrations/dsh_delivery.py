"""Core-side delivery cache and one-shot `--patch` overlay for DSH.

The `dsh-sessionflow` plugin contributes an optional `ctx.systemPrompt.section`
that reads this cache on every prompt assembly.  Publishing here is a pure
local file write — no DSH profile edit, no subprocess, no model call, and no
claim that the model actually consumed the context.

Also builds a single-run `--patch` overlay so any DSH profile can mount the
plugin without modifying the user's profile, plus `--resume` passthrough.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_TTL_S = 1800
PATCH_CONTENT = (
    "# sessionFlow one-shot overlay (does not modify the user's profile)\n"
    "- insert:\n"
    "    - id: dsh-sessionflow\n"
    "      name: dsh-sessionflow\n"
)


def delivery_dir() -> Path:
    explicit = os.environ.get("VOYAGER_DSH_DELIVERY_DIR")
    if explicit:
        return Path(explicit)
    # R41/C8: agree with the dsh-sessionflow plugin's deliveryDir() — both use
    # app_home() (VOYAGER_HOME or ~/.voyager) + "dsh-delivery", never ~/.voyager
    # only when VOYAGER_HOME is set and ~ alone otherwise.
    from ..paths import app_home
    return app_home() / "dsh-delivery"


def _norm_dir(path: Optional[str]) -> Optional[str]:
    if not path:
        return None
    try:
        return str(Path(path).resolve()).replace("\\", "/").rstrip("/").lower()
    except OSError:
        return str(path).replace("\\", "/").rstrip("/").lower()


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def publish_dsh_delivery(
    text: str,
    *,
    thread_id: Optional[str] = None,
    repo_root: Optional[str] = None,
    target_session_id: Optional[str] = None,
    ttl_s: int = DEFAULT_TTL_S,
    base_dir: Optional[Path] = None,
    allow_directory_scope: bool = True,
) -> Dict[str, Any]:
    """Atomically publish a delivery payload and update the plugin's index.

    ``allow_directory_scope=False`` (multiple active WorkThreads in one repo)
    refuses directory-scoped injection so another task's context cannot be
    picked up by the cwd-only DSH systemPrompt section (R40.2/D6).
    """
    directory = Path(base_dir) if base_dir else delivery_dir()
    directory.mkdir(parents=True, exist_ok=True)
    did = "dsh-" + uuid.uuid4().hex[:16]
    now = time.time()
    rec = {
        "delivery_id": did,
        "text": text,
        "created_at": now,
        "created_at_ms": int(now * 1000),
        "ttl_s": ttl_s,
        "thread_id": thread_id,
        "repo_root": repo_root,
        "target_session_id": target_session_id,
    }
    _atomic_write(directory / f"{did}.json",
                  json.dumps(rec, ensure_ascii=False, indent=2) + "\n")
    idx_path = directory / "index.json"
    try:
        idx = json.loads(idx_path.read_text(encoding="utf-8"))
        if not isinstance(idx, dict):
            idx = {}
    except (OSError, ValueError):
        idx = {}
    idx["updated_at"] = now
    by_dir = idx.get("by_directory")
    if not isinstance(by_dir, dict):
        by_dir = {}
    nd = _norm_dir(repo_root)
    if nd and allow_directory_scope:
        by_dir[nd] = did
        idx["current_id"] = did
    elif not repo_root:
        idx["current_id"] = did
    else:
        # Ambiguous directory scope: clear global fallback AND remove any stale
        # by_directory entry for this directory so a cwd-only section callback
        # can never fall back to an older thread's delivery.
        by_dir.pop(nd, None)
        idx["current_id"] = None
    idx["by_directory"] = by_dir
    if thread_id:
        by_thread = idx.get("by_thread")
        if not isinstance(by_thread, dict):
            by_thread = {}
        by_thread[str(thread_id)] = did
        idx["by_thread"] = by_thread
    _atomic_write(idx_path, json.dumps(idx, ensure_ascii=False, indent=2) + "\n")
    return {"delivery_id": did, "cache_dir": str(directory), "record": rec}


def dsh_plugin_available(profile: Optional[str] = None,
                         dsh_home: Optional[Path] = None) -> bool:
    """Read-only check for `dsh-sessionflow` in a DSH profile patch tree."""
    if os.environ.get("VOYAGER_DSH_PLUGIN_INSTALLED") == "1":
        return True
    home = Path(dsh_home) if dsh_home else Path(
        os.environ.get("DSH_HOME") or (Path.home() / ".dsh"))
    profiles_dir = home / "profiles"
    if profile:
        names = [profile]
    else:
        try:
            names = sorted(p.name for p in profiles_dir.iterdir() if p.is_dir())
        except OSError:
            return False
    for name in names:
        patch = profiles_dir / name / "cordis.patch.yml"
        try:
            if patch.is_file() and "dsh-sessionflow" in patch.read_text(
                    encoding="utf-8", errors="ignore"):
                return True
        except OSError:
            continue
    return False


def build_patch_overlay(path: Path) -> Path:
    """Write a one-shot patch overlay that mounts dsh-sessionflow."""
    _atomic_write(Path(path), PATCH_CONTENT)
    return Path(path)


def build_dsh_launch_argv(
    exe: str,
    profile: str,
    overlay_path: Path,
    prompt: str,
    *,
    resume_session: Optional[str] = None,
) -> List[str]:
    """Build `dsh --profile <p> --patch <overlay> [--resume <sid>] <prompt>`.

    `--patch` applies after the user's profile layer for this boot only;
    `--resume` is an app argument passed through after the launcher flags.
    """
    argv = [exe, "--profile", profile, "--patch", str(overlay_path)]
    if resume_session:
        argv += ["--resume", resume_session]
    argv.append(prompt)
    return argv
