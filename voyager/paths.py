"""Single resolver for sessionFlow-owned data paths (R38/E).

This module deliberately knows nothing about provider-native session
directories. ``VOYAGER_HOME`` moves *our* application data (bundles, logs,
context, launcher shims); ``VOYAGER_DB`` moves the index. Neither redirects
Codex/Claude/Grok/ZCode/... source history.

Precedence, highest first:

1. an explicit path passed by the caller (``--db``, ``db=``, ...);
2. ``VOYAGER_DB`` for the index;
3. ``VOYAGER_HOME`` for the application home, and ``<home>/index.db``;
4. ``~/.voyager`` (unchanged default, so old installs need no migration).

Environment paths must be absolute. Relative env values are rejected instead
of silently resolving against whatever directory the process happens to be in;
explicit paths are normalised to absolute at the call boundary so a later
``chdir`` cannot make a long-lived process switch databases. ``:memory:`` is
only valid as an explicit path for tests and embedded use.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional, Union

DEFAULT_APP_HOME_NAME = ".voyager"
DEFAULT_DB_NAME = "index.db"
IN_MEMORY = ":memory:"

HOME_ENV = "VOYAGER_HOME"
DB_ENV = "VOYAGER_DB"


class VoyagerPathError(ValueError):
    """An explicit or environment data path is missing/ambiguous/invalid."""


PathLike = Union[str, os.PathLike, Path]


def _env(name: str) -> Optional[str]:
    """Return a non-empty environment value, or None."""
    value = os.environ.get(name)
    if value is None:
        return None
    if not value.strip():
        raise VoyagerPathError(
            f"{name} is set but empty; unset it or give an absolute path")
    return value


def _absolute(value: PathLike, name: str, *, allow_relative: bool) -> Path:
    if isinstance(value, str) and not value.strip():
        raise VoyagerPathError(f"{name} is empty; supply an absolute path or omit it")
    path = Path(value).expanduser()
    if path == Path(IN_MEMORY):
        if allow_relative:
            return path
        raise VoyagerPathError(
            f"{name} must be a real absolute path, not {IN_MEMORY!r}")
    if not allow_relative and not path.is_absolute():
        raise VoyagerPathError(
            f"{name} must be an absolute path; got {str(value)!r}")
    # Path.absolute() preserves the CWD at the call boundary. It does not
    # resolve symlinks (a Junction must keep working) and does not require the
    # path to exist (a first scan may create it).
    return path.absolute()


def app_home() -> Path:
    """Directory for sessionFlow-owned files other than the index."""
    raw = _env(HOME_ENV)
    if raw is not None:
        return _absolute(raw, HOME_ENV, allow_relative=False)
    return Path.home() / DEFAULT_APP_HOME_NAME


def app_subdir(name: str) -> Path:
    """A named sub-directory of the application home (not created here)."""
    return app_home() / name


def resolve_db_path(explicit: Optional[PathLike] = None) -> Path:
    """Resolve the one index path every entry point must agree on."""
    if explicit is not None:
        if Path(explicit) == Path(IN_MEMORY):
            return Path(IN_MEMORY)
        return _absolute(explicit, "explicit db path", allow_relative=True)
    raw = _env(DB_ENV)
    if raw is not None:
        return _absolute(raw, DB_ENV, allow_relative=False)
    return app_home() / DEFAULT_DB_NAME


def resolve_db_path_source(explicit: Optional[PathLike] = None) -> str:
    """Where the effective index path came from (for diagnostics)."""
    if explicit is not None:
        return "explicit"
    if _env(DB_ENV) is not None:
        return DB_ENV
    if _env(HOME_ENV) is not None:
        return HOME_ENV
    return "default"


def path_report(explicit: Optional[PathLike] = None) -> Dict[str, Any]:
    """Machine-readable path provenance; never creates a directory."""
    # home_source is independent of the DB source; compute it directly so a
    # VOYAGER_DB override cannot be mistaken for a home override.
    if _env(HOME_ENV) is not None:
        home_source = HOME_ENV
    else:
        home_source = "default"

    conflicts: list[str] = []
    if explicit is not None and _env(DB_ENV) is not None:
        conflicts.append(
            "explicit db path overrides VOYAGER_DB; both were supplied")
    if explicit is not None and str(explicit) != str(resolve_db_path(explicit)):
        conflicts.append("explicit db path was normalised to an absolute path")

    return {
        "home": {"value": str(app_home()), "source": home_source},
        "db": {"value": str(resolve_db_path(explicit)),
               "source": resolve_db_path_source(explicit)},
        "conflicts": conflicts,
    }


def default_db_path() -> Path:
    """Backwards-compatible name used throughout the codebase and tests."""
    return resolve_db_path()
