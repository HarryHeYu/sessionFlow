"""R47.3 — synthetic fixtures, offline contract gate and the real-host runner's
refusal guards.  Nothing here launches OpenCode: the runner is only exercised
through ``--dry-run`` and through the paths that must REFUSE to run.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from voyager.integrations import opencode_import as oci

ROOT = Path(__file__).resolve().parents[1]
ACCEPTANCE = ROOT / "docs" / "r473" / "acceptance"


def _load(name):
    sys.path.insert(0, str(ACCEPTANCE))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.remove(str(ACCEPTANCE))


make_fixtures = _load("make_fixtures")
schema_gate = _load("schema_gate")
runner = _load("opencode_real_host_acceptance")


@pytest.fixture()
def forbid_spawn(monkeypatch):
    """Any attempt to start a process fails the test."""
    def _boom(*args, **kwargs):
        raise AssertionError("a subprocess was spawned: %r" % (args[:1],))
    monkeypatch.setattr(subprocess, "run", _boom)
    monkeypatch.setattr(subprocess, "Popen", _boom)


def test_fixtures_pass_the_offline_contract_gate(tmp_path):
    manifest = make_fixtures.build(tmp_path)
    report = schema_gate.gate_directory(tmp_path / "fixtures")
    assert report["ok"] is True, json.dumps(report, ensure_ascii=False, indent=2)
    assert report["pinned"]["opencode_version"] == "2.0.29"
    by_file = {item["file"]: item for item in report["files"]}
    assert by_file["05-unsettled-assistant.json"]["messages"] == 3
    # isSettled: the assistant turn without time.completed is dropped on import.
    assert by_file["05-unsettled-assistant.json"]["settled_on_import"] == 2
    assert by_file["01-shared-thread.json"]["settled_on_import"] == 4
    for entry in manifest["files"]:
        raw = (tmp_path / entry["file"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == entry["sha256"]
    assert manifest["synthetic_only"] is True
    # No fixture claims a real path: the CLI rewrites it from --directory.
    for entry in manifest["files"]:
        data = json.loads((tmp_path / entry["file"]).read_text(encoding="utf-8"))
        assert data["info"]["location"]["directory"] == make_fixtures.PLACEHOLDER_DIR
        assert "合成" in data["info"]["title"] or "synthetic" in data["info"]["title"].lower()


def test_build_import_payload_output_passes_the_same_gate(tmp_path):
    """Voyager's own payload is held to the pinned upstream schema."""
    events = [
        {"kind": "user", "role": "user", "content": "需求", "ts": 1767000005.123, "seq": 0},
        {"kind": "tool_call", "role": "assistant", "content": "x", "ts": 1767000006.0, "seq": 1,
         "tool_name": "bash"},
        {"kind": "assistant", "role": "assistant", "content": "答复", "ts": 1767000007.456, "seq": 2},
    ]
    payload = oci.build_import_payload(events, session_id="ses_" + "a" * 24,
                                       title="t", directory="E:/p")
    assert schema_gate.validate_transfer(
        {"info": payload["info"], "messages": payload["messages"]}) == []
    assert payload["loss_report"]["tool_events_not_migrated_as_native_calls"] == 1
    # The file handed to the host carries exactly {info, messages}; Voyager's
    # loss report never reaches the host.
    seen = {}

    def fake_run(argv, **kwargs):
        seen["body"] = json.loads(Path(argv[3]).read_text(encoding="utf-8"))
        return subprocess.CompletedProcess(argv, 0, "", "Session already exists\n")

    res = oci.import_into_opencode(payload, directory=str(tmp_path), exe="opencode",
                                   runner=fake_run, work_dir=tmp_path / "wd")
    assert res["ok"] is False            # not in the fake host -> export fails
    assert set(seen["body"]) == {"info", "messages"}
    assert schema_gate.validate_transfer(seen["body"]) == []


def test_gate_is_not_vacuous():
    bad = {
        "info": {"id": "wrong", "projectID": "", "cost": 0, "time": {"created": 1}},
        "location": {},
        "messages": [{"id": "m1", "type": "assistant", "content": [{"type": "text", "text": "x"}],
                      "time": {"created": 1}, "finish": "done", "agent": "build"}],
    }
    errors = schema_gate.validate_transfer(bad)
    joined = "\n".join(errors)
    assert "must start with 'ses'" in joined
    assert "tokens" in joined
    assert "must start with 'msg_'" in joined
    assert "FinishReason" in joined
    assert "unknown top-level keys" in joined


def test_pinned_contract_is_single_sourced():
    assert schema_gate.PINNED["opencode_version"] == oci.HOST_CONTRACT["opencode_version"]
    assert schema_gate.PINNED["source_commit"] == oci.HOST_CONTRACT["source_commit"]
    assert runner.PINNED_VERSION == oci.HOST_CONTRACT["opencode_version"]
    assert make_fixtures.PINNED["source_commit"] == oci.HOST_CONTRACT["source_commit"]


def test_runner_refuses_without_authorisation_and_spawns_nothing(tmp_path, forbid_spawn,
                                                                 monkeypatch, capsys):
    root = tmp_path / "scratch"
    # Neither flag nor env: refuse before touching anything.
    assert runner.main(["--root", str(root)]) == 2
    assert "refusing to launch the real host" in capsys.readouterr().err
    assert not root.exists()
    # Flag without env.
    assert runner.main(["--root", str(root), runner.AUTH_FLAG]) == 2
    assert not root.exists()
    # Env without flag.
    monkeypatch.setenv(runner.AUTH_ENV, "1")
    assert runner.main(["--root", str(root)]) == 2
    assert not root.exists()
    # Both, but the root is inside the repository.
    assert runner.main(["--root", str(ROOT / "not-scratch"), runner.AUTH_FLAG]) == 2
    assert "outside the repository" in capsys.readouterr().err
    assert not (ROOT / "not-scratch").exists()


def test_runner_dry_run_prints_plan_and_never_executes_binary(tmp_path, forbid_spawn, capsys):
    assert runner.main(["--dry-run", "--root", str(tmp_path / "scratch")]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["kind"].startswith("DRY_RUN_PLAN")
    assert plan["pinned_version"] == "2.0.29"
    assert "OPENCODE_DB" in plan["isolation_env"]
    assert plan["manual_steps_not_executed"]
    assert plan["authorisation_required"].endswith("=1")


def test_isolation_env_is_an_allowlist_with_dead_proxies(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCODE_API_KEY", "sk-should-not-survive")
    monkeypatch.setenv("OPENCODE_PASSWORD", "lease-should-not-survive")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel.example")
    monkeypatch.setenv("HTTPS_PROXY", "http://user:secret@corporate-proxy:8080")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-survive")
    monkeypatch.setenv("OPENCODE_SERVER", "http://127.0.0.1:49374")
    root = tmp_path / "scratch"
    env = runner.build_isolated_env(root)
    assert runner.env_preconditions(root, env, exe="opencode.exe") == []
    for key in ("XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME",
                "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TMP", "TEMP",
                "OPENCODE_DB", "OPENCODE_CONFIG_DIR"):
        assert Path(env[key]).resolve().is_relative_to(root.resolve()), key
    # Allowlist: nothing inherited survives except the OS variables.
    assert set(env) <= runner.ALLOWED_KEYS
    for name in ("OPENCODE_API_KEY", "OPENCODE_PASSWORD", "ANTHROPIC_API_KEY",
                 "OTEL_EXPORTER_OTLP_ENDPOINT", "OPENCODE_SERVER"):
        assert name not in env
    assert env["HTTPS_PROXY"] == runner.DEAD_PROXY == "http://127.0.0.1:9"
    assert env["NO_PROXY"] == "127.0.0.1,localhost,::1"
    assert env["OPENCODE_DISABLE_MODELS_FETCH"] == "1"
    assert env["OPENCODE_DISABLE_AUTOUPDATE"] == "1"
    assert json.loads(env["OPENCODE_CONFIG_CONTENT"])["provider"]["opencode"]["options"]["baseURL"] \
        == "http://127.0.0.1:1/v1"


def test_manifest_lists_every_acceptance_case_required_by_r473(tmp_path):
    manifest = make_fixtures.build(tmp_path)
    cases = {entry["case"] for entry in manifest["files"]}
    assert cases == {
        "shared_thread_from_other_agents", "independent_chat_other_agent",
        "same_id_after_continuation", "same_id_foreign_content",
        "import_ok_readback_fails", "child_session_hidden_from_root_list",
        # R47.3-A
        "large_history_full_import", "independent_chat_project_b",
        "unattributable_ownership_preexisting", "unattributable_ownership_readback_shorter",
        "concurrent_import_same_fixture"}
    ids = [entry["session_id"] for entry in manifest["files"]]
    # The collision fixtures deliberately reuse the shared chat's id.
    assert ids.count("ses_synthshared0000000001") == 3
    assert ids.count("ses_synthowner0000000006") == 2
    by_file = {entry["file"]: entry for entry in manifest["files"]}
    assert by_file["fixtures/07-large-history.json"]["message_count"] == 1000
    assert by_file["fixtures/01-shared-thread.json"]["source_history_bytes"] > 0
    assert by_file["fixtures/07-large-history.json"]["source_history_bytes"] > 0


def _texts(messages):
    return [(m["type"], m["text"] if m["type"] == "user"
             else "\n".join(p["text"] for p in m["content"])) for m in messages]


def test_production_payload_path_reproduces_the_fixture_turns(tmp_path):
    """source JSONL -> events -> build_import_payload gives exactly the
    fixture's turns and passes the gate: the real-host run goes this way."""
    make_fixtures.build(tmp_path)
    for name in ("01-shared-thread.json", "07-large-history.json"):
        fixture = json.loads((tmp_path / "fixtures" / name).read_text(encoding="utf-8"))
        events = []
        for i, line in enumerate((tmp_path / "fixtures" / name.replace(".json", ".source.jsonl"))
                                 .read_text(encoding="utf-8").splitlines()):
            row = json.loads(line)
            events.append({"kind": row["kind"], "role": row["role"], "content": row["text"],
                           "ts": row["ts"], "seq": i})
        payload = oci.build_import_payload(events, session_id=fixture["info"]["id"],
                                           title=fixture["info"]["title"], directory="E:/p")
        assert schema_gate.validate_transfer({"info": payload["info"], "messages": payload["messages"]}) == []
        assert _texts(payload["messages"]) == _texts(fixture["messages"])


def test_ownership_prefix_semantics_of_the_r473a_fixtures(tmp_path):
    """Offline statement of what S4/S5/S12 must observe on a real host."""
    make_fixtures.build(tmp_path)
    load = lambda n: json.loads((tmp_path / "fixtures" / n).read_text(encoding="utf-8"))  # noqa: E731
    shared, continued = _texts(load("01-shared-thread.json")["messages"]), _texts(load("03-continued-same-id.json")["messages"])
    assert oci._is_prefix(shared, continued)                    # S4: continuation keeps the prefix
    assert not oci._is_prefix(shared, _texts(load("04-foreign-same-id.json")["messages"]))  # S5
    owner, longer = _texts(load("09-owner-preexisting.json")["messages"]), _texts(load("09b-owner-preexisting-longer.json")["messages"])
    assert len(longer) == len(owner) + 1
    assert not oci._is_prefix(longer, owner)                    # S12: read-back shorter than payload
    large = load("07-large-history.json")["messages"]
    assert len(large) == 1000 and len({m["id"] for m in large}) == 1000
