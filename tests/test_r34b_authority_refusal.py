"""R34-B Phase E — Core authority / refusal invariants.

The Plugin performs the strict Agent-facing projection (tested in the Plugin
suite). These Core tests pin the resolver/planner/read-only invariants behind
it: ambiguity stays ambiguous, explicit selectors select only their thread,
invalid selectors never fall back, and no read path mutates the Store.
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

from voyager import api
from voyager.checkpoint import checkpoint_create, init_checkpoint_schema
from voyager.store import Store


def _fingerprint(db: Path) -> dict:
    out = {}
    for path in sorted(db.parent.glob(db.name + "*")):
        if path.is_file():
            out[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def _add_thread(db: Path, repo: Path, name: str, marker: str, *,
                updated_at: float | None = None,
                title: str | None = None,
                provider: str = "codex",
                file_path: str | None = None,
                with_checkpoint: bool = False) -> tuple[str, str]:
    store = Store(db)
    try:
        tid = store.thread_create(repo_root=str(repo),
                                  title=title or name, goal="goal " + name)
        sid = f"{provider}:{name}"
        now = time.time() if updated_at is None else updated_at
        store.con.execute(
            "INSERT OR REPLACE INTO sessions"
            "(id, provider, native_id, title, started_at, updated_at, "
            " source_state, repo_root, cwd) VALUES (?,?,?,?,?,?,?,?,?)",
            (sid, provider, name, title or name, now, now, "ACTIVE_SOURCE",
             str(repo), str(repo)))
        store.con.execute(
            "INSERT INTO events(sid, ts, seq, kind, role, content, file_path) "
            "VALUES (?,?,?,?,?,?,?)",
            (sid, now + 1, 1, "assistant", "assistant", marker, file_path))
        store.con.commit()
        store.thread_attach(tid, sid)
        if with_checkpoint:
            init_checkpoint_schema(store)
            state = {
                "goal": "goal " + name,
                "decisions": [{"text": "DECISION-" + name, "source": "explicit",
                               "source_session_id": None, "source_event_id": None,
                               "source_event_seq": None, "source_digest": None}],
                "constraints": [], "todo": [], "blockers": [], "notes": [],
                "files": {"mentioned": [], "touched": [], "git_changed": []},
                "runtime": {}, "git": {}, "members": [],
                "latest_activity": now, "through_ts": now,
            }
            checkpoint_create(store, tid, state["goal"], state=state,
                              through_ts=now)
        return tid, sid
    finally:
        store.close()


def _seed_two(db: Path, repo: Path, *, checkpoint: bool = True):
    t1, s1 = _add_thread(db, repo, "alpha", "ALPHA-ONLY-SENTINEL",
                         updated_at=1000.0, title="Parser fix",
                         with_checkpoint=checkpoint)
    t2, s2 = _add_thread(db, repo, "beta", "BETA-ONLY-SENTINEL",
                         updated_at=2000.0, title="Parser fix",
                         with_checkpoint=checkpoint)
    return (t1, s1), (t2, s2)


def test_two_mutually_exclusive_threads_are_ambiguous(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    (t1, s1), (t2, s2) = _seed_two(db, repo)

    out = api.current_work(db=db, repo=str(repo), target="dsh")
    assert out["thread_ambiguous"] is True
    assert {c["id"] for c in out["thread_candidates"]} == {t1, t2}
    assert "continuation" not in out
    assert out["plan"]["effective_action"] == "refused"
    assert out["plan"]["refusal_reason"] == "thread_ambiguous"
    assert out["plan"]["checkpoint_available"] is None


def test_three_candidates_are_all_reported(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    ids = []
    for i in range(3):
        tid, _ = _add_thread(db, repo, f"t{i}", f"MARKER-{i}",
                             updated_at=1000.0 + i)
        ids.append(tid)
    out = api.current_work(db=db, repo=str(repo))
    assert out["thread_ambiguous"] is True
    assert {c["id"] for c in out["thread_candidates"]} == set(ids)


def test_similar_titles_and_same_files_keywords_stay_ambiguous(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    (t1, s1), (t2, s2) = _seed_two(db, repo, checkpoint=False)
    # Give both sessions the same file and keyword content as well.
    store = Store(db)
    try:
        store.con.execute("UPDATE events SET file_path=?, content=? WHERE sid IN (?,?)",
                          ("voyager/parser.py", "shared-keyword parser",
                           s1, s2))
        store.con.commit()
    finally:
        store.close()
    out = api.current_work(db=db, repo=str(repo))
    assert out["thread_ambiguous"] is True
    assert {c["id"] for c in out["thread_candidates"]} == {t1, t2}


def test_default_thread_sentinel_is_not_in_actionable_continuation(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    (t1, s1), (t2, s2) = _seed_two(db, repo)
    out = api.current_work(db=db, repo=str(repo))
    assert out["thread"]["id"] == t2
    assert "continuation" not in out
    assert "BETA-ONLY-SENTINEL" not in str(out.get("continuation", ""))


def test_core_continue_context_keeps_read_only_preview_contract(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    (t1, s1), (t2, s2) = _seed_two(db, repo)
    out = api.continue_context(db=db, repo=str(repo))
    assert out["thread_ambiguous"] is True
    assert out["plan"]["effective_action"] == "refused"
    assert out["plan"]["refusal_reason"] == "thread_ambiguous"
    # Core's documented read-only preview remains a preview; the Plugin is the
    # Agent-facing boundary that refuses it.
    assert "bundle" in out


def test_explicit_thread_a_returns_only_a(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    (t1, s1), (t2, s2) = _seed_two(db, repo)
    out = api.current_work(db=db, repo=str(repo), thread_id=t1)
    assert out.get("thread_ambiguous") is None
    assert out["thread"]["id"] == t1
    assert "ALPHA-ONLY-SENTINEL" in out["continuation"]["bundle"]
    assert "BETA-ONLY-SENTINEL" not in out["continuation"]["bundle"]
    assert "continuation" in out


def test_explicit_thread_b_returns_only_b(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    (t1, s1), (t2, s2) = _seed_two(db, repo)
    out = api.current_work(db=db, repo=str(repo), thread_id=t2)
    assert out.get("thread_ambiguous") is None
    assert out["thread"]["id"] == t2
    assert "BETA-ONLY-SENTINEL" in out["continuation"]["bundle"]
    assert "ALPHA-ONLY-SENTINEL" not in out["continuation"]["bundle"]


def test_explicit_session_returns_only_its_thread(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    (t1, s1), (t2, s2) = _seed_two(db, repo)
    out = api.continue_context(db=db, session_refs=[s1])
    assert out["scope"] == [s1]
    assert "ALPHA-ONLY-SENTINEL" in out["bundle"]
    assert "BETA-ONLY-SENTINEL" not in out["bundle"]


def test_invalid_thread_never_falls_back(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    _seed_two(db, repo)
    cur = api.current_work(db=db, repo=str(repo), thread_id="thr_missing")
    assert cur["thread_not_found"] is True
    assert "continuation" not in cur
    assert cur["plan"]["effective_action"] == "refused"
    assert cur["plan"]["refusal_reason"] == "thread_not_found"
    cont = api.continue_context(db=db, thread_id="thr_missing")
    assert cont["thread_not_found"] is True
    assert "error" in cont
    assert "bundle" not in cont


def test_ambiguous_reads_leave_stale_pending_and_lease_untouched(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    (t1, s1), (t2, s2) = _seed_two(db, repo)
    store = Store(db)
    try:
        store.pending_record(t1, "claude", repo_root=str(repo),
                             note="stale pending")
    finally:
        store.close()
    before = _fingerprint(db)
    for _ in range(2):
        api.current_work(db=db, repo=str(repo), target="dsh")
        api.continue_context(db=db, repo=str(repo), target="dsh")
    assert _fingerprint(db) == before
    store = Store(db)
    try:
        assert len(store.pending_open(thread_id=t1)) == 1
        assert store.thread_lease_get(t1) is None
        assert store.thread_lease_get(t2) is None
    finally:
        store.close()


def test_with_and_without_checkpoint_both_refuse_ambiguous(tmp_path):
    for with_checkpoint in (True, False):
        db = tmp_path / f"index-{with_checkpoint}.db"
        repo = tmp_path / f"repo-{with_checkpoint}"
        repo.mkdir()
        _seed_two(db, repo, checkpoint=with_checkpoint)
        out = api.current_work(db=db, repo=str(repo))
        assert out["thread_ambiguous"] is True
        assert "continuation" not in out
        assert out["plan"]["refusal_reason"] == "thread_ambiguous"
        assert out["plan"]["checkpoint_available"] is None


def test_full_and_delta_ambiguous_requests_both_refuse(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    _seed_two(db, repo)
    for delta in (False, True):
        out = api.current_work(db=db, repo=str(repo), delta=delta)
        assert "continuation" not in out
        assert out["plan"]["effective_action"] == "refused"
        assert out["plan"]["refusal_reason"] == "thread_ambiguous"
        cont = api.continue_context(db=db, repo=str(repo), delta=delta)
        assert cont["plan"]["effective_action"] == "refused"
        assert cont["plan"]["refusal_reason"] == "thread_ambiguous"


def test_repeated_ambiguous_requests_are_stable(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    _seed_two(db, repo)
    first = api.current_work(db=db, repo=str(repo))
    second = api.current_work(db=db, repo=str(repo))
    assert first["thread_ambiguous"] is True
    assert second["thread_ambiguous"] is True
    assert first["thread_candidates"] == second["thread_candidates"]
    assert first["plan"] == second["plan"]


def test_provider_session_selection_stays_thread_scoped(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    t1, s1 = _add_thread(db, repo, "codex-thread", "CODEX-MARKER",
                         updated_at=1000.0, provider="codex")
    t2, s2 = _add_thread(db, repo, "claude-thread", "CLAUDE-MARKER",
                         updated_at=2000.0, provider="claude")
    out = api.current_work(db=db, repo=str(repo), thread_id=t1)
    assert out["thread"]["id"] == t1
    assert "CODEX-MARKER" in out["continuation"]["bundle"]
    assert "CLAUDE-MARKER" not in out["continuation"]["bundle"]
    assert out["scope"] == [s1]
