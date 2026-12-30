"""R46.2 B1 — red-first regressions for the three confirmed history defects.

A. full accessible history must not be silently truncated at 20000 entries.
B. cursor pagination must be stable for tail append and explicit about stale
   history after earlier inserts / rewrites / deletes (offset stays supported
   with documented weaker guarantees).
C. voyager_list repo filter must normalize Windows paths/aliases the same way
   project discovery does, and an explicit full path must not match a sibling.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from voyager import project_discovery, project_identity as pid, shared_timeline
from voyager.model import new_event, new_session
from voyager.store import Store
from voyager.verification_harness import ensure_schema


def _seed(store: Store, sid: str, provider: str, native: str, repo: str,
          events, *, t0: float = 1000.0):
    src = Path(str(store.db_path)).parent / (sid.replace(":", "_") + ".jsonl")
    src.write_text("{}", encoding="utf-8")
    evs = [new_event(sid=sid, seq=i, kind="user", ts=t0 + i, role="user",
                     content=c, origin="human")
           for i, c in events]
    s = new_session(id=sid, provider=provider, native_session_id=native,
                    title="%s %s" % (provider, native),
                    started_at=t0, updated_at=t0 + len(evs),
                    repo_root=repo, cwd=repo, message_count=len(evs),
                    can_resume=True)
    store.replace_session(s, evs, provider, src)
    return s


@pytest.fixture()
def sim(tmp_path, monkeypatch):
    db = tmp_path / "index.db"
    monkeypatch.setenv("VOYAGER_DB", str(db))
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")
    monkeypatch.setattr("voyager.store.default_db_path", lambda: db)
    st = Store(db)
    pid.init_project_schema(st)
    ensure_schema(st.con)
    repo = str(tmp_path / "proj")
    Path(repo).mkdir(parents=True, exist_ok=True)
    return {"db": db, "st": st, "repo": repo, "tmp": tmp_path}


# ---------------------------------------------------------------- Phase A
def test_a_20005_events_all_reachable_without_truncation(sim):
    st = sim["st"]
    repo = sim["repo"]
    T = st.thread_create(repo_root=repo, title="big")
    n = 20005
    src = sim["tmp"] / "big.jsonl"
    src.write_text("{}", encoding="utf-8")
    evs = [new_event(sid="codex:big", seq=i, kind="user", ts=1000 + i,
                     role="user", content="m%d" % i, origin="human")
           for i in range(1, n + 1)]
    s = new_session(id="codex:big", provider="codex", native_session_id="big",
                    title="big", started_at=1000, updated_at=1000 + n,
                    repo_root=repo, cwd=repo, message_count=n, can_resume=True)
    st.replace_session(s, evs, "codex", src)
    assert st.thread_attach(T, "codex:big")

    first = shared_timeline.build_shared_timeline(st, T, limit=5, offset=0)
    assert first["total"] == n
    assert first["entries_capped"] is False
    assert [e["content"] for e in first["entries"]] == ["m1", "m2", "m3", "m4", "m5"]

    last = shared_timeline.build_shared_timeline(st, T, limit=5, offset=n - 5)
    assert last["returned"] == 5
    assert [e["content"] for e in last["entries"]] == [
        "m%d" % i for i in range(n - 4, n + 1)]
    # walking every page reaches every event exactly once
    seen = []
    cursor = None
    while True:
        kw = {"cursor": cursor} if cursor else {"offset": 0}
        page = shared_timeline.build_shared_timeline(st, T, limit=500, **kw)
        seen.extend(e["logical_event_id"] for e in page["entries"])
        cursor = page.get("next_cursor")
        if not cursor:
            break
    assert len(seen) == n
    assert len(set(seen)) == n
    assert seen[0] == "codex:big:1" and seen[-1] == "codex:big:%d" % n
    st.close()


# ---------------------------------------------------------------- Phase B
def test_b_cursor_tail_append_has_no_duplicate_or_gap(sim):
    st = sim["st"]
    repo = sim["repo"]
    T = st.thread_create(repo_root=repo, title="tail")
    _seed(st, "codex:a1", "codex", "a1", repo,
          [(i, "m%d" % i) for i in range(1, 7)], t0=1000)
    assert st.thread_attach(T, "codex:a1")
    p1 = shared_timeline.build_shared_timeline(st, T, limit=2)
    ids1 = [e["logical_event_id"] for e in p1["entries"]]
    assert p1["has_more"] is True and p1["next_cursor"]
    # normal append: newer events at the tail
    _seed(st, "codex:a1", "codex", "a1", repo,
          [(i, "m%d" % i) for i in range(1, 9)], t0=1000)
    p2 = shared_timeline.build_shared_timeline(st, T, limit=2,
                                               cursor=p1["next_cursor"])
    ids2 = [e["logical_event_id"] for e in p2["entries"]]
    assert not (set(ids1) & set(ids2))
    rest = ids1 + ids2
    cursor = p2["next_cursor"]
    while cursor:
        pg = shared_timeline.build_shared_timeline(st, T, limit=2, cursor=cursor)
        rest.extend(e["logical_event_id"] for e in pg["entries"])
        cursor = pg.get("next_cursor")
    assert rest == ["codex:a1:%d" % i for i in range(1, 9)]
    st.close()


def test_b_cursor_reports_stale_after_earlier_insert_rewrite_or_delete(sim):
    st = sim["st"]
    repo = sim["repo"]
    T = st.thread_create(repo_root=repo, title="stale")
    _seed(st, "codex:a1", "codex", "a1", repo,
          [(i, "m%d" % i) for i in range(1, 7)], t0=1000)
    assert st.thread_attach(T, "codex:a1")
    p1 = shared_timeline.build_shared_timeline(st, T, limit=2)
    cur = p1["next_cursor"]

    # 1) earlier insert (rewrite adds an event before the cursor)
    _seed(st, "codex:a1", "codex", "a1", repo,
          [(0, "inserted")] + [(i, "m%d" % i) for i in range(1, 7)], t0=500)
    stale = shared_timeline.build_shared_timeline(st, T, limit=2, cursor=cur)
    assert stale.get("stale") is True
    assert stale.get("refresh_required") is True
    assert "entries" not in stale or not stale.get("entries")
    # restarting from scratch sees the rewritten history
    fresh = shared_timeline.build_shared_timeline(st, T, limit=2)
    assert fresh["entries"][0]["content"] == "inserted"
    cur2 = fresh["next_cursor"]

    # 2) content update at/before cursor -> stale
    _seed(st, "codex:a1", "codex", "a1", repo,
          [(0, "inserted_v2")] + [(i, "m%d" % i) for i in range(1, 7)], t0=500)
    stale2 = shared_timeline.build_shared_timeline(st, T, limit=2, cursor=cur2)
    assert stale2.get("stale") is True
    fresh2 = shared_timeline.build_shared_timeline(st, T, limit=2)
    cur3 = fresh2["next_cursor"]

    # 3) delete before cursor -> stale
    st.q("DELETE FROM events WHERE sid='codex:a1' AND seq=0")
    st.con.commit()
    stale3 = shared_timeline.build_shared_timeline(st, T, limit=2, cursor=cur3)
    assert stale3.get("stale") is True

    # malformed cursor is an explicit error, not a crash or silent guess
    bad = shared_timeline.build_shared_timeline(st, T, limit=2, cursor="not-a-cursor")
    assert bad.get("error") == "invalid_cursor"
    st.close()


def test_b_cursor_parallel_same_timestamp_is_deterministic(sim):
    st = sim["st"]
    repo = sim["repo"]
    T = st.thread_create(repo_root=repo, title="tie")
    _seed(st, "codex:a1", "codex", "a1", repo,
          [(i, "a%d" % i) for i in range(1, 4)], t0=1000)
    _seed(st, "antigravity:b1", "antigravity", "b1", repo,
          [(i, "b%d" % i) for i in range(1, 4)], t0=1000)
    assert st.thread_attach(T, "codex:a1")
    assert st.thread_attach(T, "antigravity:b1")
    seen = []
    cursor = None
    while True:
        kw = {"cursor": cursor} if cursor else {}
        pg = shared_timeline.build_shared_timeline(st, T, limit=2, **kw)
        seen.extend(e["logical_event_id"] for e in pg["entries"])
        cursor = pg.get("next_cursor")
        if not cursor:
            break
    assert len(seen) == 6 and len(set(seen)) == 6
    again = []
    cursor = None
    while True:
        kw = {"cursor": cursor} if cursor else {}
        pg = shared_timeline.build_shared_timeline(st, T, limit=2, **kw)
        again.extend(e["logical_event_id"] for e in pg["entries"])
        cursor = pg.get("next_cursor")
        if not cursor:
            break
    assert seen == again
    st.close()


def test_b_offset_interface_kept_with_documented_limit(sim):
    st = sim["st"]
    repo = sim["repo"]
    T = st.thread_create(repo_root=repo, title="off")
    _seed(st, "codex:a1", "codex", "a1", repo,
          [(i, "m%d" % i) for i in range(1, 6)], t0=1000)
    assert st.thread_attach(T, "codex:a1")
    a = shared_timeline.build_shared_timeline(st, T, limit=2, offset=0)
    b = shared_timeline.build_shared_timeline(st, T, limit=2, offset=2)
    assert [e["logical_event_id"] for e in a["entries"]] == ["codex:a1:1", "codex:a1:2"]
    assert [e["logical_event_id"] for e in b["entries"]] == ["codex:a1:3", "codex:a1:4"]
    both = shared_timeline.build_shared_timeline(
        st, T, limit=2, offset=1, cursor=a["next_cursor"])
    assert both.get("error") == "invalid_request"
    st.close()


# ---------------------------------------------------------------- Phase C
def test_c_list_repo_filter_normalizes_slashes_case_alias_and_exact_path(
        tmp_path, monkeypatch):
    db = tmp_path / "index.db"
    monkeypatch.setenv("VOYAGER_DB", str(db))
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")
    monkeypatch.setattr("voyager.store.default_db_path", lambda: db)
    st = Store(db)
    pid.init_project_schema(st)
    ensure_schema(st.con)
    repo = str(tmp_path / "Code" / "Voyager")
    sibling = str(tmp_path / "Code" / "Voyager-zero-touch-test")
    other = str(tmp_path / "Other" / "Voyager")
    for p in (repo, sibling, other):
        Path(p).mkdir(parents=True, exist_ok=True)
    _seed(st, "codex:a1", "codex", "a1", repo, [(1, "a")], t0=1000)
    _seed(st, "codex:s1", "codex", "s1", sibling, [(1, "s")], t0=1000)
    _seed(st, "codex:o1", "codex", "o1", other, [(1, "o")], t0=1000)

    class _RO:
        def q(self, sql, args=()):
            return st.q(sql, args)
    # discovery: explicit path is exact in either slash style; sibling excluded
    for form in (repo, repo.replace("/", "\\"), repo.upper()):
        assert project_discovery.discover_projects(_RO(), repo=form)["total"] == 1
    assert project_discovery.discover_projects(
        _RO(), repo=sibling)["total"] == 1
    st.close()

    from voyager import mcp_server
    backslash = repo.replace("/", "\\")
    upper = repo.upper().replace("/", "\\")

    def ids(repo_arg, platform="codex"):
        out = mcp_server.voyager_list(platform=platform, repo=repo_arg)
        return sorted(line.split("]")[1].split()[0]
                      for line in out.splitlines() if line.startswith("["))

    assert ids(repo) == ["a1"]
    assert ids(backslash) == ["a1"]
    assert ids(upper) == ["a1"]
    # explicit full path must not match the sibling with the same name prefix
    assert ids(sibling.replace("/", "\\")) == ["s1"]
    assert ids(other) == ["o1"]
    # a bare substring still lists both Voyager* projects (documented)
    assert ids("Voyager") == ["a1", "o1", "s1"]

    # discovery and list agree on the same project path
    st = Store(db)
    class RO:
        def q(self, sql, args=()):
            return st.q(sql, args)
    disc = project_discovery.discover_projects(RO(), repo=backslash, limit=50)
    hit = [p for p in disc["projects"]
           if pid.norm_key(p["path"]) == pid.norm_key(repo)]
    assert len(hit) == 1
    assert ids(hit[0]["path"]) == ["a1"]
    st.close()


def test_c_junction_alias_matches_canonical_path(tmp_path, monkeypatch):
    db = tmp_path / "index.db"
    monkeypatch.setenv("VOYAGER_DB", str(db))
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")
    monkeypatch.setattr("voyager.store.default_db_path", lambda: db)
    st = Store(db)
    pid.init_project_schema(st)
    ensure_schema(st.con)
    real = tmp_path / "real-proj"
    real.mkdir(parents=True, exist_ok=True)
    link = tmp_path / "alias-proj"
    try:
        os.symlink(str(real), str(link), target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name != "nt":
            st.close()
            pytest.skip("directory symlink/junction not permitted here")
        import subprocess
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real)],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace")
        if r.returncode != 0:
            st.close()
            pytest.skip("junction not permitted here: " + (r.stderr or "")[:80])
    _seed(st, "codex:j1", "codex", "j1", str(real), [(1, "j")], t0=1000)
    st.close()
    from voyager import mcp_server
    out = mcp_server.voyager_list(platform="codex", repo=str(link))
    assert "j1" in out and "1 session(s) total" in out
