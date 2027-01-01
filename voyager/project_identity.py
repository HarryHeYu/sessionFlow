"""Persistent project identity decoupled from directory location (R41 Phase H / P5).

Why this module exists:
WorkThread discovery historically matched ``threads.repo_root`` by string path
alone. Moving or renaming a project directory kept every event, checkpoint and
receiver frontier intact under the same ``thread_id`` yet made the thread
undiscoverable from its new path — while plain string-path aliases in the other
direction leak an old project's context to whatever new project later occupies
its vacated directory.

Design (see R41 ``project-identity-method-decision.md``):
* ``projects.id`` is a random token (``prj_<hex>``), never a path or content hash.
* State lives exclusively inside sessionFlow's own SQLite index. Nothing is ever
  written into a user's project directory, ``.git`` metadata or git refs.
* Resolution tiers, strictest first:
  1. ``path_key`` alias ONLY when its recorded inode still matches the directory
     currently occupying that path (protects against old-path takeover, D15).
  2. Tier-A working-tree / project-root ``(st_dev, st_ino)`` anchor (follows
     symlinks/Junctions, so a Junction and its target naturally agree). A clone
     or ``copytree`` copy or linked worktree has a different directory inode and
     is NEVER merged by this tier.
  3. Tier-B Git cross-volume move: matching ``root_commit`` (+ consistent
     ``remote`` when both known) AND a single candidate project whose previously
     recorded paths are no longer occupied by that same inode.
  4. Tier-C non-Git cross-volume: a matching structure fingerprint that survives
     at no known old location yields ``needs_confirmation`` ONLY. Startup never
     injects old context for an unconfirmed Tier-C match; the user confirms via
     :func:`confirm_relocation` / :func:`bind_project_path` or ``voyager project``.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

SCHEMA_VERSION = 2
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# -- default project thread (experimental, off by default) --------------------
#
# A WorkThread used to come only from an explicit command, so a project the
# user simply opened an agent in never had one and continuity never started
# there (the real index held five WorkThreads, all test repos).  With the
# user's authorization a project gets ONE default thread, created by the first
# session that starts in it.  Per project the state is
#
#     absent --create--> active(T) --archive--> retired(T)
#                        ^                                  |
#                        +---------- explicit on -----------+
#
# and these hold over every reachable state:
#   I1 at most one ACTIVE default thread per project (the partial unique index
#      below is the token: the thread row and the dedup record are one insert)
#   I2 an explicit thread always wins; explicit-vs-explicit stays AMBIGUOUS
#   I3 never across projects (scope is the verified project identity)
#   I4 a retired default thread is never re-created without an explicit "on"
#   I5 nothing is created without authorization (global or per-project)
#   I6 creating it adopts no earlier session: history is retrievable, not context
#   I7 off by default

THREAD_ORIGIN_EXPLICIT = "explicit"
THREAD_ORIGIN_PROJECT = "project"
GLOBAL_AUTO_THREAD_KEY = "auto_project_thread"
DEFAULT_THREAD_TITLE_SUFFIX = " (default project thread)"

#: A provider's own state directory.  An agent started here is usually working
#: on something else: a Codex ChatGPT Project, for one, hands the hook a cwd
#: under ``.codex/.chatgpt-projects/``, never the user's project folder.
_PROVIDER_STATE_DIR_NAMES = frozenset((
    ".codex", ".gemini", ".claude", ".antigravity", ".zcode", ".dsh", ".cursor",
    ".kiro", ".grok", ".opencode",
))

#: Directory names an agent is routinely started in that are not a project:
#: provider state, OS/installer directories, temp trees.
_NON_PROJECT_DIR_NAMES = _PROVIDER_STATE_DIR_NAMES | frozenset((
    "appdata", "windowsapps", "program files", "program files (x86)",
    "$recycle.bin", "system volume information",
))

#: Shared directories that must never be pinned to a single project by an
#: explicit `project bind` / `project confirm`.  A per-workspace leaf under
#: these roots is fine; the root itself serves unrelated projects (R43/C2).
_SHARED_BIND_ROOT_NAMES = _PROVIDER_STATE_DIR_NAMES | frozenset((
    ".workbuddy-ai", "chatgpt-projects",
))


def _normalized_path_parts(value: str) -> List[str]:
    """Split on both separators so Windows- and POSIX-shaped paths classify alike."""
    return [x for x in str(value).replace("\\", "/").split("/") if x]


def _path_same_or_under(path_norm: str, root_norm: str) -> bool:
    """Compare two normalized paths regardless of platform separator."""
    a = path_norm.replace("\\", "/").rstrip("/")
    b = root_norm.replace("\\", "/").rstrip("/")
    if not b:
        return a.startswith("/")
    return a == b or a.startswith(b + "/")


def _strip_toml_comment(line: str) -> str:
    """Drop a ``#`` comment that is outside a basic or literal string."""
    quote = None
    escaped = False
    for i, ch in enumerate(line):
        if quote == '"':
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                quote = None
        elif quote == "'":
            if ch == "'":
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "#":
            return line[:i]
    return line


def _decode_toml_basic_string(token: str) -> Optional[str]:
    """Decode one single-line TOML basic string (quotes included)."""
    if len(token) < 2 or token[0] != '"' or token[-1] != '"':
        return None
    body = token[1:-1]
    out = []
    i = 0
    simple = {"b": "\b", "t": "\t", "n": "\n", "f": "\f",
              "r": "\r", '"': '"', "\\": "\\"}
    while i < len(body):
        ch = body[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= len(body):
            return None
        esc = body[i]
        i += 1
        if esc in simple:
            out.append(simple[esc])
            continue
        if esc in ("u", "U"):
            width = 4 if esc == "u" else 8
            digits = body[i:i + width]
            if len(digits) != width:
                return None
            try:
                code = int(digits, 16)
            except ValueError:
                return None
            if code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
                return None
            out.append(chr(code))
            i += width
            continue
        return None
    return "".join(out)


def _parse_toml_string_value(value: str) -> Optional[str]:
    """Parse one quoted TOML string value (trailing comment allowed)."""
    value = value.strip()
    if not value:
        return None
    if value.startswith('"'):
        i = 1
        escaped = False
        while i < len(value):
            ch = value[i]
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                token = value[:i + 1]
                rest = value[i + 1:].strip()
                if rest and not rest.startswith("#"):
                    return None
                return _decode_toml_basic_string(token)
            i += 1
        return None
    if value.startswith("'"):
        end = value.find("'", 1)
        if end < 0:
            return None
        rest = value[end + 1:].strip()
        if rest and not rest.startswith("#"):
            return None
        return value[1:end]
    return None


def _read_projectless_workspace_root(text: str) -> Optional[str]:
    """Minimal fallback for ``[desktop].projectlessWorkspaceRoot`` (Python 3.10).

    The core install has no TOML dependency, so a full parser is not available
    before 3.11.  Codex Desktop writes this single quoted string under
    ``[desktop]``; parse only that key and leave every other table untouched.
    Basic/literal strings, common TOML escapes and trailing comments are
    handled so a valid config never silently disables the shared-root guard.
    """
    section = ""
    for raw_line in text.splitlines():
        line = _strip_toml_comment(raw_line).strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key_name = key.strip()
        if not ((section == "desktop" and key_name == "projectlessWorkspaceRoot")
                or (section == "" and key_name == "desktop.projectlessWorkspaceRoot")):
            continue
        return _parse_toml_string_value(value)
    return None


def codex_desktop_workspace_root(home: Optional[Path] = None) -> Optional[Path]:
    """Read ``[desktop].projectlessWorkspaceRoot`` from ``~/.codex/config.toml``.

    Strictly read-only. Returns None when the config is absent or malformed.
    The Desktop app uses this root for projectless chats, so binding the root
    itself would hand every unrelated chat one project's context.
    """
    try:
        import tomllib
    except ImportError:  # pragma: no cover - Python < 3.11
        try:
            import tomli as tomllib  # type: ignore[no-redef]
        except ImportError:
            tomllib = None  # type: ignore[assignment]
    cfg = (home or Path.home()) / ".codex" / "config.toml"
    try:
        text = cfg.read_text(encoding="utf-8")
        if tomllib is not None:
            data = tomllib.loads(text)
            val = (data.get("desktop") or {}).get("projectlessWorkspaceRoot")
        else:
            val = _read_projectless_workspace_root(text)
        if isinstance(val, str) and val.strip():
            return Path(val).expanduser().absolute()
    except Exception:
        return None
    return None


def validate_bindable_path(path: str, *, home: Optional[Path] = None) -> None:
    """Reject binding a shared provider directory to one project (R43/C2).

    Codex Desktop hands hooks a cwd under either
    ``~/.codex/.chatgpt-projects/g-p-<id>`` (a ChatGPT Project) or
    ``[desktop].projectlessWorkspaceRoot/<date>/<chat>`` (projectless chat).
    Those specific leaves are stable and unique and may be bound to the project
    they belong to.  Their shared parents are used by unrelated projects and
    must never be pinned to one.
    """
    raw = str(path or "")
    if not raw.strip():
        raise ValueError("directory_not_anchored")
    p = Path(raw).expanduser().absolute()
    norm = os.path.normcase(os.path.realpath(str(p)))
    parts = _normalized_path_parts(norm)
    lowered = [x.lower() for x in parts]
    if not parts or (len(parts) == 1 and lowered[0].endswith(":")):
        raise ValueError("shared_provider_directory: filesystem root cannot be bound")
    if lowered[-1] in _SHARED_BIND_ROOT_NAMES:
        raise ValueError(
            "shared_provider_directory: %s is a shared provider state directory; "
            "bind the specific workspace directory instead" % raw)
    for marker in _PROVIDER_STATE_DIR_NAMES:
        if marker in lowered:
            idx = lowered.index(marker)
            if len(lowered) - idx <= 2:
                raise ValueError(
                    "shared_provider_directory: %s is a shared provider container; "
                    "bind a specific workspace leaf (e.g. "
                    ".codex/.chatgpt-projects/g-p-*)" % raw)
            break
    root = codex_desktop_workspace_root(home)
    if root is not None:
        try:
            rn = os.path.normcase(os.path.realpath(str(root)))
        except OSError:
            rn = os.path.normcase(str(root))
        if _path_same_or_under(rn, norm):
            raise ValueError(
                "shared_provider_directory: %s is Codex Desktop's shared workspace "
                "root; bind a specific chat workspace directory under it" % raw)


# ---------------------------------------------------------------------------
# Schema (additive, idempotent)
# ---------------------------------------------------------------------------

def _conn(target: Any) -> sqlite3.Connection:
    return target.con if hasattr(target, "con") else target


def _i64(v: Any) -> Optional[int]:
    """Normalize unsigned 64-bit filesystem ids (Windows NTFS st_ino) to int64.

    NTFS file reference numbers set bits above 2^63; binding them raw to SQLite
    INTEGER raises ``OverflowError``. Always bind/compare through this helper.
    """
    if v is None:
        return None
    n = int(v) & 0xFFFFFFFFFFFFFFFF
    return n - (1 << 64) if n >= (1 << 63) else n


def init_project_schema(target: Any, *, commit: bool = True) -> None:
    """Create ``projects``, ``project_aliases`` and ``threads.project_id``."""
    con = _conn(target)
    con.execute(
        "CREATE TABLE IF NOT EXISTS projects ("
        "id TEXT PRIMARY KEY, display_name TEXT, is_git INTEGER, "
        "created_at REAL, updated_at REAL, last_known_path TEXT, "
        "auto_thread INTEGER)")   # NULL follow global / 1 on / 0 off
    if "auto_thread" not in [r[1] for r in con.execute("PRAGMA table_info(projects)")]:
        con.execute("ALTER TABLE projects ADD COLUMN auto_thread INTEGER")
    con.execute(
        "CREATE TABLE IF NOT EXISTS project_aliases ("
        "project_id TEXT NOT NULL, path TEXT NOT NULL, path_key TEXT NOT NULL, "
        "active INTEGER NOT NULL DEFAULT 1, dev INTEGER, ino INTEGER, "
        "root_commit TEXT, remote TEXT, fp_hash TEXT, bound_by TEXT, "
        "bound_thread_id TEXT, "
        "created_at REAL, last_verified_at REAL, "
        "UNIQUE(project_id, path_key))")
    if "bound_thread_id" not in [r[1] for r in con.execute("PRAGMA table_info(project_aliases)")]:
        con.execute("ALTER TABLE project_aliases ADD COLUMN bound_thread_id TEXT")
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_aliases_lookup "
        "ON project_aliases(path_key, active)")
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_aliases_inode "
        "ON project_aliases(dev, ino)")
    cols = [r[1] for r in con.execute("PRAGMA table_info(threads)")]
    if cols and "project_id" not in cols:
        con.execute("ALTER TABLE threads ADD COLUMN project_id TEXT")
    if cols and "origin" not in cols:
        # NULL never appears: legacy rows read 'explicit' through the default.
        con.execute("ALTER TABLE threads ADD COLUMN origin TEXT "
                    "NOT NULL DEFAULT 'explicit'")
    # I1: one ACTIVE default thread per project.  The thread row is its own
    # dedup record, so two sessions starting at once cannot both succeed.
    con.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_threads_project_default_active "
        "ON threads(project_id) WHERE origin='project' AND status='active'")
    # Schema stamp.  Written only when it is missing or different: this runs
    # on every open, and an unconditional upsert takes the write lock even when
    # it changes nothing -- which made every open, reads included, fail while
    # another process (scan, prune, handoff) held the lock.
    stamp = con.execute(
        "SELECT value FROM meta WHERE key='project_identity_schema_version'").fetchone()
    if stamp is None or stamp[0] != str(SCHEMA_VERSION):
        con.execute(
            "INSERT INTO meta(key, value) VALUES('project_identity_schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(SCHEMA_VERSION),))
    if commit:
        con.commit()


# ---------------------------------------------------------------------------
# Filesystem / Git read-only anchors
# ---------------------------------------------------------------------------

_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def norm_key(path: str) -> str:
    """Canonical lookup key for a path (realpath + abspath + normcase).

    Windows-origin spellings (drive letters, backslash separators) map to one
    lower-cased forward-slash key on every host, so ``E:/code/x`` and
    ``e:\\code\\x`` agree even when the index is read on Linux or macOS.

    POSIX paths keep their exact case and their literal backslash bytes: a
    directory named ``weird\\name`` is never merged with ``weird/name``, and
    two case-differing POSIX directories stay two projects. Query surfaces
    (project discovery, ``voyager_list``) additionally fall back to a
    case-insensitive key comparison so a case-variant repo alias still finds
    the project without merging persisted identity.
    """
    text = str(path)
    if os.name != "nt":
        if _WIN_DRIVE_RE.match(text):
            # Windows-origin spelling: the POSIX filesystem cannot hold it.
            return text.replace("\\", "/").lower()
        if "\\" in text and not os.path.exists(text):
            # Backslash separators on a POSIX host: Windows alias spelling of
            # a POSIX path (e.g. "\\home\\u\\proj" for /home/u/proj).
            return os.path.normcase(os.path.abspath(os.path.realpath(
                text.replace("\\", "/"))))
    return os.path.normcase(os.path.abspath(os.path.realpath(text)))


def path_fingerprint(path: Path, max_entries: int = 200) -> Optional[str]:
    """Deterministic relative-name + size fingerprint for non-Git directories.

    Used ONLY to propose candidates for user confirmation, never as an identity
    key by itself. Read-only, bounded to ``max_entries`` entries.
    """
    try:
        root = Path(path)
        if not root.is_dir():
            return None
        # An empty directory has no identity content: every empty folder
        # shares one hash, so each would propose itself as the relocation of
        # any other.  It gets no fingerprint until it holds something (the
        # anchor is refreshed on the next visit).
        with os.scandir(root) as it:
            if not any(it):
                return None
        entries: List[List[Any]] = []
        for dirpath, dirnames, filenames in os.walk(str(root)):
            dirnames[:] = sorted(d for d in dirnames
                                 if d not in (".git", ".voyager", "__pycache__"))
            rel_dir = os.path.relpath(dirpath, str(root))
            rel_prefix = "" if rel_dir == "." else rel_dir.replace("\\", "/") + "/"
            for name in dirnames:
                entries.append([rel_prefix + name + "/", None])
                if len(entries) >= max_entries:
                    break
            if len(entries) >= max_entries:
                break
            for name in sorted(filenames):
                try:
                    size = os.path.getsize(os.path.join(dirpath, name))
                except OSError:
                    size = -1
                entries.append([rel_prefix + name, size])
                if len(entries) >= max_entries:
                    break
            if len(entries) >= max_entries:
                break
        entries.sort(key=lambda x: x[0])
        blob = json.dumps(entries, ensure_ascii=True).encode("utf-8")
        return hashlib.sha256(blob).hexdigest()
    except Exception:
        return None


def _git_out(args: List[str], cwd: str) -> Optional[str]:
    try:
        env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1")
        r = subprocess.run(["git", "-C", cwd, *args], cwd=cwd, env=env,
                           capture_output=True, text=True, timeout=4,
                           creationflags=_NO_WINDOW)
        if r.returncode != 0:
            return None
        return r.stdout.strip() or None
    except Exception:
        return None


def _norm_remote(remote: Optional[str]) -> Optional[str]:
    if not remote:
        return None
    s = remote.strip().lower()
    if s.endswith("/"):
        s = s[:-1]
    if s.endswith(".git"):
        s = s[:-4]
    return s or None


def collect_anchors(path: str) -> Dict[str, Any]:
    """Collect read-only anchors for ``path`` (project root for Git toplevel)."""
    raw = str(path)
    cwd_exists = os.path.isdir(raw)
    top = _git_out(["rev-parse", "--show-toplevel"], raw) if cwd_exists else None
    is_git = bool(top)
    root_path = top if is_git else raw
    root_key = norm_key(root_path)
    try:
        if not cwd_exists:
            # A file or a path that is not there is not a project directory:
            # stat() succeeds on a regular file, so checking ino alone would
            # anchor it and let a project be created for it (R41.1 E6).
            raise OSError("not a directory")
        st = os.stat(root_path)
        dev, ino, exists = _i64(st.st_dev), _i64(st.st_ino), True
    except OSError:
        dev, ino, exists = None, None, False
    root_commit = None
    remote = None
    fp_hash = None
    if is_git and top:
        rc_out = _git_out(["rev-list", "--max-parents=0", "HEAD"], top)
        if rc_out:
            root_commit = "|".join(sorted(x.strip() for x in rc_out.splitlines()
                                          if x.strip()))
        remote = _norm_remote(_git_out(["config", "--get", "remote.origin.url"], top))
    elif exists:
        fp_hash = path_fingerprint(Path(root_path))
    return {
        "path_key": root_key,
        "input_path_key": norm_key(raw),
        "root_path": root_path,
        "real_path": os.path.realpath(raw),
        "dev": dev,
        "ino": ino,
        "exists": exists,
        "is_dir": cwd_exists,
        "is_git": is_git,
        "git_toplevel": top,
        "root_commit": root_commit,
        "remote": remote,
        "fp_hash": fp_hash,
    }


# ---------------------------------------------------------------------------
# Internal SQL helpers
# ---------------------------------------------------------------------------

def _new_project_id() -> str:
    return "prj_" + uuid.uuid4().hex[:16]


def _upsert_alias_con(con: sqlite3.Connection, project_id: str,
                      anchors: Dict[str, Any], *, bound_by: str,
                      touch_git_fields: bool = True,
                      bound_thread_id: Optional[str] = None) -> None:
    now = time.time()
    con.execute(
        "INSERT INTO project_aliases("
        "project_id, path, path_key, active, dev, ino, root_commit, remote, "
        "fp_hash, bound_by, bound_thread_id, created_at, last_verified_at) "
        "VALUES(?,?,?,1,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(project_id, path_key) DO UPDATE SET "
        "active=1, dev=excluded.dev, ino=excluded.ino, "
        "root_commit=COALESCE(excluded.root_commit, project_aliases.root_commit), "
        "remote=COALESCE(excluded.remote, project_aliases.remote), "
        "fp_hash=COALESCE(excluded.fp_hash, project_aliases.fp_hash), "
        "bound_thread_id=COALESCE(excluded.bound_thread_id, project_aliases.bound_thread_id), "
        "last_verified_at=excluded.last_verified_at",
        (project_id, anchors["root_path"], anchors["path_key"], anchors["dev"],
         anchors["ino"], anchors["root_commit"], anchors["remote"],
         anchors["fp_hash"], bound_by, bound_thread_id, now, now))
    con.execute(
        "UPDATE projects SET last_known_path=?, updated_at=? WHERE id=?",
        (anchors["root_path"], now, project_id))


def _project_still_present(store: Any, project_id: str) -> bool:
    """True if a recorded alias path still exists AND still belongs to this project."""
    try:
        rows = store.q("SELECT path, ino FROM project_aliases WHERE project_id=?",
                       (project_id,))
    except Exception:
        return False
    for r in rows:
        p = r["path"]
        if not p or not os.path.exists(p):
            continue
        ino = r["ino"]
        if ino is not None:
            try:
                if _i64(os.stat(p).st_ino) == _i64(ino):
                    return True
                continue  # path occupied by a different inode (new project)
            except OSError:
                continue
        return True  # no inode recorded: conservative existence check
    return False


def project_path_still_matches(store: Any, project_id: str,
                              recorded_path: str) -> bool:
    """Whether ``recorded_path`` is still occupied by ``project_id`` (anti-D15)."""
    try:
        rows = store.q(
            "SELECT ino FROM project_aliases WHERE project_id=? AND path_key=?",
            (project_id, norm_key(recorded_path)))
    except Exception:
        return True
    if not rows:
        return True
    try:
        cur_ino = _i64(os.stat(recorded_path).st_ino)
    except OSError:
        return False
    for r in rows:
        if r["ino"] is None or _i64(r["ino"]) == cur_ino:
            return True
    return False


def _try_auto_alias(store: Any, project_id: str, anchors: Dict[str, Any],
                    *, bound_thread_id: Optional[str] = None) -> bool:
    """Record ``anchors`` as another location of ``project_id``. Never raises."""
    try:
        _upsert_alias_con(store.con, project_id, anchors, bound_by="auto-anchor",
                          bound_thread_id=bound_thread_id)
        store.con.commit()
        return True
    except Exception:
        try:
            store.con.rollback()
        except Exception:
            pass
        return False


def _project_thread_pin(con: sqlite3.Connection, project_id: str) -> Optional[str]:
    """The project's single active thread pin, or None when absent/conflicting."""
    try:
        rows = con.execute(
            "SELECT DISTINCT bound_thread_id FROM project_aliases "
            "WHERE project_id=? AND active=1 AND bound_thread_id IS NOT NULL",
            (project_id,)).fetchall()
    except Exception:
        return None
    vals = {r[0] for r in rows if r[0]}
    return next(iter(vals)) if len(vals) == 1 else None


def _claim_absent_project(store: Any, project_id: str,
                          anchors: Dict[str, Any], *,
                          bound_thread_id: Optional[str] = None) -> bool:
    """Bind a project whose recorded locations are all gone to ``anchors``.

    The absence test is repeated under the write lock, so of two directories
    first resolved at the same moment only one can take the project. Returns
    False, changing nothing, when the project turned out to be present.
    """
    con = store.con
    own = not con.in_transaction
    try:
        if own:
            con.execute("BEGIN IMMEDIATE")
        try:
            if _project_still_present(store, project_id):
                if own:
                    con.rollback()
                return False
            _upsert_alias_con(con, project_id, anchors, bound_by="auto-anchor",
                              bound_thread_id=bound_thread_id)
            if own:
                con.commit()
            return True
        except Exception:
            if own:
                con.rollback()
            raise
    except Exception:
        return False


def claim_legacy_thread(store: Any, tid: str, recorded_repo_root: Optional[str],
                        request_root: Optional[str]) -> Optional[str]:
    """Anchor a WorkThread that predates project identity, at its own location.

    Such a thread has no filesystem anchor, so nothing could find it again
    after a move. It is claimed the first time a startup lands on exactly the
    directory the thread recorded -- the evidence the path-only match already
    accepted, now written down. A suffix match from a parent or child directory
    is not that evidence and claims nothing. Never raises.
    """
    if not recorded_repo_root or not request_root:
        return None
    if norm_key(recorded_repo_root) != norm_key(request_root):
        return None
    if not os.path.isdir(recorded_repo_root):
        return None
    con = store.con
    try:
        con.execute("SAVEPOINT r41_legacy_claim")
        try:
            pid = anchor_thread_creation(con, tid, recorded_repo_root)
            con.execute("RELEASE SAVEPOINT r41_legacy_claim")
        except Exception:
            con.execute("ROLLBACK TO SAVEPOINT r41_legacy_claim")
            con.execute("RELEASE SAVEPOINT r41_legacy_claim")
            return None
        con.commit()
        return pid
    except Exception:
        return None


def _inode_anchor_confirms(anchors: Dict[str, Any], *, path: Optional[str],
                           dev: Optional[int], ino: Optional[int],
                           root_commit: Optional[str],
                           fp_hash: Optional[str],
                           bound_by: Optional[str] = None) -> bool:
    """Whether an inode-matching alias still explains ``anchors``.

    Filesystems reuse inode numbers after deletion (ext4/tmpfs reuse them
    immediately), so a live ``(dev, ino)`` match alone must not let a new
    directory inherit a deleted project's identity.  Accept when the recorded
    path still resolves to the same inode (Junction / case alias), when the
    user explicitly bound/confirmed the location, or when content evidence
    agrees: the same Git root commit for repositories, or the same non-empty
    structure fingerprint for plain directories.  An empty auto-anchored
    directory has no fingerprint, so its old inode can never justify adopting
    a different empty directory as a relocation.
    """
    if path:
        try:
            st = os.stat(path)
        except OSError:
            st = None
        if st is not None and os.path.isdir(path):
            same_ino = _i64(st.st_ino) == _i64(ino)
            same_dev = dev is None or _i64(st.st_dev) == _i64(dev)
            if same_ino and same_dev:
                return True
    if bound_by in ("explicit", "confirmed"):
        return True
    if anchors.get("is_git") or root_commit:
        return bool(anchors.get("root_commit") and root_commit
                    and anchors["root_commit"] == root_commit)
    return bool(anchors.get("fp_hash") and fp_hash
                and anchors["fp_hash"] == fp_hash)


def _project_ids_owning_inode(con: sqlite3.Connection,
                              anchors: Dict[str, Any]) -> List[str]:
    """Projects already anchored to this directory's inode.

    Only meaningful while the caller holds the write lock (it is about to
    create a project if the list is empty): otherwise two first-time writers
    could each create one, and the directory would be ambiguous forever after.
    An inode that only collides because the filesystem reused it is rejected
    by :func:`_inode_anchor_confirms`.
    """
    if anchors["ino"] is None:
        return []
    rows = con.execute(
        "SELECT project_id, path, dev, ino, root_commit, fp_hash, bound_by "
        "FROM project_aliases WHERE active=1 AND dev=? AND ino=?",
        (anchors["dev"], anchors["ino"])).fetchall()
    owners = set()
    for r in rows:
        if _inode_anchor_confirms(
                anchors, path=r[1], dev=r[2], ino=r[3],
                root_commit=r[4], fp_hash=r[5], bound_by=r[6]):
            owners.add(r[0])
    return sorted(owners)


def anchor_thread_creation(con: sqlite3.Connection, tid: str,
                           repo_root: Optional[str]) -> Optional[str]:
    """Record initial project anchor for a newly created WorkThread.

    Runs on the caller's connection (no commit) inside a savepoint so anchor
    bookkeeping is atomic with the thread insert without risking the thread row.
    The thread INSERT has already taken the write lock, so the lookup below
    cannot race another first-time creator of the same directory.
    Threads with non-existent ``repo_root`` (synthetic unit-test paths) stay
    ``project_id=NULL`` and keep legacy exact-path matching.
    """
    if not repo_root or not os.path.isdir(repo_root):
        return None
    init_project_schema(con, commit=False)
    trow = con.execute("SELECT project_id FROM threads WHERE id=?", (tid,)).fetchone()
    existing_pid = trow[0] if trow else None
    anchors = collect_anchors(repo_root)
    pid = existing_pid
    if not pid:
        owners = _project_ids_owning_inode(con, anchors)
        if len(owners) == 1:
            pid = owners[0]
        elif len(owners) > 1:
            # Two projects already claim this directory.  Adding a third would
            # only deepen it; leave the thread unanchored and let resolution
            # report the ambiguity.
            return None
    if not pid:
        pid = _new_project_id()
        con.execute(
            "INSERT OR IGNORE INTO projects("
            "id, display_name, is_git, created_at, updated_at, last_known_path) "
            "VALUES(?,?,?,?,?,?)",
            (pid, Path(anchors["root_path"]).name, 1 if anchors["is_git"] else 0,
             time.time(), time.time(), anchors["root_path"]))
    _upsert_alias_con(con, pid, anchors, bound_by="auto-anchor")
    con.execute("UPDATE threads SET project_id=? WHERE id=?", (pid, tid))
    return pid


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------

def resolve_project(store: Any, cwd: str, *,
                    allow_auto_alias: bool = True,
                    init_schema: bool = True) -> Dict[str, Any]:
    """Resolve a directory to a persistent ``project_id`` (never leaks on doubt).

    ``init_schema=False`` keeps the call read-only (API and CLI read paths):
    on a legacy index without the identity tables every tier simply misses.
    """
    out: Dict[str, Any] = {
        "status": "no_project", "project_id": None, "match_kind": None,
        "requires_confirmation": False, "candidate_project_ids": [],
        "reason": "no_project_anchor_match", "anchors": None,
        "bound_thread_id": None,
    }
    try:
        anchors = collect_anchors(cwd)
    except Exception as exc:  # pragma: no cover - defensive
        out["reason"] = f"anchor_collection_failed: {exc}"
        return out
    out["anchors"] = anchors
    if not anchors.get("is_dir"):
        out["reason"] = "not_a_directory"
        return out

    # Best-effort additive init; SELECT queries below tolerate legacy DBs.
    if init_schema:
        try:
            init_project_schema(store)
        except Exception:
            pass

    # Tier 1: exact path_key alias — valid ONLY while inode still matches (D15).
    try:
        pk_rows = store.q(
            "SELECT * FROM project_aliases WHERE active=1 AND path_key=?",
            (anchors["path_key"],))
    except Exception:
        pk_rows = []
    pk_pids: List[str] = []
    for r in pk_rows:
        if r["ino"] is not None and anchors["ino"] is not None:
            if _i64(r["ino"]) != _i64(anchors["ino"]):
                continue
            if r["dev"] is not None and anchors["dev"] is not None and _i64(r["dev"]) != _i64(anchors["dev"]):
                continue
        if r["project_id"] not in pk_pids:
            pk_pids.append(r["project_id"])
    if len(pk_pids) == 1:
        pid = pk_pids[0]
        pins = {r["bound_thread_id"] for r in pk_rows
                if r["project_id"] == pid and r["bound_thread_id"]}
        if len(pins) > 1:
            out.update({"status": "ambiguous", "project_id": None,
                        "candidate_project_ids": [pid], "requires_confirmation": True,
                        "reason": "conflicting_bound_thread_pins"})
            return out
        pin = next(iter(pins)) if pins else None
        # Same place as last time. Refresh the stored anchors anyway: a project
        # that became a Git repository (or gained a remote) after it was first
        # recorded needs root_commit/remote on file for a later cross-volume move.
        if allow_auto_alias:
            _try_auto_alias(store, pid, anchors, bound_thread_id=pin)
        out.update({"status": "matched", "project_id": pid,
                    "match_kind": "path_key", "reason": "path_alias_inode_verified",
                    "bound_thread_id": pin})
        return out
    if len(pk_pids) > 1:
        out.update({"status": "ambiguous", "candidate_project_ids": pk_pids,
                    "requires_confirmation": True, "reason": "multiple_alias_owners"})
        return out

    # Tier 2 (A): physical working-tree inode anchor (rename / Junction / case).
    # A reused inode after deletion is not identity: require the recorded path
    # or matching content evidence (see _inode_anchor_confirms).
    if anchors["ino"] is not None:
        try:
            rows = store.q(
                "SELECT project_id, path, dev, ino, root_commit, fp_hash, bound_by "
                "FROM project_aliases WHERE active=1 AND dev=? AND ino=?",
                (anchors["dev"], anchors["ino"]))
            confirmed = {}
            for r in rows:
                pid_r = r["project_id"]
                confirmed.setdefault(pid_r, False)
                if _inode_anchor_confirms(
                        anchors, path=r["path"], dev=r["dev"], ino=r["ino"],
                        root_commit=r["root_commit"], fp_hash=r["fp_hash"],
                        bound_by=r["bound_by"]):
                    confirmed[pid_r] = True
            ino_pids = sorted(pid_r for pid_r, ok in confirmed.items() if ok)
        except Exception:
            ino_pids = []
        if len(ino_pids) == 1:
            pid = ino_pids[0]
            try:
                irows = store.q(
                    "SELECT bound_thread_id FROM project_aliases "
                    "WHERE active=1 AND dev=? AND ino=? AND project_id=?",
                    (anchors["dev"], anchors["ino"], pid))
            except Exception:
                irows = []
            pins = {r["bound_thread_id"] for r in irows if r["bound_thread_id"]}
            if len(pins) > 1:
                out.update({"status": "ambiguous", "project_id": None,
                            "candidate_project_ids": [pid], "requires_confirmation": True,
                            "reason": "conflicting_bound_thread_pins"})
                return out
            pin = next(iter(pins)) if pins else None
            if allow_auto_alias:
                _try_auto_alias(store, pid, anchors, bound_thread_id=pin)
            out.update({"status": "matched", "project_id": pid,
                        "match_kind": "anchor_inode", "reason": "inode_match",
                        "bound_thread_id": pin})
            return out
        if len(ino_pids) > 1:
            out.update({"status": "ambiguous", "candidate_project_ids": ino_pids,
                        "requires_confirmation": True, "reason": "multiple_inode_owners"})
            return out

    # Tier 3 (B): Git cross-volume move (root_commit + remote consistency +
    # unique candidate whose old locations are no longer occupied by it).
    if anchors["is_git"] and anchors["root_commit"]:
        try:
            rows = store.q(
                "SELECT project_id, remote FROM project_aliases "
                "WHERE active=1 AND root_commit=?",
                (anchors["root_commit"],))
        except Exception:
            rows = []
        cand_pids: List[str] = []
        for r in rows:
            pid = r["project_id"]
            if pid in cand_pids:
                continue
            r_remote = r["remote"]
            if r_remote and anchors["remote"] and r_remote != anchors["remote"]:
                continue
            if not _project_still_present(store, pid):
                cand_pids.append(pid)
        if len(cand_pids) == 1:
            pid = cand_pids[0]
            pin = _project_thread_pin(store.con, pid)
            if allow_auto_alias:
                # The "nowhere else" test and the write must be one step: two
                # directories first resolved at the same moment (a copy next to
                # a move) would otherwise both pass it and share the project.
                if not _claim_absent_project(store, pid, anchors,
                                             bound_thread_id=pin):
                    return out
            out.update({"status": "matched", "project_id": pid,
                        "match_kind": "git_root_cross_volume",
                        "reason": "unique_git_root_commit_cross_volume",
                        "bound_thread_id": pin})
            return out
        if len(cand_pids) > 1:
            out.update({"status": "needs_confirmation",
                        "candidate_project_ids": cand_pids,
                        "requires_confirmation": True,
                        "reason": "multiple_git_cross_volume_candidates"})
            return out

    # Tier 4 (C): non-Git cross-volume fingerprint — confirmation REQUIRED.
    if not anchors["is_git"] and anchors["fp_hash"]:
        try:
            rows = store.q(
                "SELECT project_id FROM project_aliases WHERE fp_hash=?",
                (anchors["fp_hash"],))
        except Exception:
            rows = []
        fp_pids: List[str] = []
        for r in rows:
            pid = r["project_id"]
            if pid in fp_pids:
                continue
            if not _project_still_present(store, pid):
                fp_pids.append(pid)
        if fp_pids:
            out.update({"status": "needs_confirmation",
                        "project_id": None,
                        "candidate_project_ids": sorted(fp_pids),
                        "requires_confirmation": True,
                        "reason": "non_git_cross_volume_needs_confirmation"})
            return out

    return out


# ---------------------------------------------------------------------------
# Explicit confirmation / binding APIs
# ---------------------------------------------------------------------------

def confirm_relocation(store: Any, new_path: str,
                       project_id_hint: Optional[str] = None,
                       thread_id: Optional[str] = None) -> Dict[str, Any]:
    """Explicitly confirm that ``new_path`` is a continuation of a known project.

    ``project_id_hint`` may be omitted when Tier-C fingerprint matching produced
    a candidate set (the first unique candidate is used); ``thread_id`` may be
    passed to bind a specific WorkThread directly. Idempotent per
    ``(project_id, path_key)``.
    """
    if not os.path.isdir(str(new_path)):
        raise ValueError("directory_not_anchored")
    validate_bindable_path(new_path)
    init_project_schema(store)
    pid = project_id_hint
    target_tid = thread_id
    if target_tid and not pid:
        trow = store.thread_get(target_tid)
        if trow is None:
            raise ValueError(f"thread_not_found: {target_tid}")
        pid = trow["project_id"]
    if not pid and not target_tid:
        res = resolve_project(store, new_path, allow_auto_alias=False)
        cands = res.get("candidate_project_ids") or (
            [res["project_id"]] if res.get("project_id") else [])
        if cands:
            pid = cands[0]
    if not pid and not target_tid:
        raise ValueError(
            "no_unambiguous_project_candidate: pass project_id_hint or thread_id")

    if target_tid:
        anchors = collect_anchors(new_path)
        own = store.con.in_transaction is False
        if own:
            store.con.execute("BEGIN IMMEDIATE")
        try:
            if not pid:
                pid = _new_project_id()
                store.con.execute(
                    "INSERT INTO projects(id, display_name, is_git, created_at, "
                    "updated_at, last_known_path) VALUES(?,?,?,?,?,?)",
                    (pid, Path(anchors["root_path"]).name,
                     1 if anchors["is_git"] else 0, time.time(), time.time(),
                     anchors["root_path"]))
            pin = _project_thread_pin(store.con, pid)
            _upsert_alias_con(store.con, pid, anchors, bound_by="explicit",
                              bound_thread_id=pin)
            store.con.execute("UPDATE threads SET project_id=? WHERE id=?",
                              (pid, target_tid))
            store.con.commit()
        except Exception:
            store.con.rollback()
            raise
        return {"status": "confirmed", "project_id": pid, "path": str(new_path),
                "thread_id": target_tid, "bound_thread_id": pin}

    assert pid is not None
    anchors = collect_anchors(new_path)
    own = not store.con.in_transaction
    if own:
        store.con.execute("BEGIN IMMEDIATE")
    pin = None
    try:
        prow = store.con.execute("SELECT id FROM projects WHERE id=?", (pid,)).fetchone()
        if prow is None:
            store.con.execute(
                "INSERT INTO projects(id, display_name, is_git, created_at, "
                "updated_at, last_known_path) VALUES(?,?,?,?,?,?)",
                (pid, Path(anchors["root_path"]).name,
                 1 if anchors["is_git"] else 0, time.time(), time.time(),
                 anchors["root_path"]))
        pin = _project_thread_pin(store.con, pid)
        _upsert_alias_con(store.con, pid, anchors, bound_by="confirmed",
                          bound_thread_id=pin)
        store.con.commit()
    except Exception:
        if own:
            store.con.rollback()
        raise
    # Threads bound to this project share the project binding automatically.
    return {"status": "confirmed", "project_id": pid, "path": str(new_path),
            "bound_thread_id": pin}


# Alias requested by the method decision document.
bind_project_path = confirm_relocation


def bind_project(store: Any, path: str, *, thread_id: Optional[str] = None,
                 project_id: Optional[str] = None) -> Dict[str, Any]:
    """Explicitly bind ``path`` to a WorkThread or a project.

    Contract (R41.1 Phase D):
      * ``thread_id`` pins that specific WorkThread on this directory so two
        ChatGPT Projects on the same repo can follow two different tasks without
        merging; if that thread is later archived/inactive, no sibling task is
        ever silently substituted;
      * ``project_id`` binds by project (and clears any earlier thread pin);
      * re-binding an already-bound path CORRECTS it atomically: other active
        aliases on the same ``path_key`` are soft-deactivated (rows kept), never
        left behind to make the directory `ambiguous`;
      * a non-existent ``project_id`` is rejected (no phantom project created);
      * idempotent for repeated identical binds.
    """
    init_project_schema(store)
    if not thread_id and not project_id:
        raise ValueError("bind_project requires thread_id or project_id")
    if not os.path.isdir(str(path)):
        raise ValueError("directory_not_anchored")
    validate_bindable_path(path)
    if thread_id:
        trow = store.thread_get(thread_id)
        if trow is None:
            raise ValueError(f"thread_not_found: {thread_id}")
    if project_id:
        prow = store.con.execute("SELECT id FROM projects WHERE id=?",
                                 (project_id,)).fetchone()
        if prow is None:
            raise ValueError(f"project_not_found: {project_id}")
    res = confirm_relocation(store, path, project_id_hint=project_id,
                             thread_id=thread_id)
    target_pid = res["project_id"]
    pin_tid = thread_id if thread_id else None
    anchors = collect_anchors(path)
    pk = anchors["path_key"]
    con = store.con
    own = not con.in_transaction
    try:
        if own:
            con.execute("BEGIN IMMEDIATE")
        con.execute(
            "UPDATE project_aliases SET active=0 "
            "WHERE path_key=? AND project_id<>? AND active=1",
            (pk, target_pid))
        con.execute(
            "UPDATE project_aliases SET bound_thread_id=?, bound_by=?, "
            "last_verified_at=? WHERE project_id=? AND path_key=?",
            (pin_tid, "explicit", time.time(), target_pid, pk))
        con.commit()
    except Exception:
        if own:
            con.rollback()
        raise
    res["bound_thread_id"] = pin_tid
    return res


def unbind_project_path(store: Any, path: str) -> Dict[str, Any]:
    """Unbind ``path``: soft-deactivate its active alias rows (never DELETE).

    Threads, sessions, events, checkpoints and evidence are untouched.
    Idempotent: unbinding an unbound path reports ``not_bound`` with 0 changes.
    """
    init_project_schema(store)
    pk = norm_key(path)
    con = store.con
    own = not con.in_transaction
    try:
        if own:
            con.execute("BEGIN IMMEDIATE")
        rows = con.execute(
            "SELECT project_id FROM project_aliases WHERE active=1 AND path_key=?",
            (pk,)).fetchall()
        pids = sorted({r["project_id"] for r in rows})
        cur = con.execute(
            "UPDATE project_aliases SET active=0 WHERE path_key=? AND active=1",
            (pk,))
        n = cur.rowcount if cur.rowcount is not None else len(rows)
        con.commit()
    except Exception:
        if own:
            con.rollback()
        raise
    return {"status": "unbound" if n else "not_bound", "path": str(path),
            "path_key": pk, "deactivated": n, "previous_project_ids": pids}


# ---------------------------------------------------------------------------
# Default project thread (experimental; off by default)
# ---------------------------------------------------------------------------

def global_auto_thread_enabled(store: Any) -> bool:
    try:
        return (store.meta_get(GLOBAL_AUTO_THREAD_KEY) or "0") == "1"
    except Exception:
        return False


def set_global_auto_thread(store: Any, enabled: bool) -> Dict[str, Any]:
    """The one-time global authorization. Creating nothing by itself."""
    init_project_schema(store)
    store.meta_set(GLOBAL_AUTO_THREAD_KEY, "1" if enabled else "0")
    return {"scope": "global", "enabled": bool(enabled)}


def _authorized_anywhere(store: Any) -> bool:
    """Read-only: is the feature on globally, or opted in for any project?

    Reads ``meta`` and ``projects`` only; an index without the identity
    tables has no project opt-in, so the answer is the global switch alone.
    Never raises.
    """
    if global_auto_thread_enabled(store):
        return True
    try:
        return bool(store.q("SELECT 1 FROM projects WHERE auto_thread=1 LIMIT 1"))
    except Exception:
        return False


def project_auto_thread_setting(store: Any, project_id: Optional[str]) -> Optional[str]:
    """``"on"`` / ``"off"`` / ``None`` (follows the global switch)."""
    if not project_id:
        return None
    try:
        row = store.q("SELECT auto_thread FROM projects WHERE id=?", (project_id,))
    except Exception:
        return None
    if not row or row[0][0] is None:
        return None
    return "on" if row[0][0] else "off"


def _auto_thread_enabled_con(store: Any, con: sqlite3.Connection,
                             project_id: Optional[str]) -> bool:
    """Per-project setting when set, else the global switch."""
    if project_id:
        row = con.execute("SELECT auto_thread FROM projects WHERE id=?",
                          (project_id,)).fetchone()
        if row and row[0] is not None:
            return bool(row[0])
    return (store.meta_get(GLOBAL_AUTO_THREAD_KEY) or "0") == "1"


def _disabled_reason(store: Any, project_id: Optional[str]) -> str:
    """Why nothing may be created here.  The per-project gates are reached
    only with the feature on somewhere, so a ``no`` from them means either
    this project was switched off, or it follows a global switch that is off.
    The two read the same to a hook unless they are told apart."""
    if project_auto_thread_setting(store, project_id) == "off":
        return "project_continuity_disabled"
    return "auto_project_thread_disabled"


def default_thread_eligibility(cwd: str, anchors: Dict[str, Any]) -> tuple:
    """Is this directory a place a project thread makes sense for?

    Agents are routinely started in provider state directories, installer
    directories, temp trees, the home directory and drive roots.  None of them
    is a project; a default thread there would only mix unrelated chats.
    """
    if not os.path.isdir(str(cwd or "")):
        return False, "not_a_directory"
    for raw in (cwd, anchors.get("root_path")):
        if not raw:
            continue
        p = os.path.normcase(os.path.realpath(str(raw)))
        _drive, tail = os.path.splitdrive(p)
        if not tail.strip("\\/"):
            return False, "filesystem_root"
        parts = _normalized_path_parts(tail)
        lowered = [x.lower() for x in parts]
        try:
            home = os.path.normcase(os.path.realpath(str(Path.home())))
        except Exception:
            home = None
        if home and p == home:
            return False, "home_directory"
        if lowered[:1] == ["users"] and len(lowered) <= 2:
            return False, "home_directory"
        hit = _NON_PROJECT_DIR_NAMES.intersection(lowered)
        if hit:
            return False, "system_directory:" + sorted(hit)[0]
        for env in ("TEMP", "TMP"):
            tmp = os.environ.get(env)
            if tmp:
                t = os.path.normcase(os.path.realpath(tmp)).rstrip("\\/")
                if _path_same_or_under(p, t):
                    return False, "temporary_directory"
    return True, "eligible"


def _default_threads_con(con: sqlite3.Connection, project_id: str) -> List[sqlite3.Row]:
    return con.execute(
        "SELECT id, status FROM threads WHERE project_id=? AND origin=? "
        "ORDER BY created_at", (project_id, THREAD_ORIGIN_PROJECT)).fetchall()


# SQLite primary/extended result codes that represent transient write
# contention (including Windows WAL shared-memory initialisation).  Raw codes
# are preferred on Python 3.11+; message matching remains as the 3.10 fallback
# and for injected OperationalError instances without a code.
_RETRYABLE_SQLITE_CODES = frozenset({
    5,    # SQLITE_BUSY
    6,    # SQLITE_LOCKED
    8,    # SQLITE_READONLY
    261,  # SQLITE_BUSY_RECOVERY
    517,  # SQLITE_BUSY_SNAPSHOT
    773,  # SQLITE_BUSY_TIMEOUT
    264,  # SQLITE_READONLY_RECOVERY
    520,  # SQLITE_READONLY_CANTLOCK
    776,  # SQLITE_READONLY_ROLLBACK
    1032, # SQLITE_READONLY_DBMOVED
    1288, # SQLITE_READONLY_CANTINIT
    1544, # SQLITE_READONLY_DIRECTORY
})


def _retryable_operational(exc: BaseException) -> bool:
    """Is this SQLite OperationalError transient write contention?

    WAL initialisation contention is reported as ``database is locked`` on
    POSIX and, on Windows, as ``attempt to write a readonly database`` -- the
    same pair ``Store._setup`` already retries (R41.1 Phase D).  A genuinely
    read-only file keeps failing and the bounded retry ends with the error
    surfaced, so the reason is never swallowed.  SQLITE_PERM (3) and other
    non-contention codes are never retried.
    """
    code = getattr(exc, "sqlite_errorcode", None)
    if isinstance(code, int):
        return (code & 0xFF) in (5, 6, 8) or code in _RETRYABLE_SQLITE_CODES
    msg = str(exc).lower()
    return "locked" in msg or "readonly" in msg


def ensure_default_project_thread(store: Any, cwd: str, *, repo_root: Optional[str] = None,
                                  force_new: bool = False,
                                  resolved: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Create the project's default thread if -- and only if -- this may.

    Non-forcing (the hook path): requires the feature to be on for the project,
    a directory that is a project, and a project identity that is not waiting
    for the user's confirmation; an archived default thread is left alone.
    Forcing (an explicit ``continuity on``): creates a fresh one over a
    retired one.  Never raises.  ``status`` is ``created`` / ``existing`` /
    ``skipped``; ``reason`` says why nothing was made.
    """
    out: Dict[str, Any] = {"status": "skipped", "thread_id": None,
                           "project_id": None, "reason": None}
    if not force_new:
        # Fastest gate, before any write or filesystem work: with no
        # authorization anywhere (the default) a hook must do nothing at all --
        # not even the additive schema, so a read of a legacy index on the API
        # surface stays a read (R3.4b).  Tolerates an index without the
        # identity tables: then no project can have opted in.
        if not _authorized_anywhere(store):
            out["reason"] = "auto_project_thread_disabled"
            return out
    root = repo_root or cwd
    # A regular file, a missing path or anything else that is not a directory
    # cannot be a project: reject it before any write, including the schema
    # (R41.1 E6: the forcing path skipped eligibility and created a project and
    # a default thread for a file).
    if not os.path.isdir(str(cwd)) or not os.path.isdir(str(root)):
        out["reason"] = "directory_not_anchored"
        return out
    schema_err: Optional[BaseException] = None
    for attempt in range(4):
        try:
            init_project_schema(store)
            schema_err = None
            break
        except Exception as exc:
            schema_err = exc
            if (isinstance(exc, sqlite3.OperationalError)
                    and _retryable_operational(exc) and attempt < 3):
                time.sleep(0.05 * (attempt + 1))
                continue
            break
    if schema_err is not None:
        out["reason"] = f"schema_unavailable: {schema_err}"
        return out
    try:
        anchors = collect_anchors(root)
    except Exception as exc:
        out["reason"] = f"anchor_collection_failed: {exc}"
        return out
    if anchors["ino"] is None:
        out["reason"] = "directory_not_anchored"
        return out
    if not force_new:
        ok, why = default_thread_eligibility(cwd, anchors)
        if not ok:
            out["reason"] = why
            return out
        # An unverified relocation (cross-volume non-Git, several candidates)
        # must never be turned into a thread: that would settle it by guessing.
        if resolved is None:
            try:
                resolved = resolve_project(store, cwd, allow_auto_alias=False)
            except Exception as exc:
                out["reason"] = f"project_unresolved: {exc}"
                return out
        if resolved.get("status") in ("needs_confirmation", "ambiguous"):
            out["reason"] = "project_identity_" + resolved["status"]
            return out
        # Cheap read-only gate: with the feature off no write lock is taken.
        if not _auto_thread_enabled_con(store, store.con, resolved.get("project_id")):
            out["reason"] = _disabled_reason(store, resolved.get("project_id"))
            return out

    con = store.con
    prj: Optional[str] = None
    # Bounded wait: a concurrent first starter holds the write lock briefly.
    for attempt in range(4):
        own = False
        try:
            if not con.in_transaction:
                con.execute("BEGIN IMMEDIATE")
                own = True
            owners = _project_ids_owning_inode(con, anchors)
            if len(owners) > 1:
                if own:
                    con.rollback()
                out["reason"] = "project_identity_ambiguous"
                return out
            prj = owners[0] if owners else _new_project_id()
            if not owners:
                con.execute(
                    "INSERT INTO projects(id, display_name, is_git, created_at, "
                    "updated_at, last_known_path) VALUES(?,?,?,?,?,?)",
                    (prj, Path(anchors["root_path"]).name,
                     1 if anchors["is_git"] else 0, time.time(), time.time(),
                     anchors["root_path"]))
            if not force_new and not _auto_thread_enabled_con(store, con, prj):
                if own:
                    con.rollback()
                out["project_id"] = prj
                out["reason"] = _disabled_reason(store, prj)
                return out
            _upsert_alias_con(con, prj, anchors, bound_by="auto-anchor")
            existing = _default_threads_con(con, prj)
            active = [r[0] for r in existing if (r[1] or "active") == "active"]
            if active:
                if own:
                    con.commit()
                out.update(status="existing", thread_id=active[0], project_id=prj)
                return out
            if existing and not force_new:
                # I4: the user archived it; only an explicit "on" brings one back.
                if own:
                    con.rollback()
                out.update(project_id=prj, reason="default_thread_retired")
                return out
            tid = "thr_" + uuid.uuid4().hex[:10]
            now = time.time()
            con.execute(
                "INSERT INTO threads(id, repo_root, title, goal, created_at, "
                "updated_at, status, origin, project_id) "
                "VALUES(?,?,?,NULL,?,?,'active',?,?)",
                (tid, anchors["root_path"],
                 Path(anchors["root_path"]).name + DEFAULT_THREAD_TITLE_SUFFIX,
                 now, now, THREAD_ORIGIN_PROJECT, prj))
            if own:
                con.commit()
            out.update(status="created", thread_id=tid, project_id=prj)
            return out
        except sqlite3.IntegrityError:
            # I1: another session created it first; its row is the answer.
            if own:
                con.rollback()
            out["project_id"] = prj
            if prj:
                active = [r[0] for r in _default_threads_con(con, prj)
                          if (r[1] or "active") == "active"]
                if active:
                    out.update(status="existing", thread_id=active[0])
                    return out
            out["reason"] = "default_thread_race_unresolved"
            return out
        except sqlite3.OperationalError as exc:
            if own:
                con.rollback()
            if _retryable_operational(exc) and attempt < 3:
                time.sleep(0.05 * (attempt + 1))
                continue
            out["reason"] = f"database_busy: {exc}"
            return out
        except Exception as exc:
            if own:
                con.rollback()
            out["reason"] = f"error: {exc}"
            return out
    out["reason"] = "database_busy"
    return out


def set_project_auto_thread(store: Any, path: str, enabled: bool) -> Dict[str, Any]:
    """Project-level switch: ``on`` also makes sure an active default thread
    exists (over a retired one); ``off`` retires it and blocks re-creation.

    ``off`` is a decision about the project, so it is recorded even for a
    directory sessionFlow has never resolved (the project identity is created
    to carry it; no thread is).  It never settles an unconfirmed relocation,
    and it fails -- writing nothing -- for a directory that cannot be anchored.
    """
    if not os.path.isdir(str(path)):
        return {"status": "failed", "reason": "directory_not_anchored"}
    init_project_schema(store)
    if enabled:
        res = ensure_default_project_thread(store, path, repo_root=path,
                                            force_new=True)
        if not res.get("thread_id"):
            return {"status": "failed", "reason": res.get("reason")}
        store.con.execute("UPDATE projects SET auto_thread=1 WHERE id=?",
                          (res["project_id"],))
        store.con.commit()
        return {"status": "enabled", "project_id": res["project_id"],
                "thread_id": res["thread_id"],
                "created": res["status"] == "created"}
    res = resolve_project(store, path, allow_auto_alias=False)
    project_id = res.get("project_id")
    if not project_id and res.get("status") in ("needs_confirmation", "ambiguous"):
        # Not this command's to settle: binding a look-alike here would switch
        # off the wrong project and leave the intended one on.
        return {"status": "failed", "reason": "project_identity_" + res["status"],
                "candidates": res.get("candidate_project_ids") or []}
    anchors = None
    if not project_id:
        # A directory sessionFlow never resolved.  The decision still has to
        # be on record, or a later global enable would create the very thread
        # the user excluded; giving the directory its project identity (and
        # nothing else) is what carries it.
        anchors = res.get("anchors") or collect_anchors(path)
        if not anchors.get("is_dir") or anchors.get("ino") is None:
            return {"status": "failed", "reason": "directory_not_anchored"}
    retired = None
    con = store.con
    try:
        con.execute("BEGIN IMMEDIATE")
        if not project_id:
            owners = _project_ids_owning_inode(con, anchors)
            if len(owners) > 1:
                con.rollback()
                return {"status": "failed", "reason": "project_identity_ambiguous",
                        "candidates": owners}
            project_id = owners[0] if owners else _new_project_id()
            if not owners:
                con.execute(
                    "INSERT INTO projects(id, display_name, is_git, created_at, "
                    "updated_at, last_known_path) VALUES(?,?,?,?,?,?)",
                    (project_id, Path(anchors["root_path"]).name,
                     1 if anchors["is_git"] else 0, time.time(), time.time(),
                     anchors["root_path"]))
            _upsert_alias_con(con, project_id, anchors, bound_by="explicit")
        active = [r[0] for r in _default_threads_con(con, project_id)
                  if (r[1] or "active") == "active"]
        for tid in active:
            con.execute("UPDATE threads SET status='archived', updated_at=? "
                        "WHERE id=?", (time.time(), tid))
        retired = active[0] if active else None
        con.execute("UPDATE projects SET auto_thread=0 WHERE id=?", (project_id,))
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"status": "disabled", "project_id": project_id,
            "retired_thread": retired}


def partition_threads_by_origin(rows: List[Any]) -> tuple:
    """``(explicit, default)``.  A thread with no recorded origin is explicit."""
    explicit, default = [], []
    for t in rows:
        d = dict(t)
        if d.get("origin") == THREAD_ORIGIN_PROJECT and d.get("project_id"):
            default.append(t)
        else:
            explicit.append(t)
    return explicit, default


#: Skip reasons for which the ordinary "no thread" wording is right: the
#: feature is off, or nothing could be looked at.  (The last two are
#: prefixes: the detail that follows is an error message.)
_UNSPECIAL_SKIP = ("auto_project_thread_disabled", "directory_not_anchored",
                   "anchor_collection_failed", "schema_unavailable")

_NOT_A_PROJECT = ("filesystem_root", "home_directory", "temporary_directory",
                  "system_directory", "not_a_directory")


def explain_skipped_default_thread(reason: Any) -> tuple:
    """``(auto_attach_reason, recommended_action)`` for a directory that got
    no default thread although the feature is on.

    A hook in that state used to report a plain "no thread", which is exactly
    what it reports for the problem this feature exists to fix.  ``(None,
    None)`` means there is nothing special to say.
    """
    reason = str(reason or "")
    if not reason or reason.startswith(_UNSPECIAL_SKIP):
        return None, None
    why = "no_default_thread:" + reason
    if reason in ("default_thread_retired", "project_continuity_disabled"):
        return why, "enable_project_continuity"
    head, _, detail = reason.partition(":")
    if head == "system_directory":
        if detail in _PROVIDER_STATE_DIR_NAMES:
            # Only the user can say which project's sessions run from here.
            return why, "bind_project_directory"
    if head in _NOT_A_PROJECT:
        return why, "ineligible_directory"
    return why, "none"


def project_history_note(store: Any, thread: Any) -> str:
    """A bounded retrieval hint for a default project thread -- never the history.

    Earlier sessions of the project are counted, not joined and not injected:
    sharing a directory does not make them the same task (I6).
    """
    d = dict(thread)
    if d.get("origin") != THREAD_ORIGIN_PROJECT or not d.get("repo_root"):
        return ""
    repo = d["repo_root"]
    forms = sorted({repo, repo.replace("/", "\\"), repo.replace("\\", "/")})
    try:
        marks = ", ".join("?" * len(forms))
        rows = store.q(
            "SELECT provider, COUNT(*) AS n FROM sessions "
            "WHERE (repo_root IN ({0}) OR cwd IN ({0})) "
            "AND id NOT IN (SELECT session_id FROM thread_sessions "
            "WHERE thread_id=?) "
            "GROUP BY provider ORDER BY n DESC, provider".format(marks),
            tuple(forms) + tuple(forms) + (d["id"],))
    except Exception:
        return ""
    if not rows:
        return ""
    total = sum(r["n"] for r in rows)
    providers = ", ".join("%s x%d" % (r["provider"], r["n"]) for r in rows[:6])
    return "\n".join([
        "[Project History -- not part of this thread]",
        "This is the default project thread for this directory. %d earlier "
        "session(s) are indexed in the project but were not joined to it (%s): "
        "earlier work is not assumed to be the same task." % (total, providers),
        "Search it only when the L0/L1 context above is not enough or the user "
        "asks: voyager search \"<query>\" / MCP sessionflow_search.",
        "Join one earlier session here only on the user's say-so: "
        "voyager thread attach %s <session>." % d["id"],
    ])
