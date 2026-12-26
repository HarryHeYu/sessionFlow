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
