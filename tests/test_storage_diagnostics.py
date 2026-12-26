"""R38/F — read-only storage diagnostics contract.

The database under test is synthetic and lives in tmp_path. No session body is
read or printed by the diagnostics; the marker text below is only used to prove
that.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from voyager import cli as cli_mod
from voyager import db_health
from voyager.store import Store


def _seed_db(db: Path) -> Path:
    db.parent.mkdir(parents=True, exist_ok=True)
    store = Store(db)
    store.close()
    con = sqlite3.connect(str(db))
    con.execute(
        "INSERT INTO sessions(id, provider, native_id, title, source_state) "
        "VALUES(?,?,?,?,?)",
        ("codex:s1", "codex", "s1", "storage test", "ACTIVE_SOURCE"),
    )
    con.execute(
        "INSERT INTO events(sid, kind, role, content) VALUES(?,?,?,?)",
        ("codex:s1", "message", "user", "SUPER_SECRET_MARKER_TEXT"),
    )
    con.commit()
    con.close()
    return db


def _dbstat_available(db: Path) -> bool:
    """Whether this Python/SQLite build can answer a dbstat query."""
    con = sqlite3.connect(str(db))
    try:
        con.execute("SELECT 1 FROM dbstat LIMIT 1").fetchone()
        return True
    except sqlite3.Error:
        return False
    finally:
        con.close()


def test_basic_diagnostics_reports_observed_fields(tmp_path):
    db = _seed_db(tmp_path / "index.db")
    report = db_health.storage_diagnostics(db)

    assert report["schema_version"] == 1
    fields = report["database"]
    assert fields["size_bytes"]["status"] == "observed"
    assert fields["size_bytes"]["value"] > 0
    assert fields["sessions"]["status"] == "observed"
    assert fields["sessions"]["value"] == 1
    assert fields["events"]["status"] == "observed"
    assert fields["events"]["value"] == 1
    assert fields["journal_mode"]["status"] == "observed"
    assert fields["page_count"]["status"] == "observed"
    assert fields["freelist_count"]["status"] == "observed"
    assert report["watcher"]["status"] == "observed"
    assert report["watcher"]["value"] == "stopped"
    assert report["deep"]["status"] == "not_checked"


def test_deep_diagnostics_uses_dbstat_without_reading_text(tmp_path):
    db = _seed_db(tmp_path / "index.db")
    report = db_health.storage_diagnostics(db, deep=True, budget_ms=2000)

    assert report["deep"]["budget_ms"] == 2000
    spaces = report["deep"]["spaces"]
    if _dbstat_available(db):
        assert report["deep"]["status"] == "observed"
        assert any(s["name"] == "events" for s in spaces)
        assert all(s["status"] == "observed" for s in spaces)
        assert report["deep"]["freelist_bytes"]["status"] == "estimated"
    else:
        # Some Windows Python builds ship SQLite without the read-only dbstat
        # virtual table. The contract is to say so, not to guess.
        assert report["deep"]["status"] == "unsupported"
        assert spaces == []
    assert "SUPER_SECRET_MARKER_TEXT" not in json.dumps(report, ensure_ascii=False)


def test_deep_diagnostics_degrades_when_dbstat_is_unavailable(tmp_path, monkeypatch):
    db = _seed_db(tmp_path / "index.db")
    monkeypatch.setattr(db_health, "_dbstat_available", lambda con: False)

    report = db_health.storage_diagnostics(db, deep=True, budget_ms=2000)
    assert report["deep"]["status"] == "unsupported"
    assert report["deep"]["spaces"] == []


def test_diagnostics_are_read_only(tmp_path):
    db = _seed_db(tmp_path / "index.db")
    before = db.read_bytes()
    db_health.storage_diagnostics(db, deep=True, budget_ms=2000)
    assert db.read_bytes() == before


def test_db_storage_cli_json(tmp_path, capsys):
    db = _seed_db(tmp_path / "index.db")
    assert cli_mod.main(["--db", str(db), "db", "storage", "--json", "--deep"]) == 0
    report = json.loads(capsys.readouterr().out)

    assert report["database"]["sessions"]["value"] == 1
    expected_status = "observed" if _dbstat_available(db) else "unsupported"
    assert report["deep"]["status"] == expected_status
    if expected_status == "unsupported":
        assert report["deep"]["spaces"] == []


def test_stats_storage_cli(tmp_path, capsys):
    db = _seed_db(tmp_path / "index.db")
    assert cli_mod.main(["--db", str(db), "stats", "--storage"]) == 0
    out = json.loads(capsys.readouterr().out)

    assert out["stats"]["sessions"] == 1
    assert out["storage"]["database"]["sessions"]["value"] == 1


def test_storage_diagnostics_reports_running_watcher(tmp_path):
    from voyager.watcher_lock import WatcherLock

    db = _seed_db(tmp_path / "index.db")
    with WatcherLock(db):
        report = db_health.storage_diagnostics(db)
        assert report["watcher"]["status"] == "observed"
        assert report["watcher"]["value"] == "running"
        assert "pid=" in report["watcher"]["note"]


def test_missing_database_is_not_created(tmp_path):
    db = tmp_path / "missing.db"
    report = db_health.storage_diagnostics(db)
    assert report["database"]["size_bytes"]["status"] == "unavailable"
    assert report["database"]["sessions"]["status"] == "unavailable"
    assert not db.exists()


def test_deep_on_missing_database_does_not_crash(tmp_path):
    db = tmp_path / "missing.db"
    report = db_health.storage_diagnostics(db, deep=True, budget_ms=2000)
    assert report["deep"]["status"] == "unavailable"
    assert report["deep"]["note"] == "database not found"
    assert not db.exists()
    assert cli_mod.main(["--db", str(db), "db", "storage", "--json", "--deep"]) == 0


def test_old_schema_is_not_migrated_or_initialized(tmp_path):
    db = tmp_path / "old.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE sessions(id TEXT)")
    con.commit()
    con.close()
    before = db.read_bytes()

    report = db_health.storage_diagnostics(db)
    assert report["database"]["sessions"]["status"] == "unavailable"
    assert report["database"]["events"]["status"] == "unavailable"
    assert db.read_bytes() == before


def test_corrupt_database_reports_error_without_modification(tmp_path):
    db = tmp_path / "corrupt.db"
    db.write_bytes(b"this is not a sqlite database")
    before = db.read_bytes()

    report = db_health.storage_diagnostics(db)
    assert report["database"]["size_bytes"]["status"] == "observed"
    assert report["database"]["journal_mode"]["status"] == "unavailable"
    assert db.read_bytes() == before


def test_zero_budget_returns_not_checked_without_partial_spaces(tmp_path):
    db = _seed_db(tmp_path / "index.db")
    report = db_health.storage_diagnostics(db, deep=True, budget_ms=0)
    # A build without dbstat may report unsupported before the budget guard
    # wins the race. Both states are non-observations; neither may leak a
    # partial table list.
    assert report["deep"]["status"] in ("not_checked", "unsupported")
    assert report["deep"]["spaces"] == []
    assert report["deep"]["budget_scope"] == "deep_dbstat_stage"


def test_progress_handler_is_installed_and_cleared(tmp_path, monkeypatch):
    db = _seed_db(tmp_path / "index.db")
    real_connect = db_health._readonly_connect
    proxies = []

    class Proxy:
        def __init__(self, con):
            self._con = con
            self.handlers = []
            self.closed = False

        def execute(self, *args, **kwargs):
            return self._con.execute(*args, **kwargs)

        def set_progress_handler(self, fn, steps):
            self.handlers.append((fn, steps))
            return self._con.set_progress_handler(fn, steps)

        def close(self):
            self.closed = True
            return self._con.close()

    def connect(path):
        proxy = Proxy(real_connect(path))
        proxies.append(proxy)
        return proxy

    monkeypatch.setattr(db_health, "_readonly_connect", connect)
    report = db_health.storage_diagnostics(db, deep=True, budget_ms=2000)
    assert report["deep"]["status"] in ("observed", "unsupported", "not_checked")
    assert len(proxies) == 1
    assert proxies[0].handlers[0][0] is not None
    assert proxies[0].handlers[-1] == (None, 0)
    assert proxies[0].closed is True

    # A later query on a fresh connection still works; no reader was leaked.
    again = db_health.storage_diagnostics(db)
    assert again["database"]["sessions"]["value"] == 1
