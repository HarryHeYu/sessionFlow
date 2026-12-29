"""R41 red-first regression tests for persistent identity & continuous delivery.

Derived from reproducible counterexamples on baseline 897acdee (R40-Final).
Each test states the *correct* contract; on the unmodified baseline these fail.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from voyager import receiver_state as rs
from voyager.adapters import base as ad_base
from voyager.integrations.claude import ClaudeIntegration
from voyager.integrations import dsh_delivery
from voyager.store import Store
from voyager.startup import startup_continuity

REPO = "E:/r41synthetic/proj"


#: Directory names the product's project-eligibility guard correctly refuses.
#: GitHub's Windows runner puts pytest's tmp_path under AppData\Local\Temp,
#: so a fixture that expects an eligible project directory must not live there.
_ISO_PROTECTED_PARTS = frozenset((
    "appdata", "windowsapps", "program files", "program files (x86)",
    "$recycle.bin", "system volume information",
))


def _iso_base(tmp_path: Path) -> Path:
    lowered = {part.lower() for part in tmp_path.parts}
    if lowered & _ISO_PROTECTED_PARTS:
        # Keep the fixture on the same system drive as pytest's tmp_path (so
        # cross-volume relocation tests still cross volumes to D:) but outside
        # the protected AppData/Program Files trees.  Public is writable on
        # Windows and is not a project-eligibility system directory.
        candidates = []
        public = os.environ.get("PUBLIC")
        if public:
            candidates.append(Path(public))
        if os.name == "nt":
            candidates.append(Path("C:/Users/Public"))
            candidates.append(Path(tmp_path.anchor))
        for parent in candidates:
            try:
                root = parent / f"sf-iso-{os.getpid()}-{time.time_ns()}"
                root.mkdir(parents=True, exist_ok=False)
                return root
            except OSError:
                continue
    return tmp_path


@pytest.fixture()
def iso(tmp_path, monkeypatch):
    base = _iso_base(tmp_path)
    home = base / "home"
    for sub in ("home", "appdata", "localappdata", "tmp", "voyager-home", "logs", "bundles"):
        (base / sub).mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOMEDRIVE", str(home)[:2])
    monkeypatch.setenv("HOMEPATH", str(home)[2:])
    monkeypatch.setenv("APPDATA", str(base / "appdata"))
    monkeypatch.setenv("LOCALAPPDATA", str(base / "localappdata"))
    monkeypatch.setenv("TMP", str(base / "tmp"))
    monkeypatch.setenv("TEMP", str(base / "tmp"))
    monkeypatch.setenv("VOYAGER_HOME", str(base / "voyager-home"))
    monkeypatch.setenv("VOYAGER_LOG_DIR", str(base / "logs"))
    monkeypatch.setenv("VOYAGER_CONTEXT_DIR", str(base / "context"))
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")
    monkeypatch.setenv("VOYAGER_DB", str(base / "voyager.db"))
    monkeypatch.delenv("VOYAGER_PYTHON", raising=False)
    ad_base._git_cache.clear()
    yield base
    ad_base._git_cache.clear()
    if base != tmp_path:
        shutil.rmtree(base, ignore_errors=True)


def _put(s: Store, root: Path, provider: str, native: str, tag: str,
         start: int, count: int, repo=REPO, ts_base: float | None = None,
         cwd_override=..., prefix_seq: int | None = None):
    sid = f"{provider}:{native}"
    safe = f"{provider}-{native}".replace("/", "_")
    src = root / f"{safe}-{start}.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    t0 = ts_base if ts_base is not None else time.time()
    seq0 = prefix_seq if prefix_seq is not None else start
    evs = [{"sid": sid, "ts": t0 + i, "seq": seq0 + i, "kind": "user",
            "role": "user", "content": f"{tag}-ev-{i + 1:03d} payload body"}
           for i in range(start, start + count)]
    s.replace_session(
        {"id": sid, "provider": provider, "native_session_id": native,
         "title": tag, "started_at": t0,
         "updated_at": t0 + max(count, 1),
         "cwd": (repo if cwd_override is ... else cwd_override), "repo_root": repo,
         "message_count": count, "tool_count": 0, "can_resume": False,
         "can_fork": False, "resume_cmd": None, "metadata": {}, "raw_metadata": {}},
        evs, provider, src)
    return sid


# --- Phase C: continuous interoperability ------------------------------------

def test_c1_cache_hit_syncs_external_source_events_before_serving(iso, monkeypatch):
    """A 5-min TTL cache hit must not skip incremental sync of source files."""
    s = Store(iso / "voyager.db")
    _put(s, iso, "claude", "c1", "claude", 0, 3)
    tid = s.thread_create(repo_root=REPO, title="cache-sync")
    s.thread_attach(tid, "claude:c1")

    monkeypatch.setenv("VOYAGER_NO_SYNC", "0")
    sync_calls = []

    def fake_run_scan(store, force=False, quiet=True):
        sync_calls.append(time.time())
        return {"new": 0}

    import voyager.scanner as scanner
    monkeypatch.setattr(scanner, "run_scan", fake_run_scan)

    r1 = startup_continuity("codex", cwd=REPO, native_session_id="x1", store=s)
    assert r1.continuity_available
    assert len(sync_calls) == 1

    # Another agent appends a new indexed event in a separate writer between calls.
    _put(s, iso, "claude", "c1", "claudeLATEST", 3, 1, prefix_seq=3)

    r2 = startup_continuity("codex", cwd=REPO, native_session_id="x1", store=s)
    # Either the second call ran sync and/or recompiled fresh with the new event.
    assert len(sync_calls) >= 2, "cache hit skipped incremental source sync"
    assert "claudeLATEST" in (r2.context or ""), "returned context missed new source events"
    s.close()


def test_c2_antigravity_refreshes_new_events_after_first_invocation(iso):
    """PreInvocation >0 must deliver NEW thread events once (not full dump every turn)."""
    from voyager.integrations.antigravity_session_start import (
        handle_antigravity_pre_invocation, emit)

    s = Store(iso / "voyager.db")
    _put(s, iso, "claude", "c1", "initialClaude", 0, 3)
    tid = s.thread_create(repo_root=REPO, title="agy-refresh")
    s.thread_attach(tid, "claude:c1")
    # Pre-bind this native Antigravity session so delivery frontier is per-session.
    ag_sid = "ag-conv-100"
    payload0 = json.dumps({"conversationId": ag_sid, "workspacePaths": [REPO],
                           "invocationNum": 0})
    r0 = handle_antigravity_pre_invocation(store=s, stdin_raw=payload0)
    assert r0["status"] == "context_ready", r0

    # Turn 1 immediately after turn 0: nothing new -> must not re-inject full window.
    r1 = handle_antigravity_pre_invocation(
        store=s, stdin_raw=json.dumps(
            {"conversationId": ag_sid, "workspacePaths": [REPO], "invocationNum": 1}))
    assert r1.get("status") != "context_ready", "re-injected unchanged context on turn 1"

    # Another agent adds work; scan/index updates the thread frontier.
    _put(s, iso, "codex", "x9", "codexNewerWork", 10, 2)
    s.thread_attach(tid, "codex:x9")

    r2 = handle_antigravity_pre_invocation(
        store=s, stdin_raw=json.dumps(
            {"conversationId": ag_sid, "workspacePaths": [REPO], "invocationNum": 2}))
    assert r2.get("status") == "context_ready", f"missed new events on turn 2: {r2}"
    assert "codexNewerWork" in r2.get("context", "")
    # Verify protocol envelope is persistent systemMessage, not ephemeral.
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        emit(r2)
    finally:
        sys.stdout = old
    emitted = json.loads(buf.getvalue())
    step = emitted["injectSteps"][0]
    assert "systemMessage" in step and "ephemeralMessage" not in step
    s.close()


def test_c3_antigravity_pending_resolves_by_exact_native_id(iso):
    """Hook knew exact native_session_id; adapter's NULL cwd must not veto identity match."""
    s = Store(iso / "voyager.db")
    tid = s.thread_create(repo_root=REPO, title="agy-pending")
    r = startup_continuity("antigravity", cwd=REPO, native_session_id="uuid-ag-77",
                           store=s, compile_context=False)
    assert r.attach_status == "pending_resolve", r.attach_status

    # Simulate what adapters/antigravity.py writes (cwd=None, repo_root=None).
    _put(s, iso, "antigravity", "uuid-ag-77", "antigravity", 0, 2,
         repo=None, cwd_override=None)
    from voyager.auto import resolve_pending_attaches
    st = resolve_pending_attaches(s)
    assert tid in [x["thread"] for x in st["attached"]], f"not attached: {st}"
    assert s.attached_to_thread(tid, "antigravity:uuid-ag-77")
    # Backfilled repo path so future repo-scoped queries find this member too.
    row = s.q("SELECT cwd, repo_root FROM sessions WHERE id=?",
              ("antigravity:uuid-ag-77",))[0]
    assert (row["repo_root"] or row["cwd"]), "session cwd/repo_root left NULL"
    s.close()


def test_c4_concurrent_native_sessions_same_provider_both_attach(iso):
    """Two native Codex sessions on one WorkThread must not share one pending slot."""
    s = Store(iso / "voyager.db")
    tid = s.thread_create(repo_root=REPO, title="multi-native")
    rA = startup_continuity("codex", cwd=REPO, native_session_id="nat-A", store=s,
                            compile_context=False)
    rB = startup_continuity("codex", cwd=REPO, native_session_id="nat-B", store=s,
                            compile_context=False)
    assert rA.attach_status in ("pending_resolve", "auto_attached")
    assert rB.attach_status in ("pending_resolve", "auto_attached")

    _put(s, iso, "codex", "nat-A", "A", 0, 2)
    _put(s, iso, "codex", "nat-B", "B", 10, 2)
    from voyager.auto import resolve_pending_attaches
    resolve_pending_attaches(s)
    members = set(s.thread_member_ids(tid))
    assert "codex:nat-A" in members and "codex:nat-B" in members, members
    s.close()


def test_c4b_handoff_wildcard_slot_adopts_hook_native_id(iso):
    """A handoff that preallocated no id, then the target's own hook: ONE slot.

    The hook's native id narrows the handoff's slot in place, so the handoff's
    source metadata rides along and no second slot competes for the session
    that gets indexed -- the behaviour the single-row model had, kept.
    """
    s = Store(iso / "voyager.db")
    tid = s.thread_create(repo_root=REPO, title="narrow")
    s.pending_record(tid, "cursor", native_session_id=None, repo_root=REPO,
                     cwd=REPO, source_provider="claude", source_session="claude:c1",
                     note="handoff continuation: b.md", lease_token="tok-1")
    r = startup_continuity("cursor", cwd=REPO, native_session_id="cur-9", store=s,
                           compile_context=False)
    assert r.attach_status == "pending_resolve", r.attach_status
    rows = [dict(p) for p in s.pending_open(thread_id=tid, provider="cursor")]
    assert [p["native_session_id"] for p in rows] == ["cur-9"], rows
    assert rows[0]["source_provider"] == "claude", rows
    assert rows[0]["source_session"] == "claude:c1", rows
    assert rows[0]["lease_token"] == "tok-1", rows
    s.close()


def test_c4c_same_thread_slots_do_not_contest_one_indexed_session(iso):
    """A native slot and a later handoff wildcard of ONE thread are one intent.

    The hook can fire before a handoff re-launches the same provider, which
    leaves both slots open. When one indexed session satisfies both, it must
    attach once and close both -- not be dropped as "claimed twice".
    """
    s = Store(iso / "voyager.db")
    tid = s.thread_create(repo_root=REPO, title="self-contest")
    r = startup_continuity("codex", cwd=REPO, native_session_id="nat-S", store=s,
                           compile_context=False)
    assert r.attach_status == "pending_resolve", r.attach_status
    s.pending_record(tid, "codex", native_session_id=None, repo_root=REPO, cwd=REPO,
                     source_provider="claude", source_session="claude:s1")
    open_now = sorted((p["native_session_id"] or "") for p in
                      s.pending_open(thread_id=tid, provider="codex"))
    assert open_now == ["", "nat-S"], open_now

    # nat-S is born inside the wildcard's launch window and indexed afterwards.
    sid = _put(s, iso, "codex", "nat-S", "selfcontest", 0, 2)
    from voyager.auto import resolve_pending_attaches
    st = resolve_pending_attaches(s)
    assert st["attached"] == [{"thread": tid, "session": sid}], st
    assert s.attached_to_thread(tid, sid), f"same-thread slots contested: {st}"
    assert s.pending_open(thread_id=tid, provider="codex") == []
    closed = s.q("SELECT native_session_id, status, resolved_sid "
                 "FROM thread_pending_sessions WHERE thread_id=?", (tid,))
    # The handoff slot keeps native_session_id NULL; its key is ''.
    assert {(c["native_session_id"], c["status"], c["resolved_sid"]) for c in closed} == {
        (None, "resolved", sid), ("nat-S", "resolved", sid)}, [dict(c) for c in closed]
    s.close()


def test_c4d_two_threads_claiming_one_session_still_refuse(iso):
    """Refining the contest rule by thread must not weaken it across threads."""
    s = Store(iso / "voyager.db")
    repo = "E:/r41synthetic/shared"
    t1 = s.thread_create(repo_root=repo, title="claimant-1")
    t2 = s.thread_create(repo_root=repo, title="claimant-2")
    for t in (t1, t2):
        s.pending_record(t, "cursor", native_session_id=None, repo_root=repo, cwd=repo)
    sid = _put(s, iso, "cursor", "cur-X", "disputed", 0, 2, repo=repo)
    from voyager.auto import resolve_pending_attaches
    st = resolve_pending_attaches(s)
    assert st["attached"] == [], st
    assert not s.attached_to_any_thread(sid)
    assert len(s.pending_open()) == 2, [dict(p) for p in s.pending_open()]
    s.close()


def test_c5_pending_attach_rejects_substring_sibling_directory(iso):
    """same_repo_loose substring must never authorize an attach write."""
    repo_a = "E:/r41synthetic/app"
    s = Store(iso / "voyager.db")
    tid = s.thread_create(repo_root=repo_a, title="app-thread")
    s.pending_record(tid, "codex", native_session_id=None,
                     repo_root=repo_a, cwd=repo_a)
    # Sibling directory app-backup (substring containment, NOT same repo).
    _put(s, iso, "codex", "other-proj-sess", "other", 0, 2, repo=repo_a + "-backup")
    from voyager.auto import resolve_pending_attaches
    st = resolve_pending_attaches(s)
    assert not s.attached_to_thread(tid, "codex:other-proj-sess"), st
    s.close()


def test_c6_non_codex_reindex_preserves_delta_frontier(iso):
    """Re-ingesting unchanged history must not invalidate delta baseline via rowid change."""
    s = Store(iso / "voyager.db")
    _put(s, iso, "claude", "c1", "hist", 0, 2)
    _put(s, iso, "codex", "tail", "tail", 10, 4)  # rows AFTER claude's ids shift max rowid
    tid = s.thread_create(repo_root=REPO, title="delta-reindex")
    s.thread_attach(tid, "claude:c1")
    d0 = rs.compute_receiver_delivery(s, tid, "codex", native_session_id="cx1")
    assert d0["mode"] == "full"
    rs.mark_receiver_delivered(s, tid, "codex", native_session_id="cx1",
                               frontier=d0["frontier"])

    # Scanner full-replace path for non-codex: same 2 events + 1 new appended event.
    src = iso / "claude-replace.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    evs = [{"sid": "claude:c1", "ts": time.time(), "seq": i, "kind": "user",
            "role": "user", "content": f"hist-ev-{i + 1:03d} payload body"}
           for i in range(3)]
    s.replace_session(
        {"id": "claude:c1", "provider": "claude", "native_session_id": "c1",
         "title": "hist", "started_at": time.time() - 100,
         "updated_at": time.time(), "cwd": REPO, "repo_root": REPO,
         "message_count": 3, "tool_count": 0, "can_resume": False, "can_fork": False,
         "resume_cmd": None, "metadata": {}, "raw_metadata": {}},
        evs, "claude", src)

    d1 = rs.compute_receiver_delivery(s, tid, "codex", native_session_id="cx1")
    assert d1["mode"] == "delta", f"expected delta, got {d1['mode']}"
    assert d1["event_count"] == 1, d1.get("event_count")
    assert "hist-ev-003" in (d1["context"] or "")
    s.close()


def test_c7_pending_delivery_frontier_not_advanced_past_emitted_budget(iso):
    """Frontier may only cover events actually present in emitted protocol stdout."""
    from voyager.integrations.codex_session_start import (
        handle_codex_session_start, emit)

    s = Store(iso / "voyager.db")
    # Create 80 large events (~2KB each) so raw _render_full exceeds provider cap.
    src = iso / "big.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    evs = [{"sid": "claude:c1", "ts": time.time(), "seq": i, "kind": "user",
            "role": "user", "content": f"BIGEVENT_{i:03d}_" + ("x" * 1800)}
           for i in range(80)]
    s.replace_session(
        {"id": "claude:c1", "provider": "claude", "native_session_id": "c1",
         "title": "big", "started_at": time.time() - 100, "updated_at": time.time(),
         "cwd": REPO, "repo_root": REPO, "message_count": 80, "tool_count": 0,
         "can_resume": False, "can_fork": False, "resume_cmd": None,
         "metadata": {}, "raw_metadata": {}}, evs, "claude", src)
    tid = s.thread_create(repo_root=REPO, title="big-pending")
    s.thread_attach(tid, "claude:c1")
    rs.record_receiver_prepared(s, tid, "codex", strategy="bundle", channel="hook",
                                pending_delivery=True)

    out = handle_codex_session_start(store=s, stdin_raw=json.dumps(
        {"session_id": "new-native-codex", "cwd": REPO}))
    assert out.get("status") == "context_ready", out.get("status")
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        emit(out)
    finally:
        sys.stdout = old
    payload = json.loads(buf.getvalue())
    ctx = payload["hookSpecificOutput"]["additionalContext"]
    rec = rs.get_receiver_record(s, tid, "codex", native_session_id="new-native-codex")
    dnext = rs.compute_receiver_delivery(s, tid, "codex",
                                         native_session_id="new-native-codex")
    # If every event was marked delivered (dnext == already_delivered), then every
    # BIGEVENT marker must have survived into the emitted context.
    if dnext["mode"] == "already_delivered":
        present = sum(1 for i in range(80) if f"BIGEVENT_{i:03d}_" in ctx)
        assert present == 80, (
            f"frontier advanced past all 80 events but only {present} "
            f"were actually in emitted stdout")
    s.close()


def test_c8_dsh_delivery_dir_agrees_with_plugin_default(iso, monkeypatch):
    monkeypatch.delenv("VOYAGER_HOME", raising=False)
    monkeypatch.delenv("VOYAGER_DSH_DELIVERY_DIR", raising=False)
    got = dsh_delivery.delivery_dir()
    expected = Path(os.environ["HOME"]) / ".voyager" / "dsh-delivery"
    assert Path(got) == expected, f"{got} != {expected}"


def test_c9_hook_script_prefers_sibling_package_over_ambient_path(iso):
    """Running handler by script path must import its OWN package tree."""
    worktree = Path(__file__).resolve().parents[1]
    old_root = iso / "old_install"
    pkg_dir = old_root / "voyager"
    pkg_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(worktree / "voyager", pkg_dir,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    script = worktree / "voyager" / "integrations" / "zcode_session_start.py"

    code = (
        "import sys, importlib.util;"
        f"sys.path.insert(0, {str(old_root)!r});"
        "import voyager.startup as vs;"
        "assert 'old_install' in vs.__file__, vs.__file__;"
        f"spec = importlib.util.spec_from_file_location('cand_hook', {str(script)!r});"
        "m = importlib.util.module_from_spec(spec);"
        "spec.loader.exec_module(m);"
        "import voyager.startup as after;"
        "print('LOADED=' + after.__file__)"
    )
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
    env.pop("PYTHONPATH", None)
    r = subprocess.run([sys.executable, "-B", "-c", code], cwd=str(iso), env=env,
                       capture_output=True, text=True, timeout=60,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert r.returncode == 0, r.stderr
    loaded_line = [l for l in r.stdout.splitlines() if l.startswith("LOADED=")][0]
    loaded = Path(loaded_line.split("=", 1)[1]).resolve()
    assert str(worktree.resolve()) in str(loaded), f"hook loaded ambient package: {loaded}"


def test_c10_claude_installer_matcher_covers_resume_clear_compact(iso):
    home = Path(os.environ["HOME"])
    ClaudeIntegration(home=home).install()
    cfg = json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))
    entries = cfg["hooks"]["SessionStart"]
    matchers = [e.get("matcher", "") for e in entries]
    for src in ("startup", "resume", "clear", "compact"):
        assert any(src in m.split("|") for m in matchers), (
            f"source {src} not covered by matchers {matchers}")


def test_c10b_startup_only_matcher_is_not_reported_verified(iso):
    """An entry a previous release wrote (startup only) must not read as verified.

    "Registered" is not "reaching the session": with that matcher a resumed or
    post-compaction session never refreshes its context, yet verify() used to
    report it healthy because the entry was present.
    """
    home = Path(os.environ["HOME"])
    claude = ClaudeIntegration(home=home)
    claude.install()
    settings_file = home / ".claude" / "settings.json"
    cfg = json.loads(settings_file.read_text(encoding="utf-8"))
    cfg["hooks"]["SessionStart"][0]["matcher"] = "startup"   # <= v1.9.0 wrote this
    settings_file.write_text(json.dumps(cfg), encoding="utf-8")

    v = claude.verify()
    assert v["checks"]["voyager_entry_present"] is True
    assert v["checks"]["command_uses_entrypoint"] is True
    assert v["verified"] is False, v
    failed = [k for k, ok in v["checks"].items() if not ok]
    assert any("matcher" in k for k in failed), failed

    # `integrate status` keeps the letter (the hook is registered) but must say
    # what is wrong and how to repair it.
    from voyager.skill import check_integration_status
    st = check_integration_status(providers=["claude"], home=home)[0]
    assert st["hook"]["registered"] is True and st["startup_status"] == "H"
    assert st["hook"]["matcher"] == "startup"
    assert "integrate install claude" in st["hook"]["warning"], st["hook"]

    # Re-running install repairs the entry in place: still exactly one.
    assert claude.install()["status"] == "installed"
    assert claude.verify()["verified"] is True
    assert "warning" not in check_integration_status(providers=["claude"], home=home)[0]["hook"]
    entries = json.loads(settings_file.read_text(encoding="utf-8"))["hooks"]["SessionStart"]
    assert [e["matcher"] for e in entries] == ["startup|resume|clear|compact"]


# --- Phase D: persistent project identity & relocation ------------------------

def _git(*args, cwd: Path):
    env = dict(os.environ,
               GIT_AUTHOR_NAME="r41test", GIT_AUTHOR_EMAIL="r41@test.local",
               GIT_COMMITTER_NAME="r41test", GIT_COMMITTER_EMAIL="r41@test.local",
               GIT_CONFIG_NOSYSTEM="1")
    r = subprocess.run(["git", *args], cwd=str(cwd), env=env, capture_output=True,
                       text=True, timeout=60,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert r.returncode == 0, (args, r.stderr)
    return r.stdout.strip()


def _make_git_repo(path: Path, content: str = "hello") -> str:
    """A repository with a real branch, so a clone of it has a HEAD and a root commit."""
    path.mkdir(parents=True, exist_ok=True)
    _git("init", "-q", "-b", "main", cwd=path)
    (path / "README.md").write_text(content, encoding="utf-8")
    _git("add", "README.md", cwd=path)
    tree = _git("write-tree", cwd=path)
    commit = _git("commit-tree", tree, "-m", "init", cwd=path)
    _git("update-ref", "refs/heads/main", commit, cwd=path)
    assert _git("rev-list", "--max-parents=0", "HEAD", cwd=path) == commit
    return commit


def _root_commit(path: Path) -> str:
    return _git("rev-list", "--max-parents=0", "HEAD", cwd=path)


def _put_repo(s: Store, root: Path, repo_path: str, provider: str, native: str,
              tag: str) -> str:
    sid = f"{provider}:{native}"
    src = root / f"{provider}-{native}.jsonl"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text("{}\n", encoding="utf-8")
    evs = [{"sid": sid, "ts": time.time(), "seq": 0, "kind": "user", "role": "user",
            "content": f"{tag}-marker"}]
    s.replace_session(
        {"id": sid, "provider": provider, "native_session_id": native,
         "title": tag, "started_at": time.time() - 10, "updated_at": time.time(),
         "cwd": repo_path, "repo_root": repo_path, "message_count": 1, "tool_count": 0,
         "can_resume": False, "can_fork": False, "resume_cmd": None,
         "metadata": {}, "raw_metadata": {}}, evs, provider, src)
    return sid


def test_d_relocate_rename_cross_volume_and_junction(iso):
    """D1/D2/D3/D5: moving a project preserves WorkThread discovery at new path."""
    base = iso / "world"
    p0 = base / "oldloc" / "alpha"
    _make_git_repo(p0, "alpha-initial")

    s = Store(iso / "voyager.db")
    sid = _put_repo(s, iso, str(p0), "claude", "native1", "alphaHistory")
    tid = s.thread_create(repo_root=str(p0), title="alpha-thread")
    s.thread_attach(tid, sid)

    r_before = startup_continuity("codex", cwd=str(p0), native_session_id="c1", store=s)
    assert r_before.continuity_available and r_before.thread_id == tid

    # D2: same-volume rename.
    p1 = base / "renamed_alpha"
    p1.parent.mkdir(parents=True, exist_ok=True)
    os.rename(str(p0), str(p1))
    r1 = startup_continuity("codex", cwd=str(p1), native_session_id="c1", store=s)
    assert r1.continuity_available and r1.thread_id == tid, (
        f"lost thread after same-volume rename: {r1.attach_status}")

    # The Junction and cross-volume move below use Windows-only primitives
    # (cmd mklink /J and drive letters).  The same-volume rename above already
    # covers the cross-platform relocation contract; keep the Windows-specific
    # coverage on Windows instead of failing on `cmd` elsewhere.
    if sys.platform != "win32":
        s.close()
        return

    # D5: Junction pointing at moved project must resolve to same thread, not a new one.
    junc = base / "junction_alpha"
    rc = subprocess.run(["cmd", "/c", "mklink", "/J", str(junc), str(p1)],
                        capture_output=True, creationflags=getattr(
                            subprocess, "CREATE_NO_WINDOW", 0))
    assert rc.returncode == 0
    rj = startup_continuity("codex", cwd=str(junc), native_session_id="c1", store=s)
    assert rj.continuity_available and rj.thread_id == tid

    # D3: cross-volume move (E: -> D:), only inside dedicated scratch paths.
    d_scratch = Path("D:/sessionflow-scratch-r41")
    if d_scratch.exists() or os.path.isdir("D:/"):
        d_scratch.mkdir(parents=True, exist_ok=True)
        p2 = d_scratch / f"alpha_moved_{os.getpid()}_{time.time_ns()}"
        # Test fixture only: git loose objects are 0444 read-only on Windows;
        # shutil.move's internal rmtree(src) needs write permission on files,
        # and cross-volume move-back must use shutil.move (not os.rename).
        def _writable(root_dir):
            for dr, _ds, fns in os.walk(str(root_dir)):
                for fn in fns:
                    try:
                        os.chmod(os.path.join(dr, fn), 0o666)
                    except OSError:
                        pass
        _writable(p1)
        shutil.move(str(p1), str(p2))
        r2 = startup_continuity("codex", cwd=str(p2), native_session_id="c1", store=s)
        assert r2.continuity_available and r2.thread_id == tid, (
            f"lost thread after cross-volume move to {p2}: {r2.attach_status}")
        # Move it back to E: scratch (cross-volume safe; failure still leaves
        # residual files listed in scratch without deleting user data).
        _writable(p2)
        shutil.move(str(p2), str(p1))
    s.close()


def test_d_legacy_thread_is_claimed_at_its_own_location_then_survives_move(iso):
    """A WorkThread that predates project identity must still be movable.

    Every thread on an existing install has project_id NULL and no alias. The
    first time such a thread is matched at exactly its recorded location -- the
    match the path-only model already accepted -- it is anchored there, so a
    later move can find it.
    """
    base = iso / "legacy"
    p0 = base / "proj"
    _make_git_repo(p0, "legacy content")
    s = Store(iso / "voyager.db")
    sid = _put_repo(s, iso, str(p0), "claude", "n1", "legacyHistory")
    tid = s.thread_create(repo_root=str(p0), title="legacy-thread")
    s.thread_attach(tid, sid)
    # Strip what this release writes, leaving a pre-R41 row.
    s.con.execute("UPDATE threads SET project_id=NULL WHERE id=?", (tid,))
    s.con.execute("DELETE FROM project_aliases")
    s.con.execute("DELETE FROM projects")
    s.con.commit()
    assert s.thread_get(tid)["project_id"] is None

    r0 = startup_continuity("codex", cwd=str(p0), native_session_id="c0", store=s,
                            compile_context=False)
    assert r0.thread_id == tid, r0.attach_status
    assert s.thread_get(tid)["project_id"], "legacy thread was not claimed"
    anchors = s.q("SELECT ino, root_commit FROM project_aliases")
    assert anchors and anchors[0]["ino"] is not None, [dict(a) for a in anchors]

    p1 = base / "proj_moved"
    os.rename(str(p0), str(p1))
    r1 = startup_continuity("codex", cwd=str(p1), native_session_id="c1", store=s,
                            compile_context=False)
    assert r1.continuity_available and r1.thread_id == tid, (
        f"claimed legacy thread lost after move: {r1.attach_status}")
    s.close()


def test_d15_old_path_reused_by_new_project_does_not_inherit_thread(iso):
    """A new unrelated project occupying the old path must NOT receive old thread."""
    base = iso / "reuse"
    p_old = base / "workdir"
    _make_git_repo(p_old, "original project content")
    s = Store(iso / "voyager.db")
    sid = _put_repo(s, iso, str(p_old), "claude", "orig", "secretOriginal")
    tid_old = s.thread_create(repo_root=str(p_old), title="original-thread")
    s.thread_attach(tid_old, sid)

    # Move original project away.
    p_moved = base / "elsewhere" / "workdir_moved"
    p_moved.parent.mkdir(parents=True, exist_ok=True)
    os.rename(str(p_old), str(p_moved))

    # Brand new, unrelated git project created at the vacated old path.
    _make_git_repo(p_old, "completely different new project")
    r_new = startup_continuity("codex", cwd=str(p_old),
                               native_session_id="brand-new-native", store=s)
    assert r_new.thread_id != tid_old, (
        "new unrelated project inherited old thread at reused absolute path!")

    # And the moved original project should still find its own thread.
    r_moved = startup_continuity("codex", cwd=str(p_moved),
                                 native_session_id="other-native", store=s)
    assert r_moved.continuity_available and r_moved.thread_id == tid_old
    s.close()


def test_d8_multiple_clones_of_same_remote_are_not_auto_merged(iso):
    """Two live clones of one repo must remain distinct projects until user binds."""
    base = iso / "clones"
    c1 = base / "clone_one"
    root = _make_git_repo(c1, "shared")
    _git("remote", "add", "origin", "https://example.com/org/shared.git", cwd=c1)
    # Second clone from first (shares remote URL if configured explicitly).
    c2 = base / "clone_two"
    c2.parent.mkdir(parents=True, exist_ok=True)
    _git("clone", "-q", str(c1), str(c2), cwd=base)
    _git("remote", "set-url", "origin", "https://example.com/org/shared.git", cwd=c2)
    # The guard under test is "the other location still exists", so the clone
    # must really carry the same root commit -- otherwise nothing is exercised.
    assert _root_commit(c2) == root

    s = Store(iso / "voyager.db")
    s1 = _put_repo(s, iso, str(c1), "claude", "c1n", "clone1work")
    t1 = s.thread_create(repo_root=str(c1), title="clone1-thread")
    s.thread_attach(t1, s1)

    r2 = startup_continuity("codex", cwd=str(c2), native_session_id="c2n", store=s,
                            compile_context=False)
    assert r2.thread_id != t1, "distinct live clone auto-merged into first clone's thread"
    s.close()


def _xvol_pair(iso, name: str):
    """An anchored repo and a same-history copy with a different directory inode."""
    from voyager import project_identity as pid
    base = iso / name
    p0 = base / "orig"
    _make_git_repo(p0, "x")
    s = Store(iso / "voyager.db")
    tid = s.thread_create(repo_root=str(p0), title="xvol")
    p1 = base / "elsewhere" / "copy"
    p1.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(p0, p1)
    assert pid.collect_anchors(str(p1))["ino"] != pid.collect_anchors(str(p0))["ino"]
    return s, tid, p0, p1


def test_d_cross_volume_git_move_recovers_by_root_commit(iso):
    """D6: a Git repo whose old location is gone is recovered by its root commit."""
    from voyager import project_identity as pid
    s, tid, p0, p1 = _xvol_pair(iso, "xvol-ok")
    # A cross-volume move is copy + delete: the recorded location no longer
    # exists and the new one has a new inode.
    s.con.execute("UPDATE project_aliases SET path=?, path_key=?",
                  ("Z:/gone/orig", pid.norm_key("Z:/gone/orig")))
    s.con.commit()

    res = pid.resolve_project(s, str(p1))
    assert res["status"] == "matched", res
    assert res["match_kind"] == "git_root_cross_volume", res
    r = startup_continuity("codex", cwd=str(p1), native_session_id="x1", store=s,
                           compile_context=False)
    assert r.continuity_available and r.thread_id == tid, r.attach_status
    s.close()


def test_d_copy_next_to_a_live_original_is_a_new_project(iso):
    """D10: with the original still in place, an identical copy inherits nothing."""
    from voyager import project_identity as pid
    s, tid, p0, p1 = _xvol_pair(iso, "xvol-copy")
    res = pid.resolve_project(s, str(p1))
    assert res["status"] == "no_project", res
    r = startup_continuity("codex", cwd=str(p1), native_session_id="x2", store=s,
                           compile_context=False)
    assert r.thread_id != tid, "copy of a live original inherited its thread"
    s.close()


def test_d_cross_volume_claim_rechecks_presence_under_the_write_lock(iso, monkeypatch):
    """The "nowhere else" test must hold at commit time, not only before it.

    Two directories first resolved at the same moment would both pass an
    unlocked check; the loser must see the winner's alias and back off.
    """
    from voyager import project_identity as pid
    s, _tid, p0, p1 = _xvol_pair(iso, "xvol-race")
    s.con.execute("UPDATE project_aliases SET path=?, path_key=?",
                  ("Z:/gone/orig", pid.norm_key("Z:/gone/orig")))
    s.con.commit()
    seen = []
    real = pid._project_still_present

    def raced(store, project_id):
        seen.append(project_id)
        if len(seen) == 1:
            # While this read is in flight, another resolver commits the
            # project's other location; this read predates that commit.
            pid._upsert_alias_con(store.con, project_id,
                                  pid.collect_anchors(str(p0)), bound_by="auto-anchor")
            store.con.commit()
            return False
        return real(store, project_id)

    monkeypatch.setattr(pid, "_project_still_present", raced)
    res = pid.resolve_project(s, str(p1))
    assert len(seen) >= 2, "presence was not re-checked under the write lock"
    assert res["status"] == "no_project", res
    assert s.q("SELECT 1 FROM project_aliases WHERE path_key=?",
               (pid.norm_key(str(p1)),)) == []
    s.close()


def test_d_non_git_relocation_and_checkpoint_survival(iso):
    """D7: non-Git project rename recovers via filesystem identity, keeping evidence."""
    from voyager.checkpoint import checkpoint_create, init_checkpoint_schema
    from voyager.checkpoint_state import latest_checkpoint_state

    base = iso / "nongit"
    g0 = base / "folder_a"
    g0.mkdir(parents=True)
    (g0 / "notes.txt").write_text("non-git work", encoding="utf-8")

    s = Store(iso / "voyager.db")
    init_checkpoint_schema(s)
    sid = _put_repo(s, iso, str(g0), "claude", "ng1", "nongitHistory")
    tid = s.thread_create(repo_root=str(g0), title="nongit-thread")
    s.thread_attach(tid, sid)
    cp = checkpoint_create(s, tid, "nongit-goal", next_actions=["finish-x"])

    g1 = base / "folder_b_renamed"
    os.rename(str(g0), str(g1))
    r = startup_continuity("codex", cwd=str(g1), native_session_id="cx-ng",
                           store=s, compile_context=False)
    assert r.continuity_available and r.thread_id == tid, r.attach_status

    cid, state, meta = latest_checkpoint_state(s, tid)
    assert cid and state is not None
    # Explicit thread lookup by id still recovers all checkpoints/members.
    assert s.thread_member_ids(tid) == [sid]
    s.close()
