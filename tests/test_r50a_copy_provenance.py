"""R50-A — historical copy adjudication regressions.

Deterministic synthetic SQLite only.  Counterexamples for the copy rule:

1. two independent messages in ordinary sessions with equal role/text and a
   timestamp within 2 ms are BOTH kept (text + role + time is not proof);
2. a copy in an unconfirmed session is never dropped;
3. a copy in a session confirmed by the official import record is dropped,
   including timestamp offsets, host millisecond rounding and re-index drift;
4. when a rounded copy sorts before its original, the ORIGINAL is kept;
5. a new turn typed inside the imported session after the import is kept;
6. repeated switches stay linear and never delete stored rows;
7. the store and the Shared Timeline keep every indexed row.
"""
from __future__ import annotations

from tests.test_r473_native_session_closure import (  # noqa: F401
    _index_opencode_session, _message_events, synthetic_db)
from voyager import continuity, shared_timeline
from voyager.integrations import opencode_import as oci
from voyager.model import new_event, new_session
from voyager.store import Store


def _add_session(fx, sid, provider, native, events):
    st = Store(fx["db"])
    src = fx["tmp"] / (sid.replace(":", "_") + ".jsonl")
    src.write_text("{}", encoding="utf-8")
    evs = [new_event(sid=sid, seq=seq, kind=kind, role=kind, ts=ts,
                     content=content, origin="human")
           for seq, (kind, ts, content) in enumerate(events)]
    s = new_session(id=sid, provider=provider, native_session_id=native,
                    title=sid, started_at=events[0][1], updated_at=events[-1][1],
                    repo_root=fx["alpha"], cwd=fx["alpha"],
                    message_count=len(evs), can_resume=True)
    st.replace_session(s, evs, provider, src)
    st.thread_attach(fx["thread_id"], sid)
    st.close()


def _confirmed_import(fx, sid, events, *, import_at=None):
    _index_opencode_session(fx, sid, events)
    st = Store(fx["db"])
    st.pending_record(
        fx["thread_id"], "opencode", native_session_id=sid,
        note="opencode official session import (%s)" % sid)
    if import_at is not None:
        for table in ("thread_pending_sessions", "thread_pending"):
            st.con.execute(
                "UPDATE " + table + " SET created_at=? "
                "WHERE thread_id=? AND native_session_id=?",
                (import_at, fx["thread_id"], sid))
        st.con.commit()
    st.thread_attach(fx["thread_id"], "opencode:" + sid)
    st.close()


def _l1(fx):
    st = Store(fx["db"])
    try:
        bundle = continuity.build_tiered_bundle(
            store=st, thread=st.thread_get(fx["thread_id"]),
            members=st.thread_member_sessions(fx["thread_id"]),
            session_rows=[dict(r) for r in st.sessions()])
    finally:
        st.close()
    l1 = bundle.split("[L1 Active Working Context]", 1)[1]
    for marker in ("[Runtime State]", "[Historical Evidence]", "[L2"):
        l1 = l1.split(marker, 1)[0]
    return l1


def _payload(fx):
    st = Store(fx["db"])
    try:
        events, _ = oci.collect_thread_text_events(st, fx["thread_id"])
        payload = oci.build_import_payload(
            events, session_id="ses_probe", title="t", directory=fx["alpha"])
    finally:
        st.close()
    return [m["text"] if m["type"] == "user" else m["content"][0]["text"]
            for m in payload["messages"]]


def _raw_rows(fx, content):
    st = Store(fx["db"])
    try:
        return st.q("SELECT sid, seq FROM events WHERE content=?",
                    (content,))
    finally:
        st.close()


def _timeline_count(fx, content):
    st = Store(fx["db"])
    try:
        tl = shared_timeline.build_shared_timeline(st, fx["thread_id"])
    finally:
        st.close()
    return sum(1 for e in tl.get("entries", [])
               if (e.get("content") or "").strip() == content)


# ---------------------------------------------------------------------------
# 1 / 2. Not a copy: independent ordinary messages, or unconfirmed session
# ---------------------------------------------------------------------------

def test_independent_messages_within_copy_window_are_both_kept(synthetic_db):
    """codex:a1 says "Alpha 需求一" at t; an ordinary codex:b chat says the
    same text 1 ms later.  Neither session is an official import, so this is
    two independent messages: payload and L1 must keep both, and the store and
    Shared Timeline already keep both rows."""
    fx = synthetic_db
    _add_session(fx, "codex:b", "codex", "b",
                 [("user", 1767000000.001, "Alpha 需求一")])

    texts = _payload(fx)
    l1 = _l1(fx)

    assert texts.count("Alpha 需求一") == 2
    assert l1.count("user: Alpha 需求一") == 2
    assert len(_raw_rows(fx, "Alpha 需求一")) == 2
    assert _timeline_count(fx, "Alpha 需求一") == 2


def test_unconfirmed_cross_session_duplicate_is_never_dropped(synthetic_db):
    """An OpenCode session attached without an official import record is not a
    confirmed copy, even with the exact same text, role and timestamp."""
    fx = synthetic_db
    _add_session(fx, "opencode:ses_manual", "opencode", "ses_manual",
                 [("user", 1767000000.0, "Alpha 需求一")])

    texts = _payload(fx)
    l1 = _l1(fx)

    assert texts.count("Alpha 需求一") == 2
    assert l1.count("user: Alpha 需求一") == 2
    assert len(_raw_rows(fx, "Alpha 需求一")) == 2


# ---------------------------------------------------------------------------
# 3. Confirmed copies are dropped, whatever the timestamp drift
# ---------------------------------------------------------------------------

def test_confirmed_import_copy_offset_beyond_window_is_dropped(synthetic_db):
    """A confirmed imported copy shifted by +5 ms is still a copy (predates
    its import record); payload and L1 show it once while the store and the
    Shared Timeline keep both indexed rows."""
    fx = synthetic_db
    _confirmed_import(fx, "ses_c4",
                      [("user", 1767000000.005, "Alpha 需求一")],
                      import_at=1767000100.0)

    assert _payload(fx).count("Alpha 需求一") == 1
    assert _l1(fx).count("user: Alpha 需求一") == 1
    assert len(_raw_rows(fx, "Alpha 需求一")) == 2
    assert _timeline_count(fx, "Alpha 需求一") == 2


def test_confirmed_import_copy_reindexed_later_is_dropped(synthetic_db):
    """Re-indexing moved the copy +20 s; the official import record still
    confirms it copied pre-import history, so it is not propagated again."""
    fx = synthetic_db
    _confirmed_import(fx, "ses_c6",
                      [("user", 1767000020.0, "Alpha 需求一")],
                      import_at=1767000100.0)

    assert _payload(fx).count("Alpha 需求一") == 1
    assert _l1(fx).count("user: Alpha 需求一") == 1
    assert len(_raw_rows(fx, "Alpha 需求一")) == 2


def test_confirmed_import_copy_rounded_earlier_keeps_the_original(synthetic_db):
    """Millisecond truncation can put the copy 0.9 ms BEFORE its original.
    The original session's turn must be the one kept in payload and L1."""
    fx = synthetic_db
    _confirmed_import(fx, "ses_c5",
                      [("user", 1766999999.9991, "Alpha 需求一")],
                      import_at=1767000100.0)

    st = Store(fx["db"])
    try:
        events, _ = oci.collect_thread_text_events(st, fx["thread_id"])
    finally:
        st.close()
    kept = [e for e in events if e["content"] == "Alpha 需求一"]
    assert [e["sid"] for e in kept] == ["codex:a1"]
    assert _payload(fx).count("Alpha 需求一") == 1
    l1 = _l1(fx)
    assert l1.count("user: Alpha 需求一") == 1
    assert "opencode:ses_c5" not in l1
    assert "codex:a1" in l1
    assert len(_raw_rows(fx, "Alpha 需求一")) == 2


def test_imported_session_new_turn_after_import_is_not_dropped(synthetic_db):
    """The imported session's copied turn is dropped, but a later turn the
    user typed inside the host (after the import) repeating the same text is
    real new history and stays."""
    fx = synthetic_db
    _confirmed_import(fx, "ses_new", [
        ("user", 1767000000.0, "Alpha 需求一"),      # copy of codex:a1
        ("user", 1767000200.0, "Alpha 需求一"),      # typed in OpenCode later
    ], import_at=1767000100.0)

    texts = _payload(fx)
    assert texts.count("Alpha 需求一") == 2   # original + new turn, copy gone
    assert _l1(fx).count("user: Alpha 需求一") == 2
    assert len(_raw_rows(fx, "Alpha 需求一")) == 3


# ---------------------------------------------------------------------------
# 6. Repeated switches stay linear
# ---------------------------------------------------------------------------

def test_repeated_switches_with_offset_copies_stay_linear(synthetic_db):
    """Snapshot B holds an offset copy of H1; a fresh snapshot C is built from
    the payload and joined; further rounds must not grow the payload."""
    fx = synthetic_db
    tid = fx["thread_id"]
    _confirmed_import(fx, "ses_b", [
        ("user", 1767000000.005, "Alpha 需求一"),     # +5 ms copy
        ("assistant", 1767000001.005, "Alpha 答复一"),
        ("user", 1767000100.0, "OpenCode 续聊需求"),
        ("assistant", 1767000101.0, "OpenCode 续聊答复"),
    ], import_at=1767000200.0)

    first = _payload(fx)
    assert first == ["Alpha 需求一", "Alpha 答复一", "Alpha 接续需求",
                     "Alpha 接续答复", "OpenCode 续聊需求", "OpenCode 续聊答复"]

    # A new snapshot imported from that payload is indexed and joined.
    st = Store(fx["db"])
    st.pending_record(
        tid, "opencode", native_session_id="ses_c",
        note="opencode official session import (ses_c)")
    st.close()
    _index_opencode_session(fx, "ses_c", [
        ("user", 1767000000.0, "Alpha 需求一"),
        ("assistant", 1767000001.0, "Alpha 答复一"),
        ("user", 1767000005.123, "Alpha 接续需求"),
        ("assistant", 1767000006.456, "Alpha 接续答复"),
        ("user", 1767000100.0, "OpenCode 续聊需求"),
        ("assistant", 1767000101.0, "OpenCode 续聊答复"),
    ])
    st = Store(fx["db"])
    st.thread_attach(tid, "opencode:ses_c")
    st.close()

    second = _payload(fx)
    assert second == first
    # Nothing was deleted from the store.
    assert len(_raw_rows(fx, "Alpha 需求一")) == 3
