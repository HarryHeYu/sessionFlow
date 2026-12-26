"""R38/I — one watcher per resolved database path.

The lock is an OS advisory lock on a file adjacent to the *database* (not the
user's HOME). Two different HOMEs pointing at the same DB therefore contend for
the same lock; one HOME pointing at two different DBs gets two independent
locks. The OS releases the lock when the process dies, so a stale PID or PID
reuse cannot keep a dead watcher's lock alive.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional


class WatcherAlreadyRunning(RuntimeError):
    """Another live process holds the watcher lock for this database."""

    def __init__(self, lock_path: Path, holder: Optional[Dict[str, Any]] = None):
        self.lock_path = Path(lock_path)
        self.holder = holder or {}
        who = self.holder.get("pid")
        where = self.holder.get("db")
        detail = f" (pid {who}, db {where})" if who else ""
        super().__init__(
            f"another watcher is already running for this database{detail}; "
            f"lock: {self.lock_path}")


def watcher_lock_path(db_path: Path) -> Path:
    """Lock file derived from the actual database path, not from HOME."""
    p = Path(db_path)
    return p.parent / (p.name + ".watch.lock")


def _try_lock(fh) -> bool:
    if os.name == "nt":
        import msvcrt
        try:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    import fcntl
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fh) -> None:
    if os.name == "nt":
        import msvcrt
        try:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        return
    import fcntl
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def _read_holder(lock_path: Path) -> Optional[Dict[str, Any]]:
    try:
        with open(lock_path, "rb") as fh:
            # Byte 0 is the OS-locked byte; read the JSON after it. Older or
            # hand-written lock files may have no sentinel, so fall back.
            fh.seek(1)
            raw = fh.read()
            try:
                data = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                fh.seek(0)
                data = json.loads(fh.read().decode("utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, TypeError):
        return None


class WatcherLock:
    """Context manager holding the database-scoped watcher lock."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.path = watcher_lock_path(self.db_path)
        self._fh = None

    def acquire(self) -> "WatcherLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        fh.seek(0, os.SEEK_END)
        if fh.tell() == 0:
            fh.write(b" ")
            fh.flush()
        if not _try_lock(fh):
            holder = _read_holder(self.path)
            fh.close()
            raise WatcherAlreadyRunning(self.path, holder)
        # Keep byte 0 as a sentinel: Windows byte-range locks can block reads
        # that overlap the locked byte, so the metadata starts at offset 1.
        fh.seek(0)
        fh.write(b" ")
        fh.flush()
        fh.seek(1)
        fh.truncate()
        fh.write(json.dumps({
            "pid": os.getpid(),
            "started_at": time.time(),
            "db": str(self.db_path),
        }, ensure_ascii=False).encode("utf-8"))
        fh.flush()
        self._fh = fh
        return self

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            _unlock(self._fh)
        finally:
            try:
                self._fh.close()
            finally:
                self._fh = None

    def __enter__(self) -> "WatcherLock":
        return self.acquire()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


def watcher_status(db_path: Path) -> Dict[str, Any]:
    """Read-only-ish probe: try the OS lock, then release it immediately.

    A non-existent lock file means no watcher has ever held this DB's lock in
    this installation; an unlocked file means a watcher exited. The probe never
    trusts a PID in the file, so PID reuse cannot fake a live watcher.
    """
    path = watcher_lock_path(Path(db_path))
    if not path.exists():
        return {"status": "stopped", "holder": None, "lock_path": str(path)}
    try:
        fh = open(path, "a+b")
    except OSError as e:
        return {"status": "unavailable", "holder": None,
                "lock_path": str(path), "note": str(e)}
    try:
        fh.seek(0, os.SEEK_END)
        if fh.tell() == 0:
            fh.write(b" ")
            fh.flush()
        if _try_lock(fh):
            _unlock(fh)
            return {"status": "stopped", "holder": None,
                    "lock_path": str(path)}
        return {"status": "running", "holder": _read_holder(path),
                "lock_path": str(path)}
    finally:
        fh.close()
