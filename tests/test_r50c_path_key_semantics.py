"""R50-C — path-identity semantics after cross-platform key normalisation.

Red-first counterexamples for two POSIX aggregation defects in the R50-B
``norm_key`` change, plus the Windows-origin alias contract that must keep
working on POSIX hosts and the documented case-alias query behaviour.

The POSIX-only tests are skipped on Windows, where the case-insensitive
filesystem makes the case-variant and backslash-name cases unrepresentable.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from voyager import project_discovery
from voyager import project_identity as pid
from voyager.model import new_event, new_session
from voyager.store import Store
from voyager.verification_harness import ensure_schema


def _seed(tmp_path: Path, db: Path, sid: str, repo) -> None:
    st = Store(db)
    pid.init_project_schema(st)
    ensure_schema(st.con)
    src = tmp_path / (sid.replace(":", "_") + ".jsonl")
    src.write_text("{}", encoding="utf-8")
    evs = [new_event(sid=sid, seq=1, kind="user", ts=1000.0, role="user",
                     content="hello", origin="human")]
    s = new_session(id=sid, provider="codex", native_session_id=sid,
                    title=sid, started_at=1000.0, updated_at=1001.0,
                    repo_root=str(repo), cwd=str(repo), message_count=1,
                    can_resume=True)
    st.replace_session(s, evs, "codex", src)
    st.close()


posix_only = pytest.mark.skipif(
    os.name == "nt", reason="needs a case-sensitive POSIX filesystem")


@posix_only
def test_case_differing_posix_projects_stay_separate(tmp_path):
    """Two POSIX directories that differ only by letter case are two projects:
    they must never share one discovery bucket or one persisted identity key."""
    db = tmp_path / "index.db"
    alpha = tmp_path / "Code" / "Voyager"
    beta = tmp_path / "code" / "voyager"
    alpha.mkdir(parents=True)
    beta.mkdir(parents=True)
    _seed(tmp_path, db, "codex:a1", alpha)
    _seed(tmp_path, db, "codex:a2", beta)

    assert pid.norm_key(str(alpha)) != pid.norm_key(str(beta))
    st = Store(db)

    class RO:
        def q(self, sql, args=()):
            return st.q(sql, args)

    disc = project_discovery.discover_projects(RO())
    st.close()
    assert disc["total"] == 2
    assert len({p["key"] for p in disc["projects"]}) == 2


@posix_only
def test_posix_backslash_filename_is_not_merged_with_slash_path(tmp_path):
    """A backslash is a legal byte in a POSIX filename: ``weird\\name`` is one
    directory and must never merge with ``weird/name``."""
    db = tmp_path / "index.db"
    weird = tmp_path / "weird\\name"
    slash = tmp_path / "weird" / "name"
    weird.mkdir(parents=True)
    slash.mkdir(parents=True)
    assert weird.is_dir() and slash.is_dir()
    _seed(tmp_path, db, "codex:b1", weird)
    _seed(tmp_path, db, "codex:b2", slash)

    assert pid.norm_key(str(weird)) != pid.norm_key(str(slash))
    st = Store(db)

    class RO:
        def q(self, sql, args=()):
            return st.q(sql, args)

    disc = project_discovery.discover_projects(RO())
    st.close()
    assert disc["total"] == 2


def test_windows_origin_history_is_recognised_on_any_host(tmp_path):
    """Sessions recorded with Windows drive-letter paths (e.g. a Windows agent
    history read on a Linux box) keep one canonical key across spellings."""
    db = tmp_path / "index.db"
    _seed(tmp_path, db, "codex:w1", "E:/code/x")

    st = Store(db)

    class RO:
        def q(self, sql, args=()):
            return st.q(sql, args)

    for form in ("E:/code/x", "e:\\code\\x", "E:\\code\\x", "e:/code/x"):
        disc = project_discovery.discover_projects(RO(), repo=form)
        assert disc["total"] == 1, (form, disc["total"])
    st.close()


@posix_only
def test_case_alias_query_matches_without_merging_identity(tmp_path):
    """A case-variant repo alias still finds the project through the query
    surface, while the canonical key stays exact-case POSIX."""
    db = tmp_path / "index.db"
    alpha = tmp_path / "Code" / "Voyager"
    alpha.mkdir(parents=True)
    _seed(tmp_path, db, "codex:c1", alpha)

    st = Store(db)

    class RO:
        def q(self, sql, args=()):
            return st.q(sql, args)

    disc = project_discovery.discover_projects(RO(), repo=str(alpha).upper())
    assert disc["total"] == 1
    assert disc["projects"][0]["key"] == pid.norm_key(str(alpha))
    st.close()
