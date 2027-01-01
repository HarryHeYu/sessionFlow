"""R47.4 — A→B→A→B repeated switching against the pinned OpenCode 2.0.29 contract.

Deterministic only.  The subprocess ``runner`` fake models the v2.0.29 CLI as
read from anomalyco/opencode @ 042d0832 (see
``test_r473_native_session_closure``); no real host, model or private DB is
touched, and nothing here is real-host evidence.

Question (Phase A).  A shared chat is opened in OpenCode (native session B1
holding H1), continued there (H2) and continued again in Agent A (H3).  On the
second switch, can B1 receive H3 while keeping H1, H2 and its native identity?

Answer at 2.0.29 (``packages/core/src/session/``): there is no supported path.

* ``session import`` only creates a NEW id.  An existing id answers
  ``ImportConflictError`` (HTTP 409) before any write; nothing is updated and
  there is no force flag (``transfer.ts``).
* ``session.prompt`` / ``session.synthetic`` only admit the text into the
  session inbox and wake the model (``admission.ts``): a model call that also
  records the text as if it were said inside that session.
* ``fork`` creates a CHILD session with a copied history: a new identity, and
  children are absent from the root list.
* ``update`` patches title/metadata/permissions; ``revert`` only plans a
  boundary.  Neither appends history.

So the honest options are a fresh native snapshot (new identity; nothing of
the user's is deleted) or request-time context delivery into B1 (model
context; transcript unchanged).  Overwriting B1, deleting it or writing the
host's private database are forbidden and are not attempted here.

One case does have a supported answer: when B1 already holds every current
turn of the shared chat, the second switch must RESUME B1 instead of minting a
duplicate native session.
"""
from __future__ import annotations

from tests.test_r473_native_session_closure import (  # noqa: F401
    FakeOpencodeV2029, _index_opencode_session, _message_events, synthetic_db)
from voyager import auto
from voyager.host_adapters import opencode as native_opencode
from voyager.integrations import opencode_import as oci
from voyager.model import new_event, new_session
from voyager.store import Store

# H1: the shared chat's history at the first switch (two agents' chats).
H1_A = [("user", "Alpha 需求一"), ("assistant", "Alpha 答复一")]        # codex:a1
H1_B = [("user", "Alpha 接续需求"), ("assistant", "Alpha 接续答复")]     # claude:a2
H1 = H1_A + H1_B
# H2: what the user went on to say inside the native OpenCode session.
H2 = [("user", "OpenCode 续聊需求"), ("assistant", "OpenCode 续聊答复")]
# H3: what the user went on to say back in Agent A.
H3 = [("user", "Codex 再续需求"), ("assistant", "Codex 再续答复")]

T = lambda turns: [text for _kind, text in turns]  # noqa: E731


def _texts(payload):
    return [m["text"] if m["type"] == "user" else m["content"][0]["text"]
            for m in payload["messages"]]


def _host_texts(host, sid):
    return _texts({"messages": host.native[sid]["messages"]})


def _members(fx, provider=None):
    st = Store(fx["db"])
    try:
        ids = st.thread_member_ids(fx["thread_id"])
    finally:
        st.close()
    return [i for i in ids if provider is None or i.startswith(provider + ":")]


def _continue_in_agent_a(fx, extra=()):
    """The user keeps chatting in the original codex chat: H1_A + H3 [+ extra]."""
    session_id, provider, native = "codex:a1", "codex", "a1"
    events = [
        (1, "user", 1767000000.0, H1_A[0][1], "human"),
        (2, "assistant", 1767000001.0, H1_A[1][1], None),
        (3, "user", 1767000200.0, H3[0][1], "human"),
        (4, "assistant", 1767000201.0, H3[1][1], None),
    ]
    events += [(5 + i, kind, 1767000300.0 + i, text, "human" if kind == "user" else None)
               for i, (kind, text) in enumerate(extra)]
    src = fx["tmp"] / (session_id.replace(":", "_") + ".jsonl")
    src.write_text("{}", encoding="utf-8")
    evs = [new_event(sid=session_id, seq=seq, kind=kind, role=kind, ts=ts,
                     content=content, origin=origin)
           for seq, kind, ts, content, origin in events]
    s = new_session(id=session_id, provider=provider, native_session_id=native,
                    title="Alpha 主开发", started_at=events[0][2],
                    updated_at=events[-1][2], repo_root=fx["alpha"],
                    cwd=fx["alpha"], message_count=len(evs), can_resume=True)
    st = Store(fx["db"])
    try:
        st.replace_session(s, evs, provider, src)
    finally:
        st.close()


def _first_switch(fx):
    """Open the shared chat in OpenCode: B1 is a snapshot of H1."""
    host = FakeOpencodeV2029()
    first = native_opencode.import_native_chat(
        fx["db"], thread_id=fx["thread_id"], directory=fx["alpha"],
        execute=True, exe="opencode", runner=host)
    assert first["host_confirmed"] is True, first.get("identity_trust_reason")
    assert first["pending_recorded"] is True
    b1 = first["native_session_id"]
    assert _host_texts(host, b1) == T(H1)
    return host, b1


def _continue_in_opencode(fx, host, b1):
    """The user continues inside B1 (H2); the next scan indexes the export and
    the pending attach joins B1 to the same shared chat."""
    new_turns = [("user", 1767000100.0, H2[0][1]), ("assistant", 1767000101.0, H2[1][1])]
    for i, (kind, ts, text) in enumerate(new_turns):
        ms = int(ts * 1000)
        host.native[b1]["messages"].append(
            {"id": "msg_h2_%d" % i, "time": {"created": ms}, "type": "user", "text": text}
            if kind == "user" else
            {"id": "msg_h2_%d" % i, "time": {"created": ms, "completed": ms},
             "type": "assistant", "content": [{"type": "text", "text": text}]})
    transcript = _message_events(host.native[b1]["messages"])
    assert [t[2] for t in transcript] == [t[1] for t in H1 + H2]
    _index_opencode_session(fx, b1, transcript, title="Alpha 跨 Agent 共享会话")
    st = Store(fx["db"])
    try:
        auto.resolve_pending_attaches(st)
    finally:
        st.close()
    assert _members(fx, "opencode") == ["opencode:" + b1]


# ---------------------------------------------------------------------------
# The verdict: no supported path puts H3 into B1
# ---------------------------------------------------------------------------

def test_every_further_switch_stays_linear(synthetic_db):
    """A→B→A→B→A→B.  Each native session holds a full snapshot, so after a
    few switches the thread contains several copies of H1.  The payload of
    the next snapshot must still name every turn exactly once."""
    fx = synthetic_db
    tid = fx["thread_id"]
    host, b1 = _first_switch(fx)
    _continue_in_opencode(fx, host, b1)
    _continue_in_agent_a(fx)
    second = native_opencode.import_native_chat(
        fx["db"], thread_id=tid, directory=fx["alpha"], execute=True,
        exe="opencode", runner=host)
    b2 = second["native_session_id"]
    _index_opencode_session(fx, b2, _message_events(host.native[b2]["messages"]),
                            title="Alpha 跨 Agent 共享会话")
    st = Store(fx["db"])
    try:
        auto.resolve_pending_attaches(st)
    finally:
        st.close()
    assert _members(fx, "opencode") == ["opencode:" + b1, "opencode:" + b2]

    # Nothing new anywhere: B2 is current and is resumed, not duplicated.
    third = native_opencode.import_native_chat(
        fx["db"], thread_id=tid, directory=fx["alpha"], execute=True,
        exe="opencode", runner=host)
    assert set(host.native) == {b1, b2}
    assert third["native_session_id"] == b2
    assert third["already_existed"] is True

    # Agent A continues once more (H4): the next snapshot is still linear.
    h4 = [("user", "Codex 第三轮需求"), ("assistant", "Codex 第三轮答复")]
    _continue_in_agent_a(fx, extra=h4)
    prepared = native_opencode.prepare_native_chat(fx["db"], thread_id=tid,
                                                   directory=fx["alpha"])
    assert _texts(prepared["import_payload"]) == T(H1 + H2 + H3 + h4)
    sync = prepared["native_sync"]
    assert [e["native_session_id"] for e in sync["existing_native_sessions"]] == [b2, b1]
    assert sync["existing_native_sessions"][0]["missing_turns"] == 2
    assert sync["action"] == "create_new_native_session"

def test_second_switch_creates_a_new_snapshot_and_leaves_b1_untouched(synthetic_db):
    fx = synthetic_db
    host, b1 = _first_switch(fx)
    _continue_in_opencode(fx, host, b1)
    _continue_in_agent_a(fx)

    second = native_opencode.import_native_chat(
        fx["db"], thread_id=fx["thread_id"], directory=fx["alpha"],
        execute=True, exe="opencode", runner=host)

    assert second["host_confirmed"] is True, second.get("identity_trust_reason")
    b2 = second["native_session_id"]
    assert b2 != b1, "a changed thread must not reuse the old snapshot id"
    assert set(host.native) == {b1, b2}
    assert host.deleted == [], "nothing of the user's may be deleted"
    # B1 keeps H1 + H2 and its identity; it did NOT receive H3.
    assert _host_texts(host, b1) == T(H1 + H2)
    # B2 is a full, linear snapshot: every turn exactly once, copies included
    # neither from the original chats nor from B1's imported copy of H1.
    assert _texts(second["import_payload"]) == T(H1 + H2 + H3)
    assert _host_texts(host, b2) == T(H1 + H2 + H3)
    assert second["already_existed"] is False
    assert second["pending_recorded"] is True
    # B2 joins the shared chat on the next scan, by its exact native id.
    assert _members(fx, "opencode") == ["opencode:" + b1]
    st = Store(fx["db"])
    try:
        pend = [p for p in st.pending_open(thread_id=fx["thread_id"])
                if p["provider"] == "opencode"]
    finally:
        st.close()
    assert [p["native_session_id"] for p in pend] == [b2]


def test_forcing_the_full_history_under_the_old_id_is_refused_without_deleting(synthetic_db):
    """Even a caller that deliberately addresses H3 at B1's id gets 409 and a
    content mismatch: the host never overwrites, and we never roll back."""
    fx = synthetic_db
    host, b1 = _first_switch(fx)
    _continue_in_opencode(fx, host, b1)
    _continue_in_agent_a(fx)
    prepared = native_opencode.prepare_native_chat(
        fx["db"], thread_id=fx["thread_id"], directory=fx["alpha"])
    forced_payload = dict(prepared["import_payload"])
    forced_payload["info"] = dict(forced_payload["info"], id=b1)

    forced = oci.import_into_opencode(
        forced_payload, directory=fx["alpha"], exe="opencode", runner=host,
        work_dir=fx["tmp"])

    assert forced["ok"] is False
    assert "existing_session_content_mismatch" in forced["error"]
    assert forced["rolled_back"] is False
    assert forced["rollback_skipped"] == "session_pre_existing"
    assert host.deleted == []
    assert set(host.native) == {b1}
    assert _host_texts(host, b1) == T(H1 + H2)


# ---------------------------------------------------------------------------
# The supported case: B1 already holds every current turn -> resume B1
# ---------------------------------------------------------------------------

def test_reopen_after_continuing_inside_opencode_resumes_b1(synthetic_db):
    """Counterexample: the user continued in B1 and nothing happened elsewhere.
    Re-opening the same shared chat in OpenCode used to mint a SECOND native
    session holding H1 + H2 -- a duplicate of B1 in the user's own list."""
    fx = synthetic_db
    host, b1 = _first_switch(fx)
    _continue_in_opencode(fx, host, b1)

    again = native_opencode.import_native_chat(
        fx["db"], thread_id=fx["thread_id"], directory=fx["alpha"],
        execute=True, exe="opencode", runner=host)

    assert set(host.native) == {b1}, list(host.native)
    assert host.deleted == []
    assert again["host_confirmed"] is True, again.get("identity_trust_reason")
    assert again["native_session_id"] == b1
    assert again["already_existed"] is True
    assert again["import_result"]["message_delta"] == 0
    # Already a member: nothing to attach later, so no pending row.
    assert again["pending_recorded"] is False
    assert _members(fx, "opencode") == ["opencode:" + b1]


def test_prepare_reports_whether_an_existing_native_session_is_current(synthetic_db):
    fx = synthetic_db
    tid = fx["thread_id"]
    host, b1 = _first_switch(fx)

    # Right after the import B1 is still only a pending record (it becomes a
    # member on the next scan).  With the thread unchanged the
    # content-addressed id IS B1, so the import addresses the same session.
    prepared = native_opencode.prepare_native_chat(fx["db"], thread_id=tid,
                                                   directory=fx["alpha"])
    assert prepared["planned_session_id"] == b1
    assert prepared["native_sync"] == {
        "host_updates_existing_session": False,
        "existing_native_sessions": [],
        "action": "no_existing_native_session",
    }
    assert not any("不重复创建" in n for n in prepared["notes_zh"])

    # The user continued in B1 and the scan attached it: still current (B1
    # holds H1 + H2), although the thread's text has grown past B1's own id.
    _continue_in_opencode(fx, host, b1)
    st = Store(fx["db"])
    events_now, _ = oci.collect_thread_text_events(st, tid)
    st.close()
    assert oci.deterministic_session_id(tid, events_now) != b1   # a fresh snapshot would be a NEW id
    prepared = native_opencode.prepare_native_chat(fx["db"], thread_id=tid,
                                                   directory=fx["alpha"])
    assert prepared["planned_session_id"] == b1
    assert prepared["native_sync"]["existing_native_sessions"] == [
        {"native_session_id": b1, "member_session_id": "opencode:" + b1,
         "up_to_date": True, "missing_turns": 0}]
    assert any("不重复创建" in n and b1 in n for n in prepared["notes_zh"])
    assert prepared["native_sync"]["action"] == "resume_existing_native_session"
    assert prepared["native_sync"]["existing_native_sessions"][0]["up_to_date"] is True
    assert _texts(prepared["import_payload"]) == T(H1 + H2)

    # The user then continued in Agent A (H3): B1 is stale and the host cannot
    # append to it.  The user is told, before anything is executed.
    _continue_in_agent_a(fx)
    prepared = native_opencode.prepare_native_chat(fx["db"], thread_id=tid,
                                                   directory=fx["alpha"])
    assert prepared["planned_session_id"] != b1
    sync = prepared["native_sync"]
    assert sync["host_updates_existing_session"] is False
    assert sync["existing_native_sessions"] == [
        {"native_session_id": b1, "member_session_id": "opencode:" + b1,
         "up_to_date": False, "missing_turns": 2}]
    assert sync["action"] == "create_new_native_session"
    assert any("将创建新的原生会话" in n and b1 in n for n in prepared["notes_zh"])
    assert prepared["executed"] is False
