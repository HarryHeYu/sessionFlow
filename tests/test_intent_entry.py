"""R40 Phase F — natural-language continuation entry (`--intent`).

Contract pinned here:
- `parse_intent` is deterministic and conservative: a normal new task is
  `none`, never a continuation request.
- `voyager switch --intent` / `voyager continue --intent` parse before touching
  the Store, so a refused phrase has zero side effects (no lease, no pending,
  no bundle, no thread created).
- A switch intent names a target and goes through the same resolver + handoff
  engine; a conflicting positional agent is a BAD_ARGUMENT, not a guess.
"""

from __future__ import annotations

import json

import pytest

from voyager.cli import main
from voyager.intent import parse_intent
from voyager.store import Store


@pytest.fixture
def thread_db(tmp_path):
    db = tmp_path / "s.db"
    store = Store(db)
    src = tmp_path / "s.jsonl"
    src.write_text("{}", encoding="utf-8")
    for i, prov in enumerate(["codex", "claude"]):
        s = {"id": f"{prov}:m{i}", "provider": prov,
             "native_session_id": f"m{i}", "title": f"work {i}",
             "started_at": 1000.0 + i, "updated_at": 2000.0 + i,
             "cwd": "E:/proj/demo", "repo_root": "E:/proj/demo",
             "message_count": 2, "tool_count": 1,
             "can_resume": prov == "codex",
             "can_fork": False,
             "resume_cmd": f"codex resume m{i}" if prov == "codex" else None,
             "metadata": {},
             "raw_metadata": ({"originator": "codex-tui", "source": "vscode",
                               "surface": "cli",
                               "surface_evidence": "session_meta.originator"}
                              if prov == "codex" else {})}
        store.replace_session(
            s, [{"sid": s["id"], "ts": 2000.0 + i, "seq": 0,
                 "kind": "user", "content": f"intent test work {i}"}],
            prov, src)
    tid = store.thread_create(repo_root="E:/proj/demo", title="the task")
    for sid in ("codex:m0", "claude:m1"):
        store.thread_attach(tid, sid)
    yield str(db), tid, store
    store.close()


def _pending_count(store, tid):
    row = store.con.execute(
        "SELECT COUNT(*) AS n FROM thread_pending WHERE thread_id=?",
        (tid,)).fetchone()
    return row["n"] if row is not None else 0


# --- pure parser -----------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("继续上一个 Agent 的工作", "continue"),
    ("继续", "continue"),
    ("continue", "continue"),
    ("resume the last grok session", "continue"),
    ("pick up where grok left off", "continue"),
    ("接续 Grok 中未完成的任务", "continue"),
    ("找回当前项目之前的工作", "find"),
    ("切换到 Codex", "switch"),
    ("切到 claude code", "switch"),
    ("switch to codex", "switch"),
    ("hand this to claude", "switch"),
    ("continue in codex", "switch"),
    ("帮我写一个排序算法", "none"),
    ("继续写这个函数", "none"),
    ("帮我分析这个错误", "none"),
    ("切换到另一个 agent", "none"),
    ("", "none"),
])
def test_parse_intent_classification(text, expected):
    assert parse_intent(text)["intent"] == expected


def test_parse_intent_switch_target_and_source_hint():
    sw = parse_intent("切换到 Codex")
    assert sw["target"] == "codex"
    hint = parse_intent("接续 Grok 中未完成的任务")
    assert hint["source_provider"] == "grok"
    assert hint["target"] is None


# --- CLI entry -------------------------------------------------------------

def test_switch_intent_switches_target(thread_db, capsys):
    db, tid, store = thread_db
    rc = main(["--db", db, "switch", "--intent", "切换到 claude",
               "--thread", tid, "--no-launch"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "intent: switch -> claude" in out
    assert "continuation bundle:" in out
    assert store.thread_lease_get(tid)["holder"] == "claude"


def test_switch_intent_same_provider_native_resume(thread_db, capsys):
    db, tid, store = thread_db
    rc = main(["--db", db, "switch", "--intent", "switch to codex",
               "--thread", tid, "--no-launch"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "$ codex resume m0" in out


def test_switch_intent_refuses_normal_task_without_side_effects(
        thread_db, capsys):
    db, tid, store = thread_db
    rc = main(["--db", db, "switch", "--intent", "帮我写一个排序算法",
               "--thread", tid, "--no-launch"])
    assert rc == 2
    err = capsys.readouterr().err
    assert "not a continuation request" in err
    assert store.thread_lease_get(tid) is None
    assert _pending_count(store, tid) == 0


def test_switch_intent_rejects_continue_intent(thread_db, capsys):
    db, tid, store = thread_db
    rc = main(["--db", db, "switch", "--intent", "继续上一个 Agent 的工作",
               "--thread", tid, "--no-launch"])
    assert rc == 2
    assert "voyager continue --intent" in capsys.readouterr().err
    assert store.thread_lease_get(tid) is None


def test_switch_intent_conflicting_agent_is_bad_argument(thread_db, capsys):
    db, tid, store = thread_db
    rc = main(["--db", db, "switch", "codex", "--intent", "切换到 claude",
               "--thread", tid, "--no-launch"])
    assert rc == 2
    assert "conflicting targets" in capsys.readouterr().err
    assert store.thread_lease_get(tid) is None


def test_continue_intent_resumes_thread(thread_db, capsys):
    db, tid, store = thread_db
    rc = main(["--db", db, "continue", "--intent", "继续上一个 Agent 的工作",
               "--thread", tid, "--no-launch"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "intent: continue" in out
    assert "thread" in out


def test_continue_intent_switch_sets_target(thread_db, capsys):
    db, tid, store = thread_db
    rc = main(["--db", db, "continue", "--intent", "切换到 claude",
               "--thread", tid, "--no-launch"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "intent: switch -> claude" in out
    assert store.thread_lease_get(tid)["holder"] == "claude"


def test_continue_intent_refuses_normal_task(thread_db, capsys):
    db, tid, store = thread_db
    rc = main(["--db", db, "continue", "--intent", "继续写这个函数",
               "--thread", tid, "--no-launch"])
    assert rc == 2
    assert "not a continuation request" in capsys.readouterr().err
    assert store.thread_lease_get(tid) is None


def test_continue_intent_json_not_continuation(thread_db, capsys):
    db, tid, store = thread_db
    rc = main(["--db", db, "continue", "--intent", "帮我写一个排序算法",
               "--thread", tid, "--no-launch", "--json"])
    assert rc == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["error_code"] == "NOT_CONTINUATION"
