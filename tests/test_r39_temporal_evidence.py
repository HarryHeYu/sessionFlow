"""R39-Implementation Phase C — temporal event-identity contract (CE1).

Invariant: a deduplicated CandidateFact's ``ts`` must be the timestamp of the
event its ``provenance`` points to. Folding ``ts`` forward to a later duplicate
while keeping the earlier event's provenance creates a hybrid event that
contradicts itself and can promote an old failure above genuinely recent
evidence.
"""

from __future__ import annotations

import pytest

from voyager.model import new_event, new_session
from voyager.ranker import extract_candidate_facts
from voyager.store import Store

NOW = 1789000000.0


def _make_store(tmp_path, events):
    store = Store(tmp_path / "r39.db")
    src = tmp_path / "src.jsonl"
    src.write_text("{}", encoding="utf-8")
    s = new_session(id="codex:r39", provider="codex", native_session_id="r39",
                    title="temporal", started_at=NOW - 7200,
                    updated_at=NOW - 600, cwd="E:/proj/demo",
                    repo_root="E:/proj/demo", message_count=len(events),
                    can_resume=False, resume_cmd=None)
    store.replace_session(s, events, "codex", src)
    return store


def test_dedup_fact_ts_matches_provenance_event(tmp_path):
    """CE1 red-first: old failure restated later must not get a folded ts."""
    old_ts = NOW - 100000.0
    new_ts = NOW - 10.0
    events = [
        new_event(sid="codex:r39", seq=1, ts=old_ts, kind="assistant",
                  content="REPRO failure: MAX_ATTEMPTS off by one"),
        new_event(sid="codex:r39", seq=2, ts=new_ts, kind="assistant",
                  content="REPRO failure: MAX_ATTEMPTS off by one"),
    ]
    store = _make_store(tmp_path, events)
    facts = extract_candidate_facts(store, store.sessions())
    repro = [f for f in facts if "REPRO failure" in f.text]
    assert len(repro) == 1
    f = repro[0]
    # Provenance references seq=1 (the earlier occurrence).
    assert f.provenance.endswith("#1"), f.provenance
    assert f.ts == old_ts, (
        "dedup fact ts={0} must equal the provenance event ts={1}, "
        "not the later duplicate ts={2}".format(f.ts, old_ts, new_ts))
    store.close()


def test_dedup_order_does_not_promote_old_failure(tmp_path):
    """Out-of-order / restated failure must not jump ahead of newer facts."""
    old_ts = NOW - 100000.0
    new_ts = NOW - 10.0
    events = [
        new_event(sid="codex:r39", seq=1, ts=old_ts, kind="assistant",
                  content="REPRO failure: MAX_ATTEMPTS off by one"),
        new_event(sid="codex:r39", seq=2, ts=new_ts, kind="assistant",
                  content="REPRO failure: MAX_ATTEMPTS off by one"),
        new_event(sid="codex:r39", seq=3, ts=NOW - 100.0, kind="assistant",
                  content="MAX_ATTEMPTS retry budget context"),
    ]
    store = _make_store(tmp_path, events)
    facts = extract_candidate_facts(store, store.sessions())
    repro = [f for f in facts if "REPRO failure" in f.text][0]
    assert repro.ts == old_ts
    store.close()
