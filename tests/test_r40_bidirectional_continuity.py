"""R40 Phase G — bidirectional / multi-agent continuity chains.

What this pins:
- A→B→A, A→B→C→A and A→B→C→D keep ONE WorkThread and never create extra
  WorkThreads as a side effect; new sessions from other providers join via the
  REAL pending-attach resolver (`auto.resolve_pending_attaches`), and their
  evidence with provenance reaches the next provider.
- Retrying a handoff to the same target is idempotent at the pending level
  (one open pending per (thread, provider)).
- Delivery prepared / pending recorded is NOT consumption: a bundle handoff
  records pending and compiles a file, and nothing marks the target as having
  consumed the context.
- Checkpoint frontier is a compile baseline, NOT a receipt: events indexed
  before a checkpoint are excluded from a later delta even if they were never
  delivered to this target, while the full bundle still contains them.
- Different tasks on the same repo are not auto-merged: ambiguous resolution
  refuses, explicit missing thread does not fall back.

All handoffs run through `continuity.handoff_thread` (the one engine) with
`VOYAGER_NO_SYNC=1`; nothing launches a process. Lease release between steps
models the user ending the previous session's hold before switching again
(`handoff_thread` deliberately refuses a live foreign lease without --steal).
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from voyager.auto import resolve_pending_attaches, resolve_work_thread
from voyager.checkpoint import checkpoint_create, init_checkpoint_schema
from voyager.continuity import build_continuation_bundle, handoff_thread
from voyager.delta import build_frontier, collect_delta_events
from voyager.store import Store


@pytest.fixture(autouse=True)
def _no_sync(monkeypatch):
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")


def _add_session(store, sid, provider, native, repo, text, ts):
    src = Path(repo) / f"{provider}-{native}.jsonl"
    src.write_text("{}", encoding="utf-8")
    s = {"id": sid, "provider": provider, "native_session_id": native,
         "title": f"{provider} {native}", "started_at": ts, "updated_at": ts,
         "cwd": str(repo), "repo_root": str(repo),
         "message_count": 1, "tool_count": 0, "can_resume": False,
         "can_fork": False, "resume_cmd": None, "metadata": {},
         "raw_metadata": {}}
    store.replace_session(
        s, [{"sid": sid, "ts": ts, "seq": 0, "kind": "user", "content": text}],
        provider, src)


@pytest.fixture
def world(tmp_path):
    db = tmp_path / "world.db"
    store = Store(db)
    repo = tmp_path / "repo"
    repo.mkdir()
    tid = store.thread_create(repo_root=str(repo), title="multi-agent task",
                              goal="ship R40")
    _add_session(store, "claude:a0", "claude", "a0", repo,
                 "A0 initial work", time.time() - 3600)
    store.thread_attach(tid, "claude:a0")
    yield store, str(repo), tid, tmp_path
    store.close()


def _threads_count(store):
    return store.con.execute("SELECT COUNT(*) FROM threads").fetchone()[0]


def _switch_and_bind(world, target, native_id, body):
    """Hand off to `target`, then simulate the new target session starting and
    being auto-bound by the real pending resolver."""
    store, repo, tid, _ = world
    res = handoff_thread(store=store, thread=tid, target=target,
                         bundles_dir=str(Path(repo).parent / "bundles"),
                         force_bundle=True)
    assert res["error"] is None and res["thread_id"] == tid
    assert res["pending_recorded"] is True
    now = time.time()
    _add_session(store, f"{target}:{native_id}", target, native_id, repo,
                 body, now + 1)
    stats = resolve_pending_attaches(store, now=now + 5)
    assert {"thread": tid, "session": f"{target}:{native_id}"} in \
        stats["attached"], f"auto-attach failed: {stats}"
    # End the previous holder's lease (user switching again).
    store.thread_lease_release(tid, res["lease_token"], reason="switch-next")
    return res


# --- A -> B -> A ------------------------------------------------------------

def test_chain_a_b_a(world):
    store, repo, tid, tmp_path = world
    _switch_and_bind(world, "codex", "b0", "B0 codex progress token")
    r2 = handoff_thread(store=store, thread=tid, target="claude",
                        output=str(tmp_path / "back-to-claude.md"),
                        force_bundle=True)
    assert r2["error"] is None and r2["thread_id"] == tid
    text = Path(r2["context_path"]).read_text(encoding="utf-8")
    assert "B0 codex progress token" in text
    assert "[codex:b0]" in text  # provenance: provider:native id
    assert _threads_count(store) == 1
    assert {m["id"] for m in store.thread_members(tid)} == {"claude:a0", "codex:b0"}


# --- A -> B -> C -> A and A -> B -> C -> D ---------------------------------

def test_chain_a_b_c_a(world):
    store, repo, tid, tmp_path = world
    _switch_and_bind(world, "grok", "g0", "G0 grok findings")
    r2 = handoff_thread(store=store, thread=tid, target="antigravity",
                        output=str(tmp_path / "to-agy.md"), force_bundle=True)
    assert r2["error"] is None and r2["thread_id"] == tid
    store.thread_lease_release(tid, r2["lease_token"], reason="switch-next")

    # antigravity has no auto pending binding in tests unless session starts
    # inside slack; simulate its new session + real resolver:
    now = time.time()
    _add_session(store, "antigravity:ag0", "antigravity", "ag0", repo,
                 "AG0 antigravity edits", now + 1)
    stats = resolve_pending_attaches(store, now=now + 5)
    assert {"thread": tid, "session": "antigravity:ag0"} in stats["attached"]

    r3 = handoff_thread(store=store, thread=tid, target="claude",
                        output=str(tmp_path / "back-a.md"), force_bundle=True)
    assert r3["error"] is None and r3["thread_id"] == tid
    text = Path(r3["context_path"]).read_text(encoding="utf-8")
    assert "G0 grok findings" in text and "AG0 antigravity edits" in text
    assert _threads_count(store) == 1
    assert len(store.thread_members(tid)) == 3


def test_chain_a_b_c_d_keeps_four_providers(world):
    store, repo, tid, tmp_path = world
    for prov, native, body in [("codex", "c1", "C1 codex work"),
                               ("grok", "g2", "G2 grok work"),
                               ("dsh", "d3", "D3 dsh work")]:
        _switch_and_bind(world, prov, native, body)
    last = handoff_thread(store=store, thread=tid, target="kiro",
                          output=str(tmp_path / "to-kiro.md"), force_bundle=True)
    assert last["error"] is None and last["thread_id"] == tid
    text = Path(last["context_path"]).read_text(encoding="utf-8")
    for body in ("C1 codex work", "G2 grok work", "D3 dsh work"):
        assert body in text
    assert _threads_count(store) == 1
    assert {m["provider"] for m in store.thread_members(tid)} == {
        "claude", "codex", "grok", "dsh"}


# --- retry idempotency & delivery != consumption ----------------------------

def test_retry_is_idempotent_for_open_pending(world):
    store, repo, tid, _ = world
    tokens = []
    # 1) While a handoff lease is held, a second in-flight handoff is refused
    #    (R21/I1-I3: no two subprocesses replacing each other's pending).
    first = handoff_thread(store=store, thread=tid, target="grok",
                           output=str(Path(repo).parent / "retry-0.md"),
                           force_bundle=True)
    assert first["error"] is None and first["pending_recorded"] is True
    second = handoff_thread(store=store, thread=tid, target="grok",
                            output=str(Path(repo).parent / "retry-1.md"),
                            force_bundle=True)
    assert second["error"] and second["error_code"] == "LEASE_HELD"
    rows = store.con.execute(
        "SELECT * FROM thread_pending WHERE thread_id=? AND provider=?",
        (tid, "grok")).fetchall()
    assert len(rows) == 1 and rows[0]["status"] == "open"

    # 2) Sequential re-launch after lease release replaces (never duplicates)
    #    the open pending for (thread, provider).
    store.thread_lease_release(tid, first["lease_token"], reason="retry")
    for i in (2, 3):
        r = handoff_thread(store=store, thread=tid, target="grok",
                           output=str(Path(repo).parent / f"retry-{i}.md"),
                           force_bundle=True)
        assert r["error"] is None and r["pending_recorded"] is True
        store.thread_lease_release(tid, r["lease_token"], reason="retry")
    rows = store.con.execute(
        "SELECT * FROM thread_pending WHERE thread_id=? AND provider=?",
        (tid, "grok")).fetchall()
    assert len(rows) == 1
    assert rows[0]["status"] == "open"
    assert rows[0]["resolved_sid"] is None


def test_handoff_does_not_record_consumption(world):
    store, repo, tid, _ = world
    res = handoff_thread(store=store, thread=tid, target="grok",
                         output=str(Path(repo).parent / "deliver.md"),
                         force_bundle=True)
    assert res["action"] == "bundle" and res["pending_recorded"] is True
    from voyager import verification_harness as vh
    if vh.has_evidence_table(store.con):
        n = store.con.execute(
            "SELECT COUNT(*) FROM verification_events WHERE event_type=?",
            ("CONTEXT_EMITTED",)).fetchone()[0]
        assert n == 0


# --- frontier != receipt ----------------------------------------------------

def test_checkpoint_frontier_is_not_receipt_and_full_preserves(world):
    store, repo, tid, tmp_path = world
    # B joins via a handoff that targeted B (not delivered to future C), and
    # produces work that no checkpoint-to-A delivery has carried.
    handoff_thread(store=store, thread=tid, target="codex",
                   output=str(tmp_path / "ab.md"), force_bundle=True)
    _add_session(store, "codex:undelivered", "codex", "undelivered", repo,
                 "UNDELIVERED_B_PROGRESS", time.time())
    store.thread_attach(tid, "codex:undelivered")

    init_checkpoint_schema(store)
    frontier = build_frontier(store, tid)
    checkpoint_create(store, thread_id=tid, goal="ship R40",
                      state={"goal": "ship R40"}, frontier=frontier)

    # Delta since that checkpoint does NOT carry B's earlier progress —
    # proof that a frontier is a compile baseline, not a target receipt.
    deltas = collect_delta_events(store, tid)
    assert all("UNDELIVERED_B_PROGRESS" not in (e["content"] or "")
               for e in deltas)

    # The full bundle still contains it (the recovery path).
    bundle = build_continuation_bundle(
        store=store, session_rows=store.live_thread_members(tid),
        goal="ship R40", live_git=False, thread=tid)
    assert "UNDELIVERED_B_PROGRESS" in bundle


# --- no auto-merge of different tasks on same repo --------------------------

def test_same_repo_two_tasks_never_auto_merge(world):
    store, repo, tid1, tmp_path = world
    tid2 = store.thread_create(repo_root=repo, title="different task",
                               goal="another goal")
    _add_session(store, "grok:other", "grok", "other", repo, "OTHER_TASK",
                 time.time())
    store.thread_attach(tid2, "grok:other")

    resolved = resolve_work_thread(store, repo=repo)
    assert resolved["status"] == "ambiguous"

    out = tmp_path / "t1-only.md"
    res = handoff_thread(store=store, thread=tid1, target="grok",
                         output=str(out), force_bundle=True)
    assert res["error"] is None
    text = out.read_text(encoding="utf-8")
    assert "OTHER_TASK" not in text
    assert _threads_count(store) == 2


def test_explicit_missing_thread_does_not_fallback(world):
    store, repo, tid, tmp_path = world
    res = handoff_thread(store=store, thread="thr_does_not_exist",
                         target="codex",
                         output=str(tmp_path / "none.md"),
                         force_bundle=True)
    assert res["error"]
    assert res["thread_id"] is None
