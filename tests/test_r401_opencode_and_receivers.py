"""R40.1 batch-2 red-first tests: integrate coverage + OpenCode delivery & import."""
from __future__ import annotations

import contextlib
import json
import os
from io import StringIO
from pathlib import Path

import pytest

from voyager.cli import main
from voyager.store import Store


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for sub in ("home", "appdata", "localappdata", "tmp", "voyager-home", "logs"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOMEDRIVE", str(home)[:2])
    monkeypatch.setenv("HOMEPATH", str(home)[2:])
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv("TMP", str(tmp_path / "tmp"))
    monkeypatch.setenv("TEMP", str(tmp_path / "tmp"))
    monkeypatch.setenv("VOYAGER_HOME", str(tmp_path / "voyager-home"))
    monkeypatch.setenv("VOYAGER_NO_SYNC", "1")
    monkeypatch.setenv("VOYAGER_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.delenv("OPENCODE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("VOYAGER_OPENCODE_DELIVERY_DIR", raising=False)
    return tmp_path


def _seed_thread(root: Path) -> tuple:
    db = root / "voyager.db"
    s = Store(db)
    src = root / "src.jsonl"
    src.write_text("{}\n", encoding="utf-8")
    s.replace_session(
        {"id": "claude:src0", "provider": "claude", "native_session_id": "src0",
         "title": "opencode migration task", "started_at": 1000.0, "updated_at": 2000.0,
         "cwd": "E:/proj/demo", "repo_root": "E:/proj/demo",
         "message_count": 3, "tool_count": 1, "can_resume": False,
         "can_fork": False, "resume_cmd": None, "metadata": {}, "raw_metadata": {}},
        [{"sid": "claude:src0", "ts": 1000.0, "seq": 0, "kind": "user",
          "role": "user", "content": "Build a cache layer in cache.py"},
         {"sid": "claude:src0", "ts": 1001.0, "seq": 1, "kind": "assistant",
          "role": "assistant", "content": "Added LRUCache skeleton."},
         {"sid": "claude:src0", "ts": 1002.0, "seq": 2, "kind": "tool",
          "role": "tool", "content": "pytest passed", "tool_name": "bash"}],
        "claude", src)
    tid = s.thread_create(repo_root="E:/proj/demo", title="cache task")
    s.thread_attach(tid, "claude:src0")
    s.close()
    return db, tid


@pytest.mark.parametrize("provider", ["antigravity", "zcode", "cursor", "opencode"])
def test_integrate_install_status_uninstall_receiver_providers(isolated_env, provider):
    home = Path(os.environ["HOME"])
    out = StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(StringIO()):
        rc = main(["integrate", "install", provider, "--home", str(home), "--json"])
    assert rc == 0, out.getvalue()
    payload = json.loads(out.getvalue())
    assert payload.get("status") in ("installed", "success"), payload

    out2 = StringIO()
    with contextlib.redirect_stdout(out2), contextlib.redirect_stderr(StringIO()):
        rc_s = main(["integrate", "status", provider, "--home", str(home), "--json"])
    assert rc_s == 0
    st_list = json.loads(out2.getvalue())
    st = st_list[0] if isinstance(st_list, list) else st_list["integration"][0]
    assert st.get("startup_status") == "H" or st.get("hook", {}).get("registered"), st

    out3 = StringIO()
    with contextlib.redirect_stdout(out3), contextlib.redirect_stderr(StringIO()):
        rc_u = main(["integrate", "uninstall", provider, "--home", str(home), "--json"])
    assert rc_u == 0, out3.getvalue()

    out4 = StringIO()
    with contextlib.redirect_stdout(out4), contextlib.redirect_stderr(StringIO()):
        main(["integrate", "status", provider, "--home", str(home), "--json"])
    st2_list = json.loads(out4.getvalue())
    st2 = st2_list[0] if isinstance(st2_list, list) else st2_list["integration"][0]
    assert not st2.get("hook", {}).get("registered"), st2
    assert st2.get("startup_status") != "H"


def test_opencode_plugin_delivery_publishes_context_on_switch(isolated_env, monkeypatch):
    home = Path(os.environ["HOME"])
    state_dir = isolated_env / "oc-delivery"
    monkeypatch.setenv("VOYAGER_OPENCODE_DELIVERY_DIR", str(state_dir))

    from voyager.integrations.opencode_plugin import install_opencode_plugin
    install_opencode_plugin(config_dir=home / ".config" / "opencode", state_dir=state_dir)

    db, tid = _seed_thread(isolated_env)
    out = StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(StringIO()):
        rc = main(["--db", str(db), "switch", "--intent", "切换到 OpenCode",
                   "--thread", tid, "--no-launch", "--json"])
    payload = json.loads(out.getvalue())
    assert rc == 0, payload
    assert payload.get("delivery_channel") == "plugin"
    assert payload.get("delivery_strategy") == "plugin_context_inject"
    assert payload.get("receiver_ready") is True

    # The plugin's index + payload cache must contain this WorkThread's context
    # for the target directory, so a real OpenCode session there auto-injects it.
    idx = json.loads((state_dir / "index.json").read_text(encoding="utf-8"))
    key = idx["by_directory"].get("e:/proj/demo")
    assert key, f"expected repo directory mapping in {idx}"
    rec = json.loads((state_dir / f"{key}.json").read_text(encoding="utf-8"))
    assert "Build a cache layer" in rec["text"]


def test_opencode_native_import_strategy_selected_by_planner(isolated_env):
    from voyager.planner import PlanRequest, plan_continuation

    db, tid = _seed_thread(isolated_env)
    s = Store(db)
    plan = plan_continuation(s, PlanRequest(
        target_provider="opencode", thread_id=tid,
        requested_action="transcript", launch=True, preview=True))
    s.close()
    assert plan.effective_action == "transcript", plan.refusal_reason
    assert plan.refusal_reason is None


def test_handoff_thread_opencode_native_import_binds_pending(isolated_env, monkeypatch):
    from voyager.continuity import handoff_thread
    from voyager.integrations import opencode_import as oci

    db, tid = _seed_thread(isolated_env)

    fake_sid = "ses_0123456789abcdef01234567"
    captured = {}

    def fake_import(payload, **kwargs):
        captured["payload"] = payload
        return {
            "ok": True, "native_session_id": fake_sid,
            "resume_argv": ["opencode", "--session", fake_sid],
            "verified_export": True, "roundtrip_message_count": 2,
            "loss_report": payload["loss_report"],
        }

    monkeypatch.setattr(oci, "import_into_opencode", fake_import)
    s = Store(db)
    res = handoff_thread(store=s, thread=tid, target="opencode",
                         mode="transcript", requested_action="transcript",
                         bundles_dir=str(isolated_env / "bundles"))
    assert res["action"] == "transcript", res
    assert res.get("native_session_id") == fake_sid
    assert res.get("delivery_strategy") == "native_session_import"
    assert res.get("delivery_channel") == "import"
    assert "--session" in res["argv"] and fake_sid in res["argv"]
    assert res.get("migration_loss", {}).get("tool_events_not_migrated_as_native_calls") == 1
    # Payload only contains user/assistant messages, never fake tool_result parts.
    types = [m["type"] for m in captured["payload"]["messages"]]
    assert types == ["user", "assistant"]

    prow = s.q("SELECT native_session_id FROM thread_pending "
               "WHERE thread_id=? AND provider='opencode'", (tid,))[0]
    assert prow["native_session_id"] == fake_sid
    s.close()


def test_handoff_thread_opencode_import_failure_releases_lease(isolated_env, monkeypatch):
    from voyager.continuity import handoff_thread
    from voyager.integrations import opencode_import as oci

    db, tid = _seed_thread(isolated_env)
    monkeypatch.setattr(oci, "import_into_opencode", lambda *a, **k: {
        "ok": False, "error": "simulated import failure", "rolled_back": True})

    s = Store(db)
    res = handoff_thread(store=s, thread=tid, target="opencode",
                         mode="transcript", requested_action="transcript",
                         bundles_dir=str(isolated_env / "bundles"))
    assert res["action"] == "error"
    assert res.get("exit_code") in (1, 2)
    lease = s.thread_lease_get(tid)
    assert lease is None or s.thread_lease_get(tid).get("holder") is None or \
        lease.get("released_at") is not None or res.get("lease_token") is None
    # Explicit lease_state check: not actively held for a new writer.
    from voyager.store import lease_state
    st = lease_state(s.thread_lease_get(tid)) if s.thread_lease_get(tid) else {"held": False}
    assert st["held"] is False or st.get("expired"), f"lease still blocking: {st}"
    s.close()
