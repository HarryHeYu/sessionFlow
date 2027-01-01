"""R43 Desktop Integration Closure — deterministic acceptance suite.

All state is synthetic and lives under ``tmp_path``: isolated HOME, isolated
SQLite index, synthetic provider history and a Mock Host that inspects the
protocol stdout.  No real Codex / Antigravity / WorkBuddy process or model is
launched, so ``host_consumption`` is always
``NOT VERIFIED — REAL PROVIDER EXECUTION PROHIBITED``.

Covers:
* C2 Codex Desktop: shared-directory bind guard, two projects on one parent,
  projectless chat path reconstruction, thread ambiguity, eight-state
  ``diagnose()``, install/remove idempotency, on-demand MCP fallback wording.
* C3 Antigravity: legacy ``PreInvocation`` compatibility, non-duplicating
  install/verify/remove, First Full / Delta / unchanged / no-thread / ambiguous
  / Unicode-surrogate, and frontier advancement strictly after ``emit()``.
* C4 WorkBuddy Desktop: reversible MCP + Skill config, idempotency,
  user-config preservation, malformed-config diagnosis, MCP-assisted new
  session reassociation, and CLI round trip.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import time
from pathlib import Path

import pytest

from voyager import project_identity as pid
from voyager import receiver_state as rs
from voyager.cli import main
from voyager.integrations.antigravity import AntigravityIntegration, LEGACY_HOOK_NAME
from voyager.integrations.antigravity_session_start import (
    emit, handle_antigravity_pre_invocation)
from voyager.integrations.codex import MANAGED_BLOCK, CodexIntegration
from voyager.integrations.workbuddy import (
    HOST_CONSUMPTION, MANAGED_BEGIN, MANAGED_END, WorkBuddyIntegration)
from voyager.mcp_server import voyager_context, voyager_thread_attach
from voyager.skill import check_integration_status, install_integration, uninstall_integration
from voyager.startup import startup_continuity
from voyager.store import Store

NOT_VERIFIED = "NOT VERIFIED — REAL PROVIDER EXECUTION PROHIBITED"


@pytest.fixture()
def r43(tmp_path, monkeypatch):
    """Isolated HOME / DB / config roots plus two synthetic projects."""
    home = tmp_path / "home"
    appdata = tmp_path / "appdata"
    localappdata = tmp_path / "localappdata"
    logs = tmp_path / "logs"
    tmp = tmp_path / "tmp"
    for p in (home, appdata, localappdata, logs, tmp):
        p.mkdir(parents=True, exist_ok=True)

    db = tmp_path / "voyager.db"
    config_dir = home / ".workbuddy-ai"
    config_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setenv("LOCALAPPDATA", str(localappdata))
    monkeypatch.setenv("TMP", str(tmp))
    monkeypatch.setenv("TEMP", str(tmp))
    monkeypatch.setenv("VOYAGER_HOME", str(tmp_path / "voyager-home"))
    monkeypatch.setenv("VOYAGER_DB", str(db))
    monkeypatch.setenv("VOYAGER_LOG_DIR", str(logs))
    monkeypatch.setenv("VOYAGER_CONTEXT_DIR", str(tmp_path / "context"))
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")
    monkeypatch.setenv("WORKBUDDY_CONFIG_DIR", str(config_dir))
    monkeypatch.delenv("CODEBUDDY_CONFIG_DIR", raising=False)
    monkeypatch.delenv("VOYAGER_PYTHON", raising=False)

    alpha = tmp_path / "projects" / "alpha"
    beta = tmp_path / "projects" / "beta"
    shared_parent = tmp_path / "projects"
    for p in (alpha, beta, shared_parent):
        p.mkdir(parents=True, exist_ok=True)

    # Codex Desktop simulated cwd shapes.
    chatgpt_projects = home / ".codex" / ".chatgpt-projects"
    g_alpha = chatgpt_projects / "g-p-alpha"
    g_beta = chatgpt_projects / "g-p-beta"
    for p in (g_alpha, g_beta):
        p.mkdir(parents=True, exist_ok=True)
    projectless_root = tmp_path / "codex-workspace"
    chat_1 = projectless_root / "2026-12-29" / "chat-1"
    chat_2 = projectless_root / "2026-12-29" / "chat-2"
    for p in (chat_1, chat_2):
        p.mkdir(parents=True, exist_ok=True)
    (home / ".codex").mkdir(parents=True, exist_ok=True)
    (home / ".codex" / "config.toml").write_text(
        '[desktop]\nprojectlessWorkspaceRoot = "%s"\n'
        % str(projectless_root).replace("\\", "/"),
        encoding="utf-8")

    import voyager.store as store_mod
    from voyager.verification_harness import ensure_schema
    monkeypatch.setattr(store_mod, "default_db_path", lambda: db)

    s = Store(db)
    pid.init_project_schema(s)
    ensure_schema(s.con)
    pid.set_global_auto_thread(s, True)

    t_alpha = s.thread_create(repo_root=str(alpha).replace("\\", "/"),
                              title="alpha-task", goal="ALPHA_SECRET goal")
    t_beta = s.thread_create(repo_root=str(beta).replace("\\", "/"),
                             title="beta-task", goal="BETA_SECRET goal")
    _seed_session(s, tmp_path, "claude", "alpha-1", "ALPHA_SECRET",
                  str(alpha).replace("\\", "/"))
    _seed_session(s, tmp_path, "claude", "beta-1", "BETA_SECRET",
                  str(beta).replace("\\", "/"))
    s.thread_attach(t_alpha, "claude:alpha-1")
    s.thread_attach(t_beta, "claude:beta-1")
    pid.bind_project(s, str(g_alpha), thread_id=t_alpha)
    pid.bind_project(s, str(g_beta), thread_id=t_beta)
    pid.bind_project(s, str(chat_1), thread_id=t_alpha)
    s.close()

    return {
        "root": tmp_path, "home": home, "db": db, "config_dir": config_dir,
        "alpha": alpha, "beta": beta, "parent": shared_parent,
        "g_alpha": g_alpha, "g_beta": g_beta,
        "projectless_root": projectless_root, "chat_1": chat_1, "chat_2": chat_2,
        "t_alpha": t_alpha, "t_beta": t_beta,
        "alpha_repo": str(alpha).replace("\\", "/"),
        "beta_repo": str(beta).replace("\\", "/"),
    }


def _seed_session(s: Store, root: Path, provider: str, native: str,
                  tag: str, repo: str, start: int = 0, count: int = 3,
                  ts_base: float | None = None) -> str:
    sid = "%s:%s" % (provider, native)
    src = root / ("synthetic-%s-%s-%d.jsonl" % (provider, native, start))
    src.write_text("{}\n", encoding="utf-8")
    t0 = ts_base if ts_base is not None else (1757000000.0 + start * 100)
    evs = [{"sid": sid, "ts": t0 + i, "seq": start + i, "kind": "user",
            "role": "user", "content": "%s-ev-%03d payload body" % (tag, i + 1)}
           for i in range(count)]
    s.replace_session(
        {"id": sid, "provider": provider, "native_session_id": native,
         "title": tag, "started_at": t0, "updated_at": t0 + max(count, 1),
         "cwd": repo, "repo_root": repo, "message_count": count,
         "tool_count": 0, "can_resume": False, "can_fork": False,
         "resume_cmd": None, "metadata": {}, "raw_metadata": {}},
        evs, provider, src)
    return sid


def _mock_host_stdout(fn, *args, **kwargs):
    """Run a hook/protocol function and capture stdout as a Mock Host would."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = fn(*args, **kwargs)
    return rc, buf.getvalue()


# ---------------------------------------------------------------------------
# C2 — Codex Desktop
# ---------------------------------------------------------------------------

def test_codex_c2_bind_guard_rejects_shared_dirs_and_allows_leaves(r43):
    home = r43["home"]
    shared = [
        str(home / ".codex"),
        str(home / ".CODEX"),  # case-insensitive normalization
        str(home / ".codex" / ".chatgpt-projects"),
        str(r43["projectless_root"]),
        str(r43["projectless_root"].parent),  # ancestor of shared workspace root
        str(Path(str(r43["parent"]).split(os.sep)[0] + os.sep)),
    ]
    for path in shared:
        with pytest.raises(ValueError, match="shared_provider_directory"):
            pid.validate_bindable_path(path, home=home)

    for leaf in (r43["g_alpha"], r43["g_beta"], r43["chat_1"], r43["chat_2"]):
        pid.validate_bindable_path(str(leaf), home=home)

    s = Store(r43["db"])
    before = s.q("SELECT COUNT(*) FROM project_aliases WHERE active=1")[0][0]
    with pytest.raises(ValueError, match="shared_provider_directory"):
        pid.bind_project(s, str(home / ".codex"), thread_id=r43["t_alpha"])
    after = s.q("SELECT COUNT(*) FROM project_aliases WHERE active=1")[0][0]
    assert before == after, "rejected shared bind must not mutate aliases"
    s.close()


def test_codex_c2_two_projects_on_shared_parent_do_not_leak_context(r43):
    # Two ChatGPT Projects under one .chatgpt-projects directory, bound to
    # distinct WorkThreads.  Each cwd must resolve only its own project.
    a = startup_continuity("codex", cwd=str(r43["g_alpha"]),
                           native_session_id="codex-desktop-a")
    b = startup_continuity("codex", cwd=str(r43["g_beta"]),
                           native_session_id="codex-desktop-b")
    assert a.continuity_available and b.continuity_available
    assert a.thread_id == r43["t_alpha"] and b.thread_id == r43["t_beta"]
    assert "ALPHA_SECRET" in a.context and "BETA_SECRET" not in a.context
    assert "BETA_SECRET" in b.context and "ALPHA_SECRET" not in b.context

    # The shared parent itself has no binding.
    parent_diag = CodexIntegration(home=r43["home"]).diagnose(
        cwd=str(r43["parent"]), db_path=r43["db"])
    assert parent_diag["project_bound"] is False
    assert parent_diag["first_gap"] in ("project_unbound", "hook_not_installed")


def test_codex_c2_projectless_reconstruction_and_ambiguity(r43):
    ci = CodexIntegration(home=r43["home"])
    ci.install()
    # Reconstructed path (same chat leaf) keeps its binding.
    d1 = ci.diagnose(cwd=str(r43["chat_1"]), db_path=r43["db"])
    assert d1["project_bound"] is True
    assert d1["thread_id"] == r43["t_alpha"]
    # A brand-new projectless chat under the shared root is NOT bound.
    d2 = ci.diagnose(cwd=str(r43["chat_2"]), db_path=r43["db"])
    assert d2["project_bound"] is False
    assert d2["first_gap"] == "project_unbound"

    # Two active threads in one project without a thread pin -> ambiguity
    # must be refused, never guessed.
    s = Store(r43["db"])
    extra = s.thread_create(repo_root=r43["alpha_repo"], title="alpha-second")
    s.thread_attach(extra, "claude:alpha-1")
    pid.bind_project(s, str(r43["g_alpha"]),
                     project_id=d1["project_id"])
    s.close()
    d3 = ci.diagnose(cwd=str(r43["g_alpha"]), db_path=r43["db"])
    assert d3["active_thread"] == "ambiguous"
    assert d3["first_gap"] == "ambiguous_threads"
    amb = startup_continuity("codex", cwd=str(r43["g_alpha"]),
                             native_session_id="codex-desktop-amb")
    assert not amb.continuity_available or amb.thread_id is None


def test_codex_c2_diagnose_eight_states_and_install_idempotency(r43):
    ci = CodexIntegration(home=r43["home"])
    d0 = ci.diagnose(cwd=str(r43["g_alpha"]), db_path=r43["db"])
    assert d0["hook_installed"] is False
    assert d0["first_gap"] == "hook_not_installed"
    assert d0["host_consumption"] == NOT_VERIFIED

    r1 = ci.install()
    r2 = ci.install()
    assert r1["status"] == "installed"
    assert r2["status"] in ("already_installed", "installed")
    assert ci.install()["status"] == r2["status"]  # idempotent

    d = ci.diagnose(cwd=str(r43["g_alpha"]), db_path=r43["db"])
    assert d["hook_installed"] is True
    assert d["agents_md_managed_block"] is True
    assert d["project_bound"] is True
    assert d["continuity_authorized"] is True
    assert d["active_thread"] == "single"
    assert d["thread_id"] == r43["t_alpha"]
    assert d["context_generated"] is False
    assert d["context_emitted"] is False
    assert d["host_consumption"] == NOT_VERIFIED
    assert d["first_gap"] is not None
    assert "voyager project bind" in d["next_action"] or d["next_action"]

    ci.remove()
    assert ci.diagnose(cwd=str(r43["g_alpha"]),
                       db_path=r43["db"])["hook_installed"] is False


def test_codex_c2_mcp_fallback_is_on_demand_only(r43):
    assert "voyager_context(cwd=<当前工作目录>)" in MANAGED_BLOCK
    assert "[L0 Thread State]" in MANAGED_BLOCK
    assert "voyager_startup" not in MANAGED_BLOCK
    # Mock Host: no [L0 Thread State] -> one on-demand MCP context fetch.
    ctx = voyager_context(cwd=str(r43["g_alpha"]))
    assert "ALPHA_SECRET" in ctx and "BETA_SECRET" not in ctx
    # R43.1/C4: [L0 Thread State] is a model hint, not a reliable delivery ACK;
    # explicit history requests still work, and no unconditional first-turn query.
    assert "不是可靠的宿主交付确认" in MANAGED_BLOCK
    assert "用户明确要求检索历史" in MANAGED_BLOCK
    assert "缺失标记不恢复无条件首轮重复查询" in MANAGED_BLOCK


# ---------------------------------------------------------------------------
# C3 — Antigravity
# ---------------------------------------------------------------------------

def test_antigravity_c3_legacy_verify_install_remove_preserves_user_hooks(r43):
    settings = r43["home"] / ".gemini" / "config" / "hooks.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    legacy_cmd = '"python" "C:/voyager/voyager/integrations/antigravity_session_start.py"'
    cfg = {
        "user-other-hook": {"PreInvocation": [{"type": "command",
                                               "command": "echo keep-me"}]},
        LEGACY_HOOK_NAME: {"PreInvocation": [{"type": "command",
                                              "command": legacy_cmd}]},
    }
    settings.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    ag = AntigravityIntegration(home=r43["home"])

    v = ag.verify()
    assert v["verified"] is True
    assert v["strategy"] == "NATIVE_PREINVOCATION_HOOK"
    assert v["checks"]["legacy_preinvocation_shape"] is True
    assert v["checks"]["duplicate_voyager_registration"] is False

    ri = ag.install()
    assert ri["status"] == "already_installed_legacy"
    assert json.loads(settings.read_text(encoding="utf-8")) == cfg

    rm = ag.install(force=True)
    assert rm["status"] == "installed"
    after = json.loads(settings.read_text(encoding="utf-8"))
    assert LEGACY_HOOK_NAME not in after
    assert "voyager" in after and "PreInvocation" in after["voyager"]
    assert "SessionStart" in after["voyager"]
    assert after["user-other-hook"] == cfg["user-other-hook"]
    assert ag.verify()["checks"]["duplicate_voyager_registration"] is False

    rr = ag.remove()
    assert rr["removed"] == 1
    final = json.loads(settings.read_text(encoding="utf-8"))
    assert "voyager" not in final and LEGACY_HOOK_NAME not in final
    assert final["user-other-hook"] == cfg["user-other-hook"]


def test_antigravity_c3_duplicate_registration_is_removed(r43):
    settings = r43["home"] / ".gemini" / "config" / "hooks.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    ag = AntigravityIntegration(home=r43["home"])
    cmd = ag.hook_command()
    cfg = {
        LEGACY_HOOK_NAME: {"PreInvocation": [{"type": "command", "command": cmd}]},
        "voyager": {"SessionStart": [{"type": "command", "command": cmd}],
                    "PreInvocation": [{"type": "command", "command": cmd}]},
    }
    settings.write_text(json.dumps(cfg), encoding="utf-8")
    assert ag.verify()["checks"]["duplicate_voyager_registration"] is True
    r = ag.install()
    assert "Removed duplicate legacy" in " ".join(r["warnings"])
    after = json.loads(settings.read_text(encoding="utf-8"))
    assert LEGACY_HOOK_NAME not in after and "voyager" in after


def test_antigravity_c3_first_full_delta_unchanged_ambiguous_and_unicode(r43):
    conv = "ag-conv-r43-1"
    payload0 = json.dumps({"conversationId": conv,
                           "workspacePaths": [r43["alpha_repo"]],
                           "invocationNum": 0})
    s0 = Store(r43["db"])
    r0 = handle_antigravity_pre_invocation(store=s0, stdin_raw=payload0)
    s0.close()
    assert r0["status"] == "context_ready", r0
    rc, out = _mock_host_stdout(emit, r0)
    assert rc == 0
    msg = json.loads(out)["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "ALPHA_SECRET" in msg and "BETA_SECRET" not in msg
    assert json.loads(out)["injectSteps"][0]["systemMessage"]["systemMessage"] == msg

    # The handler captures a pre-emission snapshot so emit() can roll back
    # frontier + dedup stamp if stdout fails.
    assert r0["_delivery_state_before"]["thread_id"] == r43["t_alpha"]

    # No change -> no duplicate injection.
    r1 = handle_antigravity_pre_invocation(
        store=None, stdin_raw=json.dumps(
            {"conversationId": conv, "workspacePaths": [r43["alpha_repo"]],
             "invocationNum": 1}))
    assert r1["status"] != "context_ready"

    # New cross-agent work -> delta delivered once.
    s = Store(r43["db"])
    _seed_session(s, r43["root"], "codex", "r43-new", "AG_NEW_DELTA",
                  r43["alpha_repo"], start=50, count=2)
    s.thread_attach(r43["t_alpha"], "codex:r43-new")
    s.close()
    r2 = handle_antigravity_pre_invocation(
        store=None, stdin_raw=json.dumps(
            {"conversationId": conv, "workspacePaths": [r43["alpha_repo"]],
             "invocationNum": 2}))
    assert r2["status"] == "context_ready", r2
    assert r2["_delivery_state_before"]["receiver_record"] is not None
    _, out2 = _mock_host_stdout(emit, r2)
    assert "AG_NEW_DELTA" in json.loads(out2)["injectSteps"][0]["systemMessage"]["systemMessage"]
    # Repeating the same turn does not re-inject.
    r3 = handle_antigravity_pre_invocation(
        store=None, stdin_raw=json.dumps(
            {"conversationId": conv, "workspacePaths": [r43["alpha_repo"]],
             "invocationNum": 3}))
    assert r3["status"] != "context_ready"

    # No thread / no session id -> safe skip, no stdout injection.
    # HOME is ineligible for a default project thread, so no thread is created.
    r_none = handle_antigravity_pre_invocation(
        store=None, stdin_raw=json.dumps(
            {"conversationId": "ag-no-thread", "workspacePaths": [str(r43["home"])],
             "invocationNum": 0}))
    assert r_none["status"] != "context_ready"
    _, out_none = _mock_host_stdout(emit, r_none)
    assert out_none == ""
    r_later_no_sid = handle_antigravity_pre_invocation(
        store=None, stdin_raw=json.dumps(
            {"workspacePaths": [r43["alpha_repo"]], "invocationNum": 2}))
    assert r_later_no_sid["status"] == "skipped"

    # Ambiguous threads -> refuse to guess.
    s = Store(r43["db"])
    extra = s.thread_create(repo_root=r43["alpha_repo"], title="alpha-ambig")
    s.thread_attach(extra, "claude:alpha-1")
    s.close()
    r_amb = handle_antigravity_pre_invocation(
        store=None, stdin_raw=json.dumps(
            {"conversationId": "ag-ambig", "workspacePaths": [r43["alpha_repo"]],
             "invocationNum": 0}))
    assert r_amb["status"] != "context_ready"
    _, out_amb = _mock_host_stdout(emit, r_amb)
    assert out_amb == ""

    # Lone surrogate in stdin must not crash or produce invalid stdout.
    r_sur = handle_antigravity_pre_invocation(
        store=None,
        stdin_raw='{"conversationId":"ag-uni","workspacePaths":["%s"],'
                  '"invocationNum":0,"note":"\\ud800"}' % r43["alpha_repo"])
    rc_sur, out_sur = _mock_host_stdout(emit, r_sur)
    assert rc_sur == 0
    if out_sur:
        assert isinstance(json.loads(out_sur), dict)


def test_antigravity_c3_emit_failure_keeps_frontier_for_redelivery(r43, monkeypatch):
    conv = "ag-conv-emit-fail"
    s = Store(r43["db"])
    _seed_session(s, r43["root"], "codex", "emit-fail", "DELTA_MUST_SURVIVE",
                  r43["alpha_repo"], start=80, count=2)
    s.thread_attach(r43["t_alpha"], "codex:emit-fail")
    s.close()

    # First delivery succeeds to establish a baseline.
    r0 = handle_antigravity_pre_invocation(
        store=None, stdin_raw=json.dumps(
            {"conversationId": conv, "workspacePaths": [r43["alpha_repo"]],
             "invocationNum": 0}))
    _, out0 = _mock_host_stdout(emit, r0)
    assert "ALPHA_SECRET" in json.loads(out0)["injectSteps"][0]["systemMessage"]["systemMessage"]

    # New cross-agent work after the baseline creates an undelivered delta.
    s = Store(r43["db"])
    _seed_session(s, r43["root"], "codex", "emit-fail-2", "DELTA_MUST_SURVIVE",
                  r43["alpha_repo"], start=90, count=2)
    s.thread_attach(r43["t_alpha"], "codex:emit-fail-2")
    s.close()

    # Next delta: emit() stdout write fails -> frontier must not advance.
    r1 = handle_antigravity_pre_invocation(
        store=None, stdin_raw=json.dumps(
            {"conversationId": conv, "workspacePaths": [r43["alpha_repo"]],
             "invocationNum": 1}))
    assert r1["status"] == "context_ready", r1
    before = r1["_delivery_state_before"]["receiver_record"]
    with monkeypatch.context() as m:
        m.setattr("sys.stdout.write", lambda _: (_ for _ in ()).throw(OSError("mock host down")))
        assert emit(r1) == 0

    s = Store(r43["db"])
    after = rs.get_receiver_record(s, r43["t_alpha"], "antigravity",
                                   native_session_id=conv)
    s.close()
    assert before.get("delivered_frontier") == after.get("delivered_frontier")

    # Because frontier was rolled back, the next invocation can still deliver
    # the previously unemitted delta.
    r2 = handle_antigravity_pre_invocation(
        store=None, stdin_raw=json.dumps(
            {"conversationId": conv, "workspacePaths": [r43["alpha_repo"]],
             "invocationNum": 2}))
    assert r2["status"] == "context_ready", r2
    _, out2 = _mock_host_stdout(emit, r2)
    assert "DELTA_MUST_SURVIVE" in json.loads(out2)["injectSteps"][0]["systemMessage"]["systemMessage"]


# ---------------------------------------------------------------------------
# C4 — WorkBuddy Desktop
# ---------------------------------------------------------------------------

def test_workbuddy_c4_install_status_uninstall_preserves_user_config(r43, monkeypatch):
    cfg_path = r43["config_dir"] / "mcp.json"
    cfg_path.write_text(json.dumps({
        "other-server": {"type": "stdio", "command": "echo", "args": ["keep"]},
        "customRootNote": "keep me",
    }, indent=2), encoding="utf-8")
    skill_file = r43["config_dir"] / "skills" / "voyager-continuity" / "SKILL.md"
    skill_file.parent.mkdir(parents=True, exist_ok=True)
    skill_file.write_text("# My custom skill\n\nuser notes\n", encoding="utf-8")

    # In a source checkout the configured interpreter is sys.executable, which
    # imports Core via pytest's rootdir rather than site-packages.  Mirror an
    # installed Core for the read-only interpreter probe launched from an
    # isolated cwd; mcp_entry() itself still pins only VOYAGER_DB.
    import voyager
    core_parent = str(Path(voyager.__file__).resolve().parent.parent)
    old_pythonpath = os.environ.get("PYTHONPATH", "")
    monkeypatch.setenv("PYTHONPATH", core_parent + (
        os.pathsep + old_pythonpath if old_pythonpath else ""))

    wb = WorkBuddyIntegration(home=r43["home"])
    r1 = wb.install()
    assert r1["status"] == "installed"
    assert r1["mode"] == "MCP_ASSISTED" and r1["zero_touch"] is False
    assert r1["host_consumption"] == NOT_VERIFIED
    r2 = wb.install()
    assert r2["status"] == "already_installed"

    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert cfg["mcpServers"]["voyager"]["args"] == ["-m", "voyager.mcp_server"]
    assert cfg["other-server"] == {"type": "stdio", "command": "echo", "args": ["keep"]}
    assert cfg["customRootNote"] == "keep me"
    text = skill_file.read_text(encoding="utf-8")
    assert MANAGED_BEGIN in text and MANAGED_END in text
    assert "user notes" in text

    vr = wb.verify()
    assert vr["verified"] is True
    assert vr["mode"] == "MCP_ASSISTED" and vr["zero_touch"] is False
    assert vr["host_consumption"] == NOT_VERIFIED

    monkeypatch.chdir(r43["alpha"])
    status = check_integration_status(providers=["workbuddy"], home=r43["home"])[0]
    assert status["startup_status"] == "A"  # assisted, never H/Y
    assert status["auto_attach"] is False
    assert status["hook"]["registered"] is False
    assert status["mcp"]["registered"] is True
    assert status["desktop_diagnosis"]["host_consumption"] == NOT_VERIFIED
    assert status["desktop_diagnosis"]["active_thread"] in ("single", "ambiguous")

    dry = uninstall_integration("workbuddy", home=r43["home"], dry_run=True)
    assert dry["status"] == "dry-run"
    assert json.loads(cfg_path.read_text(encoding="utf-8")) == cfg
    assert skill_file.read_text(encoding="utf-8") == text

    rem = uninstall_integration("workbuddy", home=r43["home"])
    assert rem["status"] == "removed" and rem["backups"]
    cfg_after = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert "voyager" not in cfg_after.get("mcpServers", {})
    assert cfg_after["other-server"] == cfg["other-server"]
    assert cfg_after["customRootNote"] == "keep me"
    assert "user notes" in skill_file.read_text(encoding="utf-8")
    assert MANAGED_BEGIN not in skill_file.read_text(encoding="utf-8")


def test_workbuddy_c4_malformed_config_and_no_private_db_write(r43):
    cfg_path = r43["config_dir"] / "mcp.json"
    cfg_path.write_text("{ this is not json", encoding="utf-8")
    wb = WorkBuddyIntegration(home=r43["home"])
    r = wb.install()
    assert r["status"] == "error"
    assert r["strategy"] == "FAILED_MALFORMED_CONFIG"
    assert (r43["config_dir"] / "mcp.json.corrupt.bak").is_file()
    d = wb.diagnose(cwd=str(r43["alpha"]), db_path=r43["db"])
    assert d["first_gap"] == "mcp_or_skill_not_installed"
    assert d["next_action"] == "voyager integrate install workbuddy"
    assert d["host_consumption"] == NOT_VERIFIED
    # No WorkBuddy private DB / UI files were created by the integration.
    assert not (r43["config_dir"] / "workbuddy.db").exists()
    assert wb.verify()["checks"]["voyager_mcp_registered"] is False


def test_workbuddy_c4_mcp_assisted_new_session_reassociation(r43):
    wb = WorkBuddyIntegration(home=r43["home"])
    wb.install()
    # Mock Host: user asks to continue existing work in a new WorkBuddy session.
    ctx = voyager_context(cwd=str(r43["alpha"]))
    assert "ALPHA_SECRET" in ctx and "BETA_SECRET" not in ctx

    # A new WorkBuddy session is indexed by the read-only adapter first;
    # then MCP-assisted attach links it to the existing WorkThread.
    s = Store(r43["db"])
    _seed_session(s, r43["root"], "workbuddy", "new-session-r43",
                  "WORKBUDDY_NEW_SESSION", r43["alpha_repo"], start=120, count=2)
    s.close()
    attach = voyager_thread_attach(thread_id=r43["t_alpha"],
                                   session_ids=["workbuddy:new-session-r43"])
    s = Store(r43["db"])
    members = s.thread_member_ids(r43["t_alpha"])
    s.close()
    assert "workbuddy:new-session-r43" in members
    assert "attached" in attach.lower()

    # Explicit thread_id resolves the same thread on later calls.
    ctx2 = voyager_context(thread_id=r43["t_alpha"])
    assert "ALPHA_SECRET" in ctx2 and "BETA_SECRET" not in ctx2

    # Ambiguity in beta (two threads) is never resolved by guessing.
    s = Store(r43["db"])
    s.thread_create(repo_root=r43["beta_repo"], title="beta-second")
    s.close()
    ambiguous = voyager_context(cwd=str(r43["beta"]))
    assert "active WorkThreads" in ambiguous and "nothing was chosen" in ambiguous


def test_workbuddy_c4_cli_integrate_roundtrip(r43, capsys):
    rc = main(["integrate", "install", "workbuddy",
               "--home", str(r43["home"]), "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "success"
    assert payload["startup_status"] == "A"
    assert payload["zero_touch"] is False
    assert payload["host_consumption"] == NOT_VERIFIED

    rc = main(["integrate", "status", "workbuddy",
               "--home", str(r43["home"]), "--json"])
    assert rc == 0
    row = json.loads(capsys.readouterr().out)[0]
    assert row["startup_status"] == "A"
    assert row["mcp"]["registered"] is True
    assert row["desktop_diagnosis"]["host_consumption"] == NOT_VERIFIED

    rc = main(["integrate", "uninstall", "workbuddy",
               "--home", str(r43["home"]), "--dry-run", "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["status"] == "dry-run"

    rc = main(["integrate", "remove", "workbuddy",
               "--home", str(r43["home"]), "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["status"] == "removed"

def test_py310_toml_fallback_parses_valid_strings_with_comments():
    """The fallback parser must not silently drop a valid shared-root config
    (which would disable the bind guard on Python 3.10)."""
    parse = pid._read_projectless_workspace_root
    bs = chr(92)
    root = "C:" + bs + "Users" + bs + "Me" + bs + "Work Space"
    escaped = root.replace(bs, bs + bs)
    assert parse(
        "[desktop] # desktop table\n"
        'projectlessWorkspaceRoot = "' + escaped + '" # root\n'
    ) == root
    assert parse(
        "[desktop]\n"
        "projectlessWorkspaceRoot = '" + root + "' # literal\n"
    ) == root
    quoted = "C:" + bs + "Users" + bs + 'O' + bs + '"Quoted"'
    encoded = (quoted.replace(bs, bs + bs)
               .replace('"', bs + '"'))
    assert parse(
        '[desktop]\nprojectlessWorkspaceRoot = "' + encoded + '"\n'
    ) == quoted
    assert parse('[desktop]\nprojectlessWorkspaceRoot = "C:/Work" junk\n') is None
