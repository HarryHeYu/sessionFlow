# Storage, diagnostics and watcher operations

This is the user-facing contract for the sessionFlow-owned index and the
operational commands around it. It covers four things:

1. where sessionFlow writes its own data;
2. how to inspect index size and space attribution without changing the index;
3. how the background watcher coordinates itself and handles write failures;
4. how to back up, restore and move the index safely.

It does **not** change where provider agents keep their original session
history. Setting `VOYAGER_HOME` or `VOYAGER_DB` moves sessionFlow's application
home and index only. Codex, Claude, Grok, ZCode, Cursor, Kiro, Antigravity and
DSH source directories remain wherever their products put them.

The diagnostics in this document are read-only. They never run `VACUUM`,
`checkpoint`, `prune`, a schema migration, or any operation that reads session
body text for the purpose of reporting size.

## 1. Data directory and index path

### 1.1 Resolution order

Every entry point resolves the index through the same rules, highest priority
first:

| Source | Effect |
|---|---|
| explicit `--db PATH` | wins over both environment variables |
| `VOYAGER_DB` | chooses the index path when no explicit `--db` was passed |
| `VOYAGER_HOME` | chooses the application home, and therefore `<home>/index.db` |
| default | `~/.voyager/index.db`, with `~/.voyager` as the application home |

`--db` is a global option: put it before the subcommand, for example
`voyager --db E:/sessionflow/index.db db storage --json`.

`VOYAGER_HOME` and `VOYAGER_DB` must be absolute paths. Relative environment
values are rejected rather than silently resolving against the current working
directory. A relative explicit `--db` is normalised to an absolute path at the
call boundary so a long-lived process cannot switch databases after `chdir`.
An invalid environment path does not fall back to the default database.
Commands that need to open the index report `DB_PATH_INVALID` with exit status
2 in JSON mode. `db storage` is deliberately diagnostic: it reports the path
metrics as `unavailable` with the same explanation and still exits 0.

`:memory:` is reserved for explicit embedded/test use and is not accepted as an
environment path.

### 1.2 What lives where

- **Application home** (`~/.voyager` by default): bundles, context and other
  sessionFlow-owned files, plus logs and launcher shims where applicable.
- **Index**: `index.db` under the resolved application home unless a different
  path is selected. SQLite side files (`index.db-wal`, `index.db-shm`) live next
  to it.
- **Provider source history**: unchanged. Voyager only reads provider storage;
  it is not the owner of those files.

The path resolver does not resolve symlinks or Windows Junctions. An existing
Junction at `~/.voyager` therefore keeps working: the literal path remains a
supported configuration.

### 1.3 Examples

POSIX shell:

```sh
export VOYAGER_HOME=/data/sessionflow
export VOYAGER_DB=/data/sessionflow/index.db
voyager scan
voyager --db /data/sessionflow/index.db stats --storage --json
```

Windows PowerShell:

```powershell
$env:VOYAGER_HOME = "E:\sessionflow"
$env:VOYAGER_DB   = "E:\sessionflow\index.db"
voyager scan
voyager --db "E:\sessionflow\index.db" db storage --json
```

Set these variables in the environment of every process that uses the index:
the CLI, hooks, integrations, MCP/bridge and the watcher must agree on the same
path. Restart long-running watchers after changing the environment.

To see the effective paths and their provenance, use either:

```sh
voyager stats --storage --json
voyager db storage --json
```

The `paths` section reports `home`, `db`, and any conflicting configuration.
The `source` note on each metric is `explicit`, `VOYAGER_DB`, `VOYAGER_HOME`,
or `default`.

## 2. Read-only storage diagnostics

### 2.1 Commands

```sh
voyager stats --storage [--deep] [--budget-ms N]
voyager db storage [--json] [--deep] [--budget-ms N]
voyager --db PATH db storage --json --deep --budget-ms 5000
```

`--deep` is opt-in. Without it, the command reports basic operational facts.
With it, the command asks SQLite's read-only `dbstat` virtual table to attribute
space by table. `--budget-ms` defaults to 1000 and applies to the deep stage.
A value of `0` is accepted but normally causes the deep stage to stop before
attribution; it is not a request for unlimited work.

### 2.2 Basic report

The basic report includes:

- resolved home and database paths, with source labels;
- index file size, WAL size and SHM size;
- free space on the volume containing the index;
- session and event counts;
- page count, page size, freelist count and journal mode;
- watcher lock status;
- advisory recommendations.

The connection uses SQLite `mode=ro`. A missing database is reported as
`unavailable`, not created. No schema is initialised and no maintenance command
is run.

### 2.3 Deep report

When `--deep` is used and `dbstat` is available, the report adds:

- bytes attributable to each table, ordered largest first;
- FTS shadow-table bytes, aggregated by the `event_fts_` prefix;
- an `estimated` FTS share derived from observed page sizes;
- an `estimated` freelist size derived from freelist pages times page size;
- the largest observed space source;
- a bounded elapsed time in milliseconds.

The deep scan installs a SQLite progress handler so a long `dbstat` scan can be
interrupted between VM steps. It holds no long-lived reader after the call and
does not read session body text.

### 2.4 Status vocabulary

Every metric carries its own status. Do not turn a missing measurement into
zero.

| Status | Meaning |
|---|---|
| `observed` | directly measured or read from SQLite in this call |
| `estimated` | computed from observed values; the note explains the derivation |
| `unavailable` | the information could not be obtained in this environment |
| `unsupported` | the SQLite build or query path does not support this metric |
| `not_checked` | the check was intentionally not run, often because of the time budget |

`recommendations` are advisory only. For example, a large WAL or a freelist
above 20% produces a recommendation to investigate or to run maintenance
manually; diagnostics do not perform that maintenance.

### 2.5 Watcher status is not scan health

The `watcher` metric is a probe of the OS advisory lock next to the resolved
database. `running` means a live process holds the lock. `stopped` means the
lock is absent or can be acquired. `unavailable` means the probe itself failed.

It does not prove that the last scan succeeded, that the provider sources are
healthy, or that the holder is still making progress. Use the watcher process
list and its log for those questions.

## 3. Watcher

### 3.1 Basic behaviour

```sh
voyager watch --interval 300
voyager watch --interval 300 --platform codex,claude
```

`--interval` is in seconds and defaults to 300. Values below 10 are raised to
10. While a thread lease is active, the sleep between cycles is shortened to
at most 30 seconds so holder leases do not expire between scans.

`Ctrl+C` is handled by the watch loop: it prints `watch stopped` and releases
the lock before exiting.

### 3.2 One watcher per database

The watcher creates an OS advisory lock file next to the **resolved database**,
named `<index>.watch.lock`. The lock belongs to the database, not to
`VOYAGER_HOME`:

- two homes pointing at the same database contend for the same lock;
- one home pointing at two databases can run two independent watchers;
- a second watcher for the same database exits with status 1 and prints
  `watch already running` plus the lock path and holder details;
- the OS releases the lock when the process dies, so a stale PID or PID reuse
  cannot keep a dead watcher's lock alive.

The lock file contains process metadata after a sentinel byte. Do not edit it.
The storage diagnostics probe acquires and releases the lock immediately; it
does not replace a running watcher.

### 3.3 Failure backoff

A failed scan cycle increments a failure counter and sleeps with bounded
exponential backoff. The base is `max(10, --interval)` seconds, the exponent is
capped at 6, and the delay is capped at 3600 seconds. A successful cycle resets
the counter. This prevents a transient provider or SQLite failure from turning
into a tight retry loop.

### 3.4 Disk-full semantics

If the index volume fills, SQLite failures are mapped to the stable error code
`DB_FULL` with exit status 1 in JSON mode. The message states that no partial
transaction was committed. Existing events, FTS rows and source fingerprints
are retained, so the fix is to free space and rescan rather than rebuild the
index from scratch.

While `voyager watch` is running, a failed cycle follows the backoff path and
will retry. Use `voyager db storage` to check the database volume and WAL size
before doing any manual maintenance.

## 4. Backup, restore and migration

### 4.1 Backup

```sh
voyager db backup [--output-dir PATH] [--json]
voyager --db PATH db backup --output-dir E:/sessionflow/backups --json
```

The backup uses SQLite's online backup API, not a file copy. This matters
because the index is in WAL mode: committed state may still live in
`index.db-wal`, and a plain copy can capture a stale or torn database.

The sequence is:

1. snapshot to a temporary destination;
2. verify the snapshot with `PRAGMA integrity_check` and table counts;
3. atomically rename it into place;
4. write metadata containing the source path, size, SHA-256, integrity verdict
   and table counts.

A failed attempt removes the temporary file. The source database is not
deleted, truncated or modified as part of backup.

### 4.2 Related maintenance commands

```sh
voyager db check [--json]                 # read-only integrity diagnosis
voyager db repair [--json]                # plan only
voyager db repair --apply [--json]        # apply safe derived repairs
voyager db compact [--json]               # explicit VACUUM
```

`db repair` plans by default. `--apply` authorises only deterministic rebuilds
of derived data, currently the FTS index. It does not repair critical integrity
findings automatically and never runs `VACUUM`. `db compact` is the separate,
explicit maintenance command and needs enough free space to work.

### 4.3 Moving the application home or index

There is no automatic migration command. Use a backup and an explicit
verification step:

1. Stop all writers for the index: the watcher, hook-driven CLI processes, MCP
   bridge calls and any other sessionFlow process using that database.
2. Create a backup with `voyager db backup --output-dir <destination>`.
3. Configure `VOYAGER_HOME` and/or `VOYAGER_DB` for the new location, or pass
   the new path with `--db`.
4. Restore the verified backup into an empty target directory. Do not move or
   overwrite an active `index.db`, `index.db-wal` or `index.db-shm` while any
   process can still open it.
5. Verify with `voyager db check`, `voyager db storage`, `voyager list` and a
   representative `voyager search`.
6. Keep the original files until the new path has been verified.

To roll back, point the environment or `--db` back at the original database,
or restore the backup into another empty target. Do not treat a backup file as
disposable until the new installation has been checked.

## 5. Limited Codex append-only diff write (P2-B)

### 5.1 What it is

P2-B is an opt-in write-path optimisation for Codex sessions. It does not
change discovery, parsing, the database schema, the MCP tool surface, or any
other provider.

```sh
VOYAGER_INCREMENTAL_CODEX=1 voyager scan
```

The accepted truthy values are `1`, `true`, `yes` and `on`, case-insensitive.
The feature is **off by default**. There is no CLI flag; set the variable in
the environment of the process that performs the scan or runs the watcher, and
restart long-running watchers after changing it.

### 5.2 What the fast path does

The adapter still parses the full source session. The fast path only changes
the write:

- It compares every parsed event's `(sid, seq)` and digest against the stored
  representation, including the same truncation rules used by the full write
  path.
- Existing events with matching identity are left untouched.
- New events are appended with their FTS rows, and the session metadata and
  source rows are updated from the fully parsed bundle.
- Source fingerprints are the pre-read snapshot, so a provider that appends
  during the scan is retried on the next cycle instead of being recorded as
  unchanged.
- No table or column is added. Evidence references to historical events remain
  valid because historical rows are not rewritten or renumbered.

### 5.3 When it falls back

The fast path returns `False` and the scanner performs the normal full
`replace_session` transaction if any of these conditions appears:

- the session is missing or not in `ACTIVE_SOURCE`;
- a historical event digest changed;
- a sequence number is missing or duplicated;
- the diff produced no events;
- any write step fails.

The fallback is intentional: correctness and evidence identity take priority
over avoiding a rebuild. This is limited adoption of a research result, not a
general promise that incremental indexing is enabled for all providers or that
every corpus will scan faster.

## 6. Verification boundary

These commands and behaviours are covered by unit, integration and isolated
runtime tests. Real user databases and real session bodies were not used for
this work. The real-model task-effect level (L3) is not verified, and nothing
in this document should be read as an L3 claim.
