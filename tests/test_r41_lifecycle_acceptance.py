"""R41 Phase I -- long-lived, multi-agent, multi-round continuity acceptance.

What is real here: the shipped handlers (Codex / ZCode / Antigravity / Grok),
the Core API the DSH plugin calls, the default-project-thread state machine,
the pending resolver, an isolated index on disk.  What is synthetic: the
trajectories (small marker events written the way the scanner writes) and the
"agent started" moments (handler calls, not processes).

Evidence level: **L3 emitted** -- the marker is present in the text the surface
returns (hook result, API bundle, Grok rules file).  Nothing here shows a model
read it (L5); no model is called.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from voyager import api, project_identity as pid, receiver_state as rs
from voyager.adapters import base as ad_base
from voyager.integrations import grok_native
from voyager.integrations.antigravity_session_start import (
    handle_antigravity_pre_invocation)
from voyager.integrations.codex_session_start import handle_codex_session_start
from voyager.integrations.zcode_session_start import handle_zcode_session_start
from voyager.store import Store
from tests.test_r41_persistent_continuity import iso, _make_git_repo, _put  # noqa: F401

CHAIN = ("codex", "antigravity", "zcode", "dsh", "grok")


@pytest.fixture()
def world(iso):  # noqa: F811
    proj = iso / "proj"
    _make_git_repo(proj, "lifecycle project")
    return {"iso": iso, "proj": proj, "db": iso / "voyager.db",
            "home": Path(os.environ["HOME"])}


def _open(w):
    return Store(w["db"])


def _enabled(w):
    s = _open(w)
    pid.set_global_auto_thread(s, True)
    s.close()


def start(provider, sid, cwd, invocation=0, w=None):
    """The agent's own "session started" moment, through its shipped handler."""
    if provider == "dsh":
        # DSH has no start hook; the plugin's model calls these from the workspace.
        cw = api.current_work(db=w["db"], repo=str(cwd))
        cont = api.continue_context(db=w["db"], repo=str(cwd))
        return {"thread": (cw.get("thread") or {}).get("id"),
                "context": cont.get("bundle") or "",
                "has_thread": cw.get("has_thread")}
    s = Store(w["db"]) if w else None
    try:
        if provider == "codex":
            return handle_codex_session_start(
                store=s, stdin_raw=json.dumps({"session_id": sid, "cwd": str(cwd)}))
        if provider == "zcode":
            return handle_zcode_session_start(
                store=s, stdin_raw=json.dumps({"session_id": sid, "cwd": str(cwd)}))
        if provider == "antigravity":
            return handle_antigravity_pre_invocation(
                store=s, stdin_raw=json.dumps({"conversationId": sid,
                                               "workspacePaths": [str(cwd)],
                                               "invocationNum": invocation}))
        if provider == "grok":
            # Passive start: binds and records the pending slot only.
            grok_native.session_start(session_id=sid, cwd=str(cwd),
                                      home=w["home"], store=s,
                                      env=dict(os.environ))
            # Grok reads its continuation from the rules file a scan refreshes.
            s.close()
            s = Store(w["db"])
            out = grok_native.write_context_rules(cwd=str(cwd), home=w["home"], store=s)
            return {"thread": None, "context": (
                Path(out["path"]).read_text(encoding="utf-8")
                if out.get("status") == "written" else "")}
    finally:
        if s is not None:
            s.close()
    raise AssertionError(provider)


def text_of(res):
    return res.get("context") or ""


def tid_of(res):
    """Handlers report the thread as a dict; DSH/Grok paths as a bare id."""
    t = res.get("thread")
    return t.get("id") if isinstance(t, dict) else t


def grow(w, provider, sid, cwd, markers):
    """Append events to an EXISTING native session the way a full-replace
    adapter re-indexes it: every event is rewritten, rowids change (C6)."""
    import time as _t
    s = _open(w)
    try:
        sid_full = f"{provider}:{sid}"
        src = w["iso"] / f"grow-{provider}-{sid}.jsonl"
        src.write_text("{}" + chr(10), encoding="utf-8")
        t0 = _t.time() - 100
        evs = [{"sid": sid_full, "ts": t0 + i, "seq": i, "kind": "user",
                "role": "user", "content": m} for i, m in enumerate(markers)]
        s.replace_session(
            {"id": sid_full, "provider": provider, "native_session_id": sid,
             "title": sid, "started_at": t0, "updated_at": _t.time(),
             "cwd": None, "repo_root": None, "message_count": len(evs),
             "tool_count": 0, "can_resume": False, "can_fork": False,
             "resume_cmd": None, "metadata": {}, "raw_metadata": {}},
            evs, provider, src)
    finally:
        s.close()


def work(w, provider, sid, tag, cwd, n=2, adapter_cwd=True):
    """Index a session the way the scanner would, with marker events."""
    s = _open(w)
    try:
        _put(s, w["iso"], provider, sid, tag, 0, n, repo=str(cwd) if adapter_cwd else None,
             cwd_override=str(cwd) if adapter_cwd else None)
    finally:
        s.close()


def scan(w):
    """What the watcher does after indexing: resolve pending attaches."""
    from voyager.auto import resolve_pending_attaches
    s = _open(w)
    try:
        return resolve_pending_attaches(s)
    finally:
        s.close()


def default_thread(w):
    s = _open(w)
    try:
        rows = s.q("SELECT id FROM threads WHERE origin='project' AND status='active'")
        return rows[0]["id"] if rows else None
    finally:
        s.close()


def test_chain_of_five_agents_on_a_fresh_project_with_no_manual_thread(world):
    _enabled(world)
    cwd = world["proj"]
    seen_tags = []
    thread_ids = set()
    for i, agent in enumerate(CHAIN):
        sid = f"{agent}-s1"
        res = start(agent, sid, cwd, w=world)
        tid = default_thread(world)
        assert tid, "the first session must establish the project's default thread"
        if agent != "grok":
            thread_ids.add(tid_of(res))
        ctx = text_of(res)
        # Everything earlier agents put into the thread is available to this one.
        for tag in seen_tags:
            if tag == "dsh-s1":
                continue   # see the flow-back note below
            assert f"{tag}-ev-001" in ctx, f"{agent} did not receive {tag}: {ctx[:200]!r}"
        # An agent's own just-started session is never echoed back as context.
        assert f"{sid}-ev-001" not in ctx
        work(world, agent, sid, sid, cwd, adapter_cwd=(agent != "antigravity"))
        scan(world)
        seen_tags.append(sid)
    assert thread_ids == {tid}, thread_ids
    s = _open(world)
    try:
        members = set(s.thread_member_ids(tid))
    finally:
        s.close()
    # DSH has no start hook and the plugin cannot learn its own native session
    # id, so a DSH session joins only when something names it.  Stated, not hidden.
    assert {"codex:codex-s1", "antigravity:antigravity-s1", "zcode:zcode-s1"} <= members
    assert "dsh:dsh-s1" not in members
    # Naming it (thread attach / sessionflow_merge) is what makes DSH's work flow back.
    s = _open(world)
    try:
        assert s.thread_attach(tid, "dsh:dsh-s1")
    finally:
        s.close()
    after = start("codex", "codex-s2", cwd, w=world)
    assert "dsh-s1-ev-001" in text_of(after)


def test_five_rounds_of_new_work_flow_back_and_forth(world):
    _enabled(world)
    cwd = world["proj"]
    assert start("codex", "codex-a", cwd, w=world).get("thread")
    work(world, "codex", "codex-a", "codex-a", cwd)
    scan(world)
    conv = "ag-conv-1"
    first = start("antigravity", conv, cwd, invocation=0, w=world)
    assert "codex-a-ev-001" in text_of(first)
    ag_markers = ["ag-a-1", "ag-a-2"]
    grow(world, "antigravity", conv, cwd, ag_markers)
    scan(world)

    last_delta = None
    for r in range(1, 6):                       # five rounds, each side adding work
        tag_c, tag_a = f"codex-r{r}", f"ag-r{r}"
        # A NEW Codex session: it starts (hook), works, and joins the thread.
        assert start("codex", f"codex-r{r}", cwd, w=world).get("thread")
        work(world, "codex", f"codex-r{r}", tag_c, cwd)
        scan(world)
        # Same Antigravity conversation, next turn: only the new work arrives.
        delta = start("antigravity", conv, cwd, invocation=r, w=world)
        dtext = text_of(delta)
        assert f"{tag_c}-ev-001" in dtext, f"round {r}: delta missed {tag_c}"
        if last_delta:
            assert f"{last_delta}-ev-001" not in dtext, (
                f"round {r}: re-delivered {last_delta}")
        last_delta = tag_c

        # The same Antigravity conversation produces more work (re-indexed whole).
        ag_markers = ag_markers + [f"{tag_a}-ev-001", f"{tag_a}-ev-002"]
        grow(world, "antigravity", conv, cwd, ag_markers)
        scan(world)
        # A new Codex session sees the Antigravity work of this round.
        back = start("codex", f"codex-after-{r}", cwd, w=world)
        assert f"{tag_a}-ev-001" in text_of(back), f"round {r}: codex missed {tag_a}"
        assert tid_of(back) == default_thread(world)
    # Nothing stacks: still exactly one default thread for the project.
    s = _open(world)
    try:
        assert len(s.q("SELECT id FROM threads WHERE origin='project'")) == 1
    finally:
        s.close()


def test_two_native_sessions_of_one_provider_both_continue(world):
    _enabled(world)
    cwd = world["proj"]
    work(world, "claude", "seed", "seedwork", cwd)
    # Two Codex windows open before either is indexed.
    a = start("codex", "codex-w1", cwd, w=world)
    b = start("codex", "codex-w2", cwd, w=world)
    assert a.get("thread") == b.get("thread")
    work(world, "codex", "codex-w1", "w1work", cwd)
    work(world, "codex", "codex-w2", "w2work", cwd)
    scan(world)
    tid = default_thread(world)
    s = _open(world)
    try:
        members = set(s.thread_member_ids(tid))
    finally:
        s.close()
    assert {"codex:codex-w1", "codex:codex-w2"} <= members, members
    z = start("zcode", "z-1", cwd, w=world)
    ctx = text_of(z)
    assert "w1work-ev-001" in ctx and "w2work-ev-001" in ctx


def test_receiver_watcher_and_mcp_restart_keep_continuity(world):
    _enabled(world)
    cwd = world["proj"]
    start("codex", "codex-1", cwd, w=world)
    work(world, "codex", "codex-1", "beforeRestart", cwd)
    # "Watcher restart": nothing resolves until a fresh process scans again.
    scan(world)
    # "MCP restart": the bridge is a fresh process with a fresh connection.
    cw = api.current_work(db=world["db"], repo=str(cwd))
    assert cw["has_thread"] is True
    cont = api.continue_context(db=world["db"], repo=str(cwd))
    assert "beforeRestart-ev-001" in (cont.get("bundle") or "")
    assert start("codex", "codex-2", cwd, w=world).get("thread")
    work(world, "codex", "codex-2", "afterRestart", cwd)
    scan(world)
    # "Receiver restart": a new receiver session after the restart.
    res = start("zcode", "z-2", cwd, w=world)
    assert "afterRestart-ev-001" in text_of(res)


def _handoff_pending(world, tid):
    s = _open(world)
    try:
        rs.record_receiver_prepared(s, tid, "codex", strategy="bundle",
                                    channel="hook", pending_delivery=True)
    finally:
        s.close()


def test_duplicate_hook_delivery_does_not_advance_the_frontier_twice(world):
    cwd = world["proj"]
    s = _open(world)
    work(world, "claude", "h1", "handoffBase", cwd)
    tid = s.thread_create(repo_root=str(cwd), title="explicit handoff")
    s.thread_attach(tid, "claude:h1")
    s.close()
    _handoff_pending(world, tid)
    first = start("codex", "codex-dup", cwd, w=world)
    assert "handoffBase-ev-001" in text_of(first)
    s = _open(world)
    try:
        f1 = rs.get_receiver_record(s, tid, "codex",
                                    native_session_id="codex-dup").get("delivered_frontier")
    finally:
        s.close()
    # The same event delivered again (retry / duplicate hook run).
    second = start("codex", "codex-dup", cwd, w=world)
    s = _open(world)
    try:
        f2 = rs.get_receiver_record(s, tid, "codex",
                                    native_session_id="codex-dup").get("delivered_frontier")
    finally:
        s.close()
    assert f1 == f2, "a duplicate delivery moved the frontier"
    assert text_of(second), "the repeat must still serve context (delivered-in-the-past is not in-window-now)"


def test_failed_delivery_advances_nothing_and_the_retry_delivers(world, monkeypatch):
    cwd = world["proj"]
    work(world, "claude", "h2", "retryBase", cwd)
    s = _open(world)
    tid = s.thread_create(repo_root=str(cwd), title="retry handoff")
    s.thread_attach(tid, "claude:h2")
    s.close()
    _handoff_pending(world, tid)

    def dead(*a, **k):
        return {"mode": "none", "context": None, "frontier": None}

    from voyager import auto as auto_mod
    monkeypatch.setattr(rs, "compute_receiver_delivery", dead)
    monkeypatch.setattr(auto_mod, "get_continuation_context",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("compile down")))
    failed = start("codex", "codex-retry", cwd, w=world)
    monkeypatch.undo()
    assert not text_of(failed), "a failed delivery must not claim context"
    s = _open(world)
    try:
        rec = rs.get_receiver_record(s, tid, "codex", native_session_id="codex-retry")
    finally:
        s.close()
    assert not rec.get("delivered_frontier"), rec
    assert rec.get("pending_delivery") is True, "the undelivered handoff was dropped"
    ok = start("codex", "codex-retry", cwd, w=world)
    assert "retryBase-ev-001" in text_of(ok)


def test_delivery_then_project_move_then_flow_back_at_the_new_path(world):
    _enabled(world)
    p0 = world["proj"]
    start("codex", "codex-m1", p0, w=world)
    work(world, "codex", "codex-m1", "beforeMove", p0)
    scan(world)
    tid = default_thread(world)

    p1 = world["iso"] / "proj_moved"
    os.rename(str(p0), str(p1))
    ag = start("antigravity", "ag-moved", p1, w=world)
    assert tid_of(ag) == tid, "the default thread was lost across the move"
    assert "beforeMove-ev-001" in text_of(ag)
    work(world, "antigravity", "ag-moved", "afterMove", p1, adapter_cwd=False)
    scan(world)
    back = start("zcode", "z-moved", p1, w=world)
    assert tid_of(back) == tid
    assert "afterMove-ev-001" in text_of(back)

    # A different project now sits at the old path: it inherits nothing.
    _make_git_repo(p0, "unrelated new occupant")
    stranger = start("codex", "codex-stranger", p0, w=world)
    assert tid_of(stranger) != tid
    assert "beforeMove-ev-001" not in text_of(stranger)
    assert "afterMove-ev-001" not in text_of(stranger)
