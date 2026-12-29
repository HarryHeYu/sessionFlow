"""R41 default project thread: low-friction continuity without a manual thread.

Derived from the real index (five WorkThreads, all sessionFlow test repos) and
from sessionFlow's own hook status logs (784 Antigravity + 11 ZCode
``no_thread``; 1129 Codex ``no_auto_attach``): continuity never existed in the
user's everyday projects because a WorkThread only came from an explicit
command. These tests pin the state machine and its invariants:

  I1  at most one ACTIVE default thread per project (atomic token)
  I2  an explicit thread always wins; several explicit ones stay AMBIGUOUS
  I3  never across projects
  I4  an archived default thread is never re-created behind the user's back
  I5  nothing is created without the user's authorization
  I6  creating a default thread adopts no earlier session (history is a
      retrieval hint, not context)
  I7  off by default
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
from pathlib import Path

import pytest

from voyager import project_identity as pid
from voyager.store import Store
from voyager.startup import startup_continuity
from tests.test_r41_persistent_continuity import (  # noqa: F401  (fixture `iso`)
    iso, _git, _make_git_repo, _put, _put_repo)


def _project(iso, name="alpha", git=True):
    p = iso / "projects" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    if git:
        _make_git_repo(p, "project " + name)
    else:
        p.mkdir(parents=True, exist_ok=True)
        (p / "notes.txt").write_text("non-git project", encoding="utf-8")
    return p


def _enable(s):
    assert pid.set_global_auto_thread(s, True)["enabled"] is True


def _defaults(s):
    return s.q("SELECT id, status, project_id, repo_root, title FROM threads "
               "WHERE origin='project' ORDER BY created_at")


def _history(iso, s, repo, provider, native, tag):
    return _put_repo(s, iso, str(repo), provider, native, tag)


# --- I7 / I5: nothing without authorization ---------------------------------

def test_i7_off_by_default_a_new_project_gets_no_thread(iso):
    p = _project(iso)
    s = Store(iso / "voyager.db")
    r = startup_continuity("codex", cwd=str(p), native_session_id="c1", store=s,
                           compile_context=False)
    assert not r.continuity_available
    assert r.auto_attach_reason == "no_active_workthread_for_repo"
    assert _defaults(s) == []
    assert pid.global_auto_thread_enabled(s) is False
    s.close()


def test_i5_disabled_globally_even_when_a_project_opt_in_is_absent(iso):
    p = _project(iso)
    s = Store(iso / "voyager.db")
    _enable(s)
    pid.set_global_auto_thread(s, False)
    startup_continuity("codex", cwd=str(p), native_session_id="c1", store=s,
                       compile_context=False)
    assert _defaults(s) == []
    s.close()


def test_i5_with_the_feature_off_nothing_is_written_not_even_the_schema(iso):
    """I5 for the creation function itself: with no authorization it returns
    before it touches anything -- on an index that predates the identity
    tables, not even the tables appear."""
    p = _project(iso)
    s = Store(iso / "voyager.db")
    s.con.execute("DROP TABLE project_aliases")
    s.con.execute("DROP TABLE projects")
    s.con.execute("DELETE FROM meta WHERE key='project_identity_schema_version'")
    s.con.commit()

    out = pid.ensure_default_project_thread(s, str(p))

    assert out["status"] == "skipped"
    assert out["reason"] == "auto_project_thread_disabled"
    tables = {r["name"] for r in s.q(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "projects" not in tables and "project_aliases" not in tables
    assert s.meta_get("project_identity_schema_version") is None
    assert _defaults(s) == []
    s.close()


# --- the per-project switch is authorization in its own right ---------------

def _known_project_without_a_thread(s, path):
    """The project is on record with only its switch: no default thread."""
    res = pid.set_project_auto_thread(s, str(path), False)
    assert res["status"] == "disabled" and res["project_id"], res
    return res["project_id"]


def test_project_opt_in_alone_authorizes_an_automatic_start(iso):
    """With the global switch off, a project set to on gets its default thread
    at the first start, and one set to off does not -- the per-project switch
    is what decides, with nothing else to tell the two apart."""
    on_p, off_p = _project(iso, "optin"), _project(iso, "optout")
    s = Store(iso / "voyager.db")
    on_id = _known_project_without_a_thread(s, on_p)
    off_id = _known_project_without_a_thread(s, off_p)
    s.con.execute("UPDATE projects SET auto_thread=1 WHERE id=?", (on_id,))
    s.con.commit()
    assert pid.global_auto_thread_enabled(s) is False
    assert _defaults(s) == []

    r_on = startup_continuity("codex", cwd=str(on_p), native_session_id="c1",
                              store=s, compile_context=False)
    r_off = startup_continuity("claude", cwd=str(off_p), native_session_id="c2",
                               store=s, compile_context=False)

    d = _defaults(s)
    assert r_on.thread_id and len(d) == 1 and d[0]["project_id"] == on_id, (
        "the project's own opt-in did not authorize its default thread", r_on.auto_attach_reason)
    assert not r_off.continuity_available
    assert r_off.auto_attach_reason == "no_default_thread:project_continuity_disabled"
    assert r_off.recommended_action == "enable_project_continuity"
    s.close()


def test_project_off_before_the_project_is_known_blocks_a_later_start(iso):
    """Turning a project off is a decision about that project, not about a row
    that happens to exist: recorded before sessionFlow has ever resolved the
    directory, it still holds after the user enables the feature globally."""
    p = _project(iso, "quiet")
    s = Store(iso / "voyager.db")
    assert pid.resolve_project(s, str(p))["project_id"] is None      # never seen

    off = pid.set_project_auto_thread(s, str(p), False)

    assert off["status"] == "disabled" and off["project_id"], off
    assert _defaults(s) == [], "turning a project off must not make a thread"
    _enable(s)                                                        # enabled globally later
    r = startup_continuity("codex", cwd=str(p), native_session_id="c1", store=s,
                           compile_context=False)
    assert not r.continuity_available and _defaults(s) == []
    assert r.auto_attach_reason == "no_default_thread:project_continuity_disabled"
    # ...and the same directory's opt-in lifts it again.
    assert pid.set_project_auto_thread(s, str(p), True)["status"] == "enabled"
    assert len(_defaults(s)) == 1
    s.close()


def test_turning_off_a_directory_that_does_not_exist_fails_and_writes_nothing(iso):
    s = Store(iso / "voyager.db")
    missing = iso / "projects" / "not-there"
    out = pid.set_project_auto_thread(s, str(missing), False)
    assert out["status"] == "failed" and out["reason"] == "directory_not_anchored"
    assert s.q("SELECT COUNT(*) AS n FROM projects")[0]["n"] == 0
    s.close()


def test_turning_off_never_settles_an_unconfirmed_relocation(iso):
    """A directory that merely looks like a moved project must not be bound to
    that project by an ``off``: the user asked to switch something off, not to
    confirm an identity, and a wrong guess would switch off the wrong project."""
    old = _project(iso, "origin", git=False)
    s = Store(iso / "voyager.db")
    old_id = _known_project_without_a_thread(s, old)
    twin = iso / "projects" / "twin"
    shutil.copytree(old, twin)
    shutil.rmtree(old)                              # the original is gone for good
    assert pid.resolve_project(s, str(twin))["status"] == "needs_confirmation"

    out = pid.set_project_auto_thread(s, str(twin), False)

    assert out["status"] == "failed", out
    assert out["reason"] == "project_identity_needs_confirmation"
    assert old_id in (out.get("candidates") or [])
    assert pid.resolve_project(s, str(twin), allow_auto_alias=False)["project_id"] is None, \
        "off confirmed the relocation on the user's behalf"
    s.close()


# --- the acceptance path: no create / merge / handoff ------------------------

def test_fresh_project_gets_continuity_across_agents_without_any_manual_thread(iso):
    p = _project(iso)
    s = Store(iso / "voyager.db")
    _enable(s)

    # First agent starts in a project sessionFlow has never seen.
    r1 = startup_continuity("codex", cwd=str(p), native_session_id="codex-1",
                            store=s, compile_context=False)
    assert r1.continuity_available, r1.auto_attach_reason
    d = _defaults(s)
    assert len(d) == 1 and d[0]["status"] == "active" and d[0]["project_id"]
    tid = d[0]["id"]
    assert r1.thread_id == tid
    assert dict(s.thread_get(tid))["origin"] == "project"
    assert s.thread_member_ids(tid) == [], "a brand-new thread must adopt nothing"

    # The session is indexed; the pending slot attaches it by identity.
    _put(s, iso, "codex", "codex-1", "codexFirstWork", 0, 3, repo=str(p))
    from voyager.auto import resolve_pending_attaches
    resolve_pending_attaches(s)
    assert s.thread_member_ids(tid) == ["codex:codex-1"]

    # A second agent starts in the same project: it receives the first one's work.
    r2 = startup_continuity("antigravity", cwd=str(p), native_session_id="ag-conv-7",
                            store=s)
    assert r2.thread_id == tid and r2.attach_status == "pending_resolve", (
        r2.thread_id, r2.attach_status)
    assert "codexFirstWork-ev-002" in (r2.context or "")

    # The second agent's session is indexed and attaches as well.
    _put(s, iso, "antigravity", "ag-conv-7", "antigravityReply", 0, 2,
         repo=None, cwd_override=None)
    resolve_pending_attaches(s)
    assert set(s.thread_member_ids(tid)) == {"codex:codex-1", "antigravity:ag-conv-7"}

    # Flow-back: a NEW session of the first agent sees the second agent's work.
    r3 = startup_continuity("codex", cwd=str(p), native_session_id="codex-2", store=s)
    assert r3.thread_id == tid
    assert "antigravityReply-ev-001" in (r3.context or ""), (
        "the first agent's next session did not receive the second agent's work")
    assert len(_defaults(s)) == 1, "a second default thread was created"
    s.close()


def test_project_level_opt_in_overrides_a_disabled_global_switch(iso):
    p = _project(iso, "optin")
    s = Store(iso / "voyager.db")
    on = pid.set_project_auto_thread(s, str(p), True)
    assert on["status"] == "enabled"
    r = startup_continuity("codex", cwd=str(p), native_session_id="c1", store=s,
                           compile_context=False)
    assert r.thread_id == on["thread_id"], "the project's thread was not used"
    assert len(_defaults(s)) == 1
    s.close()


# --- I2: explicit threads always win ----------------------------------------

def test_i2_explicit_thread_wins_and_is_never_ambiguity_against_the_default(iso):
    p = _project(iso)
    s = Store(iso / "voyager.db")
    _enable(s)
    # An explicit thread exists first: no default thread is created at all.
    sid = _put_repo(s, iso, str(p), "claude", "c0", "explicitHistory")
    t_explicit = s.thread_create(repo_root=str(p), title="explicit task")
    s.thread_attach(t_explicit, sid)
    r = startup_continuity("codex", cwd=str(p), native_session_id="c1", store=s,
                           compile_context=False)
    assert r.thread_id == t_explicit and _defaults(s) == []

    # The user archives it; the default thread takes over, and re-opening the
    # explicit one makes it win again instead of raising an ambiguity.
    s.thread_set_status(t_explicit, "archived")
    r2 = startup_continuity("codex", cwd=str(p), native_session_id="c2", store=s,
                            compile_context=False)
    assert r2.thread_id and r2.thread_id != t_explicit
    assert len(_defaults(s)) == 1
    s.thread_set_status(t_explicit, "active")
    r3 = startup_continuity("codex", cwd=str(p), native_session_id="c3", store=s,
                            compile_context=False)
    assert r3.thread_id == t_explicit, (r3.thread_id, r3.attach_status)
    assert r3.attach_status != "ERROR_AMBIGUOUS_WORKTHREAD"

    # Two explicit threads keep the ambiguity refusal, default thread or not.
    t2 = s.thread_create(repo_root=str(p), title="second explicit task")
    r4 = startup_continuity("codex", cwd=str(p), native_session_id="c4", store=s,
                            compile_context=False)
    assert r4.attach_status == "ERROR_AMBIGUOUS_WORKTHREAD"
    assert r4.thread_id is None
    s.close()


def test_i2_same_precedence_on_the_mcp_discovery_surface(iso):
    from voyager.auto import discover_continuity
    p = _project(iso)
    s = Store(iso / "voyager.db")
    _enable(s)
    startup_continuity("codex", cwd=str(p), native_session_id="c1", store=s,
                       compile_context=False)
    d = _defaults(s)[0]["id"]

    disc = discover_continuity(s, cwd=str(p))
    assert disc["status"] == "success" and disc["active_thread"]["id"] == d
    assert disc["origin"] == "project"

    t_explicit = s.thread_create(repo_root=str(p), title="explicit task")
    disc2 = discover_continuity(s, cwd=str(p))
    assert disc2["active_thread"]["id"] == t_explicit and disc2["origin"] == "explicit"
    s.close()


# --- I6: earlier sessions are retrievable, never adopted --------------------

def test_i6_earlier_sessions_are_hinted_not_adopted(iso):
    p = _project(iso)
    s = Store(iso / "voyager.db")
    old_a = _history(iso, s, p, "antigravity", "old-1", "ancientAntigravity")
    old_b = _history(iso, s, p, "zcode", "old-2", "ancientZcode")
    _enable(s)

    r = startup_continuity("codex", cwd=str(p), native_session_id="codex-1", store=s)
    tid = r.thread_id
    assert s.thread_member_ids(tid) == []
    assert not s.attached_to_any_thread(old_a) and not s.attached_to_any_thread(old_b)
    # Nothing of the earlier work is injected; with no member there is no L1 at all.
    assert "ancient" not in (r.context or "") and "newWork" not in (r.context or "")
    # Once the thread has a member, earlier sessions surface as a bounded hint.
    _put(s, iso, "codex", "codex-1", "newWork", 0, 2, repo=str(p))
    from voyager.auto import resolve_pending_attaches
    resolve_pending_attaches(s)
    r2 = startup_continuity("zcode", cwd=str(p), native_session_id="z-new", store=s)
    ctx = r2.context or ""
    assert "ancientAntigravity-marker" not in ctx and "ancientZcode-marker" not in ctx
    assert "[Project History" in ctx and "2 earlier session(s)" in ctx, ctx
    assert s.thread_member_ids(tid) == ["codex:codex-1"]
    s.close()


# --- I1: one active default thread per project, under concurrency -----------

def test_i1_second_active_default_thread_for_one_project_is_rejected(iso):
    p = _project(iso)
    s = Store(iso / "voyager.db")
    _enable(s)
    tid = startup_continuity("codex", cwd=str(p), native_session_id="c1", store=s,
                             compile_context=False).thread_id
    prj = s.thread_get(tid)["project_id"]
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        s.con.execute(
            "INSERT INTO threads(id, repo_root, title, created_at, updated_at,"
            " status, origin, project_id) VALUES('thr_dup','x','dup',1,1,"
            "'active','project',?)", (prj,))
    s.con.rollback()
    # Idempotent: asking again yields the same thread, never a second one.
    again = pid.ensure_default_project_thread(s, str(p), repo_root=str(p))
    assert again["status"] == "existing" and again["thread_id"] == tid
    assert len(_defaults(s)) == 1
    s.close()


def test_i1_concurrent_starts_create_exactly_one_default_thread(iso):
    p = _project(iso)
    s = Store(iso / "voyager.db")
    _enable(s)
    s.close()
    results, barrier = [], threading.Barrier(6)

    def starter():
        st = Store(iso / "voyager.db")
        barrier.wait(timeout=30)
        try:
            results.append(pid.ensure_default_project_thread(st, str(p), repo_root=str(p)))
        finally:
            st.close()

    threads = [threading.Thread(target=starter) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    s = Store(iso / "voyager.db")
    made = [r for r in results if r["thread_id"]]
    assert len(made) == 6, results
    assert len({r["thread_id"] for r in made}) == 1, results
    assert sum(1 for r in made if r["status"] == "created") == 1, results
    assert len(_defaults(s)) == 1
    # One project row for the directory too: two would be a permanent ambiguity.
    ino = pid.collect_anchors(str(p))["ino"]
    owners = s.q("SELECT DISTINCT project_id FROM project_aliases WHERE ino=?", (ino,))
    assert len(owners) == 1, [dict(o) for o in owners]
    s.close()


# --- I4 / lifecycle: archive is respected; on / off are explicit -------------

def test_i4_archiving_retires_the_default_thread_until_explicitly_re_enabled(iso):
    p = _project(iso)
    s = Store(iso / "voyager.db")
    _enable(s)
    tid = startup_continuity("codex", cwd=str(p), native_session_id="c1", store=s,
                             compile_context=False).thread_id
    s.thread_set_status(tid, "archived")

    r = startup_continuity("codex", cwd=str(p), native_session_id="c2", store=s,
                           compile_context=False)
    assert not r.continuity_available, "an archived default thread was re-created"
    assert len(_defaults(s)) == 1 and _defaults(s)[0]["status"] == "archived"
    assert r.recommended_action == "enable_project_continuity"

    # Explicit re-enable creates a fresh default thread; the old one stays retired.
    on = pid.set_project_auto_thread(s, str(p), True)
    assert on["status"] == "enabled"
    r2 = startup_continuity("codex", cwd=str(p), native_session_id="c3", store=s,
                            compile_context=False)
    assert r2.thread_id and r2.thread_id != tid
    assert [d["status"] for d in _defaults(s)] == ["archived", "active"]

    # Project-level off retires it and blocks re-creation even though global is on.
    off = pid.set_project_auto_thread(s, str(p), False)
    assert off["status"] == "disabled" and off["retired_thread"] == r2.thread_id
    r3 = startup_continuity("codex", cwd=str(p), native_session_id="c4", store=s,
                            compile_context=False)
    assert not r3.continuity_available
    assert len(_defaults(s)) == 2
    s.close()


# --- I3 / eligibility: never a system directory, never an unverified project -

@pytest.mark.parametrize("rel", [
    ".codex/.chatgpt-projects/g-p-abc", "AppData/Local/Temp/scratch",
    "Program Files/WindowsApps/OpenAI.Codex_26.1201.5006.0_x64/app",
])
def test_system_directories_never_get_a_default_thread(iso, rel):
    p = iso / "sys" / rel
    p.mkdir(parents=True, exist_ok=True)
    s = Store(iso / "voyager.db")
    _enable(s)
    out = pid.ensure_default_project_thread(s, str(p), repo_root=str(p))
    assert out["thread_id"] is None and out["reason"], out
    assert _defaults(s) == []
    s.close()


def test_home_and_drive_root_are_ineligible(iso, monkeypatch):
    s = Store(iso / "voyager.db")
    _enable(s)
    home = iso / "homeuser"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    for path in (home, Path(home.anchor)):
        out = pid.ensure_default_project_thread(s, str(path), repo_root=str(path))
        assert out["thread_id"] is None and out["reason"] == (
            "home_directory" if path == home else "filesystem_root"), out
    assert _defaults(s) == []
    s.close()


def test_unverified_relocation_gets_no_default_thread(iso):
    # Non-Git project moved across volumes: identity needs the user's confirmation.
    p0 = _project(iso, "nogit", git=False)
    s = Store(iso / "voyager.db")
    _enable(s)
    t0 = startup_continuity("codex", cwd=str(p0), native_session_id="c0", store=s,
                            compile_context=False).thread_id
    assert t0
    p1 = iso / "elsewhere" / "nogit"
    p1.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(p0, p1)   # copy+delete stands in for a cross-volume move
    for dr, _ds, fns in os.walk(str(p0)):
        for fn in fns:
            os.chmod(os.path.join(dr, fn), 0o666)
    shutil.rmtree(p0)
    s.con.execute("DELETE FROM thread_pending_sessions WHERE thread_id=?", (t0,))
    s.con.commit()

    res = pid.resolve_project(s, str(p1))
    assert res["status"] == "needs_confirmation", res
    out = pid.ensure_default_project_thread(s, str(p1), repo_root=str(p1))
    assert out["thread_id"] is None and "needs_confirmation" in out["reason"], out
    assert len(_defaults(s)) == 1
    # The user confirms; the existing default thread is what comes back.
    ok = pid.confirm_relocation(s, str(p1), thread_id=t0)
    assert ok["status"] == "confirmed"
    r = startup_continuity("codex", cwd=str(p1), native_session_id="c1", store=s,
                           compile_context=False)
    assert r.thread_id == t0, (r.thread_id, r.attach_status)
    assert len(_defaults(s)) == 1
    s.close()


# --- relocation keeps the default thread; a copy is its own project ---------

def test_move_keeps_default_thread_and_copy_gets_its_own(iso):
    p0 = _project(iso, "mover")
    s = Store(iso / "voyager.db")
    _enable(s)
    sid = _put_repo(s, iso, str(p0), "claude", "c0", "beforeMove")
    tid = startup_continuity("claude", cwd=str(p0), native_session_id="c0", store=s,
                             compile_context=False).thread_id
    s.thread_attach(tid, sid)

    p_copy = iso / "projects" / "mover_copy"
    shutil.copytree(p0, p_copy)
    r_copy = startup_continuity("codex", cwd=str(p_copy), native_session_id="k1", store=s,
                                compile_context=False)
    assert r_copy.thread_id and r_copy.thread_id != tid, "copy merged into original"

    p1 = iso / "projects" / "mover_renamed"
    os.rename(str(p0), str(p1))
    r_moved = startup_continuity("codex", cwd=str(p1), native_session_id="m1", store=s)
    assert r_moved.thread_id == tid, (r_moved.thread_id, r_moved.attach_status)
    assert "beforeMove-marker" in (r_moved.context or "")
    assert len(_defaults(s)) == 2
    s.close()


def test_project_cli_is_the_authorization_surface(iso, capsys):
    from voyager.cli import main

    def run(*argv):
        rc = main(["project", *argv, "--db", str(iso / "voyager.db")])
        return rc, capsys.readouterr().out

    p = _project(iso, "cli")
    rc, out = run("continuity", "status")
    assert rc == 0 and "global: off" in out, out          # I7: off by default
    rc, out = run("continuity", "enable")
    assert rc == 0 and "ON (global)" in out
    rc, out = run("continuity", "on", "--cwd", str(p))
    assert rc == 0 and "default thread thr_" in out, out
    rc, out = run("status", "--cwd", str(p))
    assert rc == 0 and "(default project thread)" in out, out
    rc = main(["thread", "list", "--db", str(iso / "voyager.db")])
    assert rc == 0 and "default project thread" in capsys.readouterr().out
    rc, out = run("continuity", "off", "--cwd", str(p))
    assert rc == 0 and "archived default thread" in out, out
    s = Store(iso / "voyager.db")
    assert [d["status"] for d in _defaults(s)] == ["archived"]
    s.close()


# --- E6: an illegal project path creates no project, alias or thread --------

def _drop_identity_schema(s):
    s.con.execute("DROP TABLE IF EXISTS project_aliases")
    s.con.execute("DROP TABLE IF EXISTS projects")
    s.con.execute("DELETE FROM meta WHERE key='project_identity_schema_version'")
    s.con.commit()


def _identity_tables(s):
    return {r["name"] for r in s.q(
        "SELECT name FROM sqlite_master WHERE type='table'")}


def test_illegal_project_path_never_creates_project_alias_or_thread(iso):
    """E6: a regular file (or a missing path) is not a project directory.

    ``os.stat`` succeeds on a file, so an inode-only check anchored it; the
    forcing ``continuity on`` path skipped eligibility and created a Project
    plus a default WorkThread for ``main.py``.  Every entry must refuse before
    any write, including the additive identity schema.
    """
    p = _project(iso, "legal", git=False)
    f = p / "main.py"
    f.write_text("print('x')\n", encoding="utf-8")
    missing = iso / "projects" / "not-there-e6"
    s = Store(iso / "voyager.db")
    _drop_identity_schema(s)
    # Authorization on record without touching the identity schema, so the
    # non-forcing path reaches the directory guard rather than the off gate.
    s.meta_set(pid.GLOBAL_AUTO_THREAD_KEY, "1")
    # the legal directory itself stays eligible
    assert pid.default_thread_eligibility(
        str(p), pid.collect_anchors(str(p))) == (True, "eligible")

    for bad in (f, missing):
        anchors = pid.collect_anchors(str(bad))
        assert anchors["ino"] is None and anchors["exists"] is False
        assert anchors["is_dir"] is False and anchors["fp_hash"] is None
        assert pid.default_thread_eligibility(str(bad), anchors) == (
            False, "not_a_directory")
        res = pid.resolve_project(s, str(bad), init_schema=False)
        assert res["status"] == "no_project" and res["project_id"] is None
        assert res["reason"] == "not_a_directory"
        for force in (False, True):
            out = pid.ensure_default_project_thread(
                s, str(bad), repo_root=str(bad), force_new=force)
            assert out["status"] == "skipped" and out["thread_id"] is None
            assert out["reason"] == "directory_not_anchored", out
        for enabled in (True, False):
            out = pid.set_project_auto_thread(s, str(bad), enabled)
            assert out["status"] == "failed", out
            assert out["reason"] == "directory_not_anchored", out

    tables = _identity_tables(s)
    assert "projects" not in tables and "project_aliases" not in tables
    assert s.meta_get("project_identity_schema_version") is None
    assert s.q("SELECT COUNT(*) AS n FROM threads")[0]["n"] == 0

    for bad in (f, missing):
        # hook path and the API/DSH entry share the same guard (opening a
        # Store may create the additive schema, but no business row may appear)
        r = startup_continuity("codex", cwd=str(bad), native_session_id="c1",
                               store=s, compile_context=False)
        assert r.thread_id is None and not r.continuity_available
        from voyager import api as _api
        resp = _api.handle_request(
            {"op": "dsh_session_start",
             "params": {"cwd": str(bad), "native_session_id": "dsh-1"}},
            db=iso / "voyager.db")
        assert resp["result"]["thread_id"] is None, resp
    assert s.q("SELECT COUNT(*) AS n FROM projects")[0]["n"] == 0
    assert s.q("SELECT COUNT(*) AS n FROM project_aliases")[0]["n"] == 0
    assert s.q("SELECT COUNT(*) AS n FROM threads")[0]["n"] == 0
    s.close()


def test_illegal_project_path_is_rejected_by_bind_confirm_and_cli(iso, capsys):
    from voyager.cli import main

    p = _project(iso, "legal2", git=False)
    f = p / "notes.txt"
    f.write_text("x", encoding="utf-8")
    missing = iso / "projects" / "missing2"
    s = Store(iso / "voyager.db")
    _enable(s)
    t = s.thread_create(repo_root=str(p), title="t")
    prj = s.thread_get(t)["project_id"]
    assert prj
    before = {
        "projects": s.q("SELECT COUNT(*) AS n FROM projects")[0]["n"],
        "aliases": s.q("SELECT COUNT(*) AS n FROM project_aliases")[0]["n"],
        "threads": s.q("SELECT COUNT(*) AS n FROM threads")[0]["n"],
    }
    for bad in (f, missing):
        for call in (
            lambda: pid.bind_project(s, str(bad), thread_id=t),
            lambda: pid.bind_project(s, str(bad), project_id=prj),
            lambda: pid.confirm_relocation(s, str(bad), thread_id=t),
        ):
            with pytest.raises(ValueError) as ei:
                call()
            assert "directory_not_anchored" in str(ei.value)
        rc = main(["project", "continuity", "on", "--cwd", str(bad),
                   "--db", str(iso / "voyager.db")])
        err = capsys.readouterr().err
        assert rc == 1 and "directory_not_anchored" in err, (rc, err)
        rc = main(["project", "continuity", "off", "--cwd", str(bad),
                   "--db", str(iso / "voyager.db")])
        err = capsys.readouterr().err
        assert rc == 1 and "directory_not_anchored" in err, (rc, err)
        rc = main(["project", "bind", "--path", str(bad), "--project", prj,
                   "--db", str(iso / "voyager.db")])
        err = capsys.readouterr().err
        assert rc == 1 and "directory_not_anchored" in err, (rc, err)
        rc = main(["project", "confirm", "--path", str(bad), "--thread", t,
                   "--db", str(iso / "voyager.db")])
        err = capsys.readouterr().err
        assert rc == 1 and "directory_not_anchored" in err, (rc, err)
    after = {
        "projects": s.q("SELECT COUNT(*) AS n FROM projects")[0]["n"],
        "aliases": s.q("SELECT COUNT(*) AS n FROM project_aliases")[0]["n"],
        "threads": s.q("SELECT COUNT(*) AS n FROM threads")[0]["n"],
    }
    assert after == before
    s.close()


def test_legal_directory_forms_share_one_project_and_reuse_the_alias(iso):
    p = _project(iso, "legalgit", git=True)
    s = Store(iso / "voyager.db")
    _enable(s)
    on = pid.set_project_auto_thread(s, str(p), True)
    assert on["status"] == "enabled", on
    prj, tid = on["project_id"], on["thread_id"]
    again = pid.set_project_auto_thread(s, str(p), True)
    assert again["status"] == "enabled" and again["project_id"] == prj
    assert again["thread_id"] == tid and again["created"] is False

    # a subdirectory of the Git project resolves to the same project and gets
    # no second project or default thread
    sub = p / "pkg" / "sub"
    sub.mkdir(parents=True)
    (sub / "a.py").write_text("x", encoding="utf-8")
    res_sub = pid.resolve_project(s, str(sub))
    assert res_sub["project_id"] == prj, res_sub
    out_sub = pid.ensure_default_project_thread(
        s, str(sub), repo_root=str(sub), force_new=True)
    assert out_sub["status"] == "existing" and out_sub["thread_id"] == tid

    if os.name == "nt":
        res_case = pid.resolve_project(s, str(p).upper())
        assert res_case["project_id"] == prj, res_case
        link = iso / "projects" / "legalgit_link"
        import _winapi
        _winapi.CreateJunction(str(p), str(link))
        res_j = pid.resolve_project(s, str(link))
        assert res_j["project_id"] == prj, res_j
        out_j = pid.ensure_default_project_thread(
            s, str(link), repo_root=str(link), force_new=True)
        assert out_j["status"] == "existing" and out_j["thread_id"] == tid

    assert s.q("SELECT COUNT(*) AS n FROM projects")[0]["n"] == 1
    assert s.q("SELECT COUNT(*) AS n FROM threads WHERE origin='project'")[0]["n"] == 1
    s.close()


# --- Phase D: transient WAL contention is retried, bounded, never swallowed --

def test_transient_wal_readonly_error_is_retried_and_bounded(iso, monkeypatch):
    import sqlite3

    assert pid._retryable_operational(
        sqlite3.OperationalError("attempt to write a readonly database"))
    assert pid._retryable_operational(
        sqlite3.OperationalError("database is locked"))
    assert not pid._retryable_operational(
        sqlite3.OperationalError("no such table: threads"))

    p = _project(iso, "wal")
    s = Store(iso / "voyager.db")
    _enable(s)
    real = pid.init_project_schema
    calls = {"n": 0}

    def flaky(target, *, commit=True):
        calls["n"] += 1
        if calls["n"] == 1:
            raise sqlite3.OperationalError("attempt to write a readonly database")
        return real(target, commit=commit)

    monkeypatch.setattr(pid, "init_project_schema", flaky)
    out = pid.ensure_default_project_thread(s, str(p), repo_root=str(p))
    assert out["status"] == "created", out
    assert calls["n"] >= 2, calls   # the first attempt raised, the retry won

    # a genuinely failing path is retried a bounded number of times and the
    # error is still reported, not swallowed
    calls2 = {"n": 0}

    def always_readonly(target, *, commit=True):
        calls2["n"] += 1
        raise sqlite3.OperationalError("attempt to write a readonly database")

    monkeypatch.setattr(pid, "init_project_schema", always_readonly)
    p2 = _project(iso, "wal2")
    out2 = pid.ensure_default_project_thread(s, str(p2), repo_root=str(p2))
    assert out2["status"] == "skipped" and out2["thread_id"] is None
    assert out2["reason"].startswith("schema_unavailable:")
    assert calls2["n"] == 4, calls2
    s.close()


def test_wal_retry_uses_sqlite_error_codes_when_available():
    """R41.2 Phase B: prefer SQLite raw/extended codes, keep 3.10 fallback."""
    import sqlite3

    class Coded(sqlite3.OperationalError):
        def __init__(self, msg, code):
            super().__init__(msg)
            self.sqlite_errorcode = code

    assert pid._retryable_operational(Coded("database is locked", 5))
    assert pid._retryable_operational(Coded("database table is locked", 6))
    assert pid._retryable_operational(Coded("attempt to write a readonly database", 8))
    assert pid._retryable_operational(Coded("attempt to write a readonly database", 1288))
    assert not pid._retryable_operational(Coded("permission denied", 3))
    assert not pid._retryable_operational(Coded("disk I/O error", 10))
    # injected/plain exceptions without a code still use the message fallback
    assert pid._retryable_operational(sqlite3.OperationalError("attempt to write a readonly database"))
    assert not pid._retryable_operational(sqlite3.OperationalError("permission denied"))
