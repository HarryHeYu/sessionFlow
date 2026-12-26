"""R38/M — opt-in append-only Codex diff path."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from voyager import evidence
from voyager.scanner import _incremental_codex_enabled
from voyager.store import Store
from voyager.util import event_digest

def _default_tmp_root() -> Path:
    configured = os.environ.get("SESSIONFLOW_TEST_TMPDIR")
    if configured:
        return Path(configured)
    # Keep the local E: preference, but do not assume an E: drive exists on
    # CI or on another contributor's machine. TemporaryDirectory below still
    # removes the per-test directory in every case.
    if os.name == "nt" and Path("E:/").exists():
        return Path(r"E:\sessionflow-scratch\r38\pytest-tmp")
    return Path(tempfile.gettempdir()) / "sessionflow-r38-tests"


TMP_ROOT = _default_tmp_root()


def make_events(sid, count, prefix="event"):
    return [{
        "sid": sid, "ts": 1700000000.0 + i, "seq": i + 1,
        "kind": "user" if i % 2 == 0 else "assistant",
        "role": "user" if i % 2 == 0 else "assistant",
        "origin": "human" if i % 2 == 0 else "provider_system",
        "content": f"{prefix} {i}",
        "raw_event": {"provider": "codex", "n": i},
    } for i in range(count)]


def make_session(sid):
    return {
        "id": sid, "native_session_id": sid.split(":", 1)[1],
        "title": "r38 diff fixture", "started_at": 1700000000.0,
        "updated_at": 1700000001.0, "cwd": "/repo/r38", "repo_root": "/repo/r38",
        "model": "r38", "message_count": 1, "tool_count": 0,
        "can_resume": True, "can_fork": True, "resume_cmd": "r38 resume",
        "metadata": {}, "raw_metadata": {"originator": "codex-tui"}, "_files": [],
    }


class IncrementalCodexDiffTest(unittest.TestCase):
    def setUp(self):
        TMP_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=str(TMP_ROOT))
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.sid = "codex:s001"
        self.source = self.dir / "rollout.jsonl"
        self.source.write_text("r38 source\n", encoding="utf-8")
        self.store = Store(self.dir / "index.db")
        self.events = make_events(self.sid, 5)
        self.store.replace_session(make_session(self.sid), self.events,
                                   "codex", self.source)

    def tearDown(self):
        self.store.close()

    def identities(self):
        return [(r["seq"], r["content"]) for r in self.store.q(
            "SELECT seq, content FROM events WHERE sid=? ORDER BY seq", (self.sid,))]

    def test_append_only_diff_writes_only_new_events(self):
        before = self.store.con.total_changes
        original = self.identities()
        added = make_events(self.sid, 2, "added")
        for i, ev in enumerate(added):
            ev["seq"] = 6 + i
        full = Store(self.dir / "full.db")
        full.replace_session(make_session(self.sid), self.events, "codex", self.source)
        full_before = full.con.total_changes
        full.replace_session(make_session(self.sid), self.events + added,
                             "codex", self.source)
        full_delta = full.con.total_changes - full_before
        full.close()
        result = self.store.replace_session_diff(
            make_session(self.sid), self.events + added, "codex", self.source)
        self.assertTrue(result)
        self.assertLess(self.store.con.total_changes - before, full_delta / 2)
        self.assertEqual(self.identities()[:5], original)
        self.assertEqual(len(self.identities()), 7)
        self.assertEqual(self.store.q(
            "SELECT COUNT(*) n FROM event_fts")[0]["n"], 7)
        self.assertEqual(
            [r[0] for r in self.store.q("SELECT rowid FROM event_fts ORDER BY rowid")],
            [r[0] for r in self.store.q("SELECT id FROM events ORDER BY id")])

    def test_history_change_falls_back_to_full_rebuild(self):
        changed = make_events(self.sid, 5, "changed")
        result = self.store.replace_session_diff(
            make_session(self.sid), changed, "codex", self.source)
        self.assertFalse(result)
        self.assertEqual([c for _, c in self.identities()],
                         [f"changed {i}" for i in range(5)])

    def test_duplicate_seq_falls_back(self):
        duplicated = make_events(self.sid, 5)
        duplicated[-1]["seq"] = 4
        duplicated[-1]["content"] = "event 3"
        duplicated[-1]["kind"] = "assistant"
        duplicated[-1]["role"] = "assistant"
        duplicated[-1]["origin"] = "provider_system"
        duplicated[-1]["raw_event"] = {"provider": "codex", "n": 3}
        result = self.store.replace_session_diff(
            make_session(self.sid), duplicated, "codex", self.source)
        self.assertFalse(result)
        self.assertEqual(len(self.identities()), 5)

    def test_retained_session_falls_back_and_reactivates(self):
        self.store.con.execute(
            "UPDATE sessions SET source_state='SOURCE_MISSING' WHERE id=?", (self.sid,))
        self.store.con.commit()
        added = make_events(self.sid, 1, "added")
        added[0]["seq"] = 6
        result = self.store.replace_session_diff(
            make_session(self.sid), self.events + added, "codex", self.source)
        self.assertFalse(result)
        self.assertEqual(self.store.q(
            "SELECT source_state FROM sessions WHERE id=?", (self.sid,))[0][0],
            "ACTIVE_SOURCE")
        self.assertEqual(len(self.identities()), 6)

    def test_evidence_reference_remains_valid_after_append(self):
        row = self.store.q(
            "SELECT * FROM events WHERE sid=? AND seq=3", (self.sid,))[0]
        digest = event_digest(row["kind"], row["content"], row["command"],
                              row["tool_output"], row["tool_call_id"],
                              row["exit_code"])
        added = make_events(self.sid, 1, "added")
        added[0]["seq"] = 6
        self.assertTrue(self.store.replace_session_diff(
            make_session(self.sid), self.events + added, "codex", self.source))
        got = evidence.verify(self.store, self.sid, 3, digest)
        self.assertEqual(got["status"], "MATCH")

    def test_opt_in_flag_default_off(self):
        old = os.environ.pop("VOYAGER_INCREMENTAL_CODEX", None)
        try:
            self.assertFalse(_incremental_codex_enabled())
            os.environ["VOYAGER_INCREMENTAL_CODEX"] = "1"
            self.assertTrue(_incremental_codex_enabled())
        finally:
            if old is None:
                os.environ.pop("VOYAGER_INCREMENTAL_CODEX", None)
            else:
                os.environ["VOYAGER_INCREMENTAL_CODEX"] = old


if __name__ == "__main__":
    unittest.main()
