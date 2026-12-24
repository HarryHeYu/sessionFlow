"""R40 Phase I — integration health chain and recoverable install/uninstall."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from voyager import verification_harness as vh
from voyager.cli import main
from voyager.health_chain import compute_chain
from voyager.skill import (
    check_integration_status,
    install_integration,
    uninstall_integration,
)
from voyager.store import Store


@pytest.fixture
def claude_home(tmp_path):
    h = tmp_path / "home"
    (h / ".claude").mkdir(parents=True)
    (h / ".codex").mkdir(parents=True)
    return h


# --- health chain -----------------------------------------------------------

def test_chain_not_configured_when_home_dir_only(claude_home, tmp_path):
    db = tmp_path / "idx.db"
    store = Store(db)
    store.close()
    row = check_integration_status(providers=["claude"], home=claude_home)[0]
    chain = compute_chain("claude", row, home=claude_home, db_path=db)
    # .claude directory exists so platform home is present; not configured.
    assert chain["installed"]["ok"] is True
    assert chain["configured"]["ok"] is False
    assert chain["synced"]["ok"] is False
    assert chain["consumed"]["state"] == "unknown"
    assert "consumed=" in chain["line"]


def test_chain_reports_emitted_without_claiming_consumption_and_is_read_only(
        tmp_path):
    db = tmp_path / "idx.db"
    store = Store(db)
    src = tmp_path / "s.jsonl"
    src.write_text("{}", encoding="utf-8")
    s = {"id": "claude:c1", "provider": "claude", "native_session_id": "c1",
         "title": "t", "started_at": 1000.0, "updated_at": 1001.0,
         "cwd": "E:/r", "repo_root": "E:/r", "message_count": 1,
         "tool_count": 0, "can_resume": False, "can_fork": False,
         "resume_cmd": None, "metadata": {}, "raw_metadata": {}}
    store.replace_session(s, [], "claude", src)
    tid = store.thread_create(repo_root="E:/r", title="t")
    store.thread_attach(tid, "claude:c1")
    vh.ensure_schema(store.con)
    for et in (vh.HOOK_TRIGGERED, vh.CONTEXT_PREPARED, vh.CONTEXT_EMITTED):
        vh.record_event("claude", et, "corr-1", native_session_id="c1",
                        thread_id=tid, observed_at=1000.0, con=store.con)
    store.close()

    before = db.read_bytes()
    row = {"provider": "claude", "startup_status": "H",
           "hook": {"registered": True}, "mcp": {"registered": False},
           "skill": {"installed": False}}
    chain = compute_chain("claude", row, home=tmp_path, db_path=db)
    assert chain["running"]["state"] == "observed"
    assert chain["synced"]["ok"] is True and chain["synced"]["sessions"] == 1
    assert chain["linked"]["ok"] is True and chain["linked"]["threads"] == 1
    assert chain["delivered"]["state"] == "emitted"
    # Never claim model consumption from emission.
    assert chain["consumed"]["state"] == "unknown"
    # Strictly read-only: DB bytes unchanged.
    assert db.read_bytes() == before


def test_cli_integrate_status_json_includes_chain(claude_home, tmp_path, capsys):
    db = tmp_path / "idx.db"
    Store(db).close()
    rc = main(["integrate", "status", "claude", "--home", str(claude_home),
               "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["provider"] == "claude"
    assert set(payload[0]["chain"]).issuperset(
        {"installed", "configured", "running", "synced", "linked",
         "prepared", "delivered", "consumed"})


# --- uninstall safety / dry-run / backups / rollback ------------------------

def test_uninstall_dry_run_changes_nothing(claude_home):
    install_integration("claude", home=claude_home)
    cfg = claude_home / ".claude" / "mcp.json"
    cfg.write_text(json.dumps({"MCP_SERVERS": ["voyager", "other"]}),
                   encoding="utf-8")
    before_cfg = cfg.read_bytes()
    skill_file = claude_home / ".claude/skills/voyager/SKILL.md"
    assert skill_file.exists()

    res = uninstall_integration("claude", home=claude_home, dry_run=True)
    assert res["status"] == "dry-run"
    assert res["dry_run"] is True
    assert skill_file.exists()
    assert cfg.read_bytes() == before_cfg
    assert res["backups"] == []


def test_uninstall_backs_up_and_rollback_restores(claude_home):
    install_integration("claude", home=claude_home)
    cfg = claude_home / ".claude" / "mcp.json"
    original_cfg_text = json.dumps({"MCP_SERVERS": ["voyager", "other"]},
                                   indent=2)
    cfg.write_text(original_cfg_text, encoding="utf-8")

    res = uninstall_integration("claude", home=claude_home)
    assert res["status"] == "removed"
    assert res["backups"], "expected backup records"
    after_cfg = json.loads(cfg.read_text(encoding="utf-8"))["MCP_SERVERS"]
    assert after_cfg == ["other"]  # other MCP entry preserved
    skill_file = claude_home / ".claude/skills/voyager/SKILL.md"
    assert not skill_file.exists()

    # Roll back from the reported backups.
    for item in res["backups"]:
        b, orig = Path(item["backup"]), Path(item["original"])
        assert b.exists()
        orig.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(b, orig)

    assert skill_file.exists()
    assert json.loads(cfg.read_text(encoding="utf-8")) == json.loads(original_cfg_text)


def test_uninstall_keeps_user_modified_skill_unless_force(claude_home):
    install_integration("claude", home=claude_home)
    skill_file = claude_home / ".claude/skills/voyager/SKILL.md"
    skill_file.write_text("user edited instructions", encoding="utf-8")

    res = uninstall_integration("claude", home=claude_home)
    assert res["skill"]["status"] == "kept_modified"
    assert res["status"] == "partial"
    assert skill_file.read_text(encoding="utf-8") == "user edited instructions"

    res2 = uninstall_integration("claude", home=claude_home, force=True)
    assert res2["skill"]["status"] == "removed"
    assert not skill_file.exists()


def test_uninstall_removes_grok_hook(claude_home, monkeypatch):
    called = {}

    from voyager.integrations import grok as grok_mod

    class FakeGrok:
        def __init__(self, home=None):
            self.home = home

        def remove(self):
            called["removed"] = str(self.home)
            return {"status": "removed"}

    monkeypatch.setattr(grok_mod, "GrokIntegration", FakeGrok)
    res = uninstall_integration("grok", home=claude_home)
    assert res["status"] == "removed"
    assert called.get("removed") == str(claude_home)
    assert res["hook"] == {"status": "removed"}


def test_cli_integrate_uninstall_dry_run(claude_home, capsys):
    install_integration("claude", home=claude_home)
    rc = main(["integrate", "uninstall", "claude", "--home", str(claude_home),
               "--dry-run", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "dry-run"
    assert (claude_home / ".claude/skills/voyager/SKILL.md").exists()


def test_cli_integrate_uninstall_invalid_provider_exit_2(capsys):
    rc = main(["integrate", "uninstall", "not-a-provider"])
    assert rc == 2
