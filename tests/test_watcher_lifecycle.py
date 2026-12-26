"""R38/I — watcher lock identity, stale-lock and duplicate protection."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from voyager.store import Store
from voyager.watcher_lock import (
    WatcherAlreadyRunning,
    WatcherLock,
    watcher_lock_path,
    watcher_status,
)


def test_lock_path_is_keyed_by_database_not_home(tmp_path, monkeypatch):
    db_a = tmp_path / "a" / "index.db"
    db_b = tmp_path / "b" / "index.db"
    monkeypatch.setenv("VOYAGER_HOME", str(tmp_path / "home-1"))
    lock_a = watcher_lock_path(db_a)
    monkeypatch.setenv("VOYAGER_HOME", str(tmp_path / "home-2"))
    assert watcher_lock_path(db_a) == lock_a
    assert watcher_lock_path(db_b) != lock_a


def test_second_watcher_same_db_is_refused_then_released(tmp_path):
    db = tmp_path / "index.db"
    first = WatcherLock(db)
    first.acquire()
    try:
        with pytest.raises(WatcherAlreadyRunning):
            WatcherLock(db).acquire()
        assert watcher_status(db)["status"] == "running"
    finally:
        first.release()

    assert watcher_status(db)["status"] == "stopped"
    with WatcherLock(db) as again:
        assert again.path.exists()


def test_stale_pid_in_lock_file_does_not_look_live(tmp_path):
    db = tmp_path / "index.db"
    lock = watcher_lock_path(db)
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(json.dumps({"pid": 999999, "db": str(db)}),
                    encoding="utf-8")
    # No OS lock is held, so the probe must report stopped and acquire must work.
    assert watcher_status(db)["status"] == "stopped"
    with WatcherLock(db):
        pass


def test_lock_is_released_when_process_exits(tmp_path):
    db = tmp_path / "index.db"
    checkout = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(checkout)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    code = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "from voyager.watcher_lock import WatcherLock\n"
        "lock = WatcherLock(Path(sys.argv[1])).acquire()\n"
        "print('LOCKED', flush=True)\n"
        "sys.stdin.readline()\n"
    )
    p = subprocess.Popen(
        [sys.executable, "-c", code, str(db)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, encoding="utf-8",
        cwd=str(tmp_path), env=env)
    try:
        assert p.stdout.readline().strip() == "LOCKED"
        with pytest.raises(WatcherAlreadyRunning):
            WatcherLock(db).acquire()
    finally:
        p.stdin.close()
        p.wait(timeout=10)

    assert p.returncode == 0, p.stderr.read()
    with WatcherLock(db):
        pass


def test_cli_watch_refuses_a_second_instance(tmp_path, capsys):
    from voyager import cli

    db = tmp_path / "index.db"
    Store(db).close()
    with WatcherLock(db):
        rc = cli.main(["--db", str(db), "watch"])
    assert rc == 1
    err = capsys.readouterr().err
    assert "already running" in err
    assert str(db) in err


def test_watch_releases_lock_on_keyboard_interrupt(tmp_path, monkeypatch,
                                                    capsys):
    from voyager import cli

    db = tmp_path / "index.db"
    Store(db).close()

    def stop(args):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "cmd_scan", stop)
    rc = cli.main(["--db", str(db), "watch"])
    assert rc == 0
    assert watcher_status(db)["status"] == "stopped"


def test_watch_backoff_is_bounded():
    from voyager.cli import _watch_backoff

    assert _watch_backoff(300, 0) == 300
    assert _watch_backoff(300, 1) == 600
    assert _watch_backoff(300, 10) == 3600
