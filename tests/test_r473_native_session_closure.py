"""R47.3 — native session continuation closed loop (OpenCode v2.0.29 contract).

All data is small synthetic SQLite; no real host, model, or private DB is
touched.  The subprocess ``runner`` fake below models the OpenCode v2.0.29 CLI
contract as read from the upstream source (anomalyco/opencode @ 042d0832,
``packages/cli/src/commands/handlers/session/import.ts`` and
``packages/core/src/session/transfer.ts``):

* ``session import <json> --standalone --directory <dir>`` exits 0 both when it
  creates the session (stdout ``Imported session: <id>``) and when the id
  already exists (HTTP 409 -> stderr ``Session already exists``); it never
  overwrites an existing session and has no force flag.
* ``session export <id> --standalone`` prints ``{"info": ..., "messages": ...}``.
* ``session delete <id> --standalone`` deletes the session and its children.

Each test is a counterexample for a defect found while closing the loop.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from voyager import auto
from voyager.host_adapters import opencode as native_opencode
from voyager.integrations import opencode_import as oci
from voyager.model import new_event, new_session
from voyager.store import Store
from voyager.verification_harness import ensure_schema

ALPHA = "E:/proj/r473-alpha"
TWO_TURNS = [("user", "U1"), ("assistant", "A1"), ("user", "U2"), ("assistant", "A2")]


class FakeOpencodeV2029:
    """In-memory stand-in for the v2.0.29 standalone session CLI."""

    def __init__(self, *, no_markers=False, partial_write=False):
        self.native: dict = {}            # sid -> {"info": ..., "messages": [...]}
        self.deleted: list = []
        self.calls: list = []
        self.no_markers = no_markers
        self.partial_write = partial_write

    def preexisting(self, sid, messages, directory):
        self.native[sid] = {"info": {"id": sid, "location": {"directory": directory}},
                            "messages": list(messages)}

    def __call__(self, argv, **kwargs):
        argv = [str(a) for a in argv]
        self.calls.append(tuple(argv[1:]))
        cmd = argv[1:3]
        if cmd == ["session", "import"]:
            body = json.loads(Path(argv[3]).read_text(encoding="utf-8"))
            sid = body["info"]["id"]
            directory = argv[argv.index("--directory") + 1]
            if sid in self.native:
                # v2.0.29: HTTP 409 -> "Session already exists" on stderr, exit 0.
                return subprocess.CompletedProcess(argv, 0, "", "Session already exists\n")
            messages = list(body["messages"])
            if self.partial_write:
                messages = messages[: max(1, len(messages) // 2)]
            self.native[sid] = {"info": {"id": sid, "location": {"directory": directory}},
                                "messages": messages}
            if self.no_markers:
                return subprocess.CompletedProcess(argv, 0, "", "")
            return subprocess.CompletedProcess(
                argv, 0, "Imported session: %s\n" % sid, "")
        if cmd == ["session", "export"]:
            sid = argv[3]
            if sid not in self.native:
                return subprocess.CompletedProcess(argv, 1, "", "Session not found\n")
            return subprocess.CompletedProcess(argv, 0, json.dumps(self.native[sid]), "")
        if cmd == ["session", "delete"]:
            sid = argv[3]
            self.deleted.append(sid)
            self.native.pop(sid, None)
            return subprocess.CompletedProcess(argv, 0, "Session %s deleted\n" % sid, "")
        raise AssertionError("unexpected command: %r" % argv)


def _payload(sid, turns, directory=ALPHA):
    events = [{"kind": kind, "role": kind, "content": text,
               "ts": 1767000000.0 + i, "seq": i}
              for i, (kind, text) in enumerate(turns)]
    return oci.build_import_payload(events, session_id=sid, title="t",
                                    directory=directory)


def _run(payload, host, tmp_path):
    # The requested import directory must exist on every platform: use the
    # test's own tmp_path instead of a hard-coded Windows drive letter.
    return oci.import_into_opencode(payload, directory=str(tmp_path),
                                    exe="opencode", runner=host,
                                    work_dir=tmp_path)


# ---------------------------------------------------------------------------
# Counterexample 1 — a pre-existing native session must never be deleted
# ---------------------------------------------------------------------------

def test_reimport_of_continued_native_session_never_deletes_it(tmp_path):
    """The user continued the chat in OpenCode, then the same shared chat is
    clicked again: v2.0.29 answers 409 (exit 0) and the export has MORE
    messages than the payload.  The old code read that as a round-trip
    failure and ran ``session delete`` on the user's real conversation."""
    host = FakeOpencodeV2029()
    payload = _payload("ses_pre", TWO_TURNS)
    continued = _payload("ses_pre", TWO_TURNS + [("user", "U3"), ("assistant", "A3")])
    host.preexisting("ses_pre", continued["messages"], ALPHA)

    res = _run(payload, host, tmp_path)

    assert host.deleted == [], host.deleted
    assert res["ok"] is True
    assert res["import_outcome"] == "already_exists"
    assert res["already_existed"] is True
    assert res["native_session_id"] == "ses_pre"
    assert res["verified_export"] is True
    assert res["roundtrip_message_count"] == 6
    assert res["payload_message_count"] == 4
    assert res["message_delta"] == 2


def test_reimport_under_other_directory_reports_ownership_without_deleting(tmp_path):
    host = FakeOpencodeV2029()
    payload = _payload("ses_other", TWO_TURNS)
    host.preexisting("ses_other", payload["messages"], "E:/proj/other")

    res = _run(payload, host, tmp_path)

    assert host.deleted == []
    assert res["ok"] is True
    assert res["import_outcome"] == "already_exists"
    # The caller compares this against the requested directory and withholds
    # confirmation; the wrapper only reports what the host said.
    assert res["verified_directory"] == "E:/proj/other"


def test_existing_session_with_foreign_content_is_never_trusted_or_deleted(tmp_path):
    host = FakeOpencodeV2029()
    foreign = _payload("x", [("user", "SOMETHING ELSE")])
    host.preexisting("ses_foreign", foreign["messages"], ALPHA)

    res = _run(_payload("ses_foreign", TWO_TURNS), host, tmp_path)

    assert host.deleted == []
    assert res["ok"] is False
    assert res["rolled_back"] is False
    assert res["rollback_skipped"] == "session_pre_existing"
    assert "existing_session_content_mismatch" in res["error"]


def test_created_session_that_fails_verification_is_rolled_back(tmp_path):
    """Rollback by deletion stays correct for a session THIS call created."""
    host = FakeOpencodeV2029(partial_write=True)

    res = _run(_payload("ses_new", TWO_TURNS), host, tmp_path)

    assert host.deleted == ["ses_new"]
    assert res["ok"] is False
    assert res["rolled_back"] is True
    assert res["import_outcome"] == "created"


def test_unknown_import_outcome_never_rolls_back_by_deletion(tmp_path):
    """A future CLI that prints neither marker: we cannot prove we created
    the session, so we must not delete it either."""
    host = FakeOpencodeV2029(no_markers=True, partial_write=True)

    res = _run(_payload("ses_unk", TWO_TURNS), host, tmp_path)

    assert host.deleted == []
    assert res["ok"] is False
    assert res["rolled_back"] is False
    assert res["rollback_skipped"] == "import_outcome_unknown"
    assert res["import_outcome"] == "unknown"


# ---------------------------------------------------------------------------
# Synthetic index shared by the loop tests
# ---------------------------------------------------------------------------

@pytest.fixture()
def synthetic_db(tmp_path):
    """One project, two agents' chats in one shared thread (ms-precision ts)."""
    from voyager import project_identity as pid

    db = tmp_path / "synthetic.db"
    st = Store(db)
    pid.init_project_schema(st)
    ensure_schema(st.con)
    alpha = tmp_path / "proj-alpha"
    alpha.mkdir()

    def seed(sid, provider, native, events, title=""):
        src = tmp_path / (sid.replace(":", "_") + ".jsonl")
        src.write_text("{}", encoding="utf-8")
        evs = [new_event(sid=sid, seq=seq, kind=kind, role=kind, ts=ts,
                         content=content, origin="human")
               for seq, kind, ts, content in events]
        s = new_session(id=sid, provider=provider, native_session_id=native,
                        title=title or ("%s %s" % (provider, native)),
                        started_at=events[0][2], updated_at=events[-1][2],
                        repo_root=str(alpha), cwd=str(alpha),
                        message_count=len(evs), can_resume=True)
        st.replace_session(s, evs, provider, src)

    seed("codex:a1", "codex", "a1", [
        (1, "user", 1767000000.0, "Alpha 需求一"),
        (2, "assistant", 1767000001.0, "Alpha 答复一"),
    ], title="Alpha 主开发")
    seed("claude:a2", "claude", "a2", [
        (1, "user", 1767000005.123, "Alpha 接续需求"),
        (2, "assistant", 1767000006.456, "Alpha 接续答复"),
    ], title="Alpha 接续设计")
    tid = st.thread_create(repo_root=str(alpha), title="Alpha 跨 Agent 共享会话")
    assert st.thread_attach(tid, "codex:a1")
    assert st.thread_attach(tid, "claude:a2")
    st.close()
    return {"db": db, "thread_id": tid, "alpha": str(alpha), "tmp": tmp_path}


def _message_events(messages):
    """Scanner-style events for an imported transcript (ms -> seconds)."""
    out = []
    for m in messages:
        if m["type"] == "user":
            out.append(("user", m["time"]["created"] / 1000.0, m["text"]))
        else:
            out.append(("assistant", m["time"]["created"] / 1000.0,
                        m["content"][0]["text"]))
    return out


def _index_opencode_session(fx, sid, events, title="t"):
    st = Store(fx["db"])
    src = fx["tmp"] / ("opencode_%s.jsonl" % sid)
    src.write_text("{}", encoding="utf-8")
    session_id = "opencode:" + sid
    evs = [new_event(sid=session_id, seq=i, kind=kind, role=kind, ts=ts,
                     content=content, origin="human")
           for i, (kind, ts, content) in enumerate(events)]
    s = new_session(id=session_id, provider="opencode", native_session_id=sid,
                    title=title, started_at=events[0][1], updated_at=events[-1][1],
                    repo_root=fx["alpha"], cwd=fx["alpha"],
                    message_count=len(evs), can_resume=False)
    st.replace_session(s, evs, "opencode", src)
    st.close()


# ---------------------------------------------------------------------------
# Counterexample 2 — a confirmed import must bind the native session to the
# thread so that the continuation reflows into the same logical chat
# ---------------------------------------------------------------------------

def test_confirmed_import_binds_native_session_for_reflow(synthetic_db):
    fx = synthetic_db
    host = FakeOpencodeV2029()

    res = native_opencode.import_native_chat(
        fx["db"], thread_id=fx["thread_id"], directory=fx["alpha"], execute=True,
        exe="opencode", runner=host)

    assert res["host_confirmed"] is True, res.get("identity_trust_reason")
    sid = res["native_session_id"]
    assert sid == res["planned_session_id"]
    assert res["pending_recorded"] is True

    st = Store(fx["db"])
    pend = [p for p in st.pending_open(thread_id=fx["thread_id"])
            if p["provider"] == "opencode"]
    assert [p["native_session_id"] for p in pend] == [sid]
    st.close()

    # The user continues inside OpenCode; the next scan indexes the native
    # session by its host-confirmed id and it must join the same thread.
    continued = _message_events(host.native[sid]["messages"]) + [
        ("user", 1767000100.0, "OpenCode 续聊需求"),
        ("assistant", 1767000101.0, "OpenCode 续聊答复"),
    ]
    _index_opencode_session(fx, sid, continued)

    st = Store(fx["db"])
    stats = auto.resolve_pending_attaches(st)
    members = st.thread_member_ids(fx["thread_id"])
    st.close()
    assert "opencode:" + sid in members, (stats, members)


def test_unconfirmed_import_records_no_pending(synthetic_db):
    fx = synthetic_db
    host = FakeOpencodeV2029()
    # The id already exists under ANOTHER project: not this project's chat.
    prepared = native_opencode.prepare_native_chat(fx["db"], thread_id=fx["thread_id"],
                                                   directory=fx["alpha"])
    host.preexisting(prepared["planned_session_id"],
                     prepared["import_payload"]["messages"], "E:/proj/other")

    res = native_opencode.import_native_chat(
        fx["db"], thread_id=fx["thread_id"], directory=fx["alpha"], execute=True,
        exe="opencode", runner=host)

    assert res["host_confirmed"] is False
    assert "project_directory_mismatch" in res["identity_trust_reason"]
    assert res["pending_recorded"] is False
    assert host.deleted == []
    st = Store(fx["db"])
    pend = [p for p in st.pending_open(thread_id=fx["thread_id"])
            if p["provider"] == "opencode"]
    st.close()
    assert pend == []


# ---------------------------------------------------------------------------
# Counterexample 3 — the reflowed copy must not be copied again into the
# next import payload (each switch would otherwise double the duplicates)
# ---------------------------------------------------------------------------

def test_reflowed_import_copy_is_not_duplicated_in_next_payload(synthetic_db):
    fx = synthetic_db
    st = Store(fx["db"])
    tid = fx["thread_id"]

    events1, _ = oci.collect_thread_text_events(st, tid)
    p1 = oci.build_import_payload(
        events1, session_id=oci.deterministic_session_id(tid, events1),
        title="t", directory=fx["alpha"])
    assert [m["text"] if m["type"] == "user" else m["content"][0]["text"]
            for m in p1["messages"]] == [
        "Alpha 需求一", "Alpha 答复一", "Alpha 接续需求", "Alpha 接续答复"]

    # OpenCode holds the imported copy plus two new turns; the scanner
    # indexes it (ms -> s conversion included) and it joins the thread.
    continued = _message_events(p1["messages"]) + [
        ("user", 1767000100.0, "OpenCode 续聊需求"),
        ("assistant", 1767000101.0, "OpenCode 续聊答复"),
    ]
    _index_opencode_session(fx, "ses_copy1", continued)
    # The official import path records the pending attach (R50-A provenance).
    st.pending_record(
        tid, "opencode", native_session_id="ses_copy1",
        note="opencode official session import (ses_copy1)")
    st.thread_attach(tid, "opencode:ses_copy1")

    events2, _ = oci.collect_thread_text_events(st, tid)
    p2 = oci.build_import_payload(
        events2, session_id=oci.deterministic_session_id(tid, events2),
        title="t", directory=fx["alpha"])
    texts2 = [m["text"] if m["type"] == "user" else m["content"][0]["text"]
              for m in p2["messages"]]
    assert texts2 == [
        "Alpha 需求一", "Alpha 答复一", "Alpha 接续需求", "Alpha 接续答复",
        "OpenCode 续聊需求", "OpenCode 续聊答复"]
    assert len(p2["messages"]) == len(p1["messages"]) + 2
    # New content => a new native snapshot id; the old session is left alone.
    assert p2["info"]["id"] != p1["info"]["id"]

    # Second round trip: still linear, not doubling.
    _index_opencode_session(fx, "ses_copy2", _message_events(p2["messages"]))
    st.pending_record(
        tid, "opencode", native_session_id="ses_copy2",
        note="opencode official session import (ses_copy2)")
    st.thread_attach(tid, "opencode:ses_copy2")
    events3, _ = oci.collect_thread_text_events(st, tid)
    p3 = oci.build_import_payload(
        events3, session_id=oci.deterministic_session_id(tid, events3),
        title="t", directory=fx["alpha"])
    assert len(p3["messages"]) == len(p2["messages"])
    assert p3["info"]["id"] == p2["info"]["id"]
    st.close()


def test_distinct_events_within_one_session_are_never_deduplicated(synthetic_db):
    """Deduplication only removes cross-session copies; two genuinely
    different turns in ONE session keep both, even with equal text and ts."""
    fx = synthetic_db
    st = Store(fx["db"])
    _index_opencode_session(fx, "ses_same", [
        ("user", 1767000100.0, "再来一次"), ("user", 1767000100.0, "再来一次")])
    st.thread_attach(fx["thread_id"], "opencode:ses_same")
    events, _ = oci.collect_thread_text_events(st, fx["thread_id"])
    payload = oci.build_import_payload(events, session_id="ses_x", title="t",
                                       directory=fx["alpha"])
    texts = [m["text"] if m["type"] == "user" else m["content"][0]["text"]
             for m in payload["messages"]]
    assert texts.count("再来一次") == 2
    st.close()
