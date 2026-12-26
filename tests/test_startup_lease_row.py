"""A held lease row must not break startup continuity.

Regression for a real cross-agent defect found during the Antigravity <-> Grok
walkthrough: ``startup_continuity()`` read ``lease.get("holder")`` /
``lease.get("pid")`` on the ``sqlite3.Row`` returned by
``Store.thread_lease_get()``.  ``sqlite3.Row`` has no ``.get``, so every
startup compile raised ``AttributeError`` as soon as a lease row existed --
i.e. immediately after ``voyager switch grok`` acquired the lease, which is
exactly when the Grok launcher runs ``voyager hook grok-context`` to write
``~/.grok/rules/voyager-continuation.md``.  The launcher swallows the error and
Grok starts with no context at all.

Both tests drive the production path with a real Store and a real git repo.
"""

from __future__ import annotations

import os
import subprocess
import time

from voyager.cli import main
from voyager.integrations import grok_native
from voyager.model import new_event, new_session
from voyager.startup import startup_continuity
from voyager.store import Store


def _git_repo(path):
    path.mkdir()
    subprocess.run(["git", "init", "-q", str(path)],
                   capture_output=True, timeout=60)
    return str(path)


def _seed(store, sid, provider, native, repo, content):
    src = store.db_path.parent / ("%s-src.jsonl" % provider)
    src.write_text("{}", encoding="utf-8")
    now = time.time()
    s = new_session(id=sid, provider=provider, native_session_id=native,
                    title=native, started_at=now, updated_at=now, cwd=repo,
                    repo_root=repo, message_count=1)
    store.replace_session(
        s,
        [new_event(sid=sid, ts=now, seq=0, kind="user", content=content)],
        provider, src,
    )
    return sid


def test_startup_continuity_survives_a_lease_row(tmp_path):
    repo = _git_repo(tmp_path / "repo")
    store = Store(tmp_path / "lease.db")
    try:
        tid = store.thread_create(repo_root=repo, title="lease row")
        _seed(store, "grok:g1", "grok", "g1", repo, "SENTINEL-LEASE-ROW")
        store.thread_attach(tid, "grok:g1")
        granted, lease = store.thread_lease_acquire(
            tid, "grok", pid=os.getpid())
        assert granted and lease is not None

        result = startup_continuity(provider="grok", cwd=repo, store=store)

        assert result.continuity_available is True
        assert result.thread_id == tid
        assert result.lease_state["held"] is True
        assert result.lease_state["holder"] == "grok"
        assert result.lease_state["pid"] == os.getpid()
        assert "SENTINEL-LEASE-ROW" in (result.context or "")
    finally:
        store.close()


def test_grok_context_hook_writes_rules_while_lease_is_held(tmp_path):
    repo = _git_repo(tmp_path / "repo")
    store = Store(tmp_path / "lease.db")
    try:
        tid = store.thread_create(repo_root=repo, title="lease hook")
        _seed(store, "grok:g2", "grok", "g2", repo, "SENTINEL-HOOK-LEASE")
        store.thread_attach(tid, "grok:g2")
        granted, _ = store.thread_lease_acquire(
            tid, "grok", pid=os.getpid())
        assert granted

        home = tmp_path / "userhome"
        rc = main(["hook", "grok-context", "--cwd", repo,
                   "--home", str(home), "--db", str(store.db_path),
                   "--quiet"])
        assert rc == 0

        rules = grok_native.context_rules_path(home)
        assert rules.is_file(), "a held lease must not stop the rules write"
        body = rules.read_text(encoding="utf-8")
        assert grok_native.RULES_MARKER in body
        assert "SENTINEL-HOOK-LEASE" in body
    finally:
        store.close()
