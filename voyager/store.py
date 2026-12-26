"""SQLite store: sessions / events / files / sources + FTS5.

Idempotency model
-----------------
Every parsed artifact (a rollout file, a project JSONL, a conversation DB row
group, ...) is registered in `sources` with (mtime, size). A scan skips
sources whose mtime+size are unchanged; changed/missing ones are re-parsed
and their events replaced atomically (delete + insert inside one
transaction). Therefore repeated scans never duplicate data.

FTS5 rows use rowid == events.id, so per-session rebuilds are trivial.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time

from . import paths
from .model import ORIGIN_UNKNOWN
from .util import event_digest
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# Raw events bigger than this are truncated (full data stays at source_path;
# raw's unique value is provider fields missing from the normalized columns,
# which cluster at the head of the payload).
RAW_TRUNCATE = 8_000
CONTENT_TRUNCATE = 600_000
# FTS body cap — trigram tokenizes every 3-char window, so the index runs
# ~10-30x the body size. 600B/event keeps a 130k-event corpus ~200MB;
# full text stays in `events` and at the provider source.
FTS_BODY_CAP = 600

# D13 / #11: a WorkThread is leased to at most one live writer. The lease
# expires when its heartbeat is older than this, or its holder pid is gone —
# a crashed agent must never block the next one forever.
LEASE_HEARTBEAT_TIMEOUT = 120.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id            TEXT PRIMARY KEY,      -- "provider:native_id"
    provider      TEXT NOT NULL,
    native_id     TEXT NOT NULL,
    title         TEXT,
    started_at    REAL,
    updated_at    REAL,
    cwd           TEXT,
    repo_root     TEXT,
    git_remote    TEXT,
    git_branch    TEXT,
    git_commit    TEXT,
    model         TEXT,
    message_count INTEGER DEFAULT 0,
    tool_count    INTEGER DEFAULT 0,
    can_resume    INTEGER DEFAULT 0,
    can_fork      INTEGER DEFAULT 0,
    resume_cmd    TEXT,
    metadata_json TEXT,
    raw_metadata_json TEXT,
    -- O2 retention.  Canonical runtime states (the only values runtime code
    -- writes or branches on):
    --   'ACTIVE_SOURCE'      at least one usable backing source; eligible
    --                        for live continuity
    --   'SOURCE_MISSING'     all known provider sources missing; normalized
    --                        history is retained, search/timeline keep it
    --   'ARCHIVED_CANONICAL' explicitly archived canonical Voyager copy;
    --                        historical, not live; only an explicit archive
    --                        action sets or clears it
    -- NULL / 'LIVE' / '' are migration INPUTS from pre-O2 databases only --
    -- the additive migration rewrites them to 'ACTIVE_SOURCE' at open, and
    -- no runtime path generates them.  There is deliberately no separate
    -- 'RETAINED' state: O2 behaves identically for it, and a state nothing
    -- sets is a state that gets set wrongly.
    source_state          TEXT,
    source_missing_since  REAL
);
CREATE INDEX IF NOT EXISTS idx_sessions_provider ON sessions(provider);
CREATE INDEX IF NOT EXISTS idx_sessions_repo ON sessions(repo_root);
CREATE INDEX IF NOT EXISTS idx_sessions_cwd ON sessions(cwd);
CREATE INDEX IF NOT EXISTS idx_sessions_source_state ON sessions(source_state);

CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY,
    sid         TEXT NOT NULL,
    ts          REAL,
    seq         INTEGER,
    kind        TEXT,
    role        TEXT,
    content     TEXT,
    tool_name   TEXT,
    tool_call_id TEXT,
    tool_input  TEXT,
    tool_output TEXT,
    command     TEXT,
    stdout      TEXT,
    stderr      TEXT,
    exit_code   INTEGER,
    file_path   TEXT,
    old_content TEXT,
    new_content TEXT,
    diff        TEXT,
    files_json  TEXT,
    model       TEXT,
    usage_json  TEXT,
    origin      TEXT,
    raw_json    TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_sid ON events(sid);
-- "the newest turns of one session" is the hot path for briefs and the L1
-- window; without the sort columns in the index SQLite scans every event of the
-- session and sorts them, which on a cold 1.6 GB page cache is ~38 ms per
-- session.  With them it stops after the LIMIT.
CREATE INDEX IF NOT EXISTS idx_events_sid_ts ON events(sid, ts DESC, seq DESC);
CREATE INDEX IF NOT EXISTS idx_events_kind ON events(kind);
CREATE INDEX IF NOT EXISTS idx_events_call ON events(tool_call_id);
-- The short-phrase fallback in Store.search orders by ts across the whole
-- index (a LIKE scan has no rank to sort by).  Without this index SQLite
-- sorts every matching row -- measured 3.4-5.2 s on a 469k-event index --
-- instead of walking the newest events and stopping at the LIMIT.
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts DESC);

CREATE TABLE IF NOT EXISTS files (
    sid        TEXT NOT NULL,
    path       TEXT,
    backup     TEXT,
    versions   INTEGER,
    versions_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_files_sid ON files(sid);

CREATE TABLE IF NOT EXISTS threads (
    id         TEXT PRIMARY KEY,
    repo_root  TEXT,
    title      TEXT,
    goal       TEXT,
    created_at REAL,
    updated_at REAL,
    status     TEXT DEFAULT 'active'
);

CREATE TABLE IF NOT EXISTS thread_sessions (
    thread_id   TEXT NOT NULL,
    session_id  TEXT NOT NULL,
    attached_at REAL,
    ord         INTEGER,
    PRIMARY KEY (thread_id, session_id)
);

CREATE TABLE IF NOT EXISTS thread_leases (
    thread_id         TEXT PRIMARY KEY,
    holder            TEXT NOT NULL,   -- provider currently allowed to write
    native_session_id TEXT,
    pid               INTEGER,
    acquired_at       REAL,
    heartbeat_at      REAL,
    lease_token       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sources (
    provider TEXT NOT NULL,
    path     TEXT NOT NULL,
    sid      TEXT NOT NULL,
    mtime    REAL,
    size     INTEGER,
    -- O2 source identity history: when we last saw this file on disk, and
    -- since when it has been missing.  Keeping this per-source (rather than a
    -- single bool on the session) is what lets doctor/timeline explain *why*
    -- a history was retained instead of just asserting that it was.
    last_seen     REAL,
    missing_since REAL,
    PRIMARY KEY (provider, path, sid)
);
-- prune_missing_sessions() looks sources up by (provider, sid) once per
-- session, on every scan.  The primary key is (provider, path, sid), so that
-- lookup could only use the ``provider`` prefix and scanned every source row of
-- the provider each time: 13.2 s for a 10,000-session index, against 0.55 s
-- with this index (docs/SCAN_CONSISTENCY.md).  ``path`` is in the index so the
-- lookup is answered from the index alone.
CREATE INDEX IF NOT EXISTS idx_sources_provider_sid ON sources(provider, sid, path);

CREATE TABLE IF NOT EXISTS thread_pending (
    thread_id  TEXT NOT NULL,
    provider   TEXT NOT NULL,
    -- The provider-native session id this pending expects to attach, when the
    -- recorder already knows it (a native session start does; a switch launch
    -- does not). Lets the resolver match by identity instead of by the
    -- "exactly one candidate" heuristic.
    native_session_id TEXT,
    note       TEXT,
    created_at REAL,
    repo_root  TEXT,
    cwd        TEXT,
    source_provider TEXT,
    source_session  TEXT,
    goal       TEXT,
    lease_token TEXT,
    launch_cmd TEXT,
    pid        INTEGER,
    status     TEXT DEFAULT 'open',
    resolved_at REAL,
    resolved_sid TEXT,
    PRIMARY KEY (thread_id, provider)
);

-- R41/C4: per-native-session pending slots. ``thread_pending`` keeps its legacy
-- (thread_id, provider) representative row for existing SQL readers, while this
-- additive table preserves every distinct native session's open pending intent.
CREATE TABLE IF NOT EXISTS thread_pending_sessions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id  TEXT NOT NULL,
    provider   TEXT NOT NULL,
    native_session_id TEXT,
    native_key TEXT NOT NULL DEFAULT '',
    note       TEXT,
    created_at REAL,
    repo_root  TEXT,
    cwd        TEXT,
    source_provider TEXT,
    source_session  TEXT,
    goal       TEXT,
    lease_token TEXT,
    launch_cmd TEXT,
    pid        INTEGER,
    status     TEXT DEFAULT 'open',
    resolved_at REAL,
    resolved_sid TEXT,
    UNIQUE (thread_id, provider, native_key)
);
CREATE INDEX IF NOT EXISTS idx_thread_pending_sessions_open
    ON thread_pending_sessions(thread_id, provider, status);

-- O3 lifecycle log.  Append-only, and deliberately small: it exists because
-- some facts have nowhere else to live.  `threads.status` has no timestamp
-- (and `updated_at` is also written by thread_touch, so it cannot stand in for
-- one), and a source coming back clears the only marker we had.  Everything
-- else in the timeline is DERIVED from canonical columns that already carry a
-- time, so this table never duplicates them -- see voyager/timeline.py.
CREATE TABLE IF NOT EXISTS thread_events (
    id         INTEGER PRIMARY KEY,
    thread_id  TEXT NOT NULL,
    ts         REAL NOT NULL,
    kind       TEXT NOT NULL,
    provider   TEXT,
    session_id TEXT,
    detail_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_thread_events ON thread_events(thread_id, ts, id);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE VIRTUAL TABLE IF NOT EXISTS event_fts USING fts5(
    body, file_path, command, sid UNINDEXED,
    tokenize = 'trigram'
);
"""


def _fts_has_sid(con: sqlite3.Connection) -> bool:
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(event_fts)")]
        return "sid" in cols
    except sqlite3.Error:
        return True


def _rebuild_fts(con: sqlite3.Connection) -> None:
    """Upgrade an old index: drop and refill the FTS table from events."""
    con.execute("DROP TABLE IF EXISTS event_fts")
    con.executescript(SCHEMA)
    con.execute(
        """INSERT INTO event_fts(rowid, body, file_path, command, sid)
           SELECT id,
                  COALESCE(content,'') || ' ' || COALESCE(tool_input,'') || ' '
                    || COALESCE(tool_output,'') || ' ' || COALESCE(command,'')
                    || ' ' || COALESCE(stdout,''),
                  COALESCE(file_path,''), COALESCE(command,''),
                  COALESCE(sid,'')
           FROM events"""
    )


def default_db_path() -> Path:
    """The effective default index path (R38/E).

    Kept as a function rather than a constant because the whole test suite
    patches it, and because ``VOYAGER_DB`` / ``VOYAGER_HOME`` are read at call
    time. All entry points that need a default go through here.
    """
    return paths.resolve_db_path()


def open_read(db_path: Optional[Path] = None) -> "Store":
    """Open the index for a read, without creating one that is not there.

    ``sqlite3.connect`` creates the file when it is absent.  That made a read
    against a path with no index leave a stray empty database behind -- and
    answer "0 results", which reads as *"you have no data"* rather than *"there
    is no index yet"*.  The second is what happened, and the first is what the
    user concludes, so the wrong file gets deleted or the wrong problem gets
    debugged.

    When the path does not exist the caller gets an empty in-memory index
    instead: the same (empty) results as before, and nothing written to disk.
    ``doctor`` already refuses to create a missing index and says so; this is the
    same rule for the read paths.

    Not a read-only connection: SQLite cannot enforce that here (an op may
    legitimately need a lease or a cache row), and forcing it would break paths
    that do write.  The guarantee is narrower and honest -- a read does not
    *create* a database.
    """
    path = default_db_path() if db_path is None else paths.resolve_db_path(db_path)
    if not path.exists():
        return Store(":memory:")
    return Store(path)


def _pid_alive(pid) -> bool:
    """Is a process with this pid running right now?

    Windows has no safe os.kill(pid, 0) — os.kill on nt with an arbitrary
    signal calls TerminateProcess — so probe via OpenProcess instead.
    """
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            # 87 = bad parameters (no such process); 5 = exists, denied
            return ctypes.get_last_error() == 5
        try:
            code = ctypes.c_ulong()
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return ctypes.get_last_error() == 5
            return code.value == STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    import errno
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as e:
        return e.errno == errno.EPERM
    return True


def lease_state(row, now=None) -> Dict[str, Any]:
    """Classify a lease row: {"held", "expired", "why"}.

    Not held -> free. Held but expired when the heartbeat is stale
    (LEASE_HEARTBEAT_TIMEOUT) or the holder pid is gone; a pid-less lease
    lives and dies by its heartbeat alone.
    """
    import time as _time
    now = _time.time() if now is None else now
    if row is None:
        return {"held": False, "expired": False, "why": "free"}
    hb = row["heartbeat_at"]
    if hb is None or now - hb > LEASE_HEARTBEAT_TIMEOUT:
        return {"held": True, "expired": True, "why": "heartbeat stale"}
    if row["pid"] and not _pid_alive(row["pid"]):
        return {"held": True, "expired": True, "why": "pid gone"}
    return {"held": True, "expired": False, "why": "active"}


def _truncate(s: Optional[str], limit: int) -> Optional[str]:
    if s is None:
        return None
    if len(s) <= limit:
        return s
    return s[:limit] + f"\n... [truncated {len(s) - limit} chars; full text at source]"


def _fold_origin(origin: Any) -> Any:
    """`UNKNOWN` is a classifier sentinel, never a stored state.

    `new_event` folds it, but `replace_session` writes event dicts directly, so
    the same rule has to hold here or a hand-built row could store the literal
    and make `origin IS NOT NULL` stop meaning "classified".
    """
    return None if origin == ORIGIN_UNKNOWN else origin


#: O3 — the timeline event a WorkThread status change produces.  A status is a
#: single value with no history, so the transition is logged when it happens.
_STATUS_EVENT = {
    "closed": "THREAD_CLOSED",
    "archived": "THREAD_ARCHIVED",
    "active": "THREAD_REOPENED",
}

#: Distinguishes "this path is not in the pre-read snapshot" from "it is, and it
#: could not be stat'ed then".  The two need opposite handling: the first falls
#: back to a live stat, the second must not record a fingerprint at all.
_MISSING = object()


#: SQLite error texts that mean "this file exists but is not a usable
#: database". A DatabaseError carrying one of these is a property of the
#: file, and no retry can help. Any other DatabaseError (ProgrammingError
#: from our own SQL, IntegrityError, ...) is a bug in the caller, not a
#: property of the file, and must surface as itself rather than be masked
#: as "the index is unreadable".
_UNUSABLE_FILE_SIGNATURES = (
    "not a database",
    "malformed",
    "encrypted",
)


class IndexUnreadableError(RuntimeError):
    """The index file exists but SQLite cannot use it (corrupt, not a db).

    Deliberately not a retryable condition: a file that is not a database is
    not a lock or a race, so re-running setup cannot help. The CLI renders
    this as the same one-line guidance ``doctor`` and ``db check`` already
    give, instead of a traceback on every command that merely opens the store
    (issue #34). The corrupt file itself is evidence for ``db check`` and a
    backup restore and is never rewritten or removed here.
    """


class Store:
    #: How many times to retry setup when another process is doing the same
    #: thing to the same brand-new index.
    #:
    #: `Store()` is idempotent by construction: every statement is IF NOT
    #: EXISTS, a guarded ALTER, or a write that first checks there is anything
    #: to do.  Two processes performing a *first* scan on the same fresh path
    #: therefore have no reason to conflict -- but they do, because
    #: `PRAGMA journal_mode=WAL` and the schema script have to initialise the
    #: WAL's shared-memory file, and SQLite reports that as
    #: `attempt to write a readonly database` rather than as a lock.  Measured:
    #: 1 failure in 20 pairs, so it is rare, and it costs a user a traceback on
    #: an ordinary action (two shells, first scan).  Retrying costs nothing when
    #: nothing is wrong, because the loser of the race simply re-reads the
    #: schema the winner already wrote.
    _SETUP_RETRIES = 3

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = (default_db_path() if db_path is None
                        else paths.resolve_db_path(db_path))
        if str(self.db_path) != paths.IN_MEMORY:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(self._SETUP_RETRIES):
            self.con = sqlite3.connect(str(self.db_path))
            self.con.row_factory = sqlite3.Row
            try:
                self._setup()
                return
            except sqlite3.OperationalError:
                # Leave nothing half-open behind: a second connection to the
                # same file from a dead handle is its own kind of trouble.
                try:
                    self.con.close()
                except sqlite3.Error:
                    pass
                if attempt == self._SETUP_RETRIES - 1:
                    raise
                time.sleep(0.05 * (attempt + 1))
            except sqlite3.DatabaseError as e:
                # OperationalError (the retryable arm above) is a subclass of
                # DatabaseError, so this arm fires for the other children.
                # Only the unusable-file signatures say something about the
                # FILE -- convert those to the typed error instead of letting
                # a raw traceback reach every command that opens the store
                # (#34). Anything else is a bug in the caller and re-raises
                # unchanged: a ProgrammingError masked as "index unreadable"
                # would send a user to db check / backup restore over what is
                # really our defect.
                msg = str(e).lower()
                if not any(sig in msg for sig in _UNUSABLE_FILE_SIGNATURES):
                    raise
                try:
                    self.con.close()
                except sqlite3.Error:
                    pass
                raise IndexUnreadableError(
                    "index database at {0} is unreadable: {1}".format(
                        self.db_path, e)) from e

    def _setup(self) -> None:
        # WAL + relaxed sync: bulk re-indexing does hundreds of MB in
        # many small transactions; the delete-journal default turns each
        # commit into a double-fsync on a growing file.
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA synchronous=NORMAL")
        self.con.execute("PRAGMA cache_size=-64000")   # 64MB page cache
        # migration: pre-0.1.1 sources had PK (provider, path) only, which
        # collapsed multi-session artifacts (one SQLite DB -> N sessions)
        # into a single row and let prune wipe sessions on unchanged scans.
        pk_cols = [r[1] for r in self.con.execute("PRAGMA table_info(sources)") if r[5]]
        if pk_cols and "sid" not in pk_cols:
            self.con.execute("DROP TABLE sources")
        # additive migration: pre-Automatic-Continuity thread_pending rows
        # lack the metadata columns the pending auto-resolution matches on
        pend_cols = [r[1] for r in self.con.execute("PRAGMA table_info(thread_pending)")]
        if pend_cols:
            for col, decl in (("native_session_id", "TEXT"),
                              ("repo_root", "TEXT"), ("cwd", "TEXT"),
                              ("source_provider", "TEXT"),
                              ("source_session", "TEXT"), ("goal", "TEXT"),
                              ("lease_token", "TEXT"), ("launch_cmd", "TEXT"),
                              ("pid", "INTEGER"), ("status", "TEXT DEFAULT 'open'"),
                              ("resolved_at", "REAL"), ("resolved_sid", "TEXT")):
                if col not in pend_cols:
                    self.con.execute(
                        f"ALTER TABLE thread_pending ADD COLUMN {col} {decl}")
        # additive migration: provenance.  Pre-provenance rows keep NULL, which
        # the API layer surfaces as "unknown"; nothing is backfilled here -- that
        # is the deterministic enrichment pass, and it only ever fills NULLs.
        ev_cols = [r[1] for r in self.con.execute("PRAGMA table_info(events)")]
        if ev_cols and "origin" not in ev_cols:
            self.con.execute("ALTER TABLE events ADD COLUMN origin TEXT")
        # additive migration: O2 retention + O2 state model.  Existing rows
        # keep NULL until the backfill below, which normalises the pre-O2
        # spellings ('LIVE' and NULL) to the canonical ACTIVE_SOURCE.  The
        # backfill is idempotent: after the first run it updates zero rows.
        ses_cols = [r[1] for r in self.con.execute("PRAGMA table_info(sessions)")]
        if ses_cols:
            for col, decl in (("source_state", "TEXT"),
                              ("source_missing_since", "REAL")):
                if col not in ses_cols:
                    self.con.execute(
                        f"ALTER TABLE sessions ADD COLUMN {col} {decl}")
            # Only write when there is something to normalise.  This runs on
            # every open, and an unconditional UPDATE takes the write lock even
            # when it matches no rows -- which made opening an up-to-date index
            # fail outright whenever another process held the lock (another
            # scan, a prune, a handoff).  The SELECT needs no lock at all.
            if self.con.execute(
                    "SELECT 1 FROM sessions WHERE source_state='LIVE'"
                    " OR source_state IS NULL OR source_state=''"
                    " LIMIT 1").fetchone():
                self.con.execute(
                    "UPDATE sessions SET source_state='ACTIVE_SOURCE'"
                    " WHERE source_state='LIVE' OR source_state IS NULL"
                    " OR source_state=''")
        src_cols = [r[1] for r in self.con.execute("PRAGMA table_info(sources)")]
        if src_cols:
            for col, decl in (("last_seen", "REAL"), ("missing_since", "REAL")):
                if col not in src_cols:
                    self.con.execute(
                        f"ALTER TABLE sources ADD COLUMN {col} {decl}")
        self.con.executescript(SCHEMA)
        if not _fts_has_sid(self.con):
            _rebuild_fts(self.con)
        # Guarded for the same reason as the backfill above: an INSERT takes the
        # write lock even when OR IGNORE would skip it, so writing it
        # unconditionally made every open -- including a plain read -- need
        # exclusive access to the index.
        if not self.con.execute(
                "SELECT 1 FROM meta WHERE key='schema'").fetchone():
            self.con.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES('schema', '1')")
        # R41/C4: backfill per-native pending slots from legacy representative
        # rows.  Guarded like the two statements above: an INSERT takes the
        # write lock even when OR IGNORE would skip every row, so on an index
        # with nothing to backfill (any current one) this must stay a read.
        if self.con.execute(
                "SELECT 1 FROM thread_pending p WHERE NOT EXISTS ("
                " SELECT 1 FROM thread_pending_sessions s"
                " WHERE s.thread_id = p.thread_id AND s.provider = p.provider"
                " AND s.native_key = COALESCE(p.native_session_id, ''))"
                " LIMIT 1").fetchone():
            self.con.execute(
                "INSERT OR IGNORE INTO thread_pending_sessions("
                "thread_id, provider, native_session_id, native_key, note, created_at, "
                "repo_root, cwd, source_provider, source_session, goal, lease_token, "
                "launch_cmd, pid, status, resolved_at, resolved_sid) "
                "SELECT thread_id, provider, native_session_id, "
                "COALESCE(native_session_id, ''), note, created_at, repo_root, cwd, "
                "source_provider, source_session, goal, lease_token, launch_cmd, pid, "
                "COALESCE(status, 'open'), resolved_at, resolved_sid FROM thread_pending")
        # R41/P5: additive persistent project identity schema (threads.project_id).
        from .project_identity import init_project_schema
        init_project_schema(self, commit=False)
        self.con.commit()

    # -- source tracking ---------------------------------------------------

    @staticmethod
    def source_fingerprint(path: Path) -> Tuple[float, int]:
        st = os.stat(path)
        return st.st_mtime, st.st_size

    def source_changed(self, provider: str, path: Path) -> bool:
        """A path is unchanged if ANY row for it carries the current fingerprint.

        Multi-session artifacts have one row per (path, sid); single-session
        artifacts have exactly one.
        """
        mtime, size = self.source_fingerprint(path)
        row = self.con.execute(
            "SELECT 1 FROM sources WHERE provider=? AND path=? AND mtime=? AND size=? LIMIT 1",
            (provider, str(path), mtime, size),
        ).fetchone()
        return row is None

    # -- writing -----------------------------------------------------------

    def replace_session(
        self,
        session: Dict[str, Any],
        events: Iterable[Dict[str, Any]],
        provider: str,
        source_path: Path,
        extra_sources: Optional[List[Path]] = None,
        stamp_sources: bool = True,
        fingerprints: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Atomically (re)write one session and mark its source fresh.

        ``stamp_sources=False`` writes the session but *not* its ``sources``
        row, so the artifact still reads as changed.  That is what the
        multi-session scan path needs: one SQLite artifact yields many
        sessions, and stamping each one as it lands makes a half-finished
        artifact look complete, so the sessions that were never written are
        never picked up again.  The caller stamps once, after the whole
        artifact has been written -- see ``stamp_sources`` and
        ``docs/SCAN_CONSISTENCY.md``.
        """
        sid = session["id"]
        evs = list(events)
        raw_meta = session.get("raw_metadata") or {}
        meta = session.get("metadata") or {}
        import time as _time
        seen_at = _time.time()
        self.con.execute("BEGIN")
        # O3: read the retention state BEFORE it is overwritten below.
        # Re-ingesting a session whose sources had all vanished IS the
        # reconcile, and that transition is a timeline fact.
        prev = self.con.execute(
            "SELECT source_state FROM sessions WHERE id=?", (sid,)).fetchone()
        was_retained = bool(prev) and prev["source_state"] == "SOURCE_MISSING"
        # O2: an explicit archive is a user decision -- passive re-ingest
        # must never silently un-archive a session the user fixated.
        reingest_state = (
            "ARCHIVED_CANONICAL"
            if bool(prev) and prev["source_state"] == "ARCHIVED_CANONICAL"
            else "ACTIVE_SOURCE")
        try:
            self.con.execute(
                "DELETE FROM event_fts WHERE rowid IN (SELECT id FROM events WHERE sid=?)",
                (sid,),
            )
            self.con.execute("DELETE FROM events WHERE sid=?", (sid,))
            self.con.execute("DELETE FROM files WHERE sid=?", (sid,))
            self.con.execute(
                """INSERT OR REPLACE INTO sessions(
                       id, provider, native_id, title, started_at, updated_at,
                       cwd, repo_root, git_remote, git_branch, git_commit,
                       model, message_count, tool_count,
                       can_resume, can_fork, resume_cmd,
                       metadata_json, raw_metadata_json,
                       source_state, source_missing_since)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)""",
                (
                    sid, provider, session.get("native_session_id"),
                    session.get("title"), session.get("started_at"),
                    session.get("updated_at"), session.get("cwd"),
                    session.get("repo_root"), session.get("git_remote"),
                    session.get("git_branch"), session.get("git_commit"),
                    session.get("model"), session.get("message_count", 0),
                    session.get("tool_count", 0),
                    1 if session.get("can_resume") else 0,
                    1 if session.get("can_fork") else 0,
                    session.get("resume_cmd"),
                    json.dumps(meta, ensure_ascii=False),
                    json.dumps(raw_meta, ensure_ascii=False),
                    reingest_state,
                ),
            )
            for ev in evs:
                cur = self.con.execute(
                    """INSERT INTO events(
                           sid, ts, seq, kind, role, content,
                           tool_name, tool_call_id, tool_input, tool_output,
                           command, stdout, stderr, exit_code,
                           file_path, old_content, new_content, diff,
                           files_json, model, usage_json, origin, raw_json)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        sid, ev.get("ts"), ev.get("seq"), ev.get("kind"),
                        ev.get("role"),
                        _truncate(ev.get("content"), CONTENT_TRUNCATE),
                        ev.get("tool_name"), ev.get("tool_call_id"),
                        _truncate(ev.get("tool_input"), CONTENT_TRUNCATE),
                        _truncate(ev.get("tool_output"), CONTENT_TRUNCATE),
                        ev.get("command"), _truncate(ev.get("stdout"), CONTENT_TRUNCATE),
                        _truncate(ev.get("stderr"), CONTENT_TRUNCATE),
                        ev.get("exit_code"), ev.get("file_path"),
                        None, None, ev.get("diff"),
                        json.dumps(ev.get("files") or [], ensure_ascii=False),
                        ev.get("model"),
                        json.dumps(ev.get("usage") or {}, ensure_ascii=False)
                        if ev.get("usage") else None,
                        (_fold_origin(ev.get("origin"))),
                        _truncate(
                            json.dumps(ev.get("raw_event"), ensure_ascii=False)
                            if ev.get("raw_event") is not None else None,
                            RAW_TRUNCATE,
                        ),
                    ),
                )
                body = " ".join(
                    x for x in (
                        ev.get("content"), ev.get("tool_input"), ev.get("tool_output"),
                        ev.get("command"), ev.get("stdout"),
                    ) if x
                )[:FTS_BODY_CAP]   # trigram over MB bodies explodes the index
                fpath = ev.get("file_path") or " ".join(ev.get("files") or [])
                self.con.execute(
                    "INSERT INTO event_fts(rowid, body, file_path, command, sid) VALUES (?,?,?,?,?)",
                    (cur.lastrowid, body, fpath, ev.get("command") or "", sid),
                )
            for f in session.get("_files", []) or []:
                self.con.execute(
                    "INSERT INTO files(sid, path, backup, versions, versions_json) VALUES (?,?,?,?,?)",
                    (sid, f.get("path"), f.get("backup"), f.get("versions"),
                     json.dumps(f.get("versions_json") or [], ensure_ascii=False)),
                )
            if stamp_sources:
                # last_seen/missing_since are cleared here: re-ingesting a source
                # is exactly the "source came back" reconcile, and leaving a
                # stale missing_since would make doctor report a healthy source
                # as gone.
                self._write_source_row(provider, source_path, sid, seen_at,
                                       strict=True, fingerprints=fingerprints)
                for p in extra_sources or []:
                    self._write_source_row(provider, p, sid, seen_at,
                                           strict=False, fingerprints=fingerprints)
            if was_retained:
                # O3: the session just came back.  Log it inside this
                # transaction so the marker and the timeline fact cannot
                # disagree.
                for t in self.q("SELECT thread_id FROM thread_sessions"
                                " WHERE session_id=?", (sid,)):
                    self.thread_event_record(
                        t["thread_id"], "SOURCE_RETURNED", provider=provider,
                        session_id=sid, detail={"via": "re-ingest"},
                        commit=False)
            self.con.execute("COMMIT")
        except Exception:
            try:
                self.con.execute("ROLLBACK")
            except sqlite3.Error:
                pass  # COMMIT itself failed: sqlite already rolled back
            raise

    def _diff_event_digest(self, ev: Dict[str, Any]) -> str:
        """Digest of the row `replace_session` would store for `ev`.

        The diff path must compare against the *stored representation*, not the
        raw adapter payload: truncation is part of what `event_ref` fingerprints.
        """
        return event_digest(
            ev.get("kind"),
            _truncate(ev.get("content"), CONTENT_TRUNCATE),
            ev.get("command"),
            _truncate(ev.get("tool_output"), CONTENT_TRUNCATE),
            ev.get("tool_call_id"),
            ev.get("exit_code"),
        )

    def replace_session_diff(
        self,
        session: Dict[str, Any],
        events: Iterable[Dict[str, Any]],
        provider: str,
        source_path: Path,
        extra_sources: Optional[List[Path]] = None,
        fingerprints: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Append-only fast path for an already indexed session.

        Returns True when the diff was applied, False when the caller must fall
        back to :meth:`replace_session`. Any history change, duplicate sequence,
        missing session, retained/archived state, or write failure falls back
        to the full transaction. No new schema or metadata is used.

        This is deliberately limited to appending events whose ``(sid, seq)``
        and content digest are not already indexed. It never rewrites, deletes,
        or renumbers historical events, so Evidence references stay valid.
        """
        class _DiffFallback(Exception):
            pass

        sid = session["id"]
        evs = list(events)
        if not evs:
            return False
        seen_at = time.time()
        self.con.execute("BEGIN")
        try:
            prev = self.con.execute(
                "SELECT source_state FROM sessions WHERE id=?", (sid,)).fetchone()
            if prev is None or prev["source_state"] != "ACTIVE_SOURCE":
                raise _DiffFallback()
            stored = {}
            for row in self.q(
                    "SELECT seq, kind, content, command, tool_output,"
                    " tool_call_id, exit_code FROM events WHERE sid=?", (sid,)):
                stored[row["seq"]] = event_digest(
                    row["kind"], row["content"], row["command"],
                    row["tool_output"], row["tool_call_id"], row["exit_code"])
            seen_seq = set()
            new_events = []
            for ev in evs:
                seq = ev.get("seq")
                if seq is None or seq in seen_seq:
                    raise _DiffFallback()
                seen_seq.add(seq)
                digest = self._diff_event_digest(ev)
                if seq in stored:
                    if stored[seq] != digest:
                        raise _DiffFallback()
                else:
                    new_events.append(ev)

            if new_events:
                for ev in new_events:
                    cur = self.con.execute(
                        """INSERT INTO events(
                               sid, ts, seq, kind, role, content, tool_name,
                               tool_call_id, tool_input, tool_output, command,
                               stdout, stderr, exit_code, file_path, old_content,
                               new_content, diff, files_json, model, usage_json,
                               origin, raw_json)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            sid, ev.get("ts"), ev.get("seq"), ev.get("kind"),
                            ev.get("role"),
                            _truncate(ev.get("content"), CONTENT_TRUNCATE),
                            ev.get("tool_name"), ev.get("tool_call_id"),
                            _truncate(ev.get("tool_input"), CONTENT_TRUNCATE),
                            _truncate(ev.get("tool_output"), CONTENT_TRUNCATE),
                            ev.get("command"),
                            _truncate(ev.get("stdout"), CONTENT_TRUNCATE),
                            _truncate(ev.get("stderr"), CONTENT_TRUNCATE),
                            ev.get("exit_code"), ev.get("file_path"), None, None,
                            ev.get("diff"),
                            json.dumps(ev.get("files") or [], ensure_ascii=False),
                            ev.get("model"),
                            json.dumps(ev.get("usage") or {}, ensure_ascii=False)
                            if ev.get("usage") else None,
                            _fold_origin(ev.get("origin")),
                            _truncate(
                                json.dumps(ev.get("raw_event"), ensure_ascii=False)
                                if ev.get("raw_event") is not None else None,
                                RAW_TRUNCATE),
                        ))
                    body = " ".join(
                        x for x in (
                            _truncate(ev.get("content"), CONTENT_TRUNCATE),
                            _truncate(ev.get("tool_input"), CONTENT_TRUNCATE),
                            _truncate(ev.get("tool_output"), CONTENT_TRUNCATE),
                            ev.get("command"),
                            _truncate(ev.get("stdout"), CONTENT_TRUNCATE),
                        ) if x)[:FTS_BODY_CAP]
                    self.con.execute(
                        "INSERT INTO event_fts(rowid, body, file_path, command, sid)"
                        " VALUES (?,?,?,?,?)",
                        (cur.lastrowid, body,
                         ev.get("file_path") or " ".join(ev.get("files") or []),
                         ev.get("command") or "", sid))

            raw_meta = session.get("raw_metadata") or {}
            meta = session.get("metadata") or {}
            self.con.execute(
                "UPDATE sessions SET title=?, started_at=?, updated_at=?, cwd=?,"
                " repo_root=?, git_remote=?, git_branch=?, git_commit=?, model=?,"
                " message_count=?, tool_count=?, can_resume=?, can_fork=?,"
                " resume_cmd=?, metadata_json=?, raw_metadata_json=? WHERE id=?",
                (session.get("title"), session.get("started_at"),
                 session.get("updated_at"), session.get("cwd"),
                 session.get("repo_root"), session.get("git_remote"),
                 session.get("git_branch"), session.get("git_commit"),
                 session.get("model"), session.get("message_count", 0),
                 session.get("tool_count", 0),
                 1 if session.get("can_resume") else 0,
                 1 if session.get("can_fork") else 0, session.get("resume_cmd"),
                 json.dumps(meta, ensure_ascii=False),
                 json.dumps(raw_meta, ensure_ascii=False), sid))
            self._write_source_row(provider, source_path, sid, seen_at,
                                   strict=True, fingerprints=fingerprints)
            for p in extra_sources or []:
                self._write_source_row(provider, p, sid, seen_at,
                                       strict=False, fingerprints=fingerprints)
            self.con.execute("COMMIT")
            return True
        except _DiffFallback:
            try:
                self.con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            self.replace_session(session, evs, provider, source_path,
                                 extra_sources, fingerprints=fingerprints)
            return False
        except Exception:
            try:
                self.con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise

    def _write_source_row(self, provider: str, path: Path, sid: str,
                          seen_at: float, strict: bool,
                          fingerprints: Optional[Dict[str, Any]] = None) -> bool:
        """Register one (provider, path, sid) as fresh, clearing missing_since.

        ``fingerprints`` is the pre-read snapshot from the caller: the state of
        each source *before* it was read.  Recording that, rather than a fresh
        stat, is what makes the row describe the version that was indexed -- see
        ``docs/SCAN_CONSISTENCY.md`` §12.  A path absent from the snapshot falls
        back to a live stat; a path present but unreadable then records nothing,
        so the source keeps reading as changed and is retried.

        ``strict`` keeps ``replace_session``'s long-standing behaviour for its
        anchor source: an OSError there rolls the session back so the whole
        ingest is retried, rather than leaving a session with no source row.
        Optional sources never fail the write.  Returns False when no row was
        written.
        """
        key = str(path)
        fp = (fingerprints.get(key, _MISSING)
              if fingerprints is not None else _MISSING)
        if fp is _MISSING:
            try:
                fp = self.source_fingerprint(path)
            except OSError:
                if strict:
                    raise
                return False
        if fp is None:
            # the snapshot saw this path and could not stat it: never record a
            # fingerprint for a file that was not readable when we looked
            if strict:
                raise OSError(f"source is not readable: {path}")
            return False
        mtime, size = fp
        self.con.execute(
            "INSERT OR REPLACE INTO sources(provider, path, sid, mtime, size,"
            " last_seen, missing_since) VALUES (?,?,?,?,?,?,NULL)",
            (provider, key, sid, mtime, size, seen_at),
        )
        return True

    def stamp_sources(self, entries: Iterable[Tuple[str, Path, str,
                                                    Optional[List[Path]]]],
                      fingerprints: Optional[Dict[str, Any]] = None) -> int:
        """Record freshness for a whole multi-session artifact, in one commit.

        The counterpart of ``replace_session(stamp_sources=False)``.  It runs
        *after* every session of the artifact has been written, so the artifact
        only stops looking changed once it really is fully ingested.  A scan
        that dies part-way leaves the artifact unstamped, and the next plain
        scan re-reads it and rewrites every session -- the writes are
        idempotent, so redoing is always safe.  This is the ordering that makes
        a partial write recoverable without ``--force``
        (``docs/SCAN_CONSISTENCY.md``, defect D5).

        ``fingerprints`` is the caller's pre-read snapshot, so a provider that
        wrote to the artifact while it was being read leaves current != recorded
        and the next scan re-reads it.

        Returns the number of source files registered.  A file that cannot be
        stat'ed is skipped rather than stamped, which keeps the artifact
        "changed" and costs a redo -- never a false "complete".
        """
        import time as _time
        seen_at = _time.time()
        written = 0
        self.con.execute("BEGIN")
        try:
            for provider, path, sid, extras in entries:
                if self._write_source_row(provider, path, sid, seen_at,
                                          strict=False, fingerprints=fingerprints):
                    written += 1
                for p in extras or []:
                    if self._write_source_row(provider, p, sid, seen_at,
                                              strict=False,
                                              fingerprints=fingerprints):
                        written += 1
            self.con.execute("COMMIT")
        except Exception:
            try:
                self.con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        return written

    def prune_missing_sessions(self, provider: str, disk_paths: set) -> int:
        """Mark sessions of `provider` whose source files have ALL vanished.

        O2 invariant: **absence of a source is not proof that the user wants the
        history deleted.**  This used to DELETE the session, its events, its
        file rows and its FTS rows; because the provider file is already gone at
        that point, the index held the only normalized copy, so a provider
        rotating its own storage silently erased history.  It now marks instead:

        * every source of the session missing  -> ``source_state='SOURCE_MISSING'``
          (events, files and FTS rows are kept; search/timeline/thread summaries
          still find it, continuity does not);
        * at least one source still on disk    -> ``source_state`` stays LIVE and
          the marker is cleared, so a source that comes back reconciles itself.

        Only sessions that HAVE source rows are managed here: sessions seeded
        without one (synthetic tests, manual inserts) have a lifecycle the
        caller cannot know, so they are never touched.

        Returns the number of sessions *newly* marked missing.  There is no
        automatic purge — a real deletion has to be an explicit command.
        """
        import time as _time
        now = _time.time()
        rows = self.con.execute(
            "SELECT id, source_state, source_missing_since FROM sessions"
            " WHERE provider=?", (provider,)
        ).fetchall()
        marked = []
        for r in rows:
            sid = r["id"]
            src_rows = self.q(
                "SELECT path, missing_since FROM sources WHERE provider=? AND sid=?",
                (provider, sid),
            )
            if not src_rows:
                continue  # manually seeded; not ours to manage
            all_missing = not any(sr["path"] in disk_paths for sr in src_rows)
            if all_missing:
                newly_missing = r["source_state"] != "SOURCE_MISSING"
                # R38/G: an unchanged scan must not take the write lock. Only
                # write rows whose state is actually changing; a second scan
                # over the same disk_paths is then a true no-op (zero changes,
                # zero WAL growth).
                for sr in src_rows:
                    if sr["missing_since"] is None:
                        self.con.execute(
                            "UPDATE sources SET missing_since=?"
                            " WHERE provider=? AND path=? AND sid=?"
                            " AND missing_since IS NULL",
                            (now, provider, sr["path"], sid))
                if newly_missing:
                    marked.append(sid)
                    # O3: record the episode when it happens.  Once the source
                    # comes back nothing else remembers it was ever gone, and
                    # "Codex's source rotated here" is exactly the history a
                    # timeline exists to show.
                    for t in self.q("SELECT thread_id FROM thread_sessions"
                                    " WHERE session_id=?", (sid,)):
                        self.thread_event_record(
                            t["thread_id"], "SOURCE_MISSING", provider=provider,
                            session_id=sid, ts=now,
                            detail={"missing_sources": sorted(
                                str(sr["path"]) for sr in src_rows)},
                            commit=False)
                if (newly_missing
                        or r["source_missing_since"] is None):
                    self.con.execute(
                        "UPDATE sessions SET source_state='SOURCE_MISSING',"
                        " source_missing_since=COALESCE(source_missing_since, ?)"
                        " WHERE id=?", (now, sid))
            else:
                # At least one source is back. Per-source updates instead of a
                # giant IN clause: disk_paths can outrun SQLite's variable limit
                # at six-figure session counts (O1 found "too many SQL
                # variables" at 100k sources). Only clear a marker that is
                # actually set; do not touch last_seen on an unchanged scan.
                for sr in src_rows:
                    if sr["path"] in disk_paths:
                        if sr["missing_since"] is not None:
                            self.con.execute(
                                "UPDATE sources SET last_seen=?, missing_since=NULL"
                                " WHERE provider=? AND sid=? AND path=?"
                                " AND missing_since IS NOT NULL",
                                (now, provider, sid, sr["path"]))
                    elif sr["missing_since"] is None:
                        self.con.execute(
                            "UPDATE sources SET missing_since=?"
                            " WHERE provider=? AND sid=? AND path=?"
                            " AND missing_since IS NULL",
                            (now, provider, sid, sr["path"]))
                if (r["source_state"] != "ACTIVE_SOURCE"
                        or r["source_missing_since"] is not None):
                    self.con.execute(
                        "UPDATE sessions SET source_state='ACTIVE_SOURCE',"
                        " source_missing_since=NULL WHERE id=?", (sid,))
                if r["source_state"] == "SOURCE_MISSING":
                    # O3: the return is a timeline fact with nowhere else to
                    # live -- clearing the marker erases the only trace of it.
                    for t in self.q("SELECT thread_id FROM thread_sessions"
                                    " WHERE session_id=?", (sid,)):
                        self.thread_event_record(
                            t["thread_id"], "SOURCE_RETURNED",
                            provider=provider, session_id=sid,
                            detail={"sources": sorted(str(p) for p in disk_paths)},
                            commit=False)
        self.con.commit()
        return len(marked)

    # -- WorkThreads (Phase 2) ---------------------------------------------

    def thread_create(self, repo_root=None, title=None, goal=None) -> str:
        import time as _time
        import uuid as _uuid
        tid = "thr_" + _uuid.uuid4().hex[:10]
        now = _time.time()
        self.con.execute(
            "INSERT INTO threads(id, repo_root, title, goal, created_at,"
            " updated_at, status) VALUES (?,?,?,?,?,?,'active')",
            (tid, repo_root, title, goal, now, now))
        # R41/P5: anchor project identity immediately at creation so a later move
        # can still be recovered even if startup_continuity never ran beforehand.
        # Savepoint-scoped: an anchor failure never rolls back the new thread row.
        try:
            self.con.execute("SAVEPOINT r41_project_anchor")
            try:
                from .project_identity import anchor_thread_creation
                anchor_thread_creation(self.con, tid, repo_root)
                self.con.execute("RELEASE SAVEPOINT r41_project_anchor")
            except Exception:
                self.con.execute("ROLLBACK TO SAVEPOINT r41_project_anchor")
                self.con.execute("RELEASE SAVEPOINT r41_project_anchor")
        except Exception:
            pass
        self.con.commit()
        return tid

    def thread_get(self, tid: str):
        """Exact id or unambiguous prefix; returns None otherwise."""
        rows = self.q("SELECT * FROM threads WHERE id=?", (tid,))
        if rows:
            return rows[0]
        esc = tid.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = self.q(
            "SELECT * FROM threads WHERE id LIKE ? ESCAPE '\\' ORDER BY id",
            (esc,))
        return rows[0] if len(rows) == 1 else None

    def thread_set_status(self, tid: str, status: str) -> None:
        import time as _time
        prev = self.con.execute(
            "SELECT status FROM threads WHERE id=?", (tid,)).fetchone()
        if prev is None:
            return
        if (prev["status"] or "active") == status:
            # active → active is not a transition: the timeline records
            # changes, not restatements
            return
        now = _time.time()
        self.con.execute("UPDATE threads SET status=?, updated_at=? WHERE id=?",
                         (status, now, tid))
        self.con.commit()
        # O3: when a status changed has nowhere else to live -- `status` is a
        # single value and `updated_at` is also written by thread_touch, so it
        # cannot stand in for a transition time.
        self.thread_event_record(
            tid, _STATUS_EVENT.get(status, "THREAD_STATUS"), ts=now,
            detail={"from": prev["status"], "to": status})

    def thread_event_record(self, tid: str, kind: str, *, provider=None,
                            session_id=None, detail=None,
                            ts: Optional[float] = None,
                            commit: bool = True) -> None:
        """Append one lifecycle fact to the O3 timeline log.

        Deliberately narrow: only for facts that have no other timestamped
        home (status transitions, a source coming back).  Everything else in
        the timeline is derived from canonical columns that already carry a
        time, so nothing here duplicates them.

        `commit=False` when the caller is already inside a transaction -- a
        commit here would end that transaction early.
        """
        import time as _time
        self.con.execute(
            "INSERT INTO thread_events(thread_id, ts, kind, provider,"
            " session_id, detail_json) VALUES (?,?,?,?,?,?)",
            (tid, ts if ts is not None else _time.time(), kind, provider,
             session_id,
             json.dumps(detail, ensure_ascii=False) if detail else None))
        if commit:
            self.con.commit()

    def thread_events_list(self, tid: str) -> List[sqlite3.Row]:
        return self.q(
            "SELECT * FROM thread_events WHERE thread_id=? ORDER BY ts, id",
            (tid,))

    def thread_touch(self, tid: str) -> None:
        import time as _time
        self.con.execute("UPDATE threads SET updated_at=? WHERE id=?",
                         (_time.time(), tid))
        self.con.commit()

    def thread_attach(self, tid: str, sid: str) -> bool:
        """Attach a session; duplicates are ignored. Returns True if newly
        attached. Attaching requires the session to exist."""
        if not self.q("SELECT 1 FROM sessions WHERE id=?", (sid,)):
            return False
        import time as _time
        cur = self.con.execute(
            "SELECT MAX(ord) m FROM thread_sessions WHERE thread_id=?", (tid,))
        nxt = (cur.fetchone()["m"] or 0) + 1
        cur2 = self.con.execute(
            "INSERT OR IGNORE INTO thread_sessions VALUES (?,?,?,?)",
            (tid, sid, _time.time(), nxt))
        self.con.commit()
        self.thread_touch(tid)
        return cur2.rowcount > 0

    def thread_attach_resolve_pending(self, tid: str, sid: str,
                                      rid, also_resolve: Sequence = ()) -> bool:
        """Attach a session and resolve its pending record in one transaction.

        R20/C5: doing these as two commits left an orphan ``open`` pending row
        when the process died between them.  The candidate query deliberately
        excludes already-attached sessions, so that orphan could never resolve
        again and had to wait for the 7-day TTL.  Both halves now commit or
        roll back together.

        ``also_resolve`` names further slots of the same thread that waited
        for this very session (a handoff slot beside the launch's own native
        slot); they close in the same transaction.
        """
        import time as _time
        self.con.execute("BEGIN IMMEDIATE")
        try:
            if not self.con.execute(
                    "SELECT 1 FROM sessions WHERE id=?", (sid,)).fetchone():
                self.con.rollback()
                return False
            row = self.con.execute(
                "SELECT MAX(ord) m FROM thread_sessions WHERE thread_id=?",
                (tid,)).fetchone()
            nxt = (row["m"] or 0) + 1
            now = _time.time()
            self.con.execute(
                "INSERT OR IGNORE INTO thread_sessions VALUES (?,?,?,?)",
                (tid, sid, now, nxt))
            self._apply_pending_status(rid, "resolved", sid, now)
            for other in also_resolve or ():
                self._apply_pending_status(other, "resolved", sid, now)
            self.con.execute(
                "UPDATE threads SET updated_at=? WHERE id=?", (now, tid))
            self.con.commit()
            return True
        except Exception:
            self.con.rollback()
            raise

    def thread_members(self, tid: str) -> List[sqlite3.Row]:
        """Member session rows in attach order; silently skips sessions that
        were pruned from the index."""
        return self.q(
            """SELECT s.* FROM thread_sessions t
               JOIN sessions s ON s.id = t.session_id
               WHERE t.thread_id=? ORDER BY t.ord""", (tid,))

    def live_thread_members(self, tid: str) -> List[sqlite3.Row]:
        """Members that may still feed continuity.

        A session that is not an active source (every source vanished, or the
        user explicitly archived it) is retained as history (O2), but it must
        not be compiled into a continuation context, offered as a
        native-resume candidate, or counted as live source health.  Display
        paths keep using `thread_members`, which returns it — marked, not
        hidden.
        """
        return self.q(
            """SELECT s.* FROM thread_sessions t
               JOIN sessions s ON s.id = t.session_id
               WHERE t.thread_id=?
                 AND COALESCE(s.source_state, 'ACTIVE_SOURCE')
                     = 'ACTIVE_SOURCE'
               ORDER BY t.ord""", (tid,))

    def retained_sessions(self, provider: Optional[str] = None) -> List[sqlite3.Row]:
        """Sessions retained because every one of their sources vanished."""
        if provider:
            return self.q(
                "SELECT * FROM sessions WHERE source_state='SOURCE_MISSING'"
                " AND provider=? ORDER BY source_missing_since", (provider,))
        return self.q(
            "SELECT * FROM sessions WHERE source_state='SOURCE_MISSING'"
            " ORDER BY source_missing_since")

    def retained_stats(self) -> Dict[str, Any]:
        """The cost side of O2: how much retained history is being held.

        `bytes` counts event content/tool payload columns only — it is an
        approximation of the retained payload, not of the whole database.
        """
        rows = self.q(
            """SELECT s.provider AS provider,
                      COUNT(DISTINCT s.id) AS sessions,
                      COUNT(e.id) AS events,
                      COALESCE(SUM(COALESCE(LENGTH(e.content), 0)
                                   + COALESCE(LENGTH(e.tool_input), 0)
                                   + COALESCE(LENGTH(e.tool_output), 0)), 0) AS bytes,
                      MIN(s.source_missing_since) AS oldest
               FROM sessions s LEFT JOIN events e ON e.sid = s.id
               WHERE s.source_state='SOURCE_MISSING'
               GROUP BY s.provider ORDER BY sessions DESC""")
        provs = [dict(r) for r in rows]
        return {
            "providers": provs,
            "sessions": sum(p["sessions"] for p in provs),
            "events": sum(p["events"] for p in provs),
            "bytes": sum((p["bytes"] or 0) for p in provs),
            "oldest": min((p["oldest"] for p in provs if p["oldest"]),
                          default=None),
        }

    def mark_canonical_archived(self, sid: str) -> bool:
        """Explicitly fixate a session as ARCHIVED_CANONICAL (O2).

        Only an explicit archive action may set this state: it declares that
        Voyager holds the canonical archival copy of the session's history.
        It is never set automatically (a missing source is SOURCE_MISSING,
        not an archive).  Returns True when the state actually changed.

        O3: the transition is logged to thread_events.  `source_state` keeps
        only the current value, so ACTIVE_SOURCE→ARCHIVED and
        SOURCE_MISSING→ARCHIVED would be unrecoverable otherwise.  A repeat
        archive (ARCHIVED→ARCHIVED) changes nothing and records nothing.
        """
        prev = self.con.execute(
            "SELECT provider, source_state FROM sessions WHERE id=?",
            (sid,)).fetchone()
        if prev is None:
            return False
        prev_state = prev["source_state"] or "ACTIVE_SOURCE"
        if prev_state == "ARCHIVED_CANONICAL":
            return False
        cur = self.con.execute(
            "UPDATE sessions SET source_state='ARCHIVED_CANONICAL',"
            " source_missing_since=NULL WHERE id=?", (sid,))
        if cur.rowcount:
            for t in self.q("SELECT thread_id FROM thread_sessions"
                            " WHERE session_id=?", (sid,)):
                self.thread_event_record(
                    t["thread_id"], "SOURCE_ARCHIVED",
                    provider=prev["provider"], session_id=sid,
                    detail={"from": prev_state}, commit=False)
        self.con.commit()
        return cur.rowcount > 0

    def thread_member_ids(self, tid: str) -> List[str]:
        return [r["session_id"] for r in self.q(
            "SELECT session_id FROM thread_sessions WHERE thread_id=? ORDER BY ord",
            (tid,))]
    
    def thread_member_sessions(self, tid: str) -> List[dict]:
        """Return member sessions as dicts with metadata."""
        rows = self.q(
            """SELECT s.* FROM thread_sessions ts
               JOIN sessions s ON s.id = ts.session_id
               WHERE ts.thread_id=? ORDER BY ts.ord""", (tid,))
        return [dict(r) for r in rows]

    def thread_find_by_members(self, sids: set) -> Optional[str]:
        """Return the active thread whose member set is exactly `sids`."""
        for r in self.q("SELECT id FROM threads WHERE status='active'"):
            if set(self.thread_member_ids(r["id"])) == sids:
                return r["id"]
        return None

    def thread_find_containing(self, sids) -> Optional[str]:
        """Return the active thread that contains ALL of `sids`.

        Containment, not equality: handing off *one* member of a three-member
        WorkThread must still find (and lease) that thread — which is why
        `thread_find_by_members` is not enough here.  A session that sits in
        two active threads resolves to the most recently updated one, so the
        choice is deterministic rather than row-order dependent.
        """
        sids = list(sids)
        if not sids:
            return None
        rows = self.q(
            "SELECT t.id AS id, t.updated_at AS updated_at "
            "FROM threads t JOIN thread_sessions ts ON ts.thread_id = t.id "
            "WHERE t.status='active' AND ts.session_id IN ({0}) "
            "GROUP BY t.id HAVING COUNT(ts.session_id) = ?".format(
                ", ".join("?" * len(sids))),
            tuple(sids) + (len(sids),))
        if not rows:
            return None
        return max(rows, key=lambda r: r["updated_at"] or 0)["id"]

    def thread_list(self, status: str = "active"):
        return self.q(
            """SELECT t.*, COUNT(ts.session_id) members
               FROM threads t LEFT JOIN thread_sessions ts
                 ON ts.thread_id = t.id
               WHERE t.status=?
               GROUP BY t.id ORDER BY t.updated_at DESC""", (status,))

    # -- WorkThread single-writer leases (Phase 2b / D13 / #11) -------------

    def _lease_log(self, event: str, tid: str, holder, pid, token: str) -> None:
        """Append-only audit trail for lease grants, steals and releases."""
        import time as _time
        from datetime import datetime
        line = "{0} | {1} | thread={2} | holder={3} | pid={4} | token={5}\n".format(
            datetime.fromtimestamp(_time.time()).isoformat(timespec="seconds"),
            event, tid, holder, pid, (token or "")[:8])
        try:
            with open(self.db_path.parent / "leases.log", "a",
                      encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass  # the lease itself is the source of truth; audit is best-effort

    def thread_lease_get(self, tid):
        rows = self.q("SELECT * FROM thread_leases WHERE thread_id=?", (tid,))
        return rows[0] if rows else None

    def thread_lease_acquire(self, tid: str, holder: str,
                             native_session_id=None, pid=None,
                             steal: bool = False) -> tuple:
        """Atomically take the single-writer lease on a WorkThread.

        Returns (granted, lease_row): the fresh row on success, the
        blocker's row on refusal, (False, None) when the thread doesn't
        exist. A live lease blocks unless steal=True; an expired one
        (stale heartbeat or dead pid) is taken over. BEGIN IMMEDIATE
        serializes concurrent acquirers on the same index.db — no second
        process can slip through between read and write.
        """
        if not self.q("SELECT 1 FROM threads WHERE id=?", (tid,)):
            return False, None
        import time as _time
        import uuid as _uuid
        try:
            self.con.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            # Could not take the write lock at all: refuse, never race.  A
            # sentinel (rather than None) keeps the caller from dereferencing
            # a missing blocker row and lets it report DB_LOCKED precisely.
            return False, {"holder": None, "pid": None, "heartbeat_at": None,
                           "lease_token": None, "db_locked": True}
        try:
            now = _time.time()
            row = self.thread_lease_get(tid)
            st = lease_state(row, now)
            event = ("acquire" if row is None
                     else "steal" if steal else "takeover-expired")
            if st["held"] and not st["expired"] and not steal:
                # One live writer per WorkThread, including two concurrent
                # requests from the same holder/provider.  A sequential
                # same-provider native-resume transfer still opts in with
                # steal=True; an implicit transfer here let two subprocesses
                # both report success and silently replaced each other's
                # pending attach (R21/I1-I3).
                self.con.execute("COMMIT")
                return False, row
            token = _uuid.uuid4().hex
            self.con.execute(
                """INSERT OR REPLACE INTO thread_leases(
                       thread_id, holder, native_session_id, pid,
                       acquired_at, heartbeat_at, lease_token)
                   VALUES (?,?,?,?,?,?,?)""",
                (tid, holder, native_session_id, pid, now, now, token))
            self.con.execute("COMMIT")
        except Exception:
            try:
                self.con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        self._lease_log(event, tid, holder, pid, token)
        return True, self.thread_lease_get(tid)

    def thread_lease_renew(self, tid: str, token: str) -> bool:
        """Refresh the lease heartbeat; only the token holder may."""
        import time as _time
        cur = self.con.execute(
            "UPDATE thread_leases SET heartbeat_at=? "
            "WHERE thread_id=? AND lease_token=?",
            (_time.time(), tid, token))
        self.con.commit()
        return cur.rowcount > 0

    def thread_lease_release(self, tid: str, token: str,
                             reason: str = "voluntary") -> bool:
        """Give the lease up; only the token holder (or a steal via the
        same row's token) can. Returns False when token doesn't match —
        that caller must use steal semantics instead."""
        row = self.thread_lease_get(tid)
        if row is None or row["lease_token"] != token:
            return False
        self.con.execute(
            "DELETE FROM thread_leases WHERE thread_id=? AND lease_token=?",
            (tid, token))
        self.con.commit()
        self._lease_log("release-" + reason, tid, row["holder"],
                        row["pid"], token)
        return True

    def thread_lease_renew_alive(self) -> int:
        """D13: watch is the heartbeat. Renew every lease whose holder pid
        is still alive; pid-less or dead-pid leases are left to expire on
        their heartbeat, so a crashed agent never holds the thread forever."""
        import time as _time
        now = _time.time()
        renewed = 0
        for row in self.q("SELECT * FROM thread_leases"):
            if row["pid"] and _pid_alive(row["pid"]):
                self.con.execute(
                    "UPDATE thread_leases SET heartbeat_at=? WHERE thread_id=?",
                    (now, row["thread_id"]))
                renewed += 1
        if renewed:
            self.con.commit()
        return renewed

    def thread_lease_active_count(self, now=None) -> int:
        """Live (held, not expired) leases — watch uses this to keep its
        sleep interval well under the heartbeat expiry."""
        import time as _time
        now = _time.time() if now is None else now
        n = 0
        for row in self.q("SELECT * FROM thread_leases"):
            st = lease_state(row, now)
            if st["held"] and not st["expired"]:
                n += 1
        return n

    # -- pending attach records (Automatic Continuity) ---------------------

    PENDING_COLUMNS = ("thread_id", "provider", "native_session_id", "note",
                       "created_at", "repo_root", "cwd", "source_provider",
                       "source_session", "goal", "lease_token",
                       "launch_cmd", "pid", "status", "resolved_at",
                       "resolved_sid")

    # R41/C4 slot model.  ``thread_pending_sessions`` is the source of truth:
    # one row (a slot) per pending intent, keyed (thread_id, provider,
    # native_key), where native_key is the native session id or '' for a
    # provider-level handoff that preallocated none.  Each native session of a
    # provider gets its own slot, so a second window of the same provider can
    # neither overwrite nor close the first one's intent.  ``thread_pending``
    # keeps its legacy (thread_id, provider) primary key and holds ONE
    # representative row per group -- the newest open slot, else the most
    # recently closed slot -- which is exactly the single row every pre-R41
    # reader saw, because a group with one slot has one representative.
    #
    # A rid names a slot as ``"ps:<id>"``; a bare int is the rowid of a
    # ``thread_pending`` row that no slot mirrors (written by a pre-R41 binary
    # or by hand).

    def _pending_slot_id(self, rid) -> Optional[int]:
        if isinstance(rid, str) and rid.startswith("ps:"):
            try:
                return int(rid[3:])
            except ValueError:
                return None
        return None

    def _sync_pending_representative(self, thread_id: str, provider: str) -> None:
        """Mirror a group's representative slot into the legacy table.

        Runs inside the caller's transaction.  A group with no slots is left
        alone: its legacy row is a record no slot knows about.
        """
        open_slots = self.q(
            "SELECT * FROM thread_pending_sessions WHERE thread_id=? AND provider=? "
            "AND COALESCE(status, 'open') = 'open' "
            "ORDER BY created_at DESC, id DESC", (thread_id, provider))
        if open_slots:
            rep = open_slots[0]
        else:
            closed = self.q(
                "SELECT * FROM thread_pending_sessions WHERE thread_id=? AND provider=? "
                "ORDER BY COALESCE(resolved_at, created_at, 0) DESC, id DESC",
                (thread_id, provider))
            if not closed:
                return
            rep = closed[0]
        cols = list(self.PENDING_COLUMNS)
        vals = tuple(rep[c] for c in cols)
        row = self.con.execute(
            "SELECT rowid FROM thread_pending WHERE thread_id=? AND provider=?",
            (thread_id, provider)).fetchone()
        if row:
            self.con.execute(
                "UPDATE thread_pending SET " + ", ".join(f"{c}=?" for c in cols)
                + " WHERE rowid=?", vals + (row[0],))
        else:
            self.con.execute(
                "INSERT INTO thread_pending({0}) VALUES ({1})".format(
                    ", ".join(cols), ", ".join("?" * len(cols))), vals)

    def pending_record(self, thread_id: str, provider: str, **meta) -> None:
        """Record (or refresh) one pending-attach slot.

        The slot is keyed by ``native_session_id`` when the caller knows it, so
        two native sessions of one provider never overwrite each other.  A
        handoff that preallocated no id records a provider-level slot (''), and
        when that launch's own hook later arrives with its native id, that slot
        is narrowed in place rather than duplicated: the same launch, now with
        its id, keeping the handoff's metadata.  Re-recording an open slot
        keeps the values the caller did not pass (a startup hook refreshing the
        native id must not wipe ``source_provider``); they are never taken from
        a *different* slot.  Re-recording a closed slot reopens it fresh.
        """
        import time as _time
        native = meta.get("native_session_id") or None
        key = native or ""
        explicit = {k: v for k, v in meta.items()
                    if k in self.PENDING_COLUMNS and k not in ("thread_id", "provider")}
        explicit["native_session_id"] = native
        slots = self.q(
            "SELECT * FROM thread_pending_sessions WHERE thread_id=? AND provider=?",
            (thread_id, provider))
        slot = next((r for r in slots if r["native_key"] == key), None)
        if slot is None and native:
            slot = next((r for r in slots
                         if r["native_key"] == ""
                         and (r["status"] or "open") == "open"), None)
        vals = {"thread_id": thread_id, "provider": provider,
                "created_at": _time.time(), "status": "open",
                "resolved_at": None, "resolved_sid": None}
        vals.update(explicit)
        if slot is not None and (slot["status"] or "open") == "open":
            for c in self.PENDING_COLUMNS:
                if (c not in explicit
                        and c not in ("thread_id", "provider", "created_at", "status")
                        and slot[c] is not None):
                    vals[c] = slot[c]
        cols = list(self.PENDING_COLUMNS)
        params = tuple(vals.get(c) for c in cols)
        if slot is not None:
            slot_id = slot["id"]
        else:
            # OR IGNORE: a concurrent writer may have created the same slot
            # first.  Never trust lastrowid afterwards (an ignored insert
            # leaves the previous one's) -- read the id back by key.
            self.con.execute(
                "INSERT OR IGNORE INTO thread_pending_sessions(native_key, {0}) "
                "VALUES ({1})".format(", ".join(cols), ", ".join("?" * (len(cols) + 1))),
                (key,) + params)
            slot_id = self.q(
                "SELECT id FROM thread_pending_sessions "
                "WHERE thread_id=? AND provider=? AND native_key=?",
                (thread_id, provider, key))[0]["id"]
        self.con.execute(
            "UPDATE thread_pending_sessions SET "
            + ", ".join(f"{c}=?" for c in cols)
            + " WHERE id=?", params + (slot_id,))
        self._sync_pending_representative(thread_id, provider)
        self.con.commit()

    def pending_open(self, thread_id: str = None, provider: str = None) -> List[sqlite3.Row]:
        """Open (unresolved, not stale) pending-attach slots.

        Every open slot, plus a legacy ``thread_pending`` row that no open slot
        mirrors.
        """
        sql_ps = ("SELECT ('ps:' || id) AS rid, " + ", ".join(self.PENDING_COLUMNS)
                  + " FROM thread_pending_sessions WHERE COALESCE(status, 'open') = 'open'")
        sql_legacy = (
            "SELECT rowid AS rid, * FROM thread_pending "
            "WHERE COALESCE(status, 'open') = 'open' "
            "AND NOT EXISTS (SELECT 1 FROM thread_pending_sessions ps "
            "WHERE ps.thread_id = thread_pending.thread_id "
            "AND ps.provider = thread_pending.provider "
            "AND COALESCE(ps.native_session_id, '') = COALESCE(thread_pending.native_session_id, '') "
            "AND COALESCE(ps.status, 'open') = 'open')")
        extra = ""
        args: list = []
        if thread_id:
            extra += " AND thread_id=?"
            args.append(thread_id)
        if provider:
            extra += " AND provider=?"
            args.append(provider)
        out = list(self.q(sql_ps + extra, tuple(args)))
        out += list(self.q(sql_legacy + extra, tuple(args)))
        out.sort(key=lambda r: (r["created_at"] or 0.0, str(r["rid"])))
        return out

    def pending_get_by_rowid(self, rid) -> Optional[sqlite3.Row]:
        slot_id = self._pending_slot_id(rid)
        if slot_id is not None:
            rows = self.q(
                "SELECT ('ps:' || id) AS rid, " + ", ".join(self.PENDING_COLUMNS)
                + " FROM thread_pending_sessions WHERE id=?", (slot_id,))
            return rows[0] if rows else None
        return self.q("SELECT rowid AS rid, * FROM thread_pending WHERE rowid=?",
                      (rid,))[0]

    def _apply_pending_status(self, rid, status: str, resolved_sid,
                              now: float) -> None:
        """Set a pending slot's status, then re-derive the legacy representative.

        A legacy int rid is a row no slot mirrors; mark it directly, and keep
        any open slot that does share its native id in step so the two cannot
        disagree.
        """
        con = self.con
        slot_id = self._pending_slot_id(rid)
        if slot_id is not None:
            rows = con.execute(
                "SELECT thread_id, provider FROM thread_pending_sessions WHERE id=?",
                (slot_id,)).fetchall()
            con.execute(
                "UPDATE thread_pending_sessions SET status=?, resolved_at=?, "
                "resolved_sid=? WHERE id=?", (status, now, resolved_sid, slot_id))
            for r in rows:
                self._sync_pending_representative(r[0], r[1])
            return
        rows = con.execute(
            "SELECT rowid, thread_id, provider, native_session_id "
            "FROM thread_pending WHERE rowid=?", (rid,)).fetchall()
        if not rows:
            return
        con.execute(
            "UPDATE thread_pending SET status=?, resolved_at=?, resolved_sid=? "
            "WHERE rowid=?", (status, now, resolved_sid, rows[0][0]))
        con.execute(
            "UPDATE thread_pending_sessions SET status=?, resolved_at=?, "
            "resolved_sid=? WHERE thread_id=? AND provider=? "
            "AND native_key=? AND COALESCE(status, 'open') = 'open'",
            (status, now, resolved_sid, rows[0][1], rows[0][2], rows[0][3] or ""))

    def pending_mark(self, rid, status: str, resolved_sid: str = None) -> None:
        import time as _time
        self._apply_pending_status(rid, status, resolved_sid, _time.time())
        self.con.commit()

    def thread_pending_list(self, tid: str) -> List[sqlite3.Row]:
        """Open pending records for display (thread show)."""
        return self.q(
            "SELECT * FROM thread_pending WHERE thread_id=? "
            "AND COALESCE(status, 'open') = 'open' ORDER BY created_at",
            (tid,))

    def thread_pending_clear(self, tid: str, provider: str) -> None:
        self.con.execute(
            "DELETE FROM thread_pending WHERE thread_id=? AND provider=?",
            (tid, provider))
        self.con.execute(
            "DELETE FROM thread_pending_sessions WHERE thread_id=? AND provider=?",
            (tid, provider))
        self.con.commit()

    def attached_to_any_thread(self, sid: str) -> bool:
        return bool(self.q(
            "SELECT 1 FROM thread_sessions WHERE session_id=?", (sid,)))

    def attached_to_thread(self, tid: str, sid: str) -> bool:
        """Is `sid` a member of `tid`?

        This method did not exist, yet `startup.py` called it on the
        already-attached path — so that path raised AttributeError the moment a
        session was genuinely already attached, instead of returning the state
        it was written to return.
        """
        return bool(self.q(
            "SELECT 1 FROM thread_sessions WHERE thread_id=? AND session_id=?",
            (tid, sid)))

    # -- continuity audit log (metadata only, never session content) -------

    def _continuity_log(self, event: str, **meta) -> None:
        """Append an automatic-continuity event to continuity.log.

        Only ids/providers/timestamps are logged — never user content."""
        from datetime import datetime
        meta_s = " ".join("{0}={1}".format(k, v) for k, v in meta.items())
        stamp = datetime.now().isoformat(timespec="seconds")
        try:
            with open(self.db_path.parent / "continuity.log", "a",
                      encoding="utf-8") as f:
                f.write(stamp + " | " + event + " | " + meta_s + "\n")
        except OSError:
            pass

    def pending_mark_open_resolved(self, tid: str, provider: str,
                                  native_session_id: Optional[str] = None) -> None:
        """Mark open pending records for (thread, provider) resolved -- the
        target agent's new session showed up and was attached."""
        import time as _time
        if native_session_id:
            # Caller resolved a specific native session: close the slots that
            # waited for it -- its own, and a provider-level handoff slot this
            # launch satisfies -- never a different native id's slot.
            now = _time.time()
            self.con.execute(
                "UPDATE thread_pending_sessions SET status='resolved', "
                "resolved_at=?, resolved_sid=? "
                "WHERE thread_id=? AND provider=? "
                "AND COALESCE(status, 'open')='open' "
                "AND native_key IN ('', ?)",
                (now, f"{provider}:{native_session_id}", tid, provider,
                 native_session_id))
            self._sync_pending_representative(tid, provider)
            self.con.commit()
            return
        # Prefer the exact preallocated native_session_id recorded on the
        # pending row; a bare `LIKE 'provider%'` subquery without ORDER BY/LIMIT
        # picks an arbitrary (index-first, often OLD) session of the same
        # provider in this thread.  Only close a native slot when a matching
        # session actually exists in the index (otherwise keep it open so a
        # later scan can still resolve it).
        self.con.execute(
            "UPDATE thread_pending_sessions SET status='resolved', resolved_at=?, "
            "resolved_sid=(provider || ':' || native_session_id) "
            "WHERE thread_id=? AND provider=? "
            "AND COALESCE(status, 'open') = 'open' "
            "AND native_key <> '' "
            "AND EXISTS (SELECT 1 FROM thread_sessions ts "
            "            WHERE ts.thread_id = thread_pending_sessions.thread_id "
            "            AND ts.session_id = (thread_pending_sessions.provider || ':' "
            "                                 || thread_pending_sessions.native_session_id))",
            (_time.time(), tid, provider))
        self.con.execute(
            "UPDATE thread_pending_sessions SET status='resolved', resolved_at=?, "
            "resolved_sid=(SELECT session_id FROM thread_sessions "
            "WHERE thread_id=? AND session_id LIKE ? ESCAPE '\\' "
            "ORDER BY rowid DESC LIMIT 1) "
            "WHERE thread_id=? AND provider=? "
            "AND COALESCE(status, 'open') = 'open' "
            "AND native_key = ''",
            (_time.time(), tid,
             provider.replace("%", "").replace("_", "") + ":%", tid, provider))
        self._sync_pending_representative(tid, provider)
        self.con.commit()

    # -- reading -----------------------------------------------------------

    def q(self, sql: str, args: tuple = ()) -> List[sqlite3.Row]:
        return self.con.execute(sql, args).fetchall()

    # -- meta key/value ----------------------------------------------------
    # Small persistent state that must outlive a single Store instance. The
    # startup-continuity cache lives here because callers such as the Claude
    # SessionStart hook construct a fresh Store per invocation, so an
    # in-memory cache on the instance can never be read back.

    def meta_get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        """Read a meta value. Never raises — returns `default` on any error."""
        try:
            rows = self.q("SELECT value FROM meta WHERE key=?", (key,))
        except Exception:
            return default
        return rows[0]["value"] if rows else default

    def meta_set(self, key: str, value: str) -> bool:
        """Write a meta value (upsert). Returns False if it could not be stored.

        Never raises. The return value matters: a silently dropped write would
        make a permanently-broken cache indistinguishable from a cold one.
        """
        try:
            self.con.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            self.con.commit()
        except Exception:
            return False
        return True

    def meta_delete(self, key: str) -> bool:
        """Delete a meta value. Returns False on failure. Never raises."""
        try:
            self.con.execute("DELETE FROM meta WHERE key=?", (key,))
            self.con.commit()
        except Exception:
            return False
        return True

    def sessions(self, provider: Optional[str] = None) -> List[sqlite3.Row]:
        if provider:
            return self.q(
                "SELECT * FROM sessions WHERE provider=? ORDER BY updated_at DESC",
                (provider,),
            )
        return self.q("SELECT * FROM sessions ORDER BY updated_at DESC")

    def session(self, id_or_prefix: str) -> tuple:
        """Resolve a session ref. Returns (row, ambiguous_candidates).

        row is None when nothing matched; ambiguous_candidates is non-empty
        when the ref matched several sessions and the caller should ask the
        user to disambiguate.
        """
        rows = self.q("SELECT * FROM sessions WHERE id=? OR native_id=?", (id_or_prefix, id_or_prefix))
        if len(rows) == 1:
            return rows[0], []
        if len(rows) > 1:
            return None, rows
        esc = id_or_prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        rows = self.q(
            "SELECT * FROM sessions WHERE id LIKE ? ESCAPE '\\' "
            "OR native_id LIKE ? ESCAPE '\\' ORDER BY updated_at DESC",
            (f"{esc}%", f"{esc}%"),
        )
        if len(rows) == 1:
            return rows[0], []
        if len(rows) > 1:
            return None, rows
        return None, []

    def events(self, sid: str) -> List[sqlite3.Row]:
        return self.q("SELECT * FROM events WHERE sid=? ORDER BY seq, id", (sid,))

    #: FTS5's trigram tokenizer builds 3-character windows, so a phrase shorter
    #: than this cannot match anything.  Two-character CJK words ("补丁",
    #: "账本") are what Chinese users type most, and MATCH returns 0 rows with
    #: no error -- which reads as "this word is not in the index".  Below this
    #: length the search takes a LIKE fallback over the *same* event_fts rows.
    TRIGRAM_MIN_CHARS = 3

    def _search_clause(self, f: Dict[str, Any]) -> Tuple[List[str], List[Any]]:
        """Build the filter half of a search: WHERE fragments + bound values.

        Filters narrow *where* to look; they never change what the phrase
        means.  Shared by the FTS path and the short-phrase fallback so the two
        cannot drift into selecting different row sets.
        """
        where: List[str] = []
        args: List[Any] = []

        def _in(column: str, values) -> None:
            values = [v for v in (values or []) if v]
            if values:
                where.append("%s IN (%s)" % (column, ",".join("?" * len(values))))
                args.extend(values)

        _in("s.provider", f.get("providers"))
        if f.get("thread_id"):
            # WorkThread scope: the membership table is authoritative.  An id
            # that matches no membership yields an empty IN set, so the query
            # returns nothing instead of falling back to another thread.
            where.append("s.id IN (SELECT session_id FROM thread_sessions "
                         "WHERE thread_id = ?)")
            args.append(str(f["thread_id"]))
        if f.get("repo"):
            where.append("COALESCE(s.repo_root, s.cwd, '') LIKE ?")
            args.append("%" + str(f["repo"]) + "%")
        if f.get("since") is not None:
            where.append("e.ts >= ?")
            args.append(float(f["since"]))
        if f.get("until") is not None:
            where.append("e.ts <= ?")
            args.append(float(f["until"]))
        _in("e.kind", f.get("kinds"))
        if f.get("tool"):
            where.append("COALESCE(e.tool_name, '') LIKE ?")
            args.append("%" + str(f["tool"]) + "%")
        if f.get("file"):
            where.append("COALESCE(e.file_path, '') LIKE ?")
            args.append("%" + str(f["file"]) + "%")
        if f.get("human_only"):
            where.append("e.origin = 'human'")
        else:
            _in("e.origin", f.get("origins"))
        return where, args

    def _search_short(self, text: str, limit: int, clause: str,
                      fargs: List[Any]) -> List[sqlite3.Row]:
        """Literal-scan fallback for phrases the trigram index cannot see.

        Same source as the FTS path: the ``event_fts.body`` column that
        ``MATCH`` reads, so a row found here would have been found there had
        the phrase been long enough.  The body is what the index stores (it is
        capped at :data:`FTS_BODY_CAP` on write), not a second concatenation of
        the ``events`` columns -- recomputing it would silently search text the
        index never saw.

        Ordering is ``e.ts DESC``, never ``rowid``: rowid follows insertion
        order, so a ``LIMIT`` on it returns the wrong window while looking
        fast.  ``idx_events_ts`` keeps this to a bounded scan.
        """
        # instr() is a literal substring test: no wildcard semantics to escape
        # (`%` in the query is a percent sign, as it is for FTS), and it reuses
        # the same lower() the snippet position needs.  LIKE would need ESCAPE
        # and a second scan of the body.
        n = len(text)
        sql = ("""
        WITH hits AS (
            SELECT e.id AS rid, e.sid AS esid, e.ts AS ets,
                   f.sid AS fsid, f.body AS body,
                   instr(lower(f.body), lower(?)) AS pos
              FROM events e
              JOIN event_fts f ON f.rowid = e.id
              JOIN sessions s ON s.id = e.sid
             WHERE instr(lower(f.body), lower(?)) > 0""" + clause + """
             ORDER BY e.ts DESC
             LIMIT ?
        )
        SELECT s.*, e.kind AS _kind, e.origin AS _origin, e.ts AS _ts,
               e.tool_name AS _tool, e.file_path AS _file,
               h.fsid AS _sid,
               CASE WHEN h.pos > 0
                    THEN '…' || substr(h.body, max(1, h.pos - 24), 24)
                         || '>>>' || substr(h.body, h.pos, ?) || '<<<'
                         || substr(h.body, h.pos + ?, 48) || '…'
                    ELSE '…' || substr(h.body, 1, 120) || '…'
               END AS snippet
          FROM hits h
          JOIN events e ON e.id = h.rid
          JOIN sessions s ON s.id = h.esid
         ORDER BY e.ts DESC
        """)
        # Parameter order follows the SQL text: pos, WHERE, filters, LIMIT,
        # then the two substr() lengths in the outer SELECT.
        return self.q(sql, tuple([text, text] + fargs + [limit, n, n]))

    def search(self, query: str, limit: int = 50,
               filters: Optional[Dict[str, Any]] = None) -> List[sqlite3.Row]:
        """Substring search over every event body, with optional filters.

        The user's text is always passed as ONE quoted FTS5 phrase: queries
        like `pytest -q`, `a:b` or `"unbalanced` are ordinary text to a human
        but operators/syntax errors to FTS5, and this is a substring search,
        not a query language.

        A phrase shorter than :data:`TRIGRAM_MIN_CHARS` cannot be matched by
        the trigram index at all, so it takes the LIKE fallback above instead
        of returning an empty result that looks like "no such word".

        Filters narrow *where* to look; they never change what the phrase means.
        Recognised keys: ``providers``, ``repo``, ``since``, ``until``,
        ``kinds``, ``tool``, ``file``, ``origins``, ``human_only``,
        ``thread_id`` (only sessions attached to that WorkThread; an unknown
        thread matches nothing).
        """
        text = query or ""
        where, fargs = self._search_clause(filters or {})
        clause = (" AND " + " AND ".join(where)) if where else ""

        if 0 < len(text) < self.TRIGRAM_MIN_CHARS:
            return self._search_short(text, limit, clause, fargs)

        phrase = '"' + text.replace('"', '""') + '"'
        return self.q(
            """SELECT s.*, e.kind AS _kind, e.origin AS _origin, e.ts AS _ts,
                      e.tool_name AS _tool, e.file_path AS _file,
                      f.sid AS _sid,
                      snippet(event_fts, 0, '>>>', '<<<', '…', 12) AS snippet
               FROM event_fts f
               JOIN events e ON e.id = f.rowid
               JOIN sessions s ON s.id = f.sid
               WHERE event_fts MATCH ?%s
               ORDER BY rank LIMIT ?""" % clause,
            tuple([phrase] + fargs + [limit]),
        )

    def stats(self) -> Dict[str, Any]:
        out = {"sessions": 0, "events": 0, "by_provider": {}}
        for r in self.q(
            "SELECT provider, COUNT(*) n FROM sessions GROUP BY provider"
        ):
            out["by_provider"][r["provider"]] = r["n"]
            out["sessions"] += r["n"]
        out["events"] = self.q("SELECT COUNT(*) n FROM events")[0]["n"]
        return out

    def close(self) -> None:
        self.con.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def sha256_of(path: Path, limit: int = 4 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read(limit))
    return h.hexdigest()
