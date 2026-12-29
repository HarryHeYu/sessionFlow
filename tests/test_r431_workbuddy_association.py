"""R43.1 — WorkBuddy MCP-assisted session association contract.

Verifies that "current WorkBuddy provider session ID" is NEVER guessed from
cwd or recency: ``voyager_thread_attach`` requires an explicit, already
indexed session id; ``resolve_pending_attaches`` requires identity/slot match;
ambiguity is refused and failed attaches leave state unchanged.
"""
from __future__ import annotations

from voyager.auto import resolve_pending_attaches
from voyager.mcp_server import voyager_context, voyager_thread_attach
from voyager.store import Store
from tests.test_r43_desktop_integration import _seed_session, r43  # noqa: F401


def test_two_workbuddy_sessions_unindexed_new_ambiguous_threads_and_duplicate_attach(r43):
    db = r43["db"]
    repo = r43["alpha_repo"]
    tid_a = r43["t_alpha"]

    # Two active WorkBuddy sessions in ONE project.
    s = Store(db)
    _seed_session(s, r43["root"], "workbuddy", "wb-1", "WB_ONE", repo, start=300, count=2)
    _seed_session(s, r43["root"], "workbuddy", "wb-2", "WB_TWO", repo, start=310, count=2)
    s.close()

    # A third WorkBuddy session that has not entered the index yet.
    before = Store(db)
    members_before = set(before.thread_member_ids(tid_a))
    before.close()
    out = voyager_thread_attach(thread_id=tid_a,
                                session_ids=["workbuddy:wb-not-indexed-yet"])
    assert "not found" in out
    s = Store(db)
    assert set(s.thread_member_ids(tid_a)) == members_before
    s.close()

    # Explicit attach of a known indexed session, repeated -> idempotent.
    out1 = voyager_thread_attach(thread_id=tid_a, session_ids=["workbuddy:wb-1"])
    out2 = voyager_thread_attach(thread_id=tid_a, session_ids=["workbuddy:wb-1"])
    assert "attached" in out1 and "already in" in out2
    s = Store(db)
    assert s.thread_member_ids(tid_a).count("workbuddy:wb-1") == 1
    s.close()

    # Two active WorkThreads on the same cwd: no guessing by recency/cwd.
    s = Store(db)
    s.thread_create(repo_root=repo, title="alpha-second")
    s.close()
    amb = voyager_context(cwd=str(r43["g_alpha"]))
    assert "active WorkThreads" in amb and "nothing was chosen" in amb
    assert "ALPHA_SECRET" not in amb and "BETA_SECRET" not in amb

    # Passing an explicit thread_id resolves the chosen WorkThread.
    ctx = voyager_context(thread_id=tid_a)
    assert "ALPHA_SECRET" in ctx and "BETA_SECRET" not in ctx


def test_pending_attach_mismatch_and_failed_attach_leave_state_unchanged(r43):
    db = r43["db"]
    repo = r43["alpha_repo"]
    tid = r43["t_alpha"]
    s = Store(db)
    _seed_session(s, r43["root"], "workbuddy", "wb-other", "WB_OTHER", repo,
                  start=330, count=2)
    # Pending slot targets a DIFFERENT native session id.
    s.pending_record(tid, "workbuddy", native_session_id="wb-expected",
                     cwd=repo, repo_root=repo)
    members_before = set(s.thread_member_ids(tid))
    s.close()

    stats = resolve_pending_attaches(Store(db))
    assert stats["attached"] == []
    s = Store(db)
    assert set(s.thread_member_ids(tid)) == members_before
    opens = s.pending_open(thread_id=tid, provider="workbuddy")
    assert len(opens) == 1 and opens[0]["status"] == "open"
    s.close()

    # Failed explicit attach (unknown session) also leaves pending + threads intact.
    out = voyager_thread_attach(thread_id=tid, session_ids=["workbuddy:wb-absent"])
    assert "not found" in out
    s = Store(db)
    assert set(s.thread_member_ids(tid)) == members_before
    assert len(s.pending_open(thread_id=tid, provider="workbuddy")) == 1
    s.close()
