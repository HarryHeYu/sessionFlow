"""R38/E — one data-path resolver for every sessionFlow-owned entry point.

The real user index is never touched: the autouse conftest fixture redirects
``Store()`` and HOME, and every test here either uses a tmp_path database or
calls the resolver directly.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from voyager import cli as cli_mod
from voyager import store as store_mod


def _seed_db(db: Path) -> Path:
    db.parent.mkdir(parents=True, exist_ok=True)
    store = store_mod.Store(db)
    store.close()
    con = sqlite3.connect(str(db))
    con.execute(
        "INSERT INTO sessions(id, provider, native_id, title, source_state) "
        "VALUES(?,?,?,?,?)",
        ("codex:s1", "codex", "s1", "path test", "ACTIVE_SOURCE"),
    )
    con.execute(
        "INSERT INTO events(sid, kind, role, content) VALUES(?,?,?,?)",
        ("codex:s1", "message", "user", "path marker"),
    )
    con.commit()
    con.close()
    return db


def test_voyager_db_overrides_default_everywhere(tmp_path, monkeypatch):
    from voyager import paths

    db = _seed_db(tmp_path / "custom" / "index.db")
    monkeypatch.setenv("VOYAGER_DB", str(db))
    monkeypatch.setattr(store_mod, "default_db_path", paths.default_db_path)

    assert paths.resolve_db_path() == db
    assert store_mod.default_db_path() == db
    assert store_mod.Store().db_path == db
    assert store_mod.open_read().db_path == db


def test_explicit_db_wins_over_env(tmp_path, monkeypatch):
    from voyager import paths

    env_db = tmp_path / "env.db"
    explicit = tmp_path / "explicit.db"
    monkeypatch.setenv("VOYAGER_DB", str(env_db))

    assert paths.resolve_db_path(explicit) == explicit
    assert paths.resolve_db_path_source(explicit) == "explicit"


@pytest.mark.parametrize("value", ["", "relative.db"])
def test_invalid_voyager_db_is_explicit_error(monkeypatch, value):
    from voyager import paths

    monkeypatch.setenv("VOYAGER_DB", value)
    with pytest.raises(paths.VoyagerPathError, match="VOYAGER_DB"):
        paths.resolve_db_path()


def test_empty_explicit_path_is_explicit_error():
    from voyager import paths

    with pytest.raises(paths.VoyagerPathError, match="explicit db path"):
        paths.resolve_db_path("")


def test_voyager_home_changes_default_and_app_dirs(tmp_path, monkeypatch):
    from voyager import paths

    home = tmp_path / "app-home"
    monkeypatch.setenv("VOYAGER_HOME", str(home))
    monkeypatch.delenv("VOYAGER_DB", raising=False)

    assert paths.app_home() == home
    assert paths.resolve_db_path() == home / "index.db"
    assert paths.app_subdir("bundles") == home / "bundles"
    assert paths.resolve_db_path_source() == "VOYAGER_HOME"


def test_specialized_overrides_still_win_over_voyager_home(tmp_path, monkeypatch):
    from voyager.integrations import claude_session_start

    home = tmp_path / "app-home"
    logs = tmp_path / "special-logs"
    monkeypatch.setenv("VOYAGER_HOME", str(home))
    monkeypatch.setenv("VOYAGER_LOG_DIR", str(logs))
    monkeypatch.setattr(claude_session_start, "Path", Path)

    assert claude_session_start._log_dir() == logs


def test_app_dirs_follow_voyager_home(tmp_path, monkeypatch):
    from voyager.continuity import get_bundles_dir
    from voyager.integrations import claude_session_start

    home = tmp_path / "app-home"
    monkeypatch.setenv("VOYAGER_HOME", str(home))
    monkeypatch.delenv("VOYAGER_BUNDLES_DIR", raising=False)
    monkeypatch.delenv("VOYAGER_LOG_DIR", raising=False)
    monkeypatch.delenv("VOYAGER_CONTEXT_DIR", raising=False)

    assert get_bundles_dir() == home / "bundles"
    assert claude_session_start._log_dir() == home / "logs"
    assert claude_session_start._spill_dir() == home / "context"


def test_cli_stats_uses_voyager_db_without_db_flag(tmp_path, monkeypatch, capsys):
    from voyager import paths

    db = _seed_db(tmp_path / "env-index.db")
    monkeypatch.setenv("VOYAGER_DB", str(db))
    monkeypatch.setattr(store_mod, "default_db_path", paths.default_db_path)

    assert cli_mod.main(["stats"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["sessions"] == 1
    assert out["events"] == 1


def test_cli_normalizes_explicit_db_before_cwd_changes(tmp_path, monkeypatch, capsys):
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    _seed_db(Path("rel.db"))

    captured = []
    real_open_read = cli_mod.open_read

    def fake_open_read(path=None):
        captured.append(path)
        return real_open_read(path)

    monkeypatch.setattr(cli_mod, "open_read", fake_open_read)
    assert cli_mod.main(["stats", "--db", "rel.db"]) == 0
    capsys.readouterr()

    assert captured
    assert captured[0].is_absolute()
    assert captured[0] == cwd / "rel.db"


def test_path_report_distinguishes_sources(tmp_path, monkeypatch):
    from voyager import paths

    home = tmp_path / "home"
    db = tmp_path / "elsewhere" / "index.db"
    monkeypatch.setenv("VOYAGER_HOME", str(home))
    monkeypatch.setenv("VOYAGER_DB", str(db))

    report = paths.path_report()
    assert report["home"]["source"] == "VOYAGER_HOME"
    assert report["db"]["source"] == "VOYAGER_DB"
    assert report["db"]["value"] == str(db)
    assert any("explicit" in c or "VOYAGER_DB" in c for c in report["conflicts"]) is False


def test_db_and_home_both_set_keep_distinct_roles(tmp_path, monkeypatch):
    from voyager import paths

    home = tmp_path / "app-home"
    db = tmp_path / "db-dir" / "index.db"
    monkeypatch.setenv("VOYAGER_HOME", str(home))
    monkeypatch.setenv("VOYAGER_DB", str(db))

    assert paths.app_home() == home
    assert paths.resolve_db_path() == db
    assert paths.app_subdir("bundles") == home / "bundles"
    assert paths.resolve_db_path_source() == "VOYAGER_DB"


def test_unicode_and_space_paths(tmp_path, monkeypatch):
    from voyager import paths

    home = tmp_path / "应用 数据" / "voyager home"
    db = tmp_path / "数据库 目录" / "index 库.db"
    monkeypatch.setenv("VOYAGER_HOME", str(home))
    monkeypatch.setenv("VOYAGER_DB", str(db))
    monkeypatch.setattr(store_mod, "default_db_path", paths.default_db_path)

    assert paths.app_home() == home
    assert paths.resolve_db_path() == db
    _seed_db(db)
    assert store_mod.Store().db_path == db


def test_specialized_bundle_and_context_envs_win(tmp_path, monkeypatch):
    from voyager.continuity import get_bundles_dir
    from voyager.integrations import hook_payload

    home = tmp_path / "app-home"
    bundles = tmp_path / "special-bundles"
    context = tmp_path / "special-context"
    monkeypatch.setenv("VOYAGER_HOME", str(home))
    monkeypatch.setenv("VOYAGER_BUNDLES_DIR", str(bundles))
    monkeypatch.setenv("VOYAGER_CONTEXT_DIR", str(context))

    assert get_bundles_dir() == bundles
    assert hook_payload.spill_dir() == context


def test_default_home_is_unchanged_when_env_unset(monkeypatch):
    from voyager import paths

    monkeypatch.delenv("VOYAGER_HOME", raising=False)
    monkeypatch.delenv("VOYAGER_DB", raising=False)
    assert paths.app_home() == Path.home() / ".voyager"
    assert paths.resolve_db_path() == Path.home() / ".voyager" / "index.db"


def test_launcher_shim_follows_voyager_home(tmp_path, monkeypatch):
    from voyager.integrations.grok import GrokIntegration

    home = tmp_path / "app-home"
    monkeypatch.setenv("VOYAGER_HOME", str(home))
    gi = GrokIntegration()
    assert gi.voyager_bin == home / "bin"
    # Provider-native home is deliberately not moved by VOYAGER_HOME.
    assert gi.grok_home == Path.home() / ".grok"


def test_cli_subprocess_inherits_voyager_db(tmp_path):
    db = _seed_db(tmp_path / "env-index.db")
    env = dict(os.environ)
    env.pop("VOYAGER_HOME", None)
    env["VOYAGER_DB"] = str(db)
    env["VOYAGER_NO_SYNC"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])

    proc = subprocess.run(
        [sys.executable, "-m", "voyager.cli", "stats"],
        capture_output=True, text=True, encoding="utf-8", env=env,
        cwd=str(tmp_path))
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["sessions"] == 1


def test_junction_path_is_kept_as_the_configured_path(tmp_path, monkeypatch):
    from voyager import paths

    target = tmp_path / "real-home"
    target.mkdir()
    link = tmp_path / "junction-home"
    if os.name == "nt":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or b"").decode(
                "utf-8", "replace")
            pytest.skip(f"cannot create junction: {detail}")
    else:
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError as e:
            pytest.skip(f"cannot create symlink: {e}")

    monkeypatch.setenv("VOYAGER_HOME", str(link))
    monkeypatch.delenv("VOYAGER_DB", raising=False)
    assert paths.app_home() == link
    assert paths.resolve_db_path() == link / "index.db"
    _seed_db(link / "index.db")
    assert (target / "index.db").exists()
