"""R47.4 — copy identification and fidelity boundaries of the native import.

Deterministic, synthetic SQLite only.  Each test is a counterexample for a
boundary the shared-chat import (``opencode_import``) or the one handoff
engine's L1 window (``continuity``) must keep:

1. two independent messages with the same text are never deduplicated;
2. an imported copy never becomes original history a second time;
3. a native new message is never mistaken for a copy;
4. tools / attachments / child sessions / unfinished messages have an explicit
   boundary, and events the native format cannot represent stay in sessionFlow;
5. nothing is forged (no tool operation, no human turn nobody typed).
"""
from __future__ import annotations

import pytest

from tests.test_r473_native_session_closure import (  # noqa: F401
    _index_opencode_session, synthetic_db)
from voyager import continuity
from voyager.integrations import opencode_import as oci
from voyager.model import new_event, new_session
from voyager.store import Store

ALPHA = "E:/proj/r474-alpha"


def _texts(payload):
    return [m["text"] if m["type"] == "user" else m["content"][0]["text"]
            for m in payload["messages"]]


def _ev(seq, kind, ts, content, **kw):
    return new_event(sid="s", seq=seq, kind=kind, role=kind, ts=ts,
                     content=content, **kw)


# ---------------------------------------------------------------------------
# 5. A hook-injected user-channel record is not a human turn
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("origin", ["hook_injection", "provider_bootstrap",
                                    "provider_synthetic"])
def test_injected_user_channel_records_are_not_imported_as_human_turns(origin):
    """Codex puts AGENTS.md through the user channel, Claude puts SessionStart
    ``additionalContext`` there, OpenCode child sessions get their prompt as a
    user record.  Imported as ``type: "user"`` they would show in the native
    transcript as something the human typed in that chat."""
    events = [
        _ev(1, "user", 1767000000.0, "<session-start>\nsessionFlow 共享会话（编译上下文）\n</session-start>",
            origin=origin),
        _ev(2, "user", 1767000001.0, "真实需求", origin="human"),
        _ev(3, "assistant", 1767000002.0, "真实答复"),
    ]

    payload = oci.build_import_payload(events, session_id="ses_x", title="t",
                                       directory=ALPHA)

    assert _texts(payload) == ["真实需求", "真实答复"]
    assert payload["loss_report"]["injected_user_records_skipped"] == 1
    assert payload["loss_report"]["user_messages"] == 1
    # The planned id and the copy detector classify the same way as the payload.
    assert oci.deterministic_session_id("t", events) == oci.deterministic_session_id(
        "t", events[1:])
    assert oci._text_turn_role(events[0]) is None
    assert oci._text_turn_role(events[1]) is True


def test_unclassified_user_records_are_kept_and_assistant_origins_are_ignored():
    """``origin`` is filled only by ``voyager provenance enrich``; NULL means
    "not classified", not "injected".  The OpenCode scanner labels real
    assistant output ``provider_system`` -- that origin is not a reason to
    drop an assistant turn."""
    events = [
        _ev(1, "user", 1767000000.0, "未分类需求"),
        _ev(2, "user", 1767000001.0, "unknown 来源需求", origin="unknown"),
        _ev(3, "assistant", 1767000002.0, "OpenCode 答复", origin="provider_system"),
        _ev(4, "assistant", 1767000003.0, "hook 记录的答复", origin="hook_injection"),
    ]

    payload = oci.build_import_payload(events, session_id="ses_x", title="t",
                                       directory=ALPHA)

    assert _texts(payload) == ["未分类需求", "unknown 来源需求",
                               "OpenCode 答复", "hook 记录的答复"]
    assert payload["loss_report"]["injected_user_records_skipped"] == 0


# ---------------------------------------------------------------------------
# 1 / 3. What is NOT a copy
# ---------------------------------------------------------------------------

def test_same_text_three_milliseconds_apart_in_two_sessions_is_not_a_copy(synthetic_db):
    """The copy window is 2 ms (host re-exports millisecond timestamps).  An
    identical turn in another member session outside the window is an
    independent message and both stay."""
    fx = synthetic_db
    st = Store(fx["db"])
    _index_opencode_session(fx, "ses_indep", [
        ("user", 1767000000.003, "Alpha 需求一")])
    st.thread_attach(fx["thread_id"], "opencode:ses_indep")

    events, _ = oci.collect_thread_text_events(st, fx["thread_id"])
    st.close()
    texts = [e["content"] for e in events if e["kind"] == "user"]
    assert texts.count("Alpha 需求一") == 2


def test_copy_one_millisecond_apart_in_another_session_is_dropped(synthetic_db):
    fx = synthetic_db
    st = Store(fx["db"])
    _index_opencode_session(fx, "ses_copy", [("user", 1767000000.001, "Alpha 需求一")])
    st.pending_record(
        fx["thread_id"], "opencode", native_session_id="ses_copy",
        note="opencode official session import (ses_copy)")
    st.thread_attach(fx["thread_id"], "opencode:ses_copy")

    events, _ = oci.collect_thread_text_events(st, fx["thread_id"])
    st.close()
    texts = [e["content"] for e in events if e["kind"] == "user"]
    assert texts.count("Alpha 需求一") == 1


def test_native_turn_repeating_an_earlier_text_is_not_a_copy(synthetic_db):
    """Inside the native session the user says "Alpha 需求一" again, minutes
    later.  Same text as the original turn, real timestamp: a new message."""
    fx = synthetic_db
    st = Store(fx["db"])
    _index_opencode_session(fx, "ses_again", [
        ("user", 1767000000.0, "Alpha 需求一"),      # imported copy of H1
        ("user", 1767000300.0, "Alpha 需求一"),      # said again in OpenCode
        ("assistant", 1767000301.0, "再次答复")])
    st.pending_record(
        fx["thread_id"], "opencode", native_session_id="ses_again",
        note="opencode official session import (ses_again)")
    for table in ("thread_pending_sessions", "thread_pending"):
        st.con.execute(
            "UPDATE " + table + " SET created_at=? "
            "WHERE thread_id=? AND native_session_id=?",
            (1767000100.0, fx["thread_id"], "ses_again"))
    st.con.commit()
    st.thread_attach(fx["thread_id"], "opencode:ses_again")

    events, _ = oci.collect_thread_text_events(st, fx["thread_id"])
    payload = oci.build_import_payload(
        events, session_id="ses_x", title="t", directory=fx["alpha"])
    st.close()
    assert _texts(payload) == ["Alpha 需求一", "Alpha 答复一", "Alpha 接续需求",
                               "Alpha 接续答复", "Alpha 需求一", "再次答复"]


# ---------------------------------------------------------------------------
# 2. A copy must not become original history a second time -- in the import
#    payload (R47.3) AND in the handoff engine's L1 window
# ---------------------------------------------------------------------------

def test_l1_window_shows_an_imported_copy_once(synthetic_db):
    """Counterexample.  After A→B→A, B1 sits in the thread beside the chat it
    was imported from, holding a copy of H1.  The L1 window is fed to the next
    agent as "active working context": H1 twice is the copy becoming original
    history again, and it spends the bounded L1 budget on a duplicate."""
    fx = synthetic_db
    st = Store(fx["db"])
    tid = fx["thread_id"]
    _index_opencode_session(fx, "ses_b1", [
        ("user", 1767000000.0, "Alpha 需求一"),          # copy of codex:a1 #1
        ("assistant", 1767000001.0, "Alpha 答复一"),     # copy of codex:a1 #2
        ("user", 1767000100.0, "OpenCode 续聊需求"),      # B1's own turn
        ("assistant", 1767000101.0, "OpenCode 续聊答复")])
    st.pending_record(
        tid, "opencode", native_session_id="ses_b1",
        note="opencode official session import (ses_b1)")
    st.thread_attach(tid, "opencode:ses_b1")
    bundle = continuity.build_tiered_bundle(
        store=st, thread=st.thread_get(tid), members=st.thread_member_sessions(tid),
        session_rows=[dict(r) for r in st.sessions()])
    st.close()

    l1 = bundle.split("[L1 Active Working Context]", 1)[1]
    for marker in ("[Runtime State]", "[Historical Evidence]", "[L2"):
        l1 = l1.split(marker, 1)[0]
    assert l1.count("user: Alpha 需求一") == 1, l1
    assert l1.count("assistant: Alpha 答复一") == 1, l1
    # B1's own turns are history too and stay.
    assert "user: OpenCode 续聊需求" in l1
    assert "assistant: OpenCode 续聊答复" in l1


def test_l1_window_keeps_every_turn_of_the_original_chat(synthetic_db):
    """Dropping the copy never drops the original: with B1 attached, the
    original chats still contribute all of their turns."""
    fx = synthetic_db
    st = Store(fx["db"])
    tid = fx["thread_id"]
    _index_opencode_session(fx, "ses_b1", [
        ("user", 1767000000.0, "Alpha 需求一"),
        ("assistant", 1767000001.0, "Alpha 答复一")])
    st.pending_record(
        tid, "opencode", native_session_id="ses_b1",
        note="opencode official session import (ses_b1)")
    st.thread_attach(tid, "opencode:ses_b1")
    bundle = continuity.build_tiered_bundle(
        store=st, thread=st.thread_get(tid), members=st.thread_member_sessions(tid),
        session_rows=[dict(r) for r in st.sessions()])
    st.close()
    assert "user: Alpha 需求一" in bundle
    assert "assistant: Alpha 答复一" in bundle
    assert "user: Alpha 接续需求" in bundle
    assert "assistant: Alpha 接续答复" in bundle


# ---------------------------------------------------------------------------
# 4. Explicit boundaries; nothing lost from sessionFlow
# ---------------------------------------------------------------------------

def test_unrepresentable_events_are_counted_and_left_in_sessionflow(synthetic_db):
    """Tools, reasoning and empty text are never imported as native calls
    (that would forge a tool operation); each is counted, and the store keeps
    every row -- the import only reads."""
    fx = synthetic_db
    st = Store(fx["db"])
    # codex:a1 as the fixture seeded it (seq 1-2) plus three unrepresentable events.
    evs = [
        new_event(sid="codex:a1", seq=1, kind="user", ts=1767000000.0,
                  content="Alpha 需求一", role="user", origin="human"),
        new_event(sid="codex:a1", seq=2, kind="assistant", ts=1767000001.0,
                  content="Alpha 答复一", role="assistant"),
        new_event(sid="codex:a1", seq=3, kind="reasoning", ts=1767000002.0,
                  content="先看文件", role="assistant"),
        new_event(sid="codex:a1", seq=4, kind="tool_call", ts=1767000003.0,
                  tool_name="shell", command="pytest -q", role="assistant"),
        new_event(sid="codex:a1", seq=5, kind="assistant", ts=1767000004.0,
                  content="", role="assistant"),
    ]
    src = fx["tmp"] / "codex_a1.jsonl"
    s = new_session(id="codex:a1", provider="codex", native_session_id="a1",
                    title="Alpha 主开发", started_at=1767000000.0,
                    updated_at=1767000004.0, repo_root=fx["alpha"],
                    cwd=fx["alpha"], message_count=len(evs), can_resume=True)
    st.replace_session(s, evs, "codex", src)

    events, sids = oci.collect_thread_text_events(st, fx["thread_id"])
    payload = oci.build_import_payload(events, session_id="ses_x", title="t",
                                       directory=fx["alpha"])
    loss = payload["loss_report"]
    kept = st.q("SELECT COUNT(*) AS n FROM events WHERE sid='codex:a1'")[0]["n"]
    st.close()

    assert _texts(payload) == ["Alpha 需求一", "Alpha 答复一",
                               "Alpha 接续需求", "Alpha 接续答复"]
    assert loss["tool_events_not_migrated_as_native_calls"] == 1
    assert loss["reasoning_events_not_migrated"] == 1
    assert loss["other_events_skipped"] == 0
    assert loss["empty_text_messages_skipped"] == 1
    assert loss["injected_user_records_skipped"] == 0
    assert sids == ["codex:a1", "claude:a2"]
    assert kept == 5
