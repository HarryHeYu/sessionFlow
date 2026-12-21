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
    assert report["watcher"]["status"] == "not_checked"
    assert report["deep"]["status"] == "not_checked"


def test_deep_diagnostics_uses_dbstat_without_reading_text(tmp_path):
    db = _seed_db(tmp_path / "index.db")
    report = db_health.storage_diagnostics(db, deep=True, budget_ms=2000)

    assert report["deep"]["status"] == "observed"
    assert report["deep"]["budget_ms"] == 2000
    spaces = report["deep"]["spaces"]
    assert any(s["name"] == "events" for s in spaces)
    assert all(s["status"] == "observed" for s in spaces)
    assert report["deep"]["freelist_bytes"]["status"] == "estimated"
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
    assert report["deep"]["status"] == "observed"


def test_stats_storage_cli(tmp_path, capsys):
    db = _seed_db(tmp_path / "index.db")
    assert cli_mod.main(["--db", str(db), "stats", "--storage"]) == 0
    out = json.loads(capsys.readouterr().out)

    assert out["stats"]["sessions"] == 1
    assert out["storage"]["database"]["sessions"]["value"] == 1
