"""Shared fixtures for the Voyager test suite.

Static fixtures live in ``tests/fixtures/`` and are **synthetic only** — no
real user session, path or message is used anywhere. They are text (JSON /
JSONL / SQL seeds) so they stay reviewable in diffs, and fixtures that need a
binary artifact (zstd-compressed DSH session, SQLite databases) are built
from those seeds at test time. Running the suite therefore needs no vendor
agent installed and touches nothing outside ``tmp_path``.

Each provider fixture points an adapter's module-level path globals at the
generated tree (see the ``patch_paths`` fixture) — adapters always read the
real locations, tests just redirect them.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

import pytest

from voyager.model import new_event, new_session
from voyager.store import Store

# Imported at collection time, *before* any fixture redirects HOME or APPDATA.
# `iso_guard.real_data_roots()` snapshots the real profile on import; if this
# import happened lazily inside a fixture it would capture the redirected temp
# directory and the guard would then refuse the redirection it is supposed to
# protect.  (That failure mode was observed and is why the import lives here.)
import iso_guard  # noqa: E402  (must precede the fixtures below)


def apply_scratch_root_policy(config, env=None):
    """Opt-in local-run scratch policy — never a product default.

    When ``VOYAGER_SCRATCH_ROOT`` is set (the developer explicitly asks to
    keep test artifacts off the system drive), pytest's basetemp and the
    ``TMP``/``TEMP``/``TMPDIR`` environment move under that root and
    ``tempfile`` re-resolves, so child processes inherit it too.  An explicit
    ``--basetemp`` (checked by the caller) always wins.

    When the variable is unset, nothing is touched: CI, Linux and other
    developers get pytest's and tempfile's platform-native defaults, and no
    drive letter is ever invented here.
    """
    if env is None:
        env = os.environ
    override = env.get("VOYAGER_SCRATCH_ROOT")
    if not override:
        return None
    tmp_root = Path(override) / "tmp" / "pytest"
    tmp_root.mkdir(parents=True, exist_ok=True)
    config.option.basetemp = str(tmp_root)
    for var in ("TMPDIR", "TMP", "TEMP"):
        env[var] = str(tmp_root)
    tempfile.tempdir = None       # force gettempdir() to re-resolve
    return tmp_root


def pytest_configure(config):
    if config.option.basetemp:
        return
    apply_scratch_root_policy(config)


@pytest.fixture(autouse=True)
def _no_sync_by_default(monkeypatch):
    """Tests never hit the real HOME stores during continue/handoff/merge.
    Phase 1b freshness tests opt out explicitly via monkeypatch.delenv."""
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")

@pytest.fixture(autouse=True)
def _deterministic_launchers(tmp_path_factory, monkeypatch):
    """Put no-op target launcher stubs on PATH for every test.

    Target delivery discovers launchers with ``shutil.which``.  Without this,
    tests that exercise bundle/switch/pending behaviour would pass only on a
    developer machine where real Claude/Codex/Grok/... CLIs happen to be
    installed, and fail on a clean CI runner (or, worse, exercise a real
    launcher).  Tests that need the *missing*-launcher path explicitly patch
    ``target_delivery.find_launcher`` / ``shutil.which`` to ``None``.
    """
    bin_dir = tmp_path_factory.mktemp("fake-launchers")
    for name in ("claude", "codex", "grok", "agy", "opencode", "dsh"):
        if os.name == "nt":
            (bin_dir / (name + ".exe")).write_bytes(b"")
        else:
            stub = bin_dir / name
            stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            stub.chmod(0o755)
    old_path = os.environ.get("PATH", "")
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + old_path)


FIXTURES = Path(__file__).parent / "fixtures"

# module-level path globals an adapter may expose for discovery; the isolation
# fixture below points all of them at a non-existent dir
PATH_GLOBALS = ("SESSIONS_DIR", "PROJECTS_DIR", "FILE_HISTORY_DIR",
                "DB_PATH", "VSCDB", "CONV_DIR",
                # the Codex app / VS Code extension store.  It has to be here or
                # an unredirected adapter would read the developer's own
                # conversations -- which is precisely what this guard exists to
                # prevent (a real DSH session was destroyed that way once).
                "THREAD_HISTORY_DB", "STATE_DB", "CODEX_DEV_DB",
                # The adapters capture `Path.home()` at import time to derive the
                # globals above.  Redirecting the derived names is not enough:
                # `codex._thread_history_dbs()` globs `HOME / ".codex"` at
                # *runtime*, so with the real `HOME` still in place a scan could
                # list the developer's own Codex store.  It is reached only when
                # `THREAD_HISTORY_DB` looks unpatched, which makes the exposure
                # dependent on a sentinel comparison -- exactly the kind of thing
                # that breaks silently.  Redirect `HOME` itself and the question
                # does not arise.  (Found by `tests/test_isolation.py`.)
                "HOME")


def _redirect_adapters(monkeypatch, missing: Path) -> None:
    """Point every adapter's storage globals at a path that does not exist."""
    import importlib

    from voyager.adapters import load_all
    from voyager.adapters.base import all_adapters

    load_all()
    for ad in all_adapters():
        mod = importlib.import_module(type(ad).__module__)
        for name in PATH_GLOBALS:
            if hasattr(mod, name):
                monkeypatch.setattr(mod, name, missing / name)


@pytest.fixture(autouse=True)
def _isolated_from_the_real_machine(tmp_path_factory, monkeypatch):
    """No test — passing or failing — may touch real agent data.

    Three redirections, all automatic:

    * ``Store()`` without a path resolves to a throwaway index (a bug in the
      ``--db`` plumbing once let CLI tests run against and prune the real
      ``~/.voyager/index.db``);
    * the working directory is a temp dir (``voyager continue``/``handoff``
      default to relative output paths and once dropped a package into the
      checkout);
    * every adapter's storage globals and the ``HOME``/``APPDATA`` fallbacks
      point at a non-existent directory, so a test that *forgets* to redirect
      an adapter discovers **nothing** instead of reading — or overwriting —
      the user's Codex/Claude/DSH/… sessions. A forgotten redirect shows up as
      an empty discovery (loud failure), never as silent damage.

    Tests opt back in with the ``patch_paths`` fixture.
    """
    import voyager.store as store_mod

    root = tmp_path_factory.mktemp("isolated")
    missing = root / "no-agent-storage"
    monkeypatch.setattr(store_mod, "default_db_path", lambda: root / "index.db")
    # R38/E: a developer's real VOYAGER_HOME/VOYAGER_DB must never leak into a
    # test that forgot to pass --db. Tests that exercise the resolver opt back
    # in explicitly with monkeypatch.setenv / setattr.
    monkeypatch.delenv("VOYAGER_HOME", raising=False)
    monkeypatch.delenv("VOYAGER_DB", raising=False)
    monkeypatch.chdir(tmp_path_factory.mktemp("cwd"))
    monkeypatch.setenv("HOME", str(root))
    monkeypatch.setenv("USERPROFILE", str(root))
    monkeypatch.setenv("APPDATA", str(missing))
    # LOCALAPPDATA and the XDG trio are not read by any adapter *today* -- the
    # path audit in the P28 report covers all eight -- but an adapter that
    # starts reading one must not be able to reintroduce the Kiro incident
    # unnoticed.  Redirecting them costs nothing and keeps the hole shut.
    for extra in ("LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
                  "XDG_STATE_HOME"):
        monkeypatch.setenv(extra, str(missing))
    _redirect_adapters(monkeypatch, missing)
    return missing


@pytest.fixture(autouse=True)
def _fail_closed_isolation(_isolated_from_the_real_machine):
    """Refuse the test when redirection did not take.

    The fixture above is the safety net for *forgetting* to redirect.  This one
    makes the net load-bearing: if a future change to the environment, to
    ``iso_guard.real_data_roots()`` or to the adapters' discovery leaves any
    variable pointing at the developer's own agent data, every test fails here
    with the offending variable named -- before a single session is read.

    It depends on the isolation fixture explicitly so it cannot run first.
    """
    iso_guard.guard_env()


def _copy_tree(name: str, dest: Path) -> Path:
    """Copy tests/fixtures/<name> into <dest>/<name> and return the copy."""
    dst = dest / name
    shutil.copytree(FIXTURES / name, dst)
    return dst


def _seed_sqlite(seed: str, db_path: Path) -> Path:
    """Build a SQLite fixture from a committed text seed script."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    try:
        con.executescript((FIXTURES / seed).read_text(encoding="utf-8"))
        con.commit()
    finally:
        con.close()
    return db_path


# ---------------------------------------------------------------------------
# adapter plumbing
# ---------------------------------------------------------------------------

@pytest.fixture
def adapter_of():
    """Resolve a registered adapter by provider name."""
    from voyager.adapters import load_all
    from voyager.adapters.base import get_adapter

    def _load(name: str):
        load_all()
        ad = get_adapter(name)
        assert ad is not None, f"adapter {name!r} not registered"
        return ad

    return _load


@pytest.fixture
def patch_paths(monkeypatch):
    """Redirect an adapter module's path globals at a fixture tree.

    The globals live on the adapter *module* (``voyager.adapters.codex``),
    not on the adapter instance.
    """
    import importlib

    def _patch(ad, **values):
        mod = importlib.import_module(type(ad).__module__)
        for key, value in values.items():
            assert hasattr(mod, key), f"{mod.__name__} has no global {key!r}"
            monkeypatch.setattr(mod, key, value)

    return _patch


# ---------------------------------------------------------------------------
# codex — rollout JSONL
# ---------------------------------------------------------------------------

@pytest.fixture
def codex_fixture(tmp_path):
    return _copy_tree("codex", tmp_path) / "sessions"


# ---------------------------------------------------------------------------
# claude — project JSONL (+ file-history snapshot rows)
# ---------------------------------------------------------------------------

@pytest.fixture
def claude_fixture(tmp_path):
    return _copy_tree("claude", tmp_path)


# ---------------------------------------------------------------------------
# dsh — zstd-compressed JSONL (compressed from the committed .jsonl source)
# ---------------------------------------------------------------------------

@pytest.fixture
def dsh_fixture(tmp_path):
    zstd = pytest.importorskip("zstandard", reason="dsh extra not installed")
    root = tmp_path / "dsh" / "sessions"
    src = (FIXTURES / "dsh" / "sessions" / "--E--proj--demo--" /
           "session-dsh-1" / "session.jsonl")
    session_dir = root / "--E--proj--demo--" / "session-dsh-1"
    session_dir.mkdir(parents=True)
    (session_dir / "session.jsonl.zstd").write_bytes(
        zstd.ZstdCompressor().compress(src.read_bytes()))
    return root


# ---------------------------------------------------------------------------
# zcode — SQLite CLI store
# ---------------------------------------------------------------------------

@pytest.fixture
def zcode_fixture(tmp_path):
    return _seed_sqlite("zcode/seed.sql",
                        tmp_path / "zcode" / "cli" / "db" / "db.sqlite")


# ---------------------------------------------------------------------------
# grok — chat_history.jsonl + summary.json
# ---------------------------------------------------------------------------

@pytest.fixture
def grok_fixture(tmp_path):
    return _copy_tree("grok", tmp_path) / "sessions"


# ---------------------------------------------------------------------------
# cursor — SQLite key-value store
# ---------------------------------------------------------------------------

@pytest.fixture
def cursor_fixture(tmp_path):
    return _seed_sqlite("cursor/seed.sql", tmp_path / "cursor" / "state.vscdb")


# ---------------------------------------------------------------------------
# kiro — workspace-session JSON under %APPDATA%/Kiro/...
# ---------------------------------------------------------------------------

@pytest.fixture
def kiro_fixture(tmp_path, monkeypatch):
    agent_dir = (tmp_path / "Kiro" / "User" / "globalStorage" / "kiro.kiroagent")
    shutil.copytree(FIXTURES / "kiro", agent_dir)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    return agent_dir


# ---------------------------------------------------------------------------
# antigravity — conversation SQLite with protobuf-ish step payloads
# ---------------------------------------------------------------------------

@pytest.fixture
def antigravity_fixture(tmp_path):
    d = tmp_path / "antigravity" / "conversations"
    _seed_sqlite("antigravity/seed.sql", d / "ag-1.db")
    return d


# ---------------------------------------------------------------------------
# a populated index (adapters not involved) — export / handoff / CLI tests
# ---------------------------------------------------------------------------

CODEX_NATIVE = "11111111-2222-3333-4444-555555555555"
CODEX_SID = f"codex:{CODEX_NATIVE}"
ZCODE_SID = "zcode:sess_z9"


@pytest.fixture
def indexed_store(tmp_path):
    """A real Store holding two synthetic sessions.

    One resumable codex session (full event mix: user / reasoning / tool_call
    / tool_result / error / assistant) and one ZCode session with no native
    resume path — enough to exercise export, handoff, continue and the CLI.

    The codex session is shaped like a real terminal-UI rollout started in
    VS Code's terminal (``originator=codex-tui`` with ``source=vscode``). That
    is the one Codex shape ``codex resume`` applies to, and the resume answer
    is re-derived from these labels at read time -- a session produced by the
    VS Code extension itself is not resumable and would not fit the fixture.
    """
    from voyager.model import new_event, new_session
    from voyager.store import Store

    store = Store(tmp_path / "index.db")

    src_a = tmp_path / "rollout-codex.jsonl"
    src_a.write_text("{}\n", encoding="utf-8")
    a = new_session(
        id=CODEX_SID, provider="codex", native_session_id=CODEX_NATIVE,
        title="fix the parser", started_at=1757000000.0, updated_at=1757000100.0,
        cwd="E:/proj/demo", repo_root="E:/proj/demo",
        git_remote="git@github.com:u/demo.git", git_branch="main",
        git_commit="abc1234def5678", model="gpt-5-codex",
        message_count=2, tool_count=1, can_resume=True, can_fork=True,
        resume_cmd=f"codex resume {CODEX_NATIVE}",
        metadata={"usage_totals": {"input": 100, "output": 20}},
        raw_metadata={"originator": "codex-tui", "source": "vscode",
                      "surface": "cli",
                      "surface_evidence": "session_meta.originator"},
    )
    events_a = [
        new_event(sid=CODEX_SID, ts=1757000000.0, seq=1, kind="user", role="user",
                  content="fix the parser"),
        new_event(sid=CODEX_SID, ts=1757000010.0, seq=2, kind="reasoning",
                  role="assistant", content="look at parser.py"),
        new_event(sid=CODEX_SID, ts=1757000020.0, seq=3, kind="tool_call",
                  role="assistant", tool_name="shell_command", tool_call_id="c1",
                  command="python -m pytest -q",
                  tool_input='{"command":"python -m pytest -q"}'),
        new_event(sid=CODEX_SID, ts=1757000030.0, seq=4, kind="tool_result",
                  role="tool", tool_call_id="c1", tool_output="all good",
                  exit_code=0),
        new_event(sid=CODEX_SID, ts=1757000040.0, seq=5, kind="error",
                  role="system", content="flaky network call"),
        new_event(sid=CODEX_SID, ts=1757000050.0, seq=6, kind="assistant",
                  role="assistant", content="parser fixed",
                  file_path="E:/proj/demo/parser.py"),
    ]
    store.replace_session(a, events_a, "codex", src_a)

    src_b = tmp_path / "db.sqlite"
    src_b.write_bytes(b"")
    b = new_session(
        id=ZCODE_SID, provider="zcode", native_session_id="sess_z9",
        title="装修 README", started_at=1757000000.0, updated_at=1757000000.0,
        cwd="E:/code/voyager", repo_root="E:/code/voyager",
        model="anthropic:claude-sonnet", message_count=1, tool_count=0,
        can_resume=False, resume_cmd=None,
    )
    events_b = [
        new_event(sid=ZCODE_SID, ts=1757000000.0, seq=1, kind="user", role="user",
                  content="给 README 加个架构图"),
    ]
    store.replace_session(b, events_b, "zcode", src_b)

    yield store
    store.close()


@pytest.fixture
def codex_row(indexed_store):
    """The synthetic codex session row (resumable, full event mix)."""
    row, ambiguous = indexed_store.session(CODEX_SID)
    assert row is not None and not ambiguous, "codex fixture row missing"
    return row


@pytest.fixture
def zcode_row(indexed_store):
    """The synthetic ZCode session row (no native resume path)."""
    row, ambiguous = indexed_store.session(ZCODE_SID)
    assert row is not None and not ambiguous, "zcode fixture row missing"
    return row


def patch_adapter_paths(monkeypatch, ad, **values):
    """Monkeypatch module-level path globals on an adapter's module."""
    import importlib
    mod = importlib.import_module(type(ad).__module__)
    for k, v in values.items():
        monkeypatch.setattr(mod, k, v)


@pytest.fixture
def synthetic_trio(tmp_path):
    """Create three synthetic sessions modeling:
    Session 1 (Codex, ts=1000): Propose Approach X (XML).
    Session 2 (Claude, ts=2000): Reject Approach X for Approach Y (JSON).
    Session 3 (Grok, ts=3000): Implement Approach Y.
    """
    db_file = tmp_path / "continuity_test.db"
    store = Store(db_file)
    dummy_src = tmp_path / "dummy.jsonl"
    dummy_src.write_text("{}", encoding="utf-8")

    # Session 1: Propose Approach X
    s1 = new_session(
        id="codex:sess-1",
        provider="codex",
        native_session_id="sess-1",
        title="Session 1: Propose X",
        started_at=1000.0,
        updated_at=1050.0,
        repo_root=str(tmp_path),
        cwd=str(tmp_path),
    )
    evs1 = [
        new_event(sid="codex:sess-1", seq=1, kind="user", ts=1000.0,
                  content="We need a structured data format for config."),
        new_event(sid="codex:sess-1", seq=2, kind="tool_call", ts=1010.0,
                  tool_name="shell", command="ls -la", file_path="config.xml"),
        new_event(sid="codex:sess-1", seq=3, kind="assistant", ts=1050.0,
                  content="I propose Approach X: use XML for all configurations."),
    ]
    store.replace_session(s1, evs1, "codex", dummy_src)

    # Session 2: Reject Approach X for Y
    s2 = new_session(
        id="claude:sess-2",
        provider="claude",
        native_session_id="sess-2",
        title="Session 2: Reject X for Y",
        started_at=2000.0,
        updated_at=2050.0,
        repo_root=str(tmp_path),
        cwd=str(tmp_path),
    )
    evs2 = [
        new_event(sid="claude:sess-2", seq=1, kind="user", ts=2000.0,
                  content="Review the XML config proposal."),
        new_event(sid="claude:sess-2", seq=2, kind="tool_call", ts=2010.0,
                  tool_name="shell", command="pytest tests/test_config.py", exit_code=1),
        new_event(sid="claude:sess-2", seq=3, kind="error", ts=2020.0,
                  content="XML parsing failed: tag mismatch"),
        new_event(sid="claude:sess-2", seq=4, kind="assistant", ts=2050.0,
                  content="Rejected Approach X (XML too verbose/fragile). Use Approach Y (JSON format) instead."),
    ]
    store.replace_session(s2, evs2, "claude", dummy_src)

    # Session 3: Implement Approach Y
    s3 = new_session(
        id="grok:sess-3",
        provider="grok",
        native_session_id="sess-3",
        title="Session 3: Implement Y",
        started_at=3000.0,
        updated_at=3050.0,
        repo_root=str(tmp_path),
        cwd=str(tmp_path),
    )
    evs3 = [
        new_event(sid="grok:sess-3", seq=1, kind="user", ts=3000.0,
                  content="Implement Approach Y (JSON format)."),
        new_event(sid="grok:sess-3", seq=2, kind="tool_call", ts=3010.0,
                  tool_name="shell", command="pytest tests/test_config.py", exit_code=0),
        new_event(sid="grok:sess-3", seq=3, kind="assistant", ts=3050.0,
                  content="Approach Y implemented: JSON parser complete, all tests passing."),
    ]
    store.replace_session(s3, evs3, "grok", dummy_src)

    rows = [store.session("sess-1")[0], store.session("sess-2")[0], store.session("sess-3")[0]]
    yield store, rows
    store.close()
