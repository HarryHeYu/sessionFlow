"""R38/K0 — source_state / last_seen transition matrix."""

from __future__ import annotations

from pathlib import Path

from voyager.model import new_event, new_session
from voyager.store import Store


def _seed(store: Store, tmp_path: Path, provider: str, sid: str):
    src = tmp_path / f"{sid.replace(':', '_')}.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    session = new_session(
        id=sid, provider=provider, native_session_id=sid.split(":", 1)[1],
        title=sid, started_at=1000.0, updated_at=2000.0,
        cwd=str(tmp_path), repo_root=str(tmp_path), message_count=1,
        can_resume=True, resume_cmd=f"{provider} resume {sid}",
        metadata={}, raw_metadata={})
    store.replace_session(
        session,
        [new_event(sid=sid, ts=1000.0, seq=0, kind="user",
                   content=f"event for {sid}")],
        provider, src)
    return src


def _state(store: Store, sid: str):
    return store.con.execute(
        "SELECT source_state, source_missing_since FROM sessions WHERE id=?",
        (sid,)).fetchone()


def test_active_to_active_is_zero_write(tmp_path):
    db = tmp_path / "index.db"
    store = Store(db)
    try:
        src = _seed(store, tmp_path, "codex", "codex:s1")
        before = store.con.total_changes
        assert store.prune_missing_sessions("codex", {str(src)}) == 0
        assert store.con.total_changes == before
        assert _state(store, "codex:s1")["source_state"] == "ACTIVE_SOURCE"
    finally:
        store.close()


def test_active_to_missing_to_missing_and_return(tmp_path):
    db = tmp_path / "index.db"
    store = Store(db)
    try:
        src = _seed(store, tmp_path, "codex", "codex:s1")
        events_before = store.con.execute(
            "SELECT COUNT(*) FROM events WHERE sid='codex:s1'").fetchone()[0]

        assert store.prune_missing_sessions("codex", set()) == 1
        row = _state(store, "codex:s1")
        assert row["source_state"] == "SOURCE_MISSING"
        assert row["source_missing_since"] is not None
        assert store.con.execute(
            "SELECT COUNT(*) FROM events WHERE sid='codex:s1'").fetchone()[0] == events_before

        before = store.con.total_changes
        assert store.prune_missing_sessions("codex", set()) == 0
        assert store.con.total_changes == before

        assert store.prune_missing_sessions("codex", {str(src)}) == 0
        row = _state(store, "codex:s1")
        assert row["source_state"] == "ACTIVE_SOURCE"
        assert row["source_missing_since"] is None
    finally:
        store.close()


def test_scoped_provider_prune_does_not_touch_other_provider(tmp_path):
    db = tmp_path / "index.db"
    store = Store(db)
    try:
        _seed(store, tmp_path, "codex", "codex:s1")
        _seed(store, tmp_path, "zcode", "zcode:s1")
        assert store.prune_missing_sessions("codex", set()) == 1
        assert _state(store, "codex:s1")["source_state"] == "SOURCE_MISSING"
        assert _state(store, "zcode:s1")["source_state"] == "ACTIVE_SOURCE"
    finally:
        store.close()


def test_present_but_unreadable_source_is_not_marked_missing(tmp_path):
    db = tmp_path / "index.db"
    store = Store(db)
    try:
        src = _seed(store, tmp_path, "codex", "codex:s1")
        # The scanner adds unusable_sources to disk_paths; presence alone keeps
        # the session ACTIVE even when the provider artifact cannot be parsed.
        assert store.prune_missing_sessions("codex", {str(src)}) == 0
        assert _state(store, "codex:s1")["source_state"] == "ACTIVE_SOURCE"
    finally:
        store.close()
