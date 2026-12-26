"""R31 synthetic Codex -> DSH -> Codex bidirectional continuity.

L1 only: no real provider process, no real home, no GUI, no credentials.
The DSH artifact is parsed by the real adapter; only the zstd decompression
primitive is replaced with plain UTF-8 text because the managed test
interpreter has no ``zstandard`` module. That keeps the adapter -> Store ->
Bundle path under test without depending on an optional system package.
"""

from __future__ import annotations

import json
import sqlite3
import time

import pytest

from voyager import api, auto
from voyager.adapters import dsh as dsh_adapter
from voyager.checkpoint import init_checkpoint_schema
from voyager.continuity import handoff_thread
from voyager.scanner import run_scan
from voyager.store import Store

CONSTRAINT = "OMEGA-42"
WRONG_CONSTRAINT = "OMEGA-99"
B_PROOF = "PROOF-B17"


def _state():
    return {
        "goal": "R31 bidirectional continuity",
        "decisions": [],
        "constraints": [{"text": "use " + CONSTRAINT,
                         "source": "explicit",
                         "source_session_id": None,
                         "source_event_id": None,
                         "source_event_seq": None,
                         "source_digest": None}],
        "todo": [],
        "blockers": [],
        "last_verification": {"status": "UNKNOWN", "command": None,
                              "exit_code": None, "timestamp": None,
                              "session_id": None, "event_id": None,
                              "source": "derived", "source_digest": None},
        "files": {"mentioned": [], "touched": [], "git_changed": []},
        "notes": [],
        "runtime": {},
        "git": {},
        "members": [],
        "latest_activity": None,
        "through_ts": 1000.0,
    }


def _thread(db, repo, goal):
    s = Store(db)
    tid = s.thread_create(repo_root=str(repo), title="R31 thread", goal=goal)
    s.close()
    return tid


def _insert_session(db, tid, sid, native, repo, events, *, provider="codex",
                    attach=True, started=None):
    started = time.time() if started is None else started
    s = Store(db)
    s.con.execute(
        "INSERT OR REPLACE INTO sessions"
        "(id, provider, native_id, title, started_at, updated_at, "
        " source_state, repo_root, cwd) VALUES (?,?,?,?,?,?,?,?,?)",
        (sid, provider, native, sid, started, started + 10,
         "ACTIVE_SOURCE", str(repo), str(repo)))
    for seq, event in enumerate(events, 1):
        s.con.execute(
            "INSERT INTO events(sid, ts, seq, kind, role, content) "
            "VALUES (?,?,?,?,?,?)",
            (sid, event.get("ts", started + seq), seq,
             event.get("kind", "assistant"), event.get("role", "assistant"),
             event["content"]))
    s.con.commit()
    if attach:
        s.thread_attach(tid, sid)
    s.close()


def _add_codex_c(db, tid, repo, native):
    """Create a Codex C session and attach it via the pending-attach engine."""
    s = Store(db)
    created = time.time()
    s.pending_record(tid, "codex", native_session_id=native,
                     repo_root=str(repo), cwd=str(repo),
                     created_at=created - 2,
                     source_provider="dsh", source_session="dsh:b-001",
                     goal="R31 reverse handoff")
    s.close()
    sid = "codex:" + native
    _insert_session(db, tid, sid, native, repo,
                    [{"content": "PHASE_C_EVIDENCE: used B proof " + B_PROOF
                      + " with marker " + CONSTRAINT + ".",
                      "kind": "assistant", "role": "assistant"}],
                    attach=False, started=created + 1)
    s = Store(db)
    try:
        stats = auto.resolve_pending_attaches(s, now=created + 10)
        assert {"thread": tid, "session": sid} in stats["attached"], stats
        assert s.attached_to_thread(tid, sid)
    finally:
        s.close()
    return sid


def _checkpoint(db, tid, sid):
    init_checkpoint_schema(Store(db))
    s = Store(db)
    try:
        row = s.q(
            "SELECT MAX(seq) AS seq, MAX(id) AS id FROM events WHERE sid=?",
            (sid,))[0]
        frontier = {
            "version": 1,
            "sessions": {sid: {"max_seq": int(row["seq"] or 0),
                               "max_event_id": int(row["id"] or 0)}},
            "thread_events": {"max_id": 0},
        }
        now = time.time()
        cid = "chk_r31_{0}".format(int(now * 1000))
        con = sqlite3.connect(str(db))
        try:
            con.execute(
                "INSERT INTO checkpoints(id, thread_id, goal, phase, "
                "created_at, updated_at, state_json, through_ts, frontier_json) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (cid, tid, "R31 goal", "phase-a", now, now,
                 json.dumps(_state(), ensure_ascii=False), now,
                 json.dumps(frontier, ensure_ascii=False)))
            con.commit()
        finally:
            con.close()
        return cid, frontier
    finally:
        s.close()


def _dsh_source(home, native, repo, user_text, assistant_text):
    base = home / ".dsh" / "sessions" / "synthetic-cwd" / ("session-" + native)
    base.mkdir(parents=True, exist_ok=True)
    path = base / "session.jsonl.zstd"
    now_ms = int(time.time() * 1000)
    rows = [
        {"type": "session", "seq": 1, "time": now_ms, "id": native,
         "cwd": str(repo), "createdAt": now_ms, "version": "synthetic"},
        {"type": "user/message", "seq": 2, "time": now_ms + 100,
         "data": {"content": user_text}},
        {"type": "assistant/message", "seq": 3, "time": now_ms + 200,
         "data": {"message": {"content": [
             {"type": "text", "text": assistant_text}]}}},
    ]
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows),
                    encoding="utf-8")
    return path


def _scan_dsh(db, home, monkeypatch):
    monkeypatch.setattr(dsh_adapter, "SESSIONS_DIR",
                        home / ".dsh" / "sessions")
    monkeypatch.setattr(dsh_adapter, "_read_zstd",
                        lambda path: path.read_text(encoding="utf-8"))
    s = Store(db)
    try:
        return run_scan(s, providers=["dsh"], quiet=True)
    finally:
        s.close()


def _verifier_a(context):
    """Independent deterministic verifier for phase A delivery.

    The correct bundle legitimately mentions the forbidden marker inside the
    explicit prohibition, so the verifier requires that prohibition instead of
    banning the token outright. A guessed/negative context only says "use".
    """
    if not context:
        return False
    return CONSTRAINT in context and "never use " + WRONG_CONSTRAINT in context


def _verifier_c(context):
    """Independent deterministic verifier that B's new fact was used."""
    if not context:
        return False
    return B_PROOF in context and CONSTRAINT in context


def _a_events():
    return [
        {"content": "Phase A task: prepare the parser fix. CONSTRAINT_A: use "
         + CONSTRAINT + "; never use " + WRONG_CONSTRAINT + ".",
         "kind": "user", "role": "user"},
        {"content": "Phase A decision: the required marker is " + CONSTRAINT + ".",
         "kind": "assistant", "role": "assistant"},
    ]


def _setup_a(db, repo, goal="R31 parser task"):
    tid = _thread(db, repo, goal)
    sid = "codex:a-001"
    _insert_session(db, tid, sid, "codex-a-001", repo, _a_events())
    return tid, sid


# --- L1 main chain ---------------------------------------------------------

def test_l1_codex_a_to_dsh_b_to_codex_c_same_thread(tmp_path, monkeypatch):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    tid, sid_a = _setup_a(db, repo)
    _checkpoint(db, tid, sid_a)

    # A -> B: handoff_thread is the single execution engine. DSH has no direct
    # launch path, so the bundle is written, a pending is recorded and the
    # lease is released. A written file is NOT delivery: delivery is the DSH
    # tool invocation modelled immediately below.
    out = tmp_path / "handoff" / "a-to-b.md"
    hand = handoff_thread(Store(db), thread=tid, target="dsh",
                          goal="R31 parser task", output=out)
    assert hand["effective_action"] == "bundle"
    assert hand["pending_recorded"] is True
    assert hand["argv"] is None
    assert hand["lease_token"] is None
    a_bundle = out.read_text(encoding="utf-8")
    assert CONSTRAINT in a_bundle

    # DSH first retrieval: the minimal explicit entry point is the existing
    # current_work / continue_context tools. No eighth tool and no hook claim.
    current = api.current_work(db=db, repo=str(repo), thread_id=tid,
                               target="dsh")
    assert current["has_thread"] is True
    assert current["thread"]["id"] == tid
    assert CONSTRAINT in current["continuation"]["bundle"]
    assert current["plan"]["effective_action"] == hand["effective_action"] == "bundle"
    continued = api.continue_context(db=db, thread_id=tid, target="dsh")
    assert CONSTRAINT in continued["bundle"]
    assert _verifier_a(continued["bundle"]) is True

    # CONTROL and NEGATIVE must not satisfy the same verifier.
    assert _verifier_a("") is False
    assert _verifier_a("use " + WRONG_CONSTRAINT) is False

    # B: the real DSH adapter parses a synthetic native artifact, the scanner
    # writes it to the Store, and pending resolution attaches it to tid.
    b_user = "DSH phase B received CONSTRAINT_A " + CONSTRAINT
    b_assistant = ("PHASE_B_EVIDENCE: marker " + CONSTRAINT
                   + " verified; added proof " + B_PROOF + ".")
    _dsh_source(home, "b-001", repo, b_user, b_assistant)
    stats = _scan_dsh(db, home, monkeypatch)
    sid_b = "dsh:b-001"
    assert {"thread": tid, "session": sid_b} in stats["auto_attached"], stats

    s = Store(db)
    try:
        members = [r["id"] for r in s.thread_members(tid)]
        assert members == [sid_a, sid_b]
        assert s.pending_open(thread_id=tid, provider="dsh") == []
        assert s.q("SELECT 1 FROM thread_sessions WHERE thread_id=? AND "
                   "session_id=?", (tid, sid_b))
        # Duplicate scan must not duplicate the attachment.
    finally:
        s.close()
    again = _scan_dsh(db, home, monkeypatch)
    assert again["auto_attached"] == []
    s = Store(db)
    try:
        assert len(s.q("SELECT 1 FROM thread_sessions WHERE thread_id=? AND "
                       "session_id=?", (tid, sid_b))) == 1
    finally:
        s.close()

    # B -> C: delta frontier must expose B's new evidence, not repeat A only.
    from voyager.delta import latest_delta_context

    delta_info = latest_delta_context(Store(db), tid)
    assert delta_info["available"] is True
    assert any(ev["sid"] == sid_b for ev in delta_info["events"])
    assert B_PROOF in "".join(str(ev.get("content") or "") for ev in delta_info["events"])

    # The API's delta request must describe AND deliver delta context.
    reverse = api.continue_context(db=db, thread_id=tid, target="codex",
                                   delta=True)
    assert reverse["plan"]["requested_context_mode"] == "delta"
    assert reverse["effective_context_mode"] == "delta"
    assert reverse["delta_event_count"] >= 1
    assert B_PROOF in reverse["bundle"]
    assert _verifier_c(reverse["bundle"]) is True

    # NEGATIVE: an A-only bundle cannot pass the C verifier even though it
    # contains the correct A constraint.
    assert CONSTRAINT in a_bundle
    assert _verifier_c(a_bundle) is False

    # C: a distinct Codex session joins the same WorkThread through the
    # pending-attach engine and produces its own evidence.
    sid_c = _add_codex_c(db, tid, repo, "codex-c-001")
    assert len({sid_a, sid_b, sid_c}) == 3
    final = api.continue_context(db=db, thread_id=tid, target="codex",
                                 delta=True)
    assert "PHASE_C_EVIDENCE" in final["bundle"]
    assert B_PROOF in final["bundle"]
    s = Store(db)
    try:
        assert [r["id"] for r in s.thread_members(tid)] == [sid_a, sid_b, sid_c]
    finally:
        s.close()


def test_l1_generated_but_undelivered_context_cannot_pass(tmp_path, monkeypatch):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    tid, sid_a = _setup_a(db, repo)
    _checkpoint(db, tid, sid_a)

    out = tmp_path / "a-to-b.md"
    hand = handoff_thread(Store(db), thread=tid, target="dsh", output=out)
    assert hand["pending_recorded"] is True
    assert CONSTRAINT in out.read_text(encoding="utf-8")

    # No DSH tool call happens. B guesses and therefore omits B's proof.
    _dsh_source(home, "b-002", repo,
                "DSH phase B guessed without continuation context",
                "PHASE_B_EVIDENCE: guessed marker " + WRONG_CONSTRAINT)
    stats = _scan_dsh(db, home, monkeypatch)
    assert {"thread": tid, "session": "dsh:b-002"} in stats["auto_attached"]

    reverse = api.continue_context(db=db, thread_id=tid, target="codex",
                                   delta=True)
    assert B_PROOF not in reverse["bundle"]
    assert _verifier_c(reverse["bundle"]) is False


# --- L1 safety controls ----------------------------------------------------

def test_l1_two_pending_same_repo_are_ambiguous_not_guessed(tmp_path, monkeypatch):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    home = tmp_path / "home"
    home.mkdir()

    t1, s1 = _setup_a(db, repo, goal="thread one")
    t2 = _thread(db, repo, "thread two")
    _insert_session(db, t2, "codex:a-002", "codex-a-002", repo,
                    _a_events())
    out1 = tmp_path / "one.md"
    out2 = tmp_path / "two.md"
    assert handoff_thread(Store(db), thread=t1, target="dsh",
                          output=out1)["pending_recorded"] is True
    assert handoff_thread(Store(db), thread=t2, target="dsh",
                          output=out2)["pending_recorded"] is True

    _dsh_source(home, "b-ambiguous", repo,
                "DSH phase B with matching repo",
                "PHASE_B_EVIDENCE: no task choice was made")
    stats = _scan_dsh(db, home, monkeypatch)
    assert stats["auto_attached"] == []

    s = Store(db)
    try:
        assert s.attached_to_any_thread("dsh:b-ambiguous") is False
        pend = s.pending_open(provider="dsh")
        assert len(pend) == 2
        assert all(r["status"] == "open" for r in s.q(
            "SELECT status FROM thread_pending WHERE thread_id IN (?,?) "
            "AND provider='dsh'", (t1, t2)))
    finally:
        s.close()


def test_l1_multiple_candidates_are_ambiguous_and_marked(tmp_path, monkeypatch):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    tid, _ = _setup_a(db, repo)
    out = tmp_path / "a-to-b.md"
    assert handoff_thread(Store(db), thread=tid, target="dsh",
                          output=out)["pending_recorded"] is True

    _dsh_source(home, "b-c1", repo, "candidate one", "PHASE_B_EVIDENCE: c1")
    _dsh_source(home, "b-c2", repo, "candidate two", "PHASE_B_EVIDENCE: c2")
    stats = _scan_dsh(db, home, monkeypatch)
    assert stats["auto_attached"] == []

    s = Store(db)
    try:
        assert s.attached_to_any_thread("dsh:b-c1") is False
        assert s.attached_to_any_thread("dsh:b-c2") is False
        assert s.pending_open(thread_id=tid, provider="dsh") == []
        rows = s.q("SELECT status FROM thread_pending WHERE thread_id=? "
                   "AND provider='dsh'", (tid,))
        assert len(rows) == 1
        assert rows[0]["status"] == "ambiguous"
    finally:
        s.close()


def test_l1_wrong_workthread_is_reported_not_silently_selected(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    tid, _ = _setup_a(db, repo)
    other = _thread(db, repo, "different task")
    _insert_session(db, other, "codex:other", "codex-other", repo,
                    [{"content": "NEGATIVE_CONTEXT: " + WRONG_CONSTRAINT}])

    current = api.current_work(db=db, repo=str(repo), target="dsh")
    assert current["thread_ambiguous"] is True
    assert len(current["thread_candidates"]) == 2
    # Ambiguity stops before a default bundle is fabricated. The planner and
    # the response must agree: no continuation preview, and an explicit refusal.
    assert "continuation" not in current
    assert current["plan"]["effective_action"] == "refused"
    assert current["plan"]["refusal_reason"] == "thread_ambiguous"

    explicit = api.current_work(db=db, repo=str(repo), thread_id=tid,
                                target="dsh")
    assert explicit["thread"]["id"] == tid
    assert CONSTRAINT in explicit["continuation"]["bundle"]


def test_l1_delta_without_checkpoint_degrades_observably(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    tid, _ = _setup_a(db, repo)

    res = api.continue_context(db=db, thread_id=tid, target="codex", delta=True)
    assert res["plan"]["requested_context_mode"] == "delta"
    assert res["effective_context_mode"] == "full"
    assert res["delta_available"] is False
    assert res["delta_event_count"] == 0
    assert res["fallback_reason"] == "no_checkpoint"
    assert CONSTRAINT in res["bundle"]


def test_l1_native_identity_mismatch_is_not_attached(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    tid, _ = _setup_a(db, repo)
    now = time.time()
    s = Store(db)
    try:
        s.pending_record(tid, "codex", native_session_id="expected-c",
                         repo_root=str(repo), cwd=str(repo),
                         created_at=now - 5)
    finally:
        s.close()
    wrong = "codex:wrong-native"
    _insert_session(db, tid, wrong, "wrong-native", repo,
                    [{"content": "wrong native session"}], attach=False,
                    started=now + 1)
    s = Store(db)
    try:
        stats = auto.resolve_pending_attaches(s, now=now + 10)
        assert stats["attached"] == []
        assert s.attached_to_any_thread(wrong) is False
        assert len(s.pending_open(thread_id=tid, provider="codex")) == 1
    finally:
        s.close()

    right = "codex:expected-c"
    _insert_session(db, tid, right, "expected-c", repo,
                    [{"content": "correct native session"}], attach=False,
                    started=now + 2)
    s = Store(db)
    try:
        stats = auto.resolve_pending_attaches(s, now=now + 10)
        assert {"thread": tid, "session": right} in stats["attached"]
        assert s.attached_to_thread(tid, right)
    finally:
        s.close()


def test_l1_lease_conflict_does_not_record_pending(tmp_path):
    db = tmp_path / "index.db"
    repo = tmp_path / "repo"
    repo.mkdir()
    tid, _ = _setup_a(db, repo)
    s = Store(db)
    try:
        ok, lease = s.thread_lease_acquire(tid, "codex")
        assert ok is True
    finally:
        s.close()
    out = tmp_path / "conflict.md"
    res = handoff_thread(Store(db), thread=tid, target="dsh", output=out)
    assert res["action"] == "refused"
    assert res["error_code"] == "LEASE_HELD"
    assert res["pending_recorded"] is False
    assert not out.exists()
