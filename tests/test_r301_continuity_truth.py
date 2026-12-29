"""R30.1 — Continuity truth: planner, engine and resume surface must report
the same real capability.

Red-first contract tests. Each section pins one truth the R30R audit found
broken. None of them adds a second planner, a second handoff engine or a
second transport selection; they assert the existing ones agree.

Every fixture is synthetic and lives under ``tmp_path``. Provider writes go to
an isolated HOME through ``VOYAGER_HOME_OVERRIDE``.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from voyager.cli import main
from voyager.continuity import CONTINUATION_INSTRUCTION
from voyager.model import new_event, new_session
from voyager.store import Store

REPO = "E:/proj/demo"


# ---------------------------------------------------------------------------
# world builder: a fresh index per cell, one WorkThread, synthetic members
# ---------------------------------------------------------------------------

CODEX_CLI = dict(provider="codex", native="c-cli", can_resume=True,
                 resume_cmd="codex resume c-cli",
                 raw_metadata={"surface": "cli", "originator": "codex-tui"})
CODEX_VSCODE = dict(provider="codex", native="c-vs", can_resume=False,
                    resume_cmd=None,
                    raw_metadata={"surface": "vscode", "originator": "codex_vscode"})
GROK_PLAIN = dict(provider="grok", native="g-1", can_resume=False, resume_cmd=None)
CLAUDE_PLAIN = dict(provider="claude", native="cl-1", can_resume=False,
                    resume_cmd=None)
DSH_PLAIN = dict(provider="dsh", native="d-1", can_resume=False, resume_cmd=None)
#: Rows as an earlier release stored them. The first claims resume for a
#: VS Code session; the second was labelled `vscode` by the old `source`-first
#: rule and denied, though its producer is the terminal UI.
OLD_VSCODE_ROW = dict(provider="codex", native="c-vs-old", can_resume=True,
                      resume_cmd="codex resume c-vs-old",
                      raw_metadata={"source": "vscode", "originator": "codex_vscode"})
OLD_TUI_ROW = dict(provider="codex", native="c-tui-old", can_resume=False,
                   resume_cmd=None,
                   raw_metadata={"source": "vscode", "originator": "codex-tui",
                                 "surface": "vscode",
                                 "surface_evidence": "session_meta.source"})


def _world(root: Path, members, *, source_missing=()):
    """A fresh isolated index with one WorkThread whose members are `members`."""
    root.mkdir(parents=True, exist_ok=True)
    home = root / "home"
    home.mkdir()
    store = Store(root / "index.db")
    src = root / "source.jsonl"
    src.write_text("{}", encoding="utf-8")
    ids = []
    for i, m in enumerate(members):
        sid = "{0}:{1}".format(m["provider"], m["native"])
        s = new_session(
            id=sid, provider=m["provider"], native_session_id=m["native"],
            title="r30.1 {0}".format(m["native"]), started_at=1000.0,
            updated_at=2000.0 + i, cwd=REPO, repo_root=REPO,
            message_count=1, tool_count=0, can_resume=m["can_resume"],
            resume_cmd=m["resume_cmd"], metadata={},
            raw_metadata=m.get("raw_metadata", {}))
        store.replace_session(
            s, [new_event(sid=sid, ts=1000.0, seq=0, kind="user",
                          content="r30.1 synthetic turn")],
            m["provider"], src)
        ids.append(sid)
    tid = store.thread_create(repo_root=REPO, title="r30.1 truth")
    for sid in ids:
        store.thread_attach(tid, sid)
    for native in source_missing:
        # Retention leaves can_resume / resume_cmd untouched: a stale row.
        store.con.execute(
            "UPDATE sessions SET source_state='SOURCE_MISSING' WHERE id=?",
            ("codex:" + native,))
    store.con.commit()
    store.close()
    return str(root / "index.db"), tid, home


def _home(monkeypatch, home: Path) -> Path:
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("VOYAGER_HOME_OVERRIDE", str(home))
    return home


def _run_json(argv, capsys):
    rc = main(argv)
    return rc, json.loads(capsys.readouterr().out)


def _argv(db, tid, command, *, plan, extra=()):
    """One CLI request, spelled the way a user spells it, in preview or execute
    form. `switch` names its WorkThread explicitly; `continue` names a session."""
    argv = ["--db", db, *command]
    if command[0] == "switch":
        argv += ["--thread", tid]
    argv += ["--plan", "--json"] if plan else ["--json", "--no-launch", *extra]
    return argv


class WriteSpy:
    """Counts transcript writes and remembers what the real writer returned."""

    def __init__(self, monkeypatch):
        import voyager.writers as writers
        self.calls = []
        self.real = writers.write_transcript

        def spy(store, thread_id, target, *a, **kw):
            out = self.real(store, thread_id, target, *a, **kw)
            self.calls.append((target, out))
            return out

        monkeypatch.setattr(writers, "write_transcript", spy)


# ===========================================================================
# #1  Planner and execution choose the same action
# ===========================================================================

def test_c1_auto_never_plans_a_provider_write_it_does_not_do(
        tmp_path, monkeypatch, capsys):
    """R30R S2: `switch codex --plan` said transcript + PROVIDER_WRITE_REQUIRED
    while the same command executed a bundle and wrote no provider file."""
    db, tid, home = _world(tmp_path / "w", [CODEX_VSCODE])
    _home(monkeypatch, home)
    out = tmp_path / "w" / "bundle.md"
    rc, plan = _run_json(["--db", db, "switch", "codex", "--thread", tid,
                          "--plan", "--json", "-o", str(out)], capsys)

    assert rc == 0
    assert plan["effective_action"] == "bundle"
    assert plan["reason_code"] == "bundle_fallback"
    assert plan["provider_write"] is False
    assert plan["side_effects"]["transcript_write"] is False
    assert "PROVIDER_WRITE_REQUIRED" not in [w["code"] for w in plan["warnings"]]
    # the preview argv is the one execution returns, not a writer placeholder
    assert plan["launch_argv_preview"][0] == "codex"
    assert plan["launch_supported"] is True


def test_c1b_human_plan_reports_launch_path_not_preview_side_effect(
        tmp_path, monkeypatch, capsys):
    """The text plan must not say `launch: no` just because `--plan` itself
    is read-only. Execution will use the codex bundle launch path."""
    db, tid, home = _world(tmp_path / "w", [CODEX_VSCODE])
    _home(monkeypatch, home)
    out = tmp_path / "w" / "bundle.md"
    rc = main(["--db", db, "switch", "codex", "--thread", tid,
               "--plan", "-o", str(out)])
    text = capsys.readouterr().out

    assert rc == 0
    assert "  launch path: supported" in text, text
    assert "  launch: no" not in text, text


CASES = [
    # id, members, command, expected action
    ("codex_auto_resumable", [CODEX_CLI], ["switch", "codex"], "native-resume"),
    ("codex_auto_not_resumable", [CODEX_VSCODE], ["switch", "codex"], "bundle"),
    ("grok_auto_not_resumable", [GROK_PLAIN], ["switch", "grok"], "bundle"),
    ("claude_auto_not_resumable", [CLAUDE_PLAIN], ["switch", "claude"], "bundle"),
    ("dsh_auto_no_launch_path", [CODEX_VSCODE],
     ["continue", "c-vs", "--to", "dsh"], "bundle"),
    ("codex_explicit_bundle", [CODEX_CLI],
     ["switch", "codex", "--strategy", "bundle"], "bundle"),
    ("codex_explicit_native", [CODEX_VSCODE],
     ["switch", "codex", "--strategy", "native-resume"], "refused"),
    ("codex_explicit_transcript", [CODEX_VSCODE],
     ["switch", "codex", "--strategy", "transcript"], "transcript"),
    ("grok_explicit_transcript", [GROK_PLAIN],
     ["switch", "grok", "--strategy", "transcript"], "transcript"),
    ("claude_explicit_transcript", [CLAUDE_PLAIN],
     ["switch", "claude", "--strategy", "transcript"], "refused"),
    ("dsh_explicit_transcript", [CODEX_VSCODE],
     ["continue", "c-vs", "--to", "dsh", "--strategy", "transcript"], "refused"),
    ("codex_mode_transcript", [CODEX_VSCODE],
     ["switch", "codex", "--mode", "transcript"], "transcript"),
    ("codex_delta_no_checkpoint", [CODEX_VSCODE],
     ["switch", "codex", "--delta"], "bundle"),
    ("codex_delta_resumable", [CODEX_CLI],
     ["switch", "codex", "--delta"], "bundle"),
    # A retained Codex row keeps its historical can_resume=1 / resume_cmd.
    # It must not be native-resumed: the provider has nothing to resume.
    ("codex_stale_resume_source_missing", [CLAUDE_PLAIN, CODEX_CLI],
     ["switch", "codex"], "bundle"),
    ("all_members_source_missing", [CODEX_CLI], ["switch", "codex"], "refused"),
    ("codex_old_row_vscode_claims_resume", [CLAUDE_PLAIN, OLD_VSCODE_ROW],
     ["switch", "codex"], "bundle"),
    ("codex_old_tui_row_labelled_not_resumable", [CLAUDE_PLAIN, OLD_TUI_ROW],
     ["switch", "codex"], "native-resume"),
]

SOURCE_MISSING_CASES = {"codex_stale_resume_source_missing",
                        "all_members_source_missing"}


@pytest.mark.parametrize("case,members,command,expected", CASES,
                         ids=[c[0] for c in CASES])
def test_c2_plan_and_execution_choose_the_same_action(
        case, members, command, expected, tmp_path, monkeypatch, capsys):
    missing = ("c-cli",) if case in SOURCE_MISSING_CASES else ()
    spy = WriteSpy(monkeypatch)

    # Preview and execution each get a fresh world: execution mutates state.
    pdb, ptid, phome = _world(tmp_path / case / "plan", members,
                              source_missing=missing)
    _home(monkeypatch, phome)
    prc, plan = _run_json(_argv(pdb, ptid, command, plan=True), capsys)
    assert prc == (1 if expected == "refused" else 0), plan

    edb, etid, ehome = _world(tmp_path / case / "exec", members,
                              source_missing=missing)
    _home(monkeypatch, ehome)
    erc, result = _run_json(_argv(edb, etid, command, plan=False), capsys)

    assert plan["effective_action"] == expected, plan
    # The one contract: same request, same action, on every surface.
    assert result["effective_action"] == expected, result
    assert result["action"] == expected, result
    assert plan["effective_context_mode"] == result["effective_context_mode"]

    # -- side effects: what the plan promised is what happened ---------------
    assert plan["provider_write"] == result["provider_write"], (plan, result)
    assert plan["pending_attach_would_be_written"] == result["pending_recorded"]
    assert len(spy.calls) == (1 if plan["provider_write"] else 0)
    for _target, written in spy.calls:
        assert Path(written["path"]).is_file()

    if expected != "refused":
        assert plan["launch_supported"] == result["launch_supported"], (plan, result)
    elif expected == "bundle":
        # A target without a launch path is reported as such on both sides.
        assert plan["launch_argv_preview"] == [] and result["argv"] is None
        if plan["launch_supported"]:
            # Same executable, same prompt; the output path is chosen at
            # execution.
            assert plan["launch_argv_preview"][0] == result["argv"][0], (plan, result)
            assert plan["launch_argv_preview"][1].startswith(CONTINUATION_INSTRUCTION)
            assert result["argv"][1].startswith(CONTINUATION_INSTRUCTION)
    elif expected == "transcript":
        # The preview names the transport; the fresh session id is minted at
        # execution, so only the executable can be compared.
        assert plan["launch_argv_preview"] == ["<transcript-writer>", result["target"]]
        assert result["argv"][0] == result["target"]
    elif expected == "native-resume":
        assert tuple(plan["launch_argv_preview"]) == tuple(result["argv"])


def test_c2_no_launcher_plan_and_execution_agree(tmp_path, monkeypatch,
                                                 capsys):
    """With no verified launcher and no installed hook, the planner must not
    promise a launch the executor cannot perform.  The bundle and pending row
    are still prepared; the honest exit code is 1."""
    from voyager import target_delivery as td

    def _no_launchers():
        monkeypatch.setattr(td, "find_launcher", lambda profile: None)
        monkeypatch.setattr(td.shutil, "which", lambda name, *a, **k: None)

    pdb, ptid, phome = _world(tmp_path / "nolaunch" / "plan", [CODEX_VSCODE])
    _home(monkeypatch, phome)
    _no_launchers()
    prc, plan = _run_json(_argv(pdb, ptid, ["switch", "codex"], plan=True), capsys)
    assert prc == 0, plan
    assert plan["effective_action"] == "bundle"
    assert plan["launch_supported"] is False
    assert plan["launch_argv_preview"] == []

    edb, etid, ehome = _world(tmp_path / "nolaunch" / "exec", [CODEX_VSCODE])
    _home(monkeypatch, ehome)
    _no_launchers()
    erc, result = _run_json(_argv(edb, etid, ["switch", "codex"], plan=False),
                            capsys)
    assert erc == 1, result
    assert result["effective_action"] == "bundle"
    assert result["launch_supported"] is False
    assert result["argv"] is None
    assert result["delivery_strategy"] == "hook_requires_install"
    assert Path(result["context_path"]).is_file()
    assert result["pending_recorded"] is True



def test_c3_a_refused_transcript_has_nothing_to_launch(tmp_path, monkeypatch,
                                                       capsys):
    """The launch preview used to show `<transcript-writer> dsh` for a target
    that has no writer: a launch path execution can never take."""
    db, tid, _ = _world(tmp_path / "w", [CODEX_VSCODE])
    _home(monkeypatch, tmp_path / "w" / "home")
    rc, plan = _run_json(["--db", db, "continue", "c-vs", "--to", "dsh",
                          "--strategy", "transcript", "--plan", "--json"], capsys)

    assert rc == 1
    assert plan["effective_action"] == "refused"
    assert plan["refusal_reason"] == "transcript_unavailable"
    assert plan["launch_supported"] is False
    assert plan["launch_argv_preview"] == []
    assert plan["provider_write"] is False


def test_c4_mcp_engine_path_agrees_with_the_plan(tmp_path, monkeypatch):
    """`voyager_switch` calls the engine directly for any target, not just the
    prompt-launchable ones; it must report the action the plan reports."""
    from voyager.continuity import handoff_thread
    from voyager.planner import PlanRequest, plan_continuation

    for target in ("dsh", "antigravity", "zcode", "codex", "claude", "grok"):
        db, tid, home = _world(tmp_path / target, [CODEX_VSCODE])
        _home(monkeypatch, home)
        store = Store(db)
        for requested in ("auto", "transcript", "bundle", "native-resume"):
            plan = plan_continuation(store, PlanRequest(
                target_provider=target, thread_id=tid, requested_action=requested,
                requested_context_mode="full", preview=True, launch=False))
            res = handoff_thread(store, thread=tid, target=target,
                                 requested_action=requested)
            assert plan.effective_action == res["effective_action"], (
                target, requested, plan.as_dict(), res)
            assert plan.provider_write == res["provider_write"], (target, requested)
        store.close()


def test_c5_failed_transcript_write_is_a_value_and_leaves_no_lease(
        tmp_path, monkeypatch, capsys):
    """The writer's gates raise. The engine used to let that escape with the
    lease still held, and a file the round-trip gate had just rejected."""
    import voyager.writers as writers
    db, tid, home = _world(tmp_path / "w", [CODEX_VSCODE])
    _home(monkeypatch, home)
    store = Store(db)
    monkeypatch.setattr(writers, "_round_trip_check",
                        lambda *a, **kw: (_ for _ in ()).throw(
                            RuntimeError("schema drift: injected")))

    from voyager.continuity import handoff_thread
    res = handoff_thread(store, thread=tid, target="codex",
                         requested_action="transcript")

    assert res["action"] == "error"
    assert res["error_code"] == "TRANSCRIPT_WRITE_FAILED"
    assert "schema drift" in res["error"]
    assert res["provider_write"] is False
    assert store.thread_lease_get(tid) is None, "a failed write must not dangle the lease"
    # nothing Voyager just wrote is left behind in the provider's directory
    assert not list((home / ".codex").rglob("*_voyager.jsonl"))
    store.close()


# ===========================================================================
# #2  Verification bookkeeping is fail-safe
# ===========================================================================

import importlib  # noqa: E402
import io          # noqa: E402
import sqlite3     # noqa: E402
import sys         # noqa: E402

import voyager.verification_harness as harness  # noqa: E402
from voyager.verification_harness import (  # noqa: E402
    CONTEXT_EMITTED,
    HOOK_TRIGGERED,
    LIVE_VERIFIED,
    UNIT_VERIFIED,
    begin_hook,
    new_correlation_id,
    observed_state,
)

#: The lone surrogate behind 264 real `handler_crash` lines on one workspace.
#: A path like this reaches the hook when a non-ASCII directory name is
#: decoded with the wrong code page; strict UTF-8 cannot encode it.
SURROGATE_CWD = "E:/code/12345678\udc8d"
BAD_PATHS = [
    SURROGATE_CWD,
    "E:/code/\ud800",       # lone high surrogate
    "E:/code/\ud83d",       # first half of an emoji, unpaired
    "E:/\u4e2d\u6587 \udcff",  # valid CJK plus one escaped byte
    12345,                  # a malformed payload: not even a string
    "",
    None,
]


def _evidence_db(tmp_path, monkeypatch):
    """An existing index for the evidence to land in. The harness only writes
    into an index that already exists; it never creates one."""
    db = tmp_path / "hook.db"
    Store(db).close()
    monkeypatch.setenv("VOYAGER_DB", str(db))
    return db


def _events(db):
    """(event_type, native_session_id, payload) in observation order. An index
    that never recorded a fact has no evidence table at all."""
    con = sqlite3.connect(str(db))
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                           "AND name='verification_events'").fetchone():
            return []
        return [(r[0], r[1], r[2]) for r in con.execute(
            "SELECT event_type, native_session_id, payload_json "
            "FROM verification_events ORDER BY observed_at, event_id")]
    finally:
        con.close()


def _observed(db, provider):
    """The state the evidence proves, through the harness's own derivation."""
    con = sqlite3.connect(str(db))
    con.row_factory = sqlite3.Row
    try:
        return observed_state(con, provider)["observed_state"]
    finally:
        con.close()


@pytest.mark.parametrize("cwd", BAD_PATHS,
                         ids=["dc8d", "high", "half-emoji", "mixed", "int",
                              "empty", "none"])
def test_h1_begin_hook_never_raises_on_a_bad_path(tmp_path, monkeypatch, cwd):
    db = _evidence_db(tmp_path, monkeypatch)
    cid = begin_hook("antigravity", cwd=cwd, native_session_id="conv\udc8d")
    assert cid is None or cid.startswith("vc_")


def test_h2_the_hook_fired_fact_survives_a_surrogate_path(tmp_path, monkeypatch):
    """Not crashing is not enough: the HOOK_TRIGGERED fact used to be dropped
    silently right after, because the payload could not be stored either."""
    db = _evidence_db(tmp_path, monkeypatch)
    cid = begin_hook("antigravity", cwd=SURROGATE_CWD, native_session_id="conv-1")
    assert cid
    rows = _events(db)
    assert [r[0] for r in rows] == [HOOK_TRIGGERED]
    assert json.loads(rows[0][2])["cwd"] == SURROGATE_CWD


def test_h3_a_surrogate_session_id_is_recorded_not_dropped(tmp_path, monkeypatch):
    db = _evidence_db(tmp_path, monkeypatch)
    cid = begin_hook("antigravity", cwd=SURROGATE_CWD)
    assert harness.record_event(
        "antigravity", CONTEXT_EMITTED, cid,
        native_session_id="conv\udc8d") is not None
    assert [r[0] for r in _events(db)] == [HOOK_TRIGGERED, CONTEXT_EMITTED]


def test_h4_the_evidence_store_failing_does_not_block_the_hook(
        tmp_path, monkeypatch):
    """`record_event` itself raising (locked database, full disk) must not
    stop the handler before the continuity core runs."""
    repo = tmp_path / "repo"
    repo.mkdir()
    store = Store(_evidence_db(tmp_path, monkeypatch))
    _seed_thread(store, tmp_path, repo, "antigravity")

    def boom(*a, **kw):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(harness, "record_event", boom)
    result = _fire("antigravity", cwd=str(repo), store=store, stdin='{"invocationNum": 0}',
                   monkeypatch=monkeypatch)
    assert result["status"] == "context_ready", result
    code, text = _emit("antigravity", result, monkeypatch)
    assert code == 0 and json.loads(text)["injectSteps"]
    store.close()


HANDLER_FILES = {
    "codex": ("codex_session_start", "handle_codex_session_start"),
    "claude": ("claude_session_start", "handle_claude_session_start"),
    "zcode": ("zcode_session_start", "handle_zcode_session_start"),
    "cursor": ("cursor_session_start", "handle_cursor_session_start"),
    "kiro": ("kiro_session_start", "handle_kiro_session_start"),
    "antigravity": ("antigravity_session_start",
                    "handle_antigravity_pre_invocation"),
    "grok": ("grok_native", "session_start"),
}
STDIN = {
    "antigravity": '{"conversationId": "c-1", "invocationNum": 0}',
    "kiro": '{"sessionId": "k-1"}',
}
STDIN_DEFAULT = '{"session_id": "s-1"}'


def _fire(name, *, cwd, store, stdin, monkeypatch):
    """Run one handler the way its `main()` does. `stdin=None` leaves the
    stream the test installed in place, so the handler reads it itself."""
    module, func = HANDLER_FILES[name]
    mod = importlib.import_module("voyager.integrations." + module)
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    if name == "claude":
        return mod.handle_claude_session_start(cwd=cwd)
    if name == "grok":
        return mod.session_start(session_id="g-1", cwd=cwd, store=store, env={})
    return getattr(mod, func)(cwd=cwd, store=store, stdin_raw=stdin)


def _emit(name, result, monkeypatch):
    module, _func = HANDLER_FILES[name]
    mod = importlib.import_module("voyager.integrations." + module)
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    emit = mod.emit_claude_hook_output if name == "claude" else mod.emit
    return emit(result), out.getvalue()


def _seed_thread(store, tmp_path, repo, provider):
    """One active WorkThread for `repo` with one member of `provider`."""
    repo = str(repo)
    tid = store.thread_create(repo_root=repo, title="r30.1 %s" % provider,
                              goal="keep going")
    src = tmp_path / "seed.jsonl"
    src.write_text("{}", encoding="utf-8")
    sid = "%s:seed" % provider
    store.replace_session(
        new_session(id=sid, provider=provider, native_session_id="seed",
                    title="seeded", started_at=1.0, updated_at=2.0,
                    repo_root=repo, cwd=repo),
        [new_event(sid=sid, seq=1, kind="user", ts=1.0, content="r30.1 hook turn"),
         new_event(sid=sid, seq=2, kind="assistant", ts=2.0, content="state")],
        provider, src)
    store.thread_attach(tid, sid)
    return tid


@pytest.mark.parametrize("name", sorted(HANDLER_FILES))
@pytest.mark.parametrize("cwd", [SURROGATE_CWD, "E:/code/\ud800"],
                         ids=["dc8d", "high"])
def test_h5_no_handler_is_disabled_by_a_bad_path(name, cwd, tmp_path,
                                                 monkeypatch):
    """Every handler opens its evidence chain the same way. The bookkeeping
    crash reached `main()` as `handler_crash` and returned 0 with no output,
    so the injection logic never ran.

    A path no codec will take is answered by the handler's own status, and the
    fact that the hook fired is still recorded for it."""
    db = _evidence_db(tmp_path, monkeypatch)
    store = Store(db)
    result = _fire(name, cwd=cwd, store=store, stdin=STDIN.get(name, STDIN_DEFAULT),
                   monkeypatch=monkeypatch)
    store.close()
    assert isinstance(result, dict) and result.get("status"), result
    assert HOOK_TRIGGERED in [r[0] for r in _events(db)], _events(db)


#: A directory name whose UTF-8 bytes, read back through the cp936 code page
#: of a Chinese Windows install, leave lone surrogates: the crash signature.
CJK_DIR = "a何禹壕资料"


def _mangled(payload) -> str:
    """The payload text exactly as Python would read it from a cp936 stdin."""
    text = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    mangled = text.decode("cp936", "surrogateescape")
    assert any("\udc80" <= ch <= "\udcff" for ch in mangled), "fixture lost its surrogate"
    return mangled


def _cp936_stdin(payload, monkeypatch):
    """A stdin stream exactly as Python builds it on a cp936 machine.

    The host writes UTF-8; the pipe is decoded with the ANSI code page and
    `surrogateescape`. The handler then reads the same *bytes* the real one
    would, so the test exercises `_read_stdin()` rather than a pre-decoded
    string.
    """
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    mangled = raw.decode("cp936", "surrogateescape")
    assert any("\udc80" <= ch <= "\udcff" for ch in mangled), "fixture lost its surrogate"
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(
        io.BytesIO(raw), encoding="cp936", errors="surrogateescape"))
    return mangled


def test_h6_payload_repair_is_exact_and_conservative():
    from voyager.integrations.hook_payload import repair_decoding

    payload = {"cwd": "E:/%s/0壁纸" % CJK_DIR, "workspace_roots": ["E:/解图"]}
    assert json.loads(repair_decoding(_mangled(payload), "cp936")) == payload

    # Anything without an escaped byte is returned untouched, whatever it is.
    for text in ('{"cwd": "E:/plain"}', '{"cwd": "E:/中文"}', "", "not json"):
        assert repair_decoding(text, "cp936") is text
    # Recovered bytes that are not UTF-8 are left alone rather than guessed.
    broken = "E:/x\udcff"
    assert repair_decoding(broken, "utf-8") == broken


@pytest.mark.parametrize("name", ["antigravity", "codex", "zcode", "cursor",
                                  "claude"])
def test_h7_a_non_ascii_workspace_gets_its_context(name, tmp_path, monkeypatch):
    """The workspace behind the 264 crashes. The hook payload arrives decoded
    with the wrong code page; the handler must still find its WorkThread and
    emit, and the evidence for that run must be recorded."""
    repo = tmp_path / CJK_DIR / "0壁纸"
    repo.mkdir(parents=True)
    if name == "claude":
        # this handler opens the index itself
        from voyager import store as store_mod
        db = store_mod.default_db_path()
        monkeypatch.setenv("VOYAGER_DB", str(db))
    else:
        db = _evidence_db(tmp_path, monkeypatch)
    monkeypatch.setenv("VOYAGER_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("VOYAGER_CONTEXT_DIR", str(tmp_path / "spill"))
    store = Store(db)
    _seed_thread(store, tmp_path, repo, name)
    # the path exactly as the WorkThread stores it
    path = str(repo)
    field = {"antigravity": "workspacePaths", "cursor": "workspace_roots"}.get(
        name, "cwd")
    payload = {field: [path] if field.endswith("s") else path}
    store.close()
    _cp936_stdin(payload, monkeypatch)

    store = Store(db)
    result = _fire(name, cwd=None, store=store, stdin=None, monkeypatch=monkeypatch)
    store.close()
    assert result["status"] == "context_ready", result
    # the thread that was found is the one at the real, un-mangled path
    assert Path(result["thread"]["repo"]) == repo, result["thread"]

    code, text = _emit(name, result, monkeypatch)
    assert code == 0 and text
    assert CONTEXT_EMITTED in [r[0] for r in _events(db)], _events(db)


# ===========================================================================
# #3  Context emission goes through the canonical evidence writer
# ===========================================================================

STDOUT_PROVIDERS = ["antigravity", "cursor", "kiro", "codex", "zcode"]


def _ready(tmp_path, monkeypatch, name):
    repo = tmp_path / "repo"
    repo.mkdir()
    db = _evidence_db(tmp_path, monkeypatch)
    monkeypatch.setenv("VOYAGER_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("VOYAGER_CONTEXT_DIR", str(tmp_path / "spill"))
    store = Store(db)
    _seed_thread(store, tmp_path, repo, name)
    result = _fire(name, cwd=str(repo), store=store,
                   stdin=STDIN.get(name, STDIN_DEFAULT), monkeypatch=monkeypatch)
    store.close()
    return db, result


@pytest.mark.parametrize("name", STDOUT_PROVIDERS)
def test_e1_emission_is_recorded_through_the_canonical_writer(name, tmp_path,
                                                              monkeypatch):
    db, result = _ready(tmp_path, monkeypatch, name)
    assert result["status"] == "context_ready", result

    # A compiled context proves nothing live on its own.
    before = _observed(db, name)
    assert before in (None, UNIT_VERIFIED), before

    code, text = _emit(name, result, monkeypatch)
    assert code == 0 and text
    rows = _events(db)
    assert CONTEXT_EMITTED in [r[0] for r in rows], rows
    emitted = [json.loads(r[2]) for r in rows if r[0] == CONTEXT_EMITTED]
    assert all(e["bytes"] > 0 for e in emitted)
    assert _observed(db, name) == LIVE_VERIFIED


class _BrokenStdout(io.StringIO):
    def write(self, _s):
        raise OSError("broken pipe")


@pytest.mark.parametrize("name", STDOUT_PROVIDERS)
def test_e2_a_failed_write_records_no_emission(name, tmp_path, monkeypatch):
    db, result = _ready(tmp_path, monkeypatch, name)
    assert result["status"] == "context_ready", result
    module, _func = HANDLER_FILES[name]
    mod = importlib.import_module("voyager.integrations." + module)
    monkeypatch.setattr(sys, "stdout", _BrokenStdout())

    assert mod.emit(result) == 0
    assert CONTEXT_EMITTED not in [r[0] for r in _events(db)]
    assert _observed(db, name) != LIVE_VERIFIED


@pytest.mark.parametrize("name", ["antigravity", "cursor", "kiro"])
def test_e3_nothing_emitted_records_nothing(name, tmp_path, monkeypatch):
    db = _evidence_db(tmp_path, monkeypatch)
    module, _func = HANDLER_FILES[name]
    mod = importlib.import_module("voyager.integrations." + module)
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    assert mod.emit({"status": "no_thread"}) == 0
    assert mod.emit({"status": "context_ready", "context": ""}) == 0
    assert _events(db) == []


def test_e4_claude_emission_is_recorded_through_the_canonical_writer(
        tmp_path, monkeypatch):
    """Claude's emitter has its own protocol; the evidence contract is the same.

    The audit found its correlation id was stored on a non-dict result, so
    ``CONTEXT_EMITTED`` was never recorded even when Claude received context.
    """
    from voyager import store as store_mod

    repo = tmp_path / "repo"
    repo.mkdir()
    db = store_mod.default_db_path()
    Store(db).close()
    monkeypatch.setenv("VOYAGER_DB", str(db))
    monkeypatch.setenv("VOYAGER_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("VOYAGER_CONTEXT_DIR", str(tmp_path / "spill"))
    store = Store(db)
    _seed_thread(store, tmp_path, repo, "claude")
    store.close()
    result = _fire("claude", cwd=str(repo), store=Store(db),
                   stdin=STDIN_DEFAULT, monkeypatch=monkeypatch)
    assert result["status"] == "context_ready", result
    assert _observed(db, "claude") in (None, UNIT_VERIFIED)

    code, text = _emit("claude", result, monkeypatch)
    assert code == 0 and text
    emitted = [json.loads(r[2]) for r in _events(db)
               if r[0] == CONTEXT_EMITTED]
    assert emitted and all(e["bytes"] > 0 for e in emitted)
    assert _observed(db, "claude") == LIVE_VERIFIED
