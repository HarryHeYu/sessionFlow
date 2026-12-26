"""R40.2 red-first correctness tests from reproducible Phase C/D counterexamples.

Every test here is derived from a concrete failure on baseline 77caba9
(see evidence/phase-c-counterexamples.json and phase-d-counterexamples.json).
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from voyager import receiver_state as rs
from voyager.continuity import handoff_thread
from voyager.integrations.claude import ClaudeIntegration
from voyager.store import Store
from voyager.startup import startup_continuity

REPO = "E:/proj/r402-correctness"


@pytest.fixture()
def iso(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for sub in ("home", "appdata", "localappdata", "tmp", "voyager-home", "logs", "bundles"):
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
    import voyager.target_delivery as td
    orig_find, orig_which = td.find_launcher, td.shutil.which
    td.find_launcher = lambda profile: None
    td.shutil.which = lambda name: None
    try:
        yield tmp_path
    finally:
        td.find_launcher, td.shutil.which = orig_find, orig_which


def _put(s, root, provider, native, tag, start, count, content_fn=None):
    sid = f"{provider}:{native}"
    src = root / f"{provider}-{native}.jsonl"
    if not src.exists():
        src.write_text("{}\n", encoding="utf-8")
    evs = [{"sid": sid, "ts": 1000.0 + i, "seq": i, "kind": "user",
            "role": "user",
            "content": content_fn(i) if content_fn else f"{tag}-ev-{i + 1:03d} payload body"}
           for i in range(start, start + count)]
    s.replace_session(
        {"id": sid, "provider": provider, "native_session_id": native,
         "title": tag, "started_at": 1000.0,
         "updated_at": 1000.0 + start + count,
         "cwd": REPO, "repo_root": REPO, "message_count": count,
         "tool_count": 0, "can_resume": False, "can_fork": False,
         "resume_cmd": None, "metadata": {}, "raw_metadata": {}},
        evs, provider, src)
    return sid


def test_c1_different_native_sessions_do_not_share_frontier(iso):
    ClaudeIntegration(home=Path(os.environ["HOME"])).install()
    s = Store(iso / "voyager.db")
    _put(s, iso, "claude", "c1", "claude", 0, 100)
    _put(s, iso, "codex", "x1", "codex", 100, 10)
    tid = s.thread_create(repo_root=REPO, title="two-native-sessions")
    s.thread_attach(tid, "claude:c1")
    s.thread_attach(tid, "codex:x1")
    r1 = startup_continuity("claude", cwd=REPO, native_session_id="c1", store=s)
    assert "claude-ev-001" in (r1.context or "")
    handoff_thread(store=s, thread=tid, target="claude", mode="bundle",
                   requested_action="bundle", bundles_dir=str(iso / "bundles"),
                   will_launch=False)
    r3 = startup_continuity("claude", cwd=REPO, native_session_id="c3", store=s)
    s.close()
    # A brand-new native session must receive full history, never be denied
    # context because another native session of the same provider got it.
    assert "claude-ev-001" in (r3.context or ""), r3.context_source


def test_c2_same_native_session_reverse_switch_resends_when_lifecycle_unknown(iso):
    """R40-Final/D: delivered_frontier is not proof of live runtime context.

    Without a one-shot launch-argv carrier for this exact callback, an
    explicit handoff back to the same native session re-sends context rather
    than returning an empty already_delivered payload.
    """
    ClaudeIntegration(home=Path(os.environ["HOME"])).install()
    s = Store(iso / "voyager.db")
    _put(s, iso, "claude", "c1", "claude", 0, 10)
    _put(s, iso, "codex", "x1", "codex", 10, 5)
    tid = s.thread_create(repo_root=REPO, title="same-session-delta")
    s.thread_attach(tid, "claude:c1")
    s.thread_attach(tid, "codex:x1")
    r0 = startup_continuity("claude", cwd=REPO, native_session_id="c1", store=s)
    assert "claude-ev-001" in (r0.context or "")
    handoff_thread(store=s, thread=tid, target="claude", mode="bundle",
                   requested_action="bundle", bundles_dir=str(iso / "bundles"),
                   will_launch=False)
    r_again = startup_continuity("claude", cwd=REPO, native_session_id="c1", store=s)
    s.close()
    assert r_again.context and "claude-ev-001" in r_again.context, r_again.context_source


def test_c4_long_event_body_is_not_silently_truncated(iso):
    ClaudeIntegration(home=Path(os.environ["HOME"])).install()
    s = Store(iso / "voyager.db")
    tail = "X" * 4000 + "TAIL_MARKER_9999"
    _put(s, iso, "claude", "c1", "claude", 0, 1,
         content_fn=lambda i: "HEAD_MARKER_0001 " + tail)
    tid = s.thread_create(repo_root=REPO, title="truncation")
    s.thread_attach(tid, "claude:c1")
    handoff_thread(store=s, thread=tid, target="claude", mode="bundle",
                   requested_action="bundle", bundles_dir=str(iso / "bundles"),
                   will_launch=False)
    r = startup_continuity("claude", cwd=REPO, native_session_id="c2", store=s)
    follow = rs.compute_receiver_delivery(s, tid, "claude", native_session_id="c2")
    s.close()
    assert "HEAD_MARKER_0001" in (r.context or "")
    assert "TAIL_MARKER_9999" in (r.context or ""), "truncated event must not be marked delivered"
    assert follow["mode"] == "already_delivered"


def test_c3_concurrent_receiver_updates_do_not_lose_writes(iso):
    s = Store(iso / "voyager.db")
    _put(s, iso, "claude", "c1", "claude", 0, 5)
    tid = s.thread_create(repo_root=REPO, title="concurrent")
    s.thread_attach(tid, "claude:c1")
    s.close()
    barrier = threading.Barrier(2)
    orig = rs._load_all

    def synced(store, thread_id):
        snap = orig(store, thread_id)
        barrier.wait(timeout=10)
        return snap

    rs._load_all = synced
    errors = []

    def worker(provider):
        try:
            st = Store(iso / "voyager.db")
            rs.mark_receiver_delivered(st, tid, provider, channel="hook")
            st.close()
        except Exception as e:
            errors.append(str(e))

    t1, t2 = threading.Thread(target=worker, args=("claude",)), threading.Thread(target=worker, args=("grok",))
    t1.start(); t2.start(); t1.join(15); t2.join(15)
    rs._load_all = orig
    s = Store(iso / "voyager.db")
    all_recs = rs._load_all(s, tid)
    s.close()
    assert not errors, errors
    assert "claude" in all_recs and "grok" in all_recs, sorted(all_recs.keys())


def test_c2_plugin_cache_publish_does_not_claim_delivery(iso, monkeypatch):
    from voyager.integrations.opencode_plugin import install_opencode_plugin
    cache = iso / "oc-cache"
    monkeypatch.setenv("VOYAGER_OPENCODE_DELIVERY_DIR", str(cache))
    install_opencode_plugin()
    s = Store(iso / "voyager.db")
    _put(s, iso, "claude", "c1", "claude", 0, 10)
    tid = s.thread_create(repo_root=REPO, title="plugin-premature")
    s.thread_attach(tid, "claude:c1")
    r = handoff_thread(store=s, thread=tid, target="opencode", mode="bundle",
                       requested_action="bundle", bundles_dir=str(iso / "bundles"),
                       will_launch=False)
    rec = rs.get_receiver_record(s, tid, "opencode")
    s.close()
    assert r.get("delivery_strategy") == "plugin_context_inject"
    assert rec.get("prepared_frontier") is not None
    assert rec.get("delivered_frontier") is None, "cache write is not a runtime receipt"
    assert rec.get("pending_delivery") is True
