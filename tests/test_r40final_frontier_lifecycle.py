"""R40-Final Phase D: receiver frontier vs runtime context lifecycle.

Core distinction: having *delivered* context once is not proof that the
target's current runtime context still contains it (restart, compaction,
clear/truncation, systemPrompt rebuild, or in-place history edits).  Unless
a one-shot launch-argv carrier is proven for the initial hook callback of
this exact native session, delivery must conservatively re-send context.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from voyager import receiver_state as rs
from voyager.continuity import handoff_thread
from voyager.store import Store
from voyager.startup import startup_continuity

REPO = "E:/proj/r40-final-frontier"


@pytest.fixture()
def iso(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for sub in ("home", "appdata", "localappdata", "tmp", "voyager-home", "logs", "bundles"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    for k, v in {
        "HOME": str(home), "USERPROFILE": str(home), "HOMEDRIVE": str(home)[:2],
        "HOMEPATH": str(home)[2:], "APPDATA": str(tmp_path / "appdata"),
        "LOCALAPPDATA": str(tmp_path / "localappdata"), "TMP": str(tmp_path / "tmp"),
        "TEMP": str(tmp_path / "tmp"), "VOYAGER_HOME": str(tmp_path / "voyager-home"),
        "VOYAGER_LOG_DIR": str(tmp_path / "logs"), "VOYAGER_NO_SYNC": "1",
        "VOYAGER_DB": str(tmp_path / "voyager.db"),
    }.items():
        monkeypatch.setenv(k, v)
    import voyager.target_delivery as td
    monkeypatch.setattr(td, "find_launcher", lambda profile: None)
    monkeypatch.setattr(td.shutil, "which", lambda name, *a, **k: None)
    return tmp_path


def _put(s, root, provider, native, start, count, content_fn=None):
    sid = f"{provider}:{native}"
    src = root / f"{provider}-{native}.jsonl"
    if not src.exists():
        src.write_text("{}\n", encoding="utf-8")
    evs = [{"sid": sid, "ts": 1000.0 + i, "seq": i, "kind": "user", "role": "user",
            "content": content_fn(i) if content_fn else f"MARKER-{provider}-{native}-{i + 1:03d} body"}
           for i in range(start, start + count)]
    s.replace_session(
        {"id": sid, "provider": provider, "native_session_id": native, "title": native,
         "started_at": 1000.0, "updated_at": 1000.0 + start + count, "cwd": REPO,
         "repo_root": REPO, "message_count": count, "tool_count": 0,
         "can_resume": False, "can_fork": False, "resume_cmd": None,
         "metadata": {}, "raw_metadata": {}}, evs, provider, src)
    return sid


def test_d2_native_session_restart_receives_context_not_silent_skip(iso):
    s = Store(iso / "voyager.db")
    _put(s, iso, "claude", "c1", 0, 10)
    tid = s.thread_create(repo_root=REPO, title="restart")
    s.thread_attach(tid, "claude:c1")
    r1 = startup_continuity("claude", cwd=REPO, native_session_id="c1", store=s)
    assert "MARKER-claude-c1-001" in (r1.context or "")
    r2 = startup_continuity("claude", cwd=REPO, native_session_id="c1", store=s)
    s.close()
    assert r2.context and "MARKER-claude-c1-001" in r2.context, (
        r2.context_source, r2.context)


def test_d3_explicit_handoff_after_delivered_still_delivers_payload(iso):
    s = Store(iso / "voyager.db")
    _put(s, iso, "claude", "c1", 0, 10)
    tid = s.thread_create(repo_root=REPO, title="explicit-handoff")
    s.thread_attach(tid, "claude:c1")
    r1 = startup_continuity("claude", cwd=REPO, native_session_id="c1", store=s)
    assert r1.context
    handoff_thread(store=s, thread=tid, target="claude", mode="bundle",
                   requested_action="bundle", bundles_dir=str(iso / "bundles"),
                   will_launch=False)
    r2 = startup_continuity("claude", cwd=REPO, native_session_id="c1", store=s)
    s.close()
    assert r2.context and "MARKER-claude-c1-001" in r2.context, r2.context_source


def test_d4_inline_argv_dedup_is_one_shot_not_permanent(iso):
    s = Store(iso / "voyager.db")
    _put(s, iso, "claude", "c9", 0, 8)
    tid = s.thread_create(repo_root=REPO, title="inline-one-shot")
    s.thread_attach(tid, "claude:c9")
    rs.record_receiver_prepared(
        s, tid, "claude", strategy="process_system_prompt_inject", channel="argv",
        target_session_id="c9", inline_delivered=True, mark_delivered=True,
        pending_delivery=True, native_session_id="c9")
    first = startup_continuity("claude", cwd=REPO, native_session_id="c9", store=s)
    assert first.context_source == "already_delivered_argv" and not first.context
    # A later SessionStart of the same native session (compact/resume/restart)
    # must NOT treat the stale inline flag as proof of live context.
    later = startup_continuity("claude", cwd=REPO, native_session_id="c9", store=s)
    s.close()
    assert later.context and "MARKER-claude-c9-001" in later.context, (
        later.context_source, later.context)


def test_d7_in_place_event_content_change_forces_full_redelivery(iso):
    s = Store(iso / "voyager.db")
    _put(s, iso, "claude", "c1", 0, 3)
    tid = s.thread_create(repo_root=REPO, title="inplace-edit")
    s.thread_attach(tid, "claude:c1")
    deliv = rs.compute_receiver_delivery(s, tid, "claude", native_session_id="c1")
    rs.mark_receiver_delivered(s, tid, "claude", native_session_id="c1",
                               frontier=deliv["frontier"])
    # Mutate an already-indexed event's body in place without changing seq/id.
    s.con.execute("UPDATE events SET content=? WHERE sid=? AND seq=0",
                  ("AMENDED_CRITICAL_CONSTRAINT_XYZ", "claude:c1"))
    s.con.commit()
    after = rs.compute_receiver_delivery(s, tid, "claude", native_session_id="c1")
    s.close()
    assert after["mode"] == "full", after["mode"]
    assert "AMENDED_CRITICAL_CONSTRAINT_XYZ" in (after["context"] or "")


def test_d8_legacy_provider_level_frontier_not_inherited_by_new_session(iso):
    s = Store(iso / "voyager.db")
    _put(s, iso, "claude", "c1", 0, 4)
    tid = s.thread_create(repo_root=REPO, title="legacy-record")
    s.thread_attach(tid, "claude:c1")
    # Simulate R40.1 provider-level record with a delivered_frontier.
    deliv = rs.compute_receiver_delivery(s, tid, "claude")
    s.meta_set(rs.META_PREFIX + tid, json.dumps({"claude": {
        "delivered_frontier": deliv["frontier"], "delivery_count": 1,
        "delivery_strategy": "legacy"}}))
    out = rs.compute_receiver_delivery(s, tid, "claude", native_session_id="brand-new")
    s.close()
    assert out["mode"] == "full", out["mode"]


def test_d1_cache_generated_but_not_read_keeps_frontier_unset(iso):
    # Counterexample #1: bundle/context cache written on disk is not proof the
    # host runtime ever read it into context.
    from voyager.startup import _save_context_cache
    s = Store(iso / "voyager.db")
    _put(s, iso, "claude", "c1", 0, 4)
    tid = s.thread_create(repo_root=REPO, title="cache-unread")
    s.thread_attach(tid, "claude:c1")
    assert _save_context_cache(s, tid, "claude", None, "cached body", 12345.0)
    rs.record_receiver_prepared(
        s, tid, "claude", strategy="plugin_context_inject", channel="plugin",
        pending_delivery=True, mark_delivered=False, native_session_id="p1")
    rec_c1 = rs.get_receiver_record(s, tid, "claude", native_session_id="c1")
    rec_p1 = rs.get_receiver_record(s, tid, "claude", native_session_id="p1")
    d_p1 = rs.compute_receiver_delivery(s, tid, "claude", native_session_id="p1")
    s.close()
    assert rec_c1["delivered_frontier"] is None
    assert rec_p1["delivered_frontier"] is None
    assert d_p1["mode"] == "full"


def test_d4b_compaction_with_no_new_events_still_resends_context(iso):
    # Counterexample #4 (context compaction): context was compacted away in the
    # target runtime even though no new events exist in the index.
    s = Store(iso / "voyager.db")
    _put(s, iso, "claude", "c1", 0, 5)
    tid = s.thread_create(repo_root=REPO, title="compaction")
    s.thread_attach(tid, "claude:c1")
    r1 = startup_continuity("claude", cwd=REPO, native_session_id="c1", store=s)
    assert r1.context and "MARKER-claude-c1-001" in r1.context
    r2 = startup_continuity("claude", cwd=REPO, native_session_id="c1", store=s)
    s.close()
    assert r2.context and "MARKER-claude-c1-001" in r2.context, r2.context_source


def test_d6_budget_trimmed_context_never_advances_frontier_past_dropped(iso):
    # Counterexample #7 (budget trimming): sections dropped by budget were
    # never delivered and must not be claimed by delivered_frontier.
    s = Store(iso / "voyager.db")
    _put(s, iso, "claude", "c1", 0, 3,
         content_fn=lambda i: f"BODY-{i}-" + ("x" * 4000))
    tid = s.thread_create(repo_root=REPO, title="budget-trim")
    s.thread_attach(tid, "claude:c1")
    r = startup_continuity("claude", cwd=REPO, native_session_id="c1",
                           budget="350", store=s)
    rec = rs.get_receiver_record(s, tid, "claude", native_session_id="c1")
    d = rs.compute_receiver_delivery(s, tid, "claude", native_session_id="c1")
    s.close()
    assert r.context
    assert rec["delivered_frontier"] is None, rec["delivered_frontier"]
    assert d["mode"] == "full"


def test_d6b_truncated_indexed_history_invalidates_baseline_digest(iso):
    # Counterexample #6 (history truncation/clear): an already-delivered prefix
    # event disappears -> prefix digest mismatch -> conservative Full.
    s = Store(iso / "voyager.db")
    _put(s, iso, "claude", "c1", 0, 5)
    tid = s.thread_create(repo_root=REPO, title="history-truncate")
    s.thread_attach(tid, "claude:c1")
    deliv = rs.compute_receiver_delivery(s, tid, "claude", native_session_id="c1")
    rs.mark_receiver_delivered(s, tid, "claude", native_session_id="c1",
                               frontier=deliv["frontier"])
    assert rs.compute_receiver_delivery(
        s, tid, "claude", native_session_id="c1")["mode"] == "already_delivered"
    s.con.execute("DELETE FROM events WHERE sid=? AND seq=0", ("claude:c1",))
    s.con.commit()
    after = rs.compute_receiver_delivery(s, tid, "claude", native_session_id="c1")
    s.close()
    assert after["mode"] == "full", after["mode"]


def test_d10_duplicate_requests_and_concurrent_confirmation(iso):
    # Counterexample #10: concurrent receivers on one WorkThread do not lose
    # each other's frontiers; pure compute dedups duplicate requests while
    # runtime SessionStart re-entry conservatively re-sends context.
    import threading
    s = Store(iso / "voyager.db")
    pairs = [(prov, f"{prov}-{k}") for prov in ("claude", "codex")
             for k in range(3)]
    for prov, native in pairs:
        _put(s, iso, prov, native, 0, 2)
    tid = s.thread_create(repo_root=REPO, title="concurrent-confirm")
    for prov, native in pairs:
        s.thread_attach(tid, f"{prov}:{native}")

    errors = []

    def worker(prov, native):
        st = Store(str(iso / "voyager.db"))
        try:
            d = rs.compute_receiver_delivery(st, tid, prov, native_session_id=native)
            rs.mark_receiver_delivered(st, tid, prov, native_session_id=native,
                                       frontier=d["frontier"])
        except Exception as exc:  # pragma: no cover - failure reporting
            errors.append(f"{prov}:{native}: {exc!r}")
        finally:
            st.close()

    threads = [threading.Thread(target=worker, args=p) for p in pairs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    for prov, native in pairs:
        rec = rs.get_receiver_record(s, tid, prov, native_session_id=native)
        assert rec["delivered_frontier"] is not None, (prov, native)
        dup = rs.compute_receiver_delivery(s, tid, prov, native_session_id=native)
        assert dup["mode"] == "already_delivered", (prov, native, dup["mode"])
    r_again = startup_continuity("claude", cwd=REPO,
                                 native_session_id="claude-0", store=s)
    s.close()
    assert r_again.context and "MARKER-claude-claude-0-001" in r_again.context
