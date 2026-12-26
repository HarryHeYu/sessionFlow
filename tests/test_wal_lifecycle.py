"""R38/G — no-op scans must not write the database.

The scanner already skips unchanged sources, but prune_missing_sessions used to
update last_seen/source_state on every round, taking the write lock and growing
the WAL even when nothing changed. These tests pin the zero-write property and
the reader/checkpoint boundary.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from voyager.scanner import run_scan
from voyager.store import Store


def test_unchanged_scan_does_not_write(tmp_path, adapter_of, patch_paths,
                                       codex_fixture):
    patch_paths(adapter_of("codex"), SESSIONS_DIR=codex_fixture)
    db = tmp_path / "index.db"
    store = Store(db)
    try:
        run_scan(store, providers=["codex"], quiet=True)
        wal = Path(str(db) + "-wal")
        before_changes = store.con.total_changes
        before_wal = wal.stat().st_size if wal.exists() else 0

        result = run_scan(store, providers=["codex"], quiet=True)

        assert result["skip"] >= 1
        assert store.con.total_changes == before_changes
        after_wal = wal.stat().st_size if wal.exists() else 0
        assert after_wal == before_wal
    finally:
        store.close()


def test_disk_full_keeps_existing_events_and_retries(tmp_path, adapter_of,
                                                     patch_paths,
                                                     codex_fixture,
                                                     monkeypatch):
    patch_paths(adapter_of("codex"), SESSIONS_DIR=codex_fixture)
    src = next(codex_fixture.rglob("rollout-*.jsonl"))
    db = tmp_path / "index.db"
    store = Store(db)
    try:
        run_scan(store, providers=["codex"], quiet=True)
        before_events = store.con.execute(
            "SELECT COUNT(*) FROM events").fetchone()[0]
        assert store.source_changed("codex", src) is False

        with open(src, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "timestamp": "2026-08-01T10:02:00Z", "ordinal": 7,
                "type": "response_item",
                "payload": {"type": "message", "role": "user",
                            "content": [{"type": "input_text",
                                         "text": "disk full retry"}]},
            }) + "\n")

        real = Store.replace_session

        def full(self, *a, **kw):
            raise sqlite3.OperationalError("database or disk is full")

        monkeypatch.setattr(Store, "replace_session", full)
        result = run_scan(store, providers=["codex"], quiet=True)
        assert result["write_failures"] == 1
        assert store.con.execute(
            "SELECT COUNT(*) FROM events").fetchone()[0] == before_events
        assert store.source_changed("codex", src) is True

        monkeypatch.setattr(Store, "replace_session", real)
        result = run_scan(store, providers=["codex"], quiet=True)
        assert result["new"] == 1
        assert store.con.execute(
            "SELECT COUNT(*) FROM events").fetchone()[0] == before_events + 1
        assert store.source_changed("codex", src) is False
    finally:
        store.close()


def test_long_reader_keeps_writer_working_but_blocks_truncate(tmp_path,
                                                               adapter_of,
                                                               patch_paths,
                                                               codex_fixture):
    patch_paths(adapter_of("codex"), SESSIONS_DIR=codex_fixture)
    db = tmp_path / "index.db"
    store = Store(db)
    reader = None
    try:
        run_scan(store, providers=["codex"], quiet=True)
        reader = sqlite3.connect(str(db))
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM events").fetchone()

        # A writer in WAL mode must still be able to commit while the reader
        # holds its snapshot; it must not be promoted into a long read
        # transaction just because the connection exists.
        run_scan(store, providers=["codex"], force=True, quiet=True)
        row = store.con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        assert row[0] == 1, "TRUNCATE should be busy while a reader holds a snapshot"
    finally:
        if reader is not None:
            reader.close()
        store.close()
