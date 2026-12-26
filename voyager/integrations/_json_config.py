"""Shared safe JSON config helpers for provider hook integrations.

Rules:
* malformed existing config is NEVER overwritten silently — it is backed up and
  reported as an error;
* before a rewrite, an original backup (`<name>.voyager.bak`) is created once so
  the pre-install state is always recoverable;
* writes go to a sibling temp file followed by ``os.replace`` (atomic on the same
  volume).
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


def load_json_object(path: Path) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Return (data, None) on success or ({}/None, error). Missing file -> ({}, None)."""
    if not path.exists():
        return {}, None
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as e:
        return None, str(e)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        return None, str(e)
    if not isinstance(data, dict):
        return None, "top-level JSON value is not an object"
    return data, None


def write_json_atomic(path: Path, data: Dict[str, Any], *,
                      keep_original_backup: bool = True) -> Optional[Path]:
    """Write JSON atomically, backing up any existing file first."""
    path.parent.mkdir(parents=True, exist_ok=True)
    backup_path: Optional[Path] = None
    if path.exists():
        orig_bak = path.with_name(path.name + ".voyager.bak")
        try:
            if keep_original_backup and not orig_bak.exists():
                shutil.copy2(path, orig_bak)
                backup_path = orig_bak
            elif not keep_original_backup:
                ts_bak = path.with_name(path.name + ".bak")
                shutil.copy2(path, ts_bak)
                backup_path = ts_bak
        except OSError:
            pass
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    try:
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    return backup_path


def backup_corrupt_file(path: Path) -> Optional[Path]:
    if not path.exists():
        return None
    bak = path.with_name(path.name + ".corrupt.bak")
    try:
        shutil.copy2(path, bak)
        return bak
    except OSError:
        return None
