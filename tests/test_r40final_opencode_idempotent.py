"""R40-Final Phase G: OpenCode native import repeat idempotency.

OpenCode's official `session import` is natively idempotent on `info.id`
("Session already exists", no duplicate messages) — provided Voyager does not
mint a fresh random session/message ID on every retry.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from voyager.store import Store

REPO = "E:/proj/r40-opencode-idem"


@pytest.fixture()
def iso(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for sub in ("home", "appdata", "localappdata", "tmp", "voyager-home", "logs"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    for k, v in {
        "HOME": str(home), "USERPROFILE": str(home),
        "APPDATA": str(tmp_path / "appdata"),
        "LOCALAPPDATA": str(tmp_path / "localappdata"),
        "TMP": str(tmp_path / "tmp"), "TEMP": str(tmp_path / "tmp"),
        "VOYAGER_HOME": str(tmp_path / "voyager-home"),
        "VOYAGER_LOG_DIR": str(tmp_path / "logs"), "VOYAGER_NO_SYNC": "1",
    }.items():
        monkeypatch.setenv(k, v)
    return tmp_path


def _seed(s, root):
    src = root / "src.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    s.replace_session(
        {"id": "claude:oc1", "provider": "claude", "native_session_id": "oc1",
         "title": "src", "started_at": 1000.0, "updated_at": 1001.0,
         "cwd": REPO, "repo_root": REPO, "message_count": 2, "tool_count": 0,
         "can_resume": False, "can_fork": False, "resume_cmd": None,
         "metadata": {}, "raw_metadata": {}},
        [{"sid": "claude:oc1", "ts": 1000.0, "seq": 0, "kind": "user", "role": "user",
          "content": "OC_IDEM_USER_1"},
         {"sid": "claude:oc1", "ts": 1001.0, "seq": 1, "kind": "assistant", "role": "assistant",
          "content": "OC_IDEM_ASST_2"}], "claude", src)
    tid = s.thread_create(repo_root=REPO, title="oc-idem")
    s.thread_attach(tid, "claude:oc1")
    return tid


def test_repeat_opencode_import_reuses_native_session_until_content_changes(iso, monkeypatch):
    from voyager.continuity import handoff_thread
    from voyager.integrations import opencode_import as oci

    db = iso / "voyager.db"
    s = Store(db)
    tid = _seed(s, iso)

    # Simulate OpenCode's real native store idempotency keyed by info.id.
    native_sessions: dict[str, list[dict]] = {}
    calls = []

    def fake_import(payload, **kwargs):
        sid = payload["info"]["id"]
        calls.append(sid)
        if sid not in native_sessions:
            native_sessions[sid] = list(payload["messages"])
        return {
            "ok": True, "native_session_id": sid,
            "resume_argv": ["opencode.exe", "--session", sid],
            "verified_export": True,
            "roundtrip_message_count": len(native_sessions[sid]),
            "loss_report": payload["loss_report"],
        }

    monkeypatch.setattr(oci, "import_into_opencode", fake_import)
    r1 = handoff_thread(store=s, thread=tid, target="opencode", mode="transcript",
                        requested_action="transcript",
                        bundles_dir=str(iso / "bundles"))
    if r1.get("lease_token"):
        s.thread_lease_release(tid, r1["lease_token"])
    r2 = handoff_thread(store=s, thread=tid, target="opencode", mode="transcript",
                        requested_action="transcript",
                        bundles_dir=str(iso / "bundles"))
    assert r1["action"] == "transcript" and r2["action"] == "transcript", (r1, r2)
    assert r1["native_session_id"] == r2["native_session_id"], (r1, r2)
    assert len(native_sessions) == 1, native_sessions

    # Same deterministic payload & msg ids given same session_id and events.
    p_a = oci.build_import_payload(
        [{"kind": "user", "role": "user", "content": "x", "ts": 1.0}],
        session_id="ses_fixed", title="t", directory=REPO)
    p_b = oci.build_import_payload(
        [{"kind": "user", "role": "user", "content": "x", "ts": 1.0}],
        session_id="ses_fixed", title="t", directory=REPO)
    assert p_a["messages"][0]["id"] == p_b["messages"][0]["id"]

    # New thread text produces a fresh native snapshot without deleting the old.
    s.con.execute(
        "INSERT INTO events (sid, ts, seq, kind, role, content) VALUES (?,?,?,?,?,?)",
        ("claude:oc1", 1002.0, 2, "user", "user", "OC_NEW_TURN_3"))
    s.con.commit()
    if r2.get("lease_token"):
        s.thread_lease_release(tid, r2["lease_token"])
    r3 = handoff_thread(store=s, thread=tid, target="opencode", mode="transcript",
                        requested_action="transcript",
                        bundles_dir=str(iso / "bundles"))
    assert r3["native_session_id"] != r1["native_session_id"]
    assert len(native_sessions) == 2
    s.close()
