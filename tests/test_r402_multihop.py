"""R40.2 Phase J: deterministic multi-provider reverse-continuation chains.

All chains use synthetic sessions in an isolated HOME/DB ([SYN]); receivers
are hook/plugin channels prepared by the real production engine.  No model
calls, no GUI, no real user data.  L3 model consumption remains NOT VERIFIED.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from voyager import receiver_state as rs
from voyager.continuity import handoff_thread
from voyager.integrations.claude import ClaudeIntegration
from voyager.integrations.codex import CodexIntegration
from voyager.integrations.cursor import CursorIntegration
from voyager.integrations.dsh_delivery import publish_dsh_delivery
from voyager.integrations.grok import GrokIntegration
from voyager.integrations.opencode_plugin import install_opencode_plugin
from voyager.store import Store
from voyager.startup import startup_continuity

REPO = "E:/proj/r402-multihop"
GOAL = "ship R40.2 correctness closure with no silent history loss"


@pytest.fixture()
def iso(tmp_path, monkeypatch):
    home = tmp_path / "home"
    subdirs = ("home", "appdata", "localappdata", "tmp", "voyager-home", "logs", "bundles", "dsh-cache", "oc-cache")
    for sub in subdirs:
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOMEDRIVE", str(home)[:2])
    monkeypatch.setenv("HOMEPATH", str(home)[2:])
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv("TMP", str(tmp_path / "tmp"))
    monkeypatch.setenv("TEMP", str(tmp_path / "tmp"))
    monkeypatch.setenv("VOYAGER_HOME", str(tmp_path / "voyager-home"))
    monkeypatch.setenv("VOYAGER_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")
    monkeypatch.setenv("VOYAGER_DB", str(tmp_path / "voyager.db"))
    monkeypatch.setenv("VOYAGER_DSH_DELIVERY_DIR", str(tmp_path / "dsh-cache"))
    monkeypatch.setenv("VOYAGER_OPENCODE_DELIVERY_DIR", str(tmp_path / "oc-cache"))
    monkeypatch.setenv("VOYAGER_DSH_PLUGIN_INSTALLED", "1")
    import voyager.target_delivery as td
    orig_find, orig_which = td.find_launcher, td.shutil.which
    td.find_launcher = lambda profile: None
    td.shutil.which = lambda name, *a, **k: None
    ClaudeIntegration(home=home).install()
    CodexIntegration(home=home).install()
    GrokIntegration(home=home).install()
    CursorIntegration(home=home).install()
    install_opencode_plugin()
    try:
        yield tmp_path
    finally:
        td.find_launcher, td.shutil.which = orig_find, orig_which


def _put(s, root, provider, native, tag, start, count, base_ts=1000.0):
    sid = f"{provider}:{native}"
    src = root / f"{provider}-{native}.jsonl"
    if not src.exists():
        src.write_text("{}\n", encoding="utf-8")
    evs = [{"sid": sid, "ts": base_ts + i, "seq": i, "kind": "user",
            "role": "user", "content": f"{tag}-ev-{i + 1:03d}"}
           for i in range(start, start + count)]
    s.replace_session(
        {"id": sid, "provider": provider, "native_session_id": native,
         "title": GOAL, "started_at": base_ts,
         "updated_at": base_ts + start + count,
         "cwd": REPO, "repo_root": REPO, "message_count": count,
         "tool_count": 0, "can_resume": False, "can_fork": False,
         "resume_cmd": None, "metadata": {}, "raw_metadata": {}},
        evs, provider, src)
    return sid


def _switch_and_start(s, iso, tid, target, native, expect_marker):
    res = handoff_thread(store=s, thread=tid,
                         target=target, mode="bundle", requested_action="bundle",
                         bundles_dir=str(iso / "bundles"), will_launch=False)
    if target in ("dsh", "opencode"):
        # Plugin channel: inspect the published payload, then simulate the
        # real host ack explicitly ([SYN]).
        cache = iso / ("dsh-cache" if target == "dsh" else "oc-cache")
        idx = json.loads((cache / "index.json").read_text(encoding="utf-8"))
        did = res.get("dsh_delivery_id") or res.get("opencode_delivery_id")
        payload = json.loads((cache / f"{did}.json").read_text(encoding="utf-8"))["text"]
        rs.mark_receiver_delivered(s, tid, target,
                                   channel="plugin", native_session_id=native,
                                   runtime_ack="plugin_context_ack_simulated")
        ctx = _put(s, iso, target, native, target, 0, 1)
        text = payload
    else:
        r = startup_continuity(provider=target, native_session_id=native,
                               cwd=REPO, store=s)
        ctx = _put(s, iso, target, native, target, 0, 1)
        text = r.context or ""
    assert res["context_prepared"] is True, res
    assert expect_marker in text, (target, expect_marker, len(text))
    s.thread_attach(tid, ctx)


@pytest.mark.parametrize("chain", [
    ("claude", "c1", "codex", "x1", "claude", "c1"),
    ("codex", "x1", "grok", "g1", "codex", "x1"),
    ("claude", "c1", "codex", "x1", "claude", "c1"),
    ("codex", "x1", "dsh", "d1", "codex", "x1"),
    ("codex", "x1", "opencode", "o1", "codex", "x1"),
    ("cursor", "cur1", "claude", "c1", "cursor", "cur1"),
])
def test_reverse_continuation_preserves_goal_and_new_evidence(iso, chain):
    a, a_sid, b, b_sid, back, back_sid = chain
    s = Store(iso / "voyager.db")
    a_row = _put(s, iso, a, a_sid, a, 0, 5)
    tid = s.thread_create(repo_root=REPO, title=GOAL, goal=GOAL)
    s.thread_attach(tid, a_row)
    r0 = startup_continuity(provider=a, native_session_id=a_sid, cwd=REPO, store=s)
    assert f"{a}-ev-001" in (r0.context or "")

    # A -> B, B produces new evidence.
    _switch_and_start(s, iso, tid, b, b_sid, f"{a}-ev-005")
    b_row = f"{b}:{b_sid}"
    s.con.execute(
        "INSERT INTO events(sid, ts, seq, kind, role, content) VALUES(?,?,?,?,?,?)",
        (b_row, 2000.0, 100, "user", "user", f"{b}-new-constraint-001"))
    s.con.commit()

    # B -> A (same native session): new evidence must be present, goal retained.
    handoff_res = handoff_thread(store=s, thread=tid, target=back, mode="bundle",
                                 requested_action="bundle", bundles_dir=str(iso / "bundles"),
                                 will_launch=False)
    if back in ("dsh", "opencode"):
        cache = iso / ("dsh-cache" if back == "dsh" else "oc-cache")
        did = handoff_res.get("dsh_delivery_id") or handoff_res.get("opencode_delivery_id")
        ctx = json.loads((cache / f"{did}.json").read_text(encoding="utf-8"))["text"]
        rs.mark_receiver_delivered(s, tid, back, channel="plugin",
                                   native_session_id=back_sid,
                                   runtime_ack="plugin_context_ack_simulated")
        source = "plugin_simulated"
    else:
        r_back = startup_continuity(provider=back, native_session_id=back_sid,
                                    cwd=REPO, store=s)
        ctx = r_back.context or ""
        source = r_back.context_source
    assert f"{b}-new-constraint-001" in ctx, (chain, source)
    assert GOAL in ctx or tid in ctx
    # A different native session of the same provider must still get full history.
    other = startup_continuity(provider=a, native_session_id=a_sid + "-fresh",
                               cwd=REPO, store=s)
    assert f"{a}-ev-001" in (other.context or ""), chain
    s.close()
