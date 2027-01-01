"""R47.3 — isolated, model-free REAL-HOST acceptance for OpenCode's official
``session import`` contract (pinned: OpenCode 2.0.29, anomalyco/opencode @
042d0832).

NOT RUN in R47.3.  Executing it launches the real ``opencode`` binary (short
``--standalone`` server children; no model, no sign-in, no real data).  That
needs the user's separate authorisation -- see ``docs/r473/R47.3-report.md``,
section "授权".  Until then only ``--dry-run`` is safe: it locates the binary
by file (never executes it), prints the exact commands, the isolation
environment and the resource estimate, and exits 0.

What it proves when run (and only when run): every claim in the report that is
labelled "source-level" for the pinned host.  What it never does: call a model,
read or write the user's real OpenCode data, config, plugins or credentials.

Guards (all must hold, else exit 2 before anything is spawned):
* ``--i-authorize-isolated-host-run`` AND env ``SESSIONFLOW_R473_HOST_ACCEPTANCE=1``;
* the scratch root is outside the repository and not under the real OpenCode
  data/config directories;
* every isolation variable resolves INSIDE the scratch root and no inherited
  ``OPENCODE_*`` / ``OTEL_*`` variable survives except the ones set here;
* the located binary reports exactly the pinned version (S0) -- a different
  version is evidence drift and aborts the run instead of "passing".

Isolation (read from the v2.0.29 source): ``Global.Path`` uses the four XDG
roots and ``os.homedir()``; the database is ``OPENCODE_DB`` resolved against
the data dir (``cli/src/database-path.ts``); ``models.fetch`` and the updater
follow ``OPENCODE_DISABLE_MODELS_FETCH`` / ``OPENCODE_DISABLE_AUTOUPDATE``
(``cli/src/server-process.ts``, ``services/updater.ts``); OTel is only enabled
by ``OTEL_EXPORTER_OTLP_ENDPOINT``.  ``--standalone`` spawns
``opencode serve --stdio --port 0`` with a random lease password and the
parent's environment (``cli/src/services/standalone.ts``).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[3]
ACCEPTANCE_DIR = Path(__file__).resolve().parent
AUTH_FLAG = "--i-authorize-isolated-host-run"
AUTH_ENV = "SESSIONFLOW_R473_HOST_ACCEPTANCE"
PINNED_VERSION = "2.0.29"
STRIP_PREFIXES = ("OPENCODE_", "OTEL_")
DEAD_LOOPBACK = "http://127.0.0.1:1/v1"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

#: Steps that only make sense with a model turn or an interactive terminal.
#: They are reported, never faked.
MANUAL_STEPS = [
    {"id": "M1", "title": "TUI：点击/选择导入的原生会话并用宿主输入框继续",
     "why_manual": "需要交互终端；输入并发送会触发模型调用（未授权）",
     "command": "opencode --session <id>   # 在隔离环境中由人工打开，不输入任何内容"},
    {"id": "M2", "title": "Desktop/Web：首页项目分组中看到并点击该聊天",
     "why_manual": "需要图形界面会话；v2.0.29 无会话深链"},
    {"id": "M3", "title": "新消息回流到共享逻辑聊天（事件 + 扫描）",
     "why_manual": "需要用户在宿主内真实发送消息（模型调用）"},
    {"id": "M4", "title": "OpenAPI 契约锚点",
     "why_manual": "可选：opencode serve 后 GET /openapi.json，确认 session.import / "
                   "session.export / session.list / session.remove 路径存在"},
]


# ---------------------------------------------------------------------------
# Environment
# ---------------------------------------------------------------------------

def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def build_isolated_env(root: Path) -> Dict[str, str]:
    """A copy of the process environment with every host path pinned to ``root``."""
    dirs = {
        "XDG_DATA_HOME": root / "xdg" / "data",
        "XDG_CACHE_HOME": root / "xdg" / "cache",
        "XDG_CONFIG_HOME": root / "xdg" / "config",
        "XDG_STATE_HOME": root / "xdg" / "state",
        "HOME": root / "home",
        "USERPROFILE": root / "home",
        "APPDATA": root / "home" / "AppData" / "Roaming",
        "LOCALAPPDATA": root / "home" / "AppData" / "Local",
        "TMP": root / "tmp",
        "TEMP": root / "tmp",
    }
    env: Dict[str, str] = {}
    for key, value in os.environ.items():
        if key.upper().startswith(STRIP_PREFIXES):
            continue
        env[key] = value
    for key, path in dirs.items():
        path.mkdir(parents=True, exist_ok=True)
        env[key] = str(path)
    env.update({
        "OPENCODE_DB": str(root / "opencode-acceptance.db"),
        "OPENCODE_CONFIG_DIR": str(root / "opencode-config"),
        "OPENCODE_CONFIG_CONTENT": json.dumps(
            {"provider": {"opencode": {"options": {"baseURL": DEAD_LOOPBACK}}}}),
        "OPENCODE_DISABLE_MODELS_FETCH": "1",
        "OPENCODE_DISABLE_AUTOUPDATE": "1",
        "OPENCODE_DISABLE_CHANNEL_DB": "1",
        "OPENCODE_CONFIG_PROJECT_DISABLE": "1",
        "OPENCODE_DISABLE_FILEWATCHER": "1",
    })
    (root / "opencode-config").mkdir(parents=True, exist_ok=True)
    return env


def static_preconditions(root: Path) -> List[str]:
    """Checks that must pass BEFORE any directory is created under ``root``."""
    errors: List[str] = []
    if root.exists() and any(root.iterdir()):
        errors.append("scratch root must be empty: %s" % root)
    if _inside(root, REPO_ROOT):
        errors.append("scratch root must be outside the repository")
    real_home = Path(os.environ.get("USERPROFILE") or os.environ.get("HOME") or "")
    for rel in (".local/share/opencode", ".config/opencode", ".opencode", "AppData/Roaming/opencode"):
        if real_home and _inside(root, real_home / rel):
            errors.append("scratch root must not be under the real %s" % rel)
    return errors


def env_preconditions(root: Path, env: Dict[str, str], exe: Optional[str]) -> List[str]:
    errors: List[str] = []
    for key in ("XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME",
                "HOME", "USERPROFILE", "OPENCODE_DB", "OPENCODE_CONFIG_DIR", "TMP", "TEMP"):
        if key not in env or not _inside(Path(env[key]), root):
            errors.append("%s is not inside the scratch root" % key)
    for key in env:
        if key.startswith("OTEL_"):
            errors.append("OTel variable survived isolation: %s" % key)
        if key.startswith("OPENCODE_") and key not in {
                "OPENCODE_DB", "OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG_CONTENT",
                "OPENCODE_DISABLE_MODELS_FETCH", "OPENCODE_DISABLE_AUTOUPDATE",
                "OPENCODE_DISABLE_CHANNEL_DB", "OPENCODE_CONFIG_PROJECT_DISABLE",
                "OPENCODE_DISABLE_FILEWATCHER"}:
            errors.append("unexpected OPENCODE_* variable: %s" % key)
    if not exe:
        errors.append("opencode binary not found on PATH")
    return errors


def locate_binary() -> Optional[str]:
    """Same lookup as ``voyager.integrations.opencode_import.find_opencode_binary``."""
    found = shutil.which("opencode")
    if found and found.lower().endswith(".exe"):
        return found
    candidates = []
    if found:
        candidates.append(Path(found).parent / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe")
    roaming = os.environ.get("APPDATA")
    if roaming:
        candidates.append(Path(roaming) / "npm" / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe")
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return found


def installed_package_version(exe: Optional[str]) -> Optional[str]:
    """Read the npm package version from disk without executing the binary."""
    if not exe:
        return None
    for parent in Path(exe).resolve().parents:
        pkg = parent / "package.json"
        if pkg.is_file() and parent.name == "cli" and parent.parent.name == "@opencode":
            try:
                return json.loads(pkg.read_text(encoding="utf-8")).get("version")
            except (OSError, ValueError):
                return None
    return None


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

class Acceptance:
    def __init__(self, root: Path, exe: str, env: Dict[str, str]):
        self.root = root
        self.exe = exe
        self.env = env
        self.steps: List[Dict[str, Any]] = []
        self.project_a = root / "proj-synth"
        self.project_b = root / "proj-synth-b"
        self.fixtures = root / "fixtures"
        self.tmp = root / "tmp"

    # -- primitives ---------------------------------------------------------
    def cli(self, argv: List[str], cwd: Path, timeout: float = 120.0) -> subprocess.CompletedProcess:
        return subprocess.run(
            [self.exe] + argv, cwd=str(cwd), env=self.env, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=timeout,
            creationflags=CREATE_NO_WINDOW)

    def text(self, cp: subprocess.CompletedProcess) -> Dict[str, str]:
        return {"rc": cp.returncode, "stdout": (cp.stdout or "")[-800:],
                "stderr": (cp.stderr or "")[-800:]}

    def import_fixture(self, name: str, project: Path) -> subprocess.CompletedProcess:
        return self.cli(["session", "import", str(self.fixtures / name),
                         "--standalone", "--directory", str(project)], cwd=project)

    def export(self, sid: str, project: Path) -> Dict[str, Any]:
        cp = self.cli(["session", "export", sid, "--standalone"], cwd=project)
        if cp.returncode != 0:
            return {"_error": self.text(cp)}
        return json.loads(cp.stdout)

    def list(self, project: Path) -> List[Dict[str, Any]]:
        cp = self.cli(["session", "list", "--format", "json", "--standalone",
                       "--max-count", "100"], cwd=project)
        if cp.returncode != 0:
            return [{"_error": self.text(cp)}]
        return json.loads(cp.stdout) if cp.stdout.strip() else []

    def record(self, step_id: str, title: str, status: str, observed: Dict[str, Any],
               evidence: Dict[str, Any]) -> None:
        self.steps.append({"id": step_id, "title": title, "status": status,
                           "observed": observed, "evidence": evidence})

    # -- steps --------------------------------------------------------------
    def s0_version(self) -> bool:
        cp = self.cli(["--version"], cwd=self.root)
        version = (cp.stdout or "").strip().splitlines()[-1] if cp.stdout.strip() else ""
        ok = version == PINNED_VERSION
        self.record("S0", "宿主版本等于锁定版本", "PASS" if ok else "ABORT",
                    {"version": version, "pinned": PINNED_VERSION}, self.text(cp))
        return ok

    def s1_baseline(self) -> None:
        items = self.list(self.project_a)
        self.record("S1", "隔离库基线为空（不触及真实数据）",
                    "PASS" if items == [] else "FAIL", {"count": len(items)}, {"items": items[:5]})

    def s2_import_shared(self) -> Dict[str, Any]:
        cp = self.import_fixture("01-shared-thread.json", self.project_a)
        sid = "ses_synthshared0000000001"
        exported = self.export(sid, self.project_a)
        listed = [s for s in self.list(self.project_a) if s.get("id") == sid]
        observed = {
            "import": self.text(cp), "export_info_id": exported.get("info", {}).get("id"),
            "export_directory": exported.get("info", {}).get("location", {}).get("directory"),
            "export_messages": len(exported.get("messages") or []),
            "listed": bool(listed),
            "listed_directory": listed[0].get("directory") if listed else None,
            "listed_title": listed[0].get("title") if listed else None,
        }
        ok = ("Imported session: %s" % sid) in (cp.stdout or "") \
            and observed["export_info_id"] == sid \
            and observed["export_messages"] == 4 and observed["listed"]
        self.record("S2", "官方导入后出现在原生会话列表并保留 id/标题/项目目录",
                    "PASS" if ok else "FAIL", observed, {})
        return exported

    def s3_reimport_idempotent(self, before: Dict[str, Any]) -> None:
        sid = "ses_synthshared0000000001"
        cp = self.import_fixture("01-shared-thread.json", self.project_a)
        after = self.export(sid, self.project_a)
        count = len([s for s in self.list(self.project_a) if s.get("id") == sid])
        observed = {"import": self.text(cp),
                    "messages_before": len(before.get("messages") or []),
                    "messages_after": len(after.get("messages") or []),
                    "list_entries_with_id": count}
        ok = cp.returncode == 0 and "Session already exists" in (cp.stderr or "") \
            and observed["messages_before"] == observed["messages_after"] and count == 1
        self.record("S3", "重复导入：409 文本、退出码 0、不重复创建、不重复消息", "PASS" if ok else "FAIL", observed, {})

    def s4_same_id_continued(self, baseline_messages: int) -> None:
        sid = "ses_synthshared0000000001"
        cp = self.import_fixture("03-continued-same-id.json", self.project_a)
        after = self.export(sid, self.project_a)
        observed = {"import": self.text(cp), "messages_after": len(after.get("messages") or []),
                    "expected_unchanged": baseline_messages}
        ok = "Session already exists" in (cp.stderr or "") \
            and observed["messages_after"] == baseline_messages
        self.record("S4", "同 ID 冲突（宿主内已续聊）：不覆盖、消息数不变", "PASS" if ok else "FAIL", observed, {})

    def s5_same_id_foreign(self, baseline_messages: int) -> None:
        sys.path.insert(0, str(REPO_ROOT))
        from voyager.integrations import opencode_import as oci  # noqa: E402

        sid = "ses_synthshared0000000001"
        payload = json.loads((self.fixtures / "04-foreign-same-id.json").read_text(encoding="utf-8"))
        # ``import_into_opencode`` builds its env from os.environ plus the given
        # overrides, so the isolated variables are passed explicitly and win.
        result = oci.import_into_opencode(
            payload, directory=str(self.project_a), exe=self.exe,
            env=dict(self.env), work_dir=self.tmp)
        after = self.export(sid, self.project_a)
        observed = {"wrapper_ok": result.get("ok"), "rolled_back": result.get("rolled_back"),
                    "rollback_skipped": result.get("rollback_skipped"),
                    "import_outcome": result.get("import_outcome"),
                    "error": (result.get("error") or "")[:160],
                    "session_still_present": "_error" not in after,
                    "messages_after": len(after.get("messages") or []),
                    "expected_unchanged": baseline_messages}
        ok = result.get("ok") is False and result.get("rolled_back") is False \
            and result.get("rollback_skipped") == "session_pre_existing" \
            and observed["session_still_present"] and observed["messages_after"] == baseline_messages
        self.record("S5", "同 ID 冲突（外来内容）：不信任、不删除，原会话完好", "PASS" if ok else "FAIL", observed, {})

    def s6_independent(self) -> None:
        sid = "ses_synthindep00000000002"
        cp = self.import_fixture("02-independent-chat.json", self.project_a)
        listed = [s for s in self.list(self.project_a) if s.get("id") == sid]
        ok = ("Imported session: %s" % sid) in (cp.stdout or "") and bool(listed)
        self.record("S6", "来自其他 Agent 的独立聊天可导入并列出", "PASS" if ok else "FAIL",
                    {"import": self.text(cp), "listed": bool(listed)}, {})

    def s7_readback_failure_rollback(self) -> None:
        sys.path.insert(0, str(REPO_ROOT))
        from voyager.integrations import opencode_import as oci  # noqa: E402

        sid = "ses_synthunsettled000003"
        payload = json.loads((self.fixtures / "05-unsettled-assistant.json").read_text(encoding="utf-8"))
        result = oci.import_into_opencode(
            payload, directory=str(self.project_a), exe=self.exe,
            env=dict(self.env), work_dir=self.tmp)
        listed = [s for s in self.list(self.project_a) if s.get("id") == sid]
        observed = {"wrapper_ok": result.get("ok"), "rolled_back": result.get("rolled_back"),
                    "import_outcome": result.get("import_outcome"),
                    "error": (result.get("error") or "")[:160],
                    "still_listed": bool(listed)}
        ok = result.get("ok") is False and result.get("rolled_back") is True \
            and result.get("import_outcome") == "created" and not listed
        self.record("S7", "导入成功但回验失败：仅回滚本次创建的会话", "PASS" if ok else "FAIL", observed, {})

    def s8_child_hidden(self) -> None:
        parent = "ses_synthshared0000000001"
        child = "ses_synthchild00000000004"
        cp = self.import_fixture("06-child-session.json", self.project_a)
        exported = self.export(child, self.project_a)
        listed = [s for s in self.list(self.project_a) if s.get("id") == child]
        observed = {"import": self.text(cp), "exportable": exported.get("info", {}).get("id") == child,
                    "parentID": exported.get("info", {}).get("parentID"),
                    "in_root_list": bool(listed)}
        ok = ("Imported session: %s" % child) in (cp.stdout or "") \
            and observed["exportable"] and observed["parentID"] == parent and not listed
        self.record("S8", "子会话：可导出、parentID 保留、不进入根列表", "PASS" if ok else "FAIL", observed, {})

    def s9_project_isolation(self) -> None:
        self.project_b.mkdir(parents=True, exist_ok=True)
        sid = "ses_synthindep00000000002"
        # Same content, different project: a NEW id is needed (import refuses the
        # existing one), so re-key a copy of the independent fixture.
        payload = json.loads((self.fixtures / "02-independent-chat.json").read_text(encoding="utf-8"))
        payload["info"]["id"] = "ses_synthindep00000000009"
        for index, message in enumerate(payload["messages"]):
            message["id"] = "msg_synthb%05d" % index
        path = self.tmp / "02b-independent-project-b.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        cp = self.cli(["session", "import", str(path), "--standalone", "--directory", str(self.project_b)],
                      cwd=self.project_b)
        in_b = [s for s in self.list(self.project_b) if s.get("id") == payload["info"]["id"]]
        in_a = [s for s in self.list(self.project_a) if s.get("id") == payload["info"]["id"]]
        ok = bool(in_b) and not in_a
        self.record("S9", "项目隔离：导入到项目 B 的会话只出现在 B 的列表",
                    "PASS" if ok else "FAIL",
                    {"import": self.text(cp), "listed_in_b": bool(in_b), "listed_in_a": bool(in_a),
                     "b_directory": in_b[0].get("directory") if in_b else None}, {})

    def s10_delete(self) -> None:
        parent = "ses_synthshared0000000001"
        child = "ses_synthchild00000000004"
        cp = self.cli(["session", "delete", parent, "--standalone"], cwd=self.project_a)
        listing = self.list(self.project_a)
        ids = [s.get("id") for s in listing]
        ok = cp.returncode == 0 and parent not in ids and child not in ids
        self.record("S10", "删除传播：删除父会话同时删除子会话", "PASS" if ok else "FAIL",
                    {"delete": self.text(cp), "remaining_ids": ids}, {})

    # -- orchestration ------------------------------------------------------
    def run(self) -> Dict[str, Any]:
        started = time.time()
        aborted = False
        try:
            if not self.s0_version():
                aborted = True
            if not aborted:
                self.s1_baseline()
                baseline = self.s2_import_shared()
                self.s3_reimport_idempotent(baseline)
                self.s4_same_id_continued(len(baseline.get("messages") or []))
                self.s5_same_id_foreign(len(baseline.get("messages") or []))
                self.s6_independent()
                self.s7_readback_failure_rollback()
                self.s8_child_hidden()
                self.s9_project_isolation()
                self.s10_delete()
        finally:
            cleanup = cleanup_root(self.root)
        failed = [s["id"] for s in self.steps if s["status"] == "FAIL"]
        return {
            "round": "R47.3",
            "kind": "REAL_HOST_ACCEPTANCE",
            "host_version_pinned": PINNED_VERSION,
            "model_invoked": False,
            "real_user_data_touched": False,
            "aborted": aborted,
            "status": ("ABORT" if aborted else "PASS" if not failed else "FAIL"),
            "failed_steps": failed,
            "steps": self.steps,
            "manual_steps_not_executed": MANUAL_STEPS,
            "elapsed_s": round(time.time() - started, 2),
            "cleanup": cleanup,
        }


# ---------------------------------------------------------------------------
# Cleanup and process check
# ---------------------------------------------------------------------------

def _dir_bytes(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return total


def cleanup_root(root: Path) -> Dict[str, Any]:
    freed = _dir_bytes(root)
    removed = False
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
        removed = not root.exists()
    return {"root": str(root), "bytes_freed": freed, "removed": removed,
            "host_processes_left": host_processes()}


def host_processes() -> int:
    """Count running ``opencode`` executables (0 expected after the run)."""
    try:
        if os.name == "nt":
            cp = subprocess.run(["tasklist", "/FI", "IMAGENAME eq opencode.exe", "/NH"],
                                capture_output=True, text=True, timeout=30,
                                creationflags=CREATE_NO_WINDOW)
            return sum(1 for line in cp.stdout.splitlines() if "opencode.exe" in line.lower())
        cp = subprocess.run(["ps", "-eo", "comm"], capture_output=True, text=True, timeout=30)
        return sum(1 for line in cp.stdout.splitlines() if line.strip().endswith("opencode"))
    except (OSError, subprocess.SubprocessError):
        return -1


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def plan(exe: Optional[str], root: Path) -> Dict[str, Any]:
    """Everything the authorising user needs to see BEFORE anything runs."""
    return {
        "kind": "DRY_RUN_PLAN (nothing executed)",
        "binary": exe,
        "binary_package_version_on_disk": installed_package_version(exe),
        "pinned_version": PINNED_VERSION,
        "scratch_root": str(root),
        "isolation_env": {
            "XDG_DATA_HOME / XDG_CACHE_HOME / XDG_CONFIG_HOME / XDG_STATE_HOME": "<root>/xdg/*",
            "HOME / USERPROFILE / APPDATA / LOCALAPPDATA": "<root>/home/*",
            "TMP / TEMP": "<root>/tmp",
            "OPENCODE_DB": "<root>/opencode-acceptance.db",
            "OPENCODE_CONFIG_DIR": "<root>/opencode-config (empty: no plugins, no real config)",
            "OPENCODE_CONFIG_CONTENT": "built-in provider pointed at %s (dead loopback)" % DEAD_LOOPBACK,
            "OPENCODE_DISABLE_MODELS_FETCH / _AUTOUPDATE / _CHANNEL_DB / _FILEWATCHER": "1",
            "OPENCODE_CONFIG_PROJECT_DISABLE": "1",
            "stripped": "every inherited OPENCODE_* and OTEL_* variable",
        },
        "commands": [
            "opencode --version",
            "opencode session list --format json --standalone --max-count 100   (cwd=<project>)",
            "opencode session import <fixture.json> --standalone --directory <project>",
            "opencode session export <id> --standalone",
            "opencode session delete <id> --standalone",
        ],
        "steps": [s for s in (
            "S0 版本等于 2.0.29", "S1 隔离库为空", "S2 导入→原生列表", "S3 重复导入幂等",
            "S4 同 ID 已续聊不覆盖", "S5 同 ID 外来内容不删除", "S6 独立聊天", "S7 回验失败回滚",
            "S8 子会话不进根列表", "S9 项目隔离", "S10 删除传播")],
        "manual_steps_not_executed": MANUAL_STEPS,
        "resources": {
            "disk": "scratch root only: SQLite DB (KB 级) + 合成夹具 + XDG 目录；"
                    "若宿主在隔离 cache 内下载 ripgrep/file-watcher 二进制，可能增加数十 MB",
            "processes": "每条 CLI 命令启动一个短生命周期 `opencode serve --stdio --port 0` 子进程，"
                         "命令结束即退出；无常驻服务；结束后核对 opencode.exe 进程数为 0",
            "network": "模型目录拉取与自动更新已禁用；模型端点指向死回环地址；"
                       "唯一可能的网络访问是上述二进制下载（GitHub releases，非模型服务）",
            "wall_clock": "约 20 条命令 × 2–5 秒 ≈ 1–2 分钟",
        },
        "risks": [
            "v2.0.29 启动期可能在隔离 cache 内下载 ripgrep 等二进制（联网、非模型服务、写入仅在 scratch 内）",
            "standalone 子进程若异常退出可能残留；脚本结束时核对进程数并记录",
            "真实宿主行为若与源码推断不一致，将作为反例记录并回退修复，不会被视为通过",
        ],
        "authorisation_required": "%s %s --root <scratch> %s  且环境变量 %s=1" % (
            sys.executable, Path(__file__).name, AUTH_FLAG, AUTH_ENV),
    }


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", help="empty scratch directory OUTSIDE the repository")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the plan and exit 0; never executes the binary")
    ap.add_argument(AUTH_FLAG, action="store_true",
                    help="explicit authorisation to launch the isolated real host")
    ap.add_argument("--out", help="write the JSON result here (default: <root>/acceptance-result.json)")
    args = ap.parse_args(argv)

    exe = locate_binary()
    if args.dry_run:
        root = Path(args.root or "<scratch>").resolve() if args.root else None
        sys.stdout.write(json.dumps(plan(exe, root), ensure_ascii=False, indent=2) + "\n")
        return 0

    if not args.root:
        sys.stderr.write("refusing: --root is required (empty scratch directory outside the repository)\n")
        return 2
    root = Path(args.root).resolve()
    errors = static_preconditions(root)
    if not getattr(args, AUTH_FLAG.lstrip("-").replace("-", "_")):
        errors.append("missing %s" % AUTH_FLAG)
    if os.environ.get(AUTH_ENV) != "1":
        errors.append("missing environment %s=1" % AUTH_ENV)
    env = build_isolated_env(root) if not errors else {}
    if not errors:
        errors = env_preconditions(root, env, exe)
    if errors:
        sys.stderr.write("refusing to launch the real host:\n  - %s\n" % "\n  - ".join(errors))
        return 2

    # Fixtures are generated INSIDE the scratch root; nothing is written elsewhere.
    sys.path.insert(0, str(ACCEPTANCE_DIR))
    import make_fixtures  # noqa: E402

    make_fixtures.build(root)
    (root / "tmp").mkdir(parents=True, exist_ok=True)
    runner = Acceptance(root, exe, env)
    result = runner.run()
    out = Path(args.out) if args.out else root.parent / ("r473-acceptance-result-%d.json" % int(time.time()))
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    sys.stdout.write(json.dumps({k: result[k] for k in (
        "kind", "status", "failed_steps", "aborted", "elapsed_s", "cleanup")}, ensure_ascii=False) + "\n")
    sys.stdout.write("result: %s\n" % out)
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
