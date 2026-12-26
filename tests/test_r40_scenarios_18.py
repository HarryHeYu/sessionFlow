"""R40 Phase J — supplemental 18-scenario gap tests.

Complements existing suites for:
- different projects never share a thread's context by accident
- different git worktrees (distinct repo_root strings) stay distinct
- E3 migration loss is real and explicit (tool calls/reasoning dropped by `_flatten`)
- concurrent multi-instance lease contention on the same index.db
"""

from __future__ import annotations

import threading
from pathlib import Path

from voyager.continuity import handoff_thread
from voyager.store import Store
from voyager.writers import _flatten


def _seed(store, sid, provider, native, repo, text, ts):
    src = Path(repo) / f"{provider}-{native}.jsonl"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text("{}", encoding="utf-8")
    s = {"id": sid, "provider": provider, "native_session_id": native,
         "title": f"{provider} {native}", "started_at": ts, "updated_at": ts,
         "cwd": str(repo), "repo_root": str(repo), "message_count": 1,
         "tool_count": 1, "can_resume": False, "can_fork": False,
         "resume_cmd": None, "metadata": {}, "raw_metadata": {}}
    store.replace_session(
        s, [{"sid": sid, "ts": ts, "seq": 0, "kind": "user", "content": text}],
        provider, src)


def test_different_projects_are_isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")
    store = Store(tmp_path / "i.db")
    r1, r2 = tmp_path / "proj1", tmp_path / "proj2"
    r1.mkdir(); r2.mkdir()
    t1 = store.thread_create(repo_root=str(r1), title="proj1 task")
    _seed(store, "claude:p1", "claude", "p1", r1, "SECRET_PROJ1_TOKEN", 100)
    store.thread_attach(t1, "claude:p1")
    _seed(store, "claude:p2", "claude", "p2", r2, "SECRET_PROJ2_TOKEN", 200)

    res = handoff_thread(store=store, thread=t1, target="grok",
                         output=str(tmp_path / "p1-bundle.md"),
                         force_bundle=True)
    assert res["error"] is None
    text = Path(res["context_path"]).read_text(encoding="utf-8")
    assert "SECRET_PROJ1_TOKEN" in text
    assert "SECRET_PROJ2_TOKEN" not in text
    store.close()


def test_different_worktrees_do_not_merge(tmp_path, monkeypatch):
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")
    store = Store(tmp_path / "i.db")
    wt1 = tmp_path / "wt-main"
    wt2 = tmp_path / "wt-feature"
    wt1.mkdir(); wt2.mkdir()
    t1 = store.thread_create(repo_root=str(wt1), title="wt1 task")
    _seed(store, "claude:w1", "claude", "w1", wt1, "WT1_ONLY_WORK", 100)
    store.thread_attach(t1, "claude:w1")
    _seed(store, "codex:w2", "codex", "w2", wt2, "WT2_ONLY_WORK", 200)

    out = tmp_path / "wt1.md"
    res = handoff_thread(store=store, thread=t1, target="codex",
                         output=str(out), force_bundle=True)
    assert res["error"] is None
    text = out.read_text(encoding="utf-8")
    assert "WT1_ONLY_WORK" in text
    assert "WT2_ONLY_WORK" not in text
    store.close()


def test_e3_transcript_migration_loss_is_explicit():
    events = [
        {"kind": "user", "content": "do X"},
        {"kind": "tool_call", "content": None, "command": "rm -rf /tmp/x"},
        {"kind": "tool", "content": "command output body"},
        {"kind": "reasoning", "content": "internal chain of thought"},
        {"kind": "assistant", "content": "did X"},
    ]
    turns = _flatten(events)
    assert turns == [{"role": "user", "text": "do X"},
                     {"role": "assistant", "text": "did X"}]
    # Everything non-text-turn is dropped — this is the documented loss.
    blob = str(turns)
    assert "rm -rf" not in blob and "command output" not in blob \
        and "internal chain" not in blob


def test_concurrent_multi_instance_lease_only_one_wins(tmp_path):
    db = tmp_path / "shared.db"
    s1 = Store(db)
    tid = s1.thread_create(repo_root=str(tmp_path), title="race")
    s1.close()

    results = []
    barrier = threading.Barrier(4)

    def contender(name):
        st = Store(db)
        barrier.wait(timeout=10)
        ok, row = st.thread_lease_acquire(tid, name)
        results.append((name, ok))
        st.close()

    names = ["codex", "claude", "grok", "zcode"]
    threads = [threading.Thread(target=contender, args=(n,)) for n in names]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    granted = [n for n, ok in results if ok]
    assert len(results) == 4 and len(granted) == 1, results
    final = Store(db)
    assert final.thread_lease_get(tid)["holder"] == granted[0]
    final.close()
