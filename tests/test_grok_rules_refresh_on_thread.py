"""Thread create/attach must refresh Grok's continuation rule.

Grok's ``SessionStart`` hook is passive (its stdout is ignored), so the only
channel into an interactive ``grok`` launch is
``~/.grok/rules/voyager-continuation.md``.  Only ``voyager scan`` (from that
cwd) and ``voyager hook grok-context`` wrote it; binding sessions to a
WorkThread with ``thread create --attach`` or ``thread attach`` did not.  A user
who establishes the thread and then launches ``grok`` directly still got no
context.  These tests pin the refresh on the two commands that establish the
thread.
"""

from __future__ import annotations

import subprocess
import time

import pytest

from voyager.cli import main
from voyager.integrations import grok_native
from voyager.model import new_event, new_session
from voyager.store import Store


@pytest.fixture(scope="module")
def git_repo(tmp_path_factory):
    repo = tmp_path_factory.mktemp("grokrefresh") / "workrepo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)],
                   capture_output=True, timeout=60)
    return repo


def _seed(store, sid, repo, content="SENTINEL-REFRESH"):
    src = store.db_path.parent / "s.jsonl"
    src.write_text("{}", encoding="utf-8")
    born = time.time()
    s = new_session(id=sid, provider="grok", native_session_id="native-" + sid,
                    title="t", started_at=born, updated_at=born,
                    cwd=repo, repo_root=repo, message_count=1)
    store.replace_session(
        s,
        [new_event(sid=sid, ts=born, seq=0, kind="user", content=content)],
        "grok", src,
    )


def test_thread_create_with_attach_writes_grok_rules(
        tmp_path, git_repo, monkeypatch):
    home = tmp_path / "userhome"
    monkeypatch.setenv("GROK_HOME", str(home / ".grok"))
    db = tmp_path / "index.db"
    store = Store(db)
    sid = "grok:create-refresh"
    _seed(store, sid, str(git_repo))
    store.close()

    rc = main(["--db", str(db), "thread", "create", "--repo", str(git_repo),
               "--title", "t", "--goal", "g", "--attach", sid])
    assert rc == 0

    rules = grok_native.context_rules_path(home)
    assert rules.is_file(), (
        "thread create must refresh Grok's continuation rule so a direct "
        "`grok` launch carries the WorkThread context")
    body = rules.read_text(encoding="utf-8")
    assert grok_native.RULES_MARKER in body
    assert "SENTINEL-REFRESH" in body


def test_thread_attach_writes_grok_rules(tmp_path, git_repo, monkeypatch):
    home = tmp_path / "userhome"
    monkeypatch.setenv("GROK_HOME", str(home / ".grok"))
    db = tmp_path / "index.db"
    store = Store(db)
    sid = "grok:attach-refresh"
    _seed(store, sid, str(git_repo))
    tid = store.thread_create(repo_root=str(git_repo), title="t", goal="g")
    store.close()

    rules = grok_native.context_rules_path(home)
    assert not rules.exists()

    rc = main(["--db", str(db), "thread", "attach", tid, sid])
    assert rc == 0

    assert rules.is_file(), (
        "thread attach must refresh Grok's continuation rule so a direct "
        "`grok` launch carries the WorkThread context")
    body = rules.read_text(encoding="utf-8")
    assert grok_native.RULES_MARKER in body
    assert "SENTINEL-REFRESH" in body
