"""R41 -- sessions that start outside the project folder.

On the user's machine the single largest source of Codex "no context" was a
Codex ChatGPT Project: 463 hooks / 387 sessions whose cwd is
``<home>/.codex/.chatgpt-projects/<id>`` -- a directory inside the provider's
own state folder, never the folder the user thinks the project is in.  Nothing
on disk links the two, so no resolver may guess the link.

Pinned contract:

* a provider state directory never gets a default thread, even with the
  feature on (unrelated chats there must not be mixed into one thread), and
  the result says so instead of reading like an ordinary "no thread";
* the user's explicit ``project bind`` is what joins them: a session started
  there continues the project's default thread, and its own work flows back
  into the project;
* an empty directory has no fingerprint identity: every empty folder shares
  one, so it must never be proposed as a moved project.

Evidence level L3 (handler output); synthetic trajectories; no model called.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from voyager import project_identity as pid
from voyager.store import Store
from tests.test_r41_lifecycle_acceptance import (  # noqa: F401
    default_thread, scan, start, text_of, tid_of, work, world)
from tests.test_r41_persistent_continuity import iso  # noqa: F401


def _open(w):
    return Store(w["db"])


def _chatgpt_project_dir(w, name="g-p-6a9a3948915481919d28d5f6b4467e4b"):
    """The cwd Codex hands the hook inside a ChatGPT Project."""
    d = w["home"] / ".codex" / ".chatgpt-projects" / name
    d.mkdir(parents=True)
    return d


def _enabled(w):
    s = _open(w)
    pid.set_global_auto_thread(s, True)
    s.close()


def _antigravity_leaves_work_in(w, real, sid="agy-s1"):
    start("antigravity", sid, real, w=w)
    work(w, "antigravity", sid, sid, real, adapter_cwd=False)
    scan(w)


def test_provider_state_directory_gets_no_default_thread_and_says_why(world):
    _enabled(world)
    real = world["proj"]
    _antigravity_leaves_work_in(world, real)
    tid = default_thread(world)

    state_dir = _chatgpt_project_dir(world)
    out = start("codex", "cx-chatgpt-1", state_dir, w=world)

    assert out["status"] == "no_thread"
    # Not an ordinary "no thread": the feature is on, and this is why it still
    # did nothing.  Without the reason the log reads exactly like the bug.
    assert out["continuity_info"]["reason"] == "no_default_thread:system_directory:.codex"
    assert out["continuity_info"]["recommended_action"] == "bind_project_directory"
    assert "agy-s1-ev-001" not in (out.get("context") or "")
    s = _open(world)
    try:
        assert [r["n"] for r in s.q("SELECT COUNT(*) AS n FROM projects")] == [1]
        assert [r["n"] for r in s.q(
            "SELECT COUNT(*) AS n FROM threads WHERE origin='project'")] == [1]
        # The session is not parked on the project's thread either.
        assert s.pending_open(tid, "codex") == []
    finally:
        s.close()


def test_explicit_bind_joins_a_provider_directory_to_the_project(world):
    _enabled(world)
    real = world["proj"]
    _antigravity_leaves_work_in(world, real)
    tid = default_thread(world)
    state_dir = _chatgpt_project_dir(world)

    s = _open(world)
    try:
        project = s.thread_get(tid)["project_id"]
        bound = pid.bind_project(s, str(state_dir), project_id=project)
    finally:
        s.close()
    assert bound["status"] == "confirmed" and bound["project_id"] == project

    # Codex, started inside the ChatGPT Project directory, continues the project.
    out = start("codex", "cx-chatgpt-1", state_dir, w=world)
    assert out["status"] == "context_ready", out
    assert tid_of(out) == tid
    assert "agy-s1-ev-001" in text_of(out)
    # Its own work flows back to the project...
    work(world, "codex", "cx-chatgpt-1", "cx-chatgpt-1", state_dir)
    scan(world)
    s = _open(world)
    try:
        assert "codex:cx-chatgpt-1" in set(s.thread_member_ids(tid))
        # ...without a second thread or a second project.
        assert [r["n"] for r in s.q(
            "SELECT COUNT(*) AS n FROM threads WHERE origin='project' AND status='active'")] == [1]
        assert [r["n"] for r in s.q("SELECT COUNT(*) AS n FROM projects")] == [1]
    finally:
        s.close()
    # ...and an agent in the real folder sees it on its next turn.
    nxt = start("antigravity", "agy-s2", real, w=world)
    assert "cx-chatgpt-1-ev-001" in text_of(nxt), text_of(nxt)[:300]


def test_an_unbound_provider_directory_stays_out_of_the_project(world):
    """The guard, not luck: the same Codex session without the bind never
    joins, so the bridge above is the user's doing and nothing else."""
    _enabled(world)
    real = world["proj"]
    _antigravity_leaves_work_in(world, real)
    tid = default_thread(world)
    state_dir = _chatgpt_project_dir(world)

    work(world, "codex", "cx-chatgpt-1", "cx-chatgpt-1", state_dir)
    scan(world)
    s = _open(world)
    try:
        assert "codex:cx-chatgpt-1" not in set(s.thread_member_ids(tid))
    finally:
        s.close()
    nxt = start("antigravity", "agy-s2", real, w=world)
    assert "cx-chatgpt-1-ev-001" not in text_of(nxt)


def test_reused_inode_does_not_inherit_a_deleted_projects_identity(world):
    """Filesystems reuse inode numbers after deletion.  Even if a new empty
    directory happens to get the old directory's (dev, ino), the stale alias
    must not adopt it as a relocation."""
    _enabled(world)
    first = world["iso"] / "inode-first"
    first.mkdir()
    start("codex", "cx-i1", first, w=world)
    s = _open(world)
    try:
        stale = s.thread_get(default_thread(world))["project_id"]
    finally:
        s.close()
    shutil.rmtree(first)

    second = world["iso"] / "inode-second"
    second.mkdir()
    anchors = pid.collect_anchors(str(second))
    s = _open(world)
    try:
        s.con.execute(
            "UPDATE project_aliases SET dev=?, ino=? WHERE project_id=?",
            (anchors["dev"], anchors["ino"], stale))
        s.con.commit()
    finally:
        s.close()

    out = start("codex", "cx-i2", second, w=world)
    info = out["continuity_info"]
    assert info["recommended_action"] != "confirm_relocation", out
    assert "project_relocation_needs_confirmation" not in str(out)
    s = _open(world)
    try:
        new_tid = [r["id"] for r in s.q(
            "SELECT id FROM threads WHERE origin='project' AND status='active'")]
        assert len(new_tid) == 2, new_tid
        fresh = {r["project_id"] for r in s.q(
            "SELECT DISTINCT project_id FROM threads WHERE origin='project' "
            "AND status='active'")}
        assert stale in fresh and len(fresh) == 2, fresh
    finally:
        s.close()


def test_empty_directory_is_never_taken_for_a_moved_project(world):
    """Every empty non-Git directory has the same fingerprint.  A folder that
    was anchored while empty and is gone today must not make the next new,
    empty folder look like its relocation: that asks the user to confirm a
    move that never happened, and a careless yes merges two unrelated
    projects."""
    _enabled(world)
    first = world["iso"] / "empty-first"
    first.mkdir()
    start("codex", "cx-e1", first, w=world)         # anchored while empty
    s = _open(world)
    try:
        stale = s.thread_get(default_thread(world))["project_id"]
        rows = s.q("SELECT fp_hash FROM project_aliases WHERE project_id=?", (stale,))
        assert rows and all(r["fp_hash"] is None for r in rows), (
            "an empty directory must carry no fingerprint", [tuple(r) for r in rows])
    finally:
        s.close()
    shutil.rmtree(first)                              # gone for good

    second = world["iso"] / "empty-second"
    second.mkdir()
    out = start("codex", "cx-e2", second, w=world)
    info = out["continuity_info"]
    assert info["recommended_action"] != "confirm_relocation", out
    assert "project_relocation_needs_confirmation" not in str(out)
    s = _open(world)
    try:
        new_tid = [r["id"] for r in s.q(
            "SELECT id FROM threads WHERE origin='project' AND status='active'")]
        assert len(new_tid) == 2, new_tid
        fresh = [r["project_id"] for r in s.q(
            "SELECT DISTINCT project_id FROM threads WHERE id IN (?, ?)", tuple(new_tid))]
        assert stale in fresh and len(fresh) == 2, fresh
    finally:
        s.close()
