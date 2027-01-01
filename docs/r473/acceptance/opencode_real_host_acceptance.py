"""R47.3 / R47.3-A — isolated, model-free REAL-HOST acceptance for OpenCode's
official session-management contract (pinned: OpenCode 2.0.29,
anomalyco/opencode @ 042d0832).

Authorised command set (nothing else is ever executed against the host):
``opencode --version``, ``session list``, ``session import``, ``session
export``, ``session delete`` -- every session command with ``--standalone``.
No interactive agent, GUI, TUI, prompt or model call.  All data is the
synthetic fixture set from ``make_fixtures.py``.

Guards (all must hold, else exit 2 before anything is spawned):
* ``--i-authorize-isolated-host-run`` AND env ``SESSIONFLOW_R473_HOST_ACCEPTANCE=1``;
* the scratch root is empty, outside the repository and not under the real
  OpenCode data/config directories;
* the child environment is an ALLOWLIST (OS variables + isolated paths + the
  OpenCode switches set here + dead-loopback proxies); every isolation
  variable resolves INSIDE the scratch root; no secret-looking name, no
  ``OTEL_*``, no inherited proxy or service parameter survives;
* the located binary reports exactly the pinned version (S0) -- a different
  version is evidence drift and aborts the run instead of "passing".

Isolation, read from the 2.0.29 source: ``Global.Path`` uses the four XDG
roots and ``os.homedir()``; the database is ``OPENCODE_DB`` resolved against the
data dir (``cli/src/database-path.ts``); ``models.fetch`` follows
``OPENCODE_DISABLE_MODELS_FETCH`` and the updater is skipped under
``OPENCODE_DISABLE_AUTOUPDATE`` (``cli/src/server-process.ts``,
``services/updater.ts``); the only binary download (ripgrep,
``core/src/ripgrep/binary.ts``) is lazy on first grep/glob use, never on the
session commands, and goes through ``FetchHttpClient`` (proxy-aware); OTel is
only enabled by ``OTEL_EXPORTER_OTLP_ENDPOINT``.  ``--standalone`` always
starts its own ``opencode serve --stdio --port 0`` child bound to 127.0.0.1
and never calls ``Service.discover``, so it cannot connect to a running user
service (``cli/src/services/server-connection.ts`` L41-43).

Network isolation is layered because kernel-level egress blocking is not
available to this process (not elevated; a per-program firewall rule would also
hit the user's own running OpenCode service): (1) every switch above,
(2) ``HTTP(S)_PROXY`` pointed at a dead loopback port for every fetch-based
code path, ``NO_PROXY`` limited to loopback so the standalone client/server
link still works, (3) a TCP monitor of the spawned processes (whole table every ~50 ms, pid set
refreshed every ~0.5 s, rows attributed by pid) -- the first non-loopback connection, or any contact with the user service's
listening port, aborts the run and is recorded.

Budgets: ``PER_COMMAND_TIMEOUT_S`` per command, ``OVERALL_DEADLINE_S`` for the
whole run, ``MAX_SCRATCH_BYTES`` for the scratch root.  Deletion is limited to
the isolated database AND to sessions this run can prove it created.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import stat
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

REPO_ROOT = Path(__file__).resolve().parents[3]
ACCEPTANCE_DIR = Path(__file__).resolve().parent
AUTH_FLAG = "--i-authorize-isolated-host-run"
AUTH_ENV = "SESSIONFLOW_R473_HOST_ACCEPTANCE"
PINNED_VERSION = "2.0.29"
PINNED_SOURCE_COMMIT = "042d0832f5f3a73eaa039a58a7d565776f6d4290"
DEAD_LOOPBACK = "http://127.0.0.1:1/v1"
DEAD_PROXY = "http://127.0.0.1:9"
NO_PROXY = "127.0.0.1,localhost,::1"
IS_WINDOWS = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

PER_COMMAND_TIMEOUT_S = 120.0
OVERALL_DEADLINE_S = 900.0
MAX_SCRATCH_BYTES = 500 * 1024 * 1024

#: OS variables a child needs to start and open sockets.  Everything else the
#: parent had -- API keys, OAuth tokens, proxy credentials, provider settings,
#: service connection parameters -- is dropped.
PASSTHROUGH_VARS = (("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "OS",
                     "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER", "NUMBER_OF_PROCESSORS")
                    if IS_WINDOWS else ("PATH", "LANG", "LC_ALL", "TZ"))
DIR_VARS = ("XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME",
            "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TMP", "TEMP")
PROXY_VARS = (("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")
              if IS_WINDOWS else ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                                  "http_proxy", "https_proxy", "all_proxy"))
NO_PROXY_VARS = ("NO_PROXY",) if IS_WINDOWS else ("NO_PROXY", "no_proxy")
#: The only OPENCODE_* variables the child may see.
OPENCODE_SETTINGS: Dict[str, str] = {
    "OPENCODE_DISABLE_MODELS_FETCH": "1",
    "OPENCODE_DISABLE_AUTOUPDATE": "1",
    "OPENCODE_DISABLE_CHANNEL_DB": "1",
    "OPENCODE_CONFIG_PROJECT_DISABLE": "1",
    "OPENCODE_DISABLE_FILEWATCHER": "1",
    "OPENCODE_DISABLE_FFF": "1",
    "OPENCODE_DISABLE_EMBEDDED_WEB_UI": "1",
}
OPENCODE_PATH_VARS = ("OPENCODE_DB", "OPENCODE_CONFIG_DIR")
ALLOWED_KEYS = (set(PASSTHROUGH_VARS) | set(DIR_VARS) | set(PROXY_VARS) | set(NO_PROXY_VARS)
                | set(OPENCODE_SETTINGS) | set(OPENCODE_PATH_VARS) | {"OPENCODE_CONFIG_CONTENT"})
SECRET_NAME = re.compile(r"(API_KEY|TOKEN|SECRET|PASSWORD|OAUTH|CREDENTIAL)", re.I)

MANUAL_STEPS = [
    {"id": "M1", "title": "TUI：在 /sessions 选择器中看到并打开导入的原生会话",
     "why_manual": "交互式终端；本轮授权不包括 TUI", "verified": False},
    {"id": "M2", "title": "Desktop/Web：首页项目分组中看到并点击该聊天",
     "why_manual": "图形界面；2.0.29 无会话深链；本轮授权不包括 GUI", "verified": False},
    {"id": "M3", "title": "模型上下文消费：在导入会话中发送消息",
     "why_manual": "需要模型调用（未授权）", "verified": False},
    {"id": "M4", "title": "真实新消息回流到共享逻辑聊天",
     "why_manual": "需要用户在宿主内真实发送消息（模型调用）", "verified": False},
]

EVIDENCE_LAYERS = {
    "SOURCE": "官方源码级证据（anomalyco/opencode @ 042d0832）",
    "REAL_CLI": "真实 CLI 会话管理证据（本机二进制，隔离 standalone）",
    "REAL_LIST": "真实原生列表查询证据（session list --format json）",
    "DET_ON_REAL": "基于真实导出的隔离确定性证据（sessionFlow 侧逻辑，不是宿主行为）",
    "UNVERIFIED": "尚未在真实宿主验证",
}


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
    """Allowlisted child environment with every host path pinned to ``root``."""
    passthrough = {name.upper() for name in PASSTHROUGH_VARS}
    env: Dict[str, str] = {k: v for k, v in os.environ.items() if k.upper() in passthrough}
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
    for key, path in dirs.items():
        path.mkdir(parents=True, exist_ok=True)
        env[key] = str(path)
    (root / "opencode-config").mkdir(parents=True, exist_ok=True)
    env.update({
        "OPENCODE_DB": str(root / "opencode-acceptance.db"),
        "OPENCODE_CONFIG_DIR": str(root / "opencode-config"),
        "OPENCODE_CONFIG_CONTENT": json.dumps(
            {"provider": {"opencode": {"options": {"baseURL": DEAD_LOOPBACK}}}}),
    })
    env.update(OPENCODE_SETTINGS)
    for name in PROXY_VARS:
        env[name] = DEAD_PROXY
    for name in NO_PROXY_VARS:
        env[name] = NO_PROXY
    return env


def env_preconditions(root: Path, env: Dict[str, str], exe: Optional[str]) -> List[str]:
    errors: List[str] = []
    for key in DIR_VARS + OPENCODE_PATH_VARS:
        if key not in env or not _inside(Path(env[key]), root):
            errors.append("%s is not inside the scratch root" % key)
    for key in env:
        if key not in ALLOWED_KEYS:
            errors.append("variable outside the allowlist: %s" % key)
        if SECRET_NAME.search(key):
            errors.append("secret-looking variable survived isolation: %s" % key)
        if key.startswith("OTEL_"):
            errors.append("OTel variable survived isolation: %s" % key)
    for key in PROXY_VARS:
        if env.get(key) != DEAD_PROXY:
            errors.append("%s is not the dead loopback proxy" % key)
    for key in NO_PROXY_VARS:
        if env.get(key) != NO_PROXY:
            errors.append("%s must be limited to loopback" % key)
    for key, value in OPENCODE_SETTINGS.items():
        if env.get(key) != value:
            errors.append("%s is not set to %s" % (key, value))
    if json.loads(env.get("OPENCODE_CONFIG_CONTENT", "{}")).get("provider", {}).get(
            "opencode", {}).get("options", {}).get("baseURL") != DEAD_LOOPBACK:
        errors.append("built-in provider is not pointed at the dead loopback")
    if not exe:
        errors.append("opencode binary not found on PATH")
    return errors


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


def binary_sha256(exe: Optional[str]) -> Optional[str]:
    if not exe:
        return None
    digest = hashlib.sha256()
    try:
        with open(exe, "rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Processes and network (read-only observation; nothing is ever stopped here)
# ---------------------------------------------------------------------------

def _capture(argv: List[str], timeout: float = 30.0) -> Optional[str]:
    """Run a read-only OS query and return its output.

    Output is decoded as bytes with ``errors="replace"``: these tools print in
    the console code page (Chinese Windows emits GBK), and ``text=True`` with
    a UTF-8 reader dies in the reader thread, leaving ``stdout=None`` WITHOUT
    an exception in the caller -- a silent sampling gap in the first run.
    ``None`` is returned on failure so callers can count it.
    """
    try:
        cp = subprocess.run(argv, capture_output=True, timeout=timeout,
                            creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    return (cp.stdout or b"").decode("utf-8", errors="replace")


def opencode_processes() -> List[Dict[str, Any]]:
    """Every running ``opencode.exe`` with pid, creation time and command line."""
    if not IS_WINDOWS:
        return []
    text = (_capture(["powershell", "-NoProfile", "-Command",
                      "Get-CimInstance Win32_Process -Filter \"Name='opencode.exe'\" | "
                      "Select-Object ProcessId,CreationDate,CommandLine | ConvertTo-Json -Compress"],
                     timeout=60) or "").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    rows = data if isinstance(data, list) else [data]
    return [{"pid": int(r["ProcessId"]), "created": r.get("CreationDate"),
             "cmdline": r.get("CommandLine")} for r in rows if r.get("ProcessId")]


def listening_ports(pid: int) -> List[int]:
    if not IS_WINDOWS:
        return []
    text = _capture(["powershell", "-NoProfile", "-Command",
                     "(Get-NetTCPConnection -OwningProcess %d -State Listen -ErrorAction SilentlyContinue "
                     "| Select-Object -ExpandProperty LocalPort) -join ','" % pid], timeout=60)
    return [int(p) for p in (text or "").strip().split(",") if p.strip().isdigit()]


_PID_ROW = re.compile(r'"opencode\.exe","(\d+)"')


def _opencode_pids_fast() -> Optional[Set[int]]:
    text = _capture(["tasklist", "/FI", "IMAGENAME eq opencode.exe", "/FO", "CSV", "/NH"], timeout=15)
    if text is None:
        return None
    return {int(m.group(1)) for m in _PID_ROW.finditer(text)}


_TCP_ROW = re.compile(r"^\s*TCP\s+(\S+)\s+(\S+)\s+(\S+)\s+(\d+)\s*$")


def _tcp_rows() -> Optional[List[Tuple[str, str, str, int]]]:
    text = _capture(["netstat", "-ano", "-p", "TCP"], timeout=15)
    if text is None:
        return None
    rows = []
    for line in text.splitlines():
        m = _TCP_ROW.match(line)
        if m:
            rows.append((m.group(1), m.group(2), m.group(3), int(m.group(4))))
    return rows


def _is_loopback(endpoint: str) -> bool:
    host = endpoint.rsplit(":", 1)[0].strip("[]")
    return host in ("127.0.0.1", "::1", "0.0.0.0", "::")


Row = Tuple[str, str, str, int]


class NetworkMonitor(threading.Thread):
    """Observes the TCP table and attributes rows to the OpenCode processes
    THIS run spawned.

    Two independent samplers in one thread: the whole TCP table is polled every
    ``row_poll_s`` (~20 Hz) and the set of ``opencode.exe`` pids is refreshed
    every ``pid_refresh_s``.  Rows are attributed after the fact by pid, so a
    short-lived client/server pair is caught even when the two samplers are out
    of step.  The user's pre-existing service (and any opencode.exe that was
    already running) is excluded by pid.  Any non-loopback remote endpoint, or
    any contact with the user service's listening port, is a violation.
    Sampling failures are COUNTED, never swallowed.
    """

    def __init__(self, exclude_pids: Set[int], guarded_ports: Set[int],
                 pid_refresh_s: float = 0.5, row_poll_s: float = 0.05):
        super().__init__(daemon=True)
        self.exclude = set(exclude_pids)
        self.guarded = set(guarded_ports)
        self.pid_refresh_s = pid_refresh_s
        self.row_poll_s = row_poll_s
        self._stop = threading.Event()
        self.row_polls = 0
        self.pid_refreshes = 0
        self.errors = 0
        self.pids: Set[int] = set()
        self.rows: Dict[Row, Tuple[float, float]] = {}
        self.loopback: Set[Tuple[str, str, str]] = set()
        self.non_loopback: Set[Tuple[str, str, str]] = set()
        self.guarded_contacts: Set[Tuple[str, str, str]] = set()
        self.violation = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        last_refresh = 0.0
        while not self._stop.is_set():
            now = time.time()
            rows = _tcp_rows()
            if rows is None:
                self.errors += 1
            else:
                self.row_polls += 1
                for row in rows:
                    first, _ = self.rows.get(row, (now, now))
                    self.rows[row] = (first, now)
                # forget rows nobody has held for a while
                if len(self.rows) > 20000:
                    self.rows = {r: t for r, t in self.rows.items() if now - t[1] < 10}
            if now - last_refresh >= self.pid_refresh_s:
                last_refresh = now
                pids = _opencode_pids_fast()
                if pids is None:
                    self.errors += 1
                else:
                    self.pid_refreshes += 1
                    before = len(self.pids)
                    self.pids |= pids - self.exclude
                    if len(self.pids) != before:
                        self._evaluate()
            self._stop.wait(self.row_poll_s)
        self._evaluate()

    def _evaluate(self) -> None:
        for (local, remote, state, pid) in self.rows:
            if pid not in self.pids:
                continue
            if state != "LISTENING" and not _is_loopback(remote):
                self.non_loopback.add((local, remote, state))
                self.violation.set()
            else:
                self.loopback.add((local, remote, state))
            try:
                if state != "LISTENING" and int(remote.rsplit(":", 1)[1]) in self.guarded:
                    self.guarded_contacts.add((local, remote, state))
                    self.violation.set()
            except (ValueError, IndexError):
                pass

    def summary(self) -> Dict[str, Any]:
        self._evaluate()
        return {"available": IS_WINDOWS,
                "row_polls": self.row_polls, "pid_refreshes": self.pid_refreshes,
                "errors": self.errors, "rows_buffered": len(self.rows),
                "spawned_pids_seen": sorted(self.pids),
                "loopback_endpoints": sorted(self.loopback)[:50],
                "non_loopback_endpoints": sorted(self.non_loopback),
                "user_service_port_contacts": sorted(self.guarded_contacts),
                "violation": self.violation.is_set()}


# ---------------------------------------------------------------------------
# Acceptance
# ---------------------------------------------------------------------------

class NetworkViolation(RuntimeError):
    pass


class Acceptance:
    def __init__(self, root: Path, exe: str, env: Dict[str, str], monitor: NetworkMonitor):
        self.root = root
        self.exe = exe
        self.env = env
        self.monitor = monitor
        self.steps: List[Dict[str, Any]] = []
        self.created: Set[str] = set()      # sessions PROVEN created by this run
        self.peak_scratch = 0
        self.project_a = root / "proj-synth"
        self.project_b = root / "proj-synth-b"
        self.fixtures = root / "fixtures"
        self.tmp = root / "tmp"
        self.db_path = root / "opencode-acceptance.db"
        self.commands = 0
        self.started_at = time.time()

    # -- primitives ---------------------------------------------------------
    def _budget(self) -> None:
        if self.monitor.violation.is_set():
            raise NetworkViolation("network isolation violated; see monitor summary")
        if time.time() - self.started_at > OVERALL_DEADLINE_S:
            raise RuntimeError("overall deadline exceeded (%ss)" % OVERALL_DEADLINE_S)
        size = _dir_bytes(self.root)
        self.peak_scratch = max(self.peak_scratch, size)
        if size > MAX_SCRATCH_BYTES:
            raise RuntimeError("scratch budget exceeded: %d bytes" % size)

    def cli(self, argv: List[str], cwd: Path, timeout: float = PER_COMMAND_TIMEOUT_S
            ) -> subprocess.CompletedProcess:
        self._budget()
        self.commands += 1
        started = time.time()
        cp = subprocess.run(
            [self.exe] + argv, cwd=str(cwd), env=self.env, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=timeout,
            creationflags=CREATE_NO_WINDOW)
        cp.elapsed_s = round(time.time() - started, 2)  # type: ignore[attr-defined]
        return cp

    def popen(self, argv: List[str], cwd: Path) -> subprocess.Popen:
        self._budget()
        self.commands += 1
        return subprocess.Popen(
            [self.exe] + argv, cwd=str(cwd), env=self.env, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW)

    @staticmethod
    def text(cp: subprocess.CompletedProcess) -> Dict[str, Any]:
        return {"rc": cp.returncode, "stdout": (cp.stdout or "")[-1200:],
                "stderr": (cp.stderr or "")[-1200:], "elapsed_s": getattr(cp, "elapsed_s", None)}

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
                       "--max-count", "200"], cwd=project)
        if cp.returncode != 0:
            return [{"_error": self.text(cp)}]
        return json.loads(cp.stdout) if cp.stdout.strip() else []

    def db_bytes(self) -> int:
        return sum(p.stat().st_size for p in (self.db_path, Path(str(self.db_path) + "-wal"),
                                               Path(str(self.db_path) + "-shm")) if p.exists())

    def record(self, step_id: str, title: str, layer: str, status: str,
               observed: Dict[str, Any], evidence: Optional[Dict[str, Any]] = None) -> None:
        self._budget()
        self.steps.append({"id": step_id, "title": title, "evidence_layer": layer,
                           "status": status, "observed": observed, "evidence": evidence or {}})

    @staticmethod
    def _texts(messages: List[Dict[str, Any]]) -> List[Tuple[str, str]]:
        out = []
        for m in messages:
            if m.get("type") == "user":
                out.append(("user", m.get("text") or ""))
            elif m.get("type") == "assistant":
                out.append(("assistant", "\n".join(
                    (p.get("text") or "") for p in (m.get("content") or [])
                    if isinstance(p, dict) and p.get("type") == "text")))
        return out

    def fidelity(self, payload_messages: List[Dict[str, Any]], exported: Dict[str, Any]) -> Dict[str, Any]:
        got = self._texts(exported.get("messages") or [])
        want = self._texts(payload_messages)
        first_diff = next((i for i, (a, b) in enumerate(zip(want, got)) if a != b), None)
        return {"expected": len(want), "exported": len(got),
                "exact_text_match": want == got, "first_mismatch_index": first_diff,
                "total_chars_expected": sum(len(t) for _, t in want),
                "total_chars_exported": sum(len(t) for _, t in got)}

    def load_payload(self, name: str) -> Dict[str, Any]:
        return json.loads((self.fixtures / name).read_text(encoding="utf-8"))

    def load_source_events(self, name: str) -> List[Dict[str, Any]]:
        events = []
        for i, line in enumerate((self.fixtures / name).read_text(encoding="utf-8").splitlines()):
            if line.strip():
                row = json.loads(line)
                events.append({"kind": row["kind"], "role": row["role"], "content": row["text"],
                               "ts": row["ts"], "seq": i})
        return events

    # -- steps --------------------------------------------------------------
    def s0_version(self) -> bool:
        cp = self.cli(["--version"], cwd=self.root)
        # Observed shape on the pinned build: "opencode v2.0.29".
        match = re.search(r"v?(\d+\.\d+\.\d+)", cp.stdout or "")
        version = match.group(1) if match else ""
        ok = version == PINNED_VERSION
        self.record("S0", "官方版本等于锁定版本", EVIDENCE_LAYERS["REAL_CLI"],
                    "PASS" if ok else "ABORT", {"version": version, "pinned": PINNED_VERSION},
                    self.text(cp))
        return ok

    def s1_baseline(self) -> None:
        items = self.list(self.project_a)
        ok = items == []
        self.record("S1", "隔离库基线为空；standalone 子进程仅回环通信", EVIDENCE_LAYERS["REAL_LIST"],
                    "PASS" if ok else "FAIL",
                    {"count": len(items), "db_bytes": self.db_bytes()}, {"items": items[:5]})

    def s2_shared_thread_production_path(self) -> Dict[str, Any]:
        """source JSONL -> events -> build_import_payload -> official import."""
        sys.path.insert(0, str(REPO_ROOT))
        from voyager.integrations import opencode_import as oci  # noqa: E402

        events = self.load_source_events("01-shared-thread.source.jsonl")
        source_bytes = (self.fixtures / "01-shared-thread.source.jsonl").stat().st_size
        # The fixture's own id/title, so the fixture-driven steps below (repeat
        # import, same-id conflicts, child session) target THIS native session.
        reference = self.load_payload("01-shared-thread.json")
        sid = reference["info"]["id"]
        payload = oci.build_import_payload(events, session_id=sid,
                                           title=reference["info"]["title"],
                                           directory=str(self.project_a))
        payload_bytes = len(json.dumps({"info": payload["info"], "messages": payload["messages"]},
                                       ensure_ascii=False, indent=2).encode("utf-8"))
        before = self.db_bytes()
        result = oci.import_into_opencode(payload, directory=str(self.project_a), exe=self.exe,
                                          env=dict(self.env), work_dir=self.tmp)
        after = self.db_bytes()
        exported = self.export(sid, self.project_a)
        listed = [s for s in self.list(self.project_a) if s.get("id") == sid]
        fid = self.fidelity(payload["messages"], exported) if "_error" not in exported else {}
        requested = str(self.project_a.resolve())
        directory_ok = bool(listed) and Path(listed[0].get("directory", "")).resolve() == Path(requested)
        observed = {
            "wrapper_ok": result.get("ok"), "import_outcome": result.get("import_outcome"),
            "verified_session_id": result.get("verified_session_id"),
            "verified_directory": result.get("verified_directory"),
            "export_id": exported.get("info", {}).get("id"),
            "export_directory": exported.get("info", {}).get("location", {}).get("directory"),
            "export_title": exported.get("info", {}).get("title"),
            "listed": bool(listed), "listed_directory": listed[0].get("directory") if listed else None,
            "listed_title": listed[0].get("title") if listed else None,
            "listed_project_id": listed[0].get("projectId") if listed else None,
            "directory_matches_project_a": directory_ok,
            "fidelity": fid,
            "storage": {"source_history_bytes": source_bytes, "payload_json_bytes": payload_bytes,
                        "db_bytes_before": before, "db_bytes_after": after, "db_growth_bytes": after - before},
        }
        if result.get("import_outcome") == "created":
            self.created.add(sid)
        ok = (result.get("ok") is True and result.get("import_outcome") == "created"
              and observed["export_id"] == sid and directory_ok
              and observed["export_directory"] and Path(observed["export_directory"]).resolve() == Path(requested)
              and fid.get("exact_text_match") is True and fid.get("expected") == fid.get("exported") > 0)
        self.record("S2", "官方导入实际创建合成原生会话；列表可见；id/目录正确；导出回验逐字一致",
                    EVIDENCE_LAYERS["REAL_CLI"], "PASS" if ok else "FAIL", observed,
                    {"wrapper_error": (result.get("error") or "")[:300]})
        return payload

    def s3_repeat_import(self, payload: Dict[str, Any]) -> None:
        sys.path.insert(0, str(REPO_ROOT))
        from voyager.integrations import opencode_import as oci  # noqa: E402

        sid = payload["info"]["id"]
        before = self.db_bytes()
        direct = self.import_fixture("01-shared-thread.json", self.project_a)
        result = oci.import_into_opencode(payload, directory=str(self.project_a), exe=self.exe,
                                          env=dict(self.env), work_dir=self.tmp)
        after = self.db_bytes()
        exported = self.export(sid, self.project_a)
        count = len([s for s in self.list(self.project_a) if s.get("id") == sid])
        observed = {"direct_import": self.text(direct), "wrapper_ok": result.get("ok"),
                    "wrapper_outcome": result.get("import_outcome"), "already_existed": result.get("already_existed"),
                    "message_delta": result.get("message_delta"),
                    "messages_after": len(exported.get("messages") or []),
                    "list_entries_with_id": count,
                    "storage": {"db_bytes_before": before, "db_bytes_after": after,
                                "db_growth_bytes": after - before}}
        ok = ("Session already exists" in (direct.stderr or "") and direct.returncode == 0
              and result.get("import_outcome") == "already_exists" and result.get("ok") is True
              and result.get("message_delta") == 0 and count == 1)
        self.record("S3", "重复导入：409 文本、退出码 0、不重复创建、不重复消息、存储不增长",
                    EVIDENCE_LAYERS["REAL_CLI"], "PASS" if ok else "FAIL", observed, {})

    def s4_same_id_continued(self, baseline: int) -> None:
        sid = "ses_synthshared0000000001"
        target = self.payload_by_id(sid)
        cp = self.import_fixture("03-continued-same-id.json", self.project_a)
        exported = self.export(sid, self.project_a)
        observed = {"import": self.text(cp), "messages_after": len(exported.get("messages") or []),
                    "expected_unchanged": baseline, "target": target}
        ok = "Session already exists" in (cp.stderr or "") and observed["messages_after"] == baseline
        self.record("S4", "同 ID 冲突（宿主内已续聊）：不覆盖、消息数不变",
                    EVIDENCE_LAYERS["REAL_CLI"], "PASS" if ok else "FAIL", observed, {})

    def s5_same_id_foreign(self) -> None:
        sys.path.insert(0, str(REPO_ROOT))
        from voyager.integrations import opencode_import as oci  # noqa: E402

        sid = "ses_synthshared0000000001"
        target = self.payload_by_id(sid)
        payload = self.load_payload("04-foreign-same-id.json")
        payload["info"]["id"] = target["info"]["id"]
        result = oci.import_into_opencode(payload, directory=str(self.project_a), exe=self.exe,
                                          env=dict(self.env), work_dir=self.tmp)
        exported = self.export(target["info"]["id"], self.project_a)
        observed = {"wrapper_ok": result.get("ok"), "rolled_back": result.get("rolled_back"),
                    "rollback_skipped": result.get("rollback_skipped"),
                    "import_outcome": result.get("import_outcome"),
                    "error": (result.get("error") or "")[:200],
                    "session_still_present": "_error" not in exported,
                    "messages_after": len(exported.get("messages") or [])}
        ok = (result.get("ok") is False and result.get("rolled_back") is False
              and result.get("rollback_skipped") == "session_pre_existing"
              and observed["session_still_present"]
              and observed["messages_after"] == len(target["messages"]))
        self.record("S5", "同 ID 冲突（外来内容）：不信任、不删除，既有会话完好",
                    EVIDENCE_LAYERS["REAL_CLI"], "PASS" if ok else "FAIL", observed, {})

    def payload_by_id(self, sid: str) -> Dict[str, Any]:
        for path in sorted(self.fixtures.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            if data["info"]["id"] == sid and "parentID" not in data["info"]:
                return data
        raise KeyError(sid)

    def s6_independent_and_large(self) -> None:
        sid = "ses_synthindep00000000002"
        cp = self.import_fixture("02-independent-chat.json", self.project_a)
        listed = [s for s in self.list(self.project_a) if s.get("id") == sid]
        ok = ("Imported session: %s" % sid) in (cp.stdout or "") and bool(listed)
        if ok:
            self.created.add(sid)
        self.record("S6", "来自其他 Agent 的独立聊天可导入并列出", EVIDENCE_LAYERS["REAL_LIST"],
                    "PASS" if ok else "FAIL", {"import": self.text(cp), "listed": bool(listed)}, {})

        # S6b: full import of a larger synthetic history through the production path.
        sys.path.insert(0, str(REPO_ROOT))
        from voyager.integrations import opencode_import as oci  # noqa: E402

        events = self.load_source_events("07-large-history.source.jsonl")
        source_bytes = (self.fixtures / "07-large-history.source.jsonl").stat().st_size
        sid = oci.deterministic_session_id("synth-large-history-1", events)
        payload = oci.build_import_payload(events, session_id=sid, title="大历史完整导入（合成数据）",
                                           directory=str(self.project_a))
        payload_bytes = len(json.dumps({"info": payload["info"], "messages": payload["messages"]},
                                       ensure_ascii=False, indent=2).encode("utf-8"))
        before = self.db_bytes()
        started = time.time()
        result = oci.import_into_opencode(payload, directory=str(self.project_a), exe=self.exe,
                                          env=dict(self.env), work_dir=self.tmp)
        elapsed = round(time.time() - started, 2)
        after = self.db_bytes()
        exported = self.export(sid, self.project_a)
        fid = self.fidelity(payload["messages"], exported) if "_error" not in exported else {}
        listed = [s for s in self.list(self.project_a) if s.get("id") == sid]
        if result.get("import_outcome") == "created":
            self.created.add(sid)
        ok = (result.get("ok") is True and fid.get("exact_text_match") is True
              and fid.get("expected") == fid.get("exported") == len(payload["messages"]) and bool(listed))
        self.record("S6b", "大型合成历史完整导入：无截断、列表可见", EVIDENCE_LAYERS["REAL_CLI"],
                    "PASS" if ok else "FAIL",
                    {"wrapper_ok": result.get("ok"), "fidelity": fid, "listed": bool(listed),
                     "elapsed_s": elapsed,
                     "storage": {"source_history_bytes": source_bytes, "payload_json_bytes": payload_bytes,
                                 "db_bytes_before": before, "db_bytes_after": after,
                                 "db_growth_bytes": after - before}},
                    {"wrapper_error": (result.get("error") or "")[:300]})

    def s7_readback_failure_rollback(self) -> None:
        sys.path.insert(0, str(REPO_ROOT))
        from voyager.integrations import opencode_import as oci  # noqa: E402

        sid = "ses_synthunsettled000003"
        before_ids = sorted(s.get("id") for s in self.list(self.project_a))
        payload = self.load_payload("05-unsettled-assistant.json")
        result = oci.import_into_opencode(payload, directory=str(self.project_a), exe=self.exe,
                                          env=dict(self.env), work_dir=self.tmp)
        after = self.list(self.project_a)
        after_ids = sorted(s.get("id") for s in after)
        observed = {"wrapper_ok": result.get("ok"), "rolled_back": result.get("rolled_back"),
                    "import_outcome": result.get("import_outcome"),
                    "error": (result.get("error") or "")[:200],
                    "still_listed": sid in after_ids,
                    "other_sessions_untouched": [i for i in before_ids if i != sid] == after_ids}
        ok = (result.get("ok") is False and result.get("rolled_back") is True
              and result.get("import_outcome") == "created" and not observed["still_listed"]
              and observed["other_sessions_untouched"])
        self.record("S7", "导入成功但回验失败：只回滚本次创建的会话，其他会话不受影响",
                    EVIDENCE_LAYERS["REAL_CLI"], "PASS" if ok else "FAIL", observed, {})

    def s8_child_hidden(self) -> None:
        parent = "ses_synthshared0000000001"
        child = "ses_synthchild00000000004"
        cp = self.import_fixture("06-child-session.json", self.project_a)
        exported = self.export(child, self.project_a)
        listed = [s for s in self.list(self.project_a) if s.get("id") == child]
        observed = {"import": self.text(cp), "exportable": exported.get("info", {}).get("id") == child,
                    "parentID": exported.get("info", {}).get("parentID"),
                    "in_root_list": bool(listed)}
        if ("Imported session: %s" % child) in (cp.stdout or ""):
            self.created.add(child)
        ok = ("Imported session: %s" % child) in (cp.stdout or "") \
            and observed["exportable"] and observed["parentID"] == parent and not listed
        self.record("S8", "子会话：可导出、parentID 保留、不进入根列表",
                    EVIDENCE_LAYERS["REAL_LIST"], "PASS" if ok else "FAIL", observed, {})

    def s9_project_isolation(self) -> None:
        self.project_b.mkdir(parents=True, exist_ok=True)
        sid = "ses_synthindep00000000009"
        cp = self.import_fixture("08-independent-project-b.json", self.project_b)
        in_b = [s for s in self.list(self.project_b) if s.get("id") == sid]
        in_a = [s for s in self.list(self.project_a) if s.get("id") == sid]
        a_in_b = [s.get("id") for s in self.list(self.project_b) if s.get("id") == "ses_synthshared0000000001"]
        if ("Imported session: %s" % sid) in (cp.stdout or ""):
            self.created.add(sid)
        ok = bool(in_b) and not in_a and not a_in_b
        self.record("S9", "项目隔离：项目 B 的会话只出现在 B 的列表，A 的会话不出现在 B",
                    EVIDENCE_LAYERS["REAL_LIST"], "PASS" if ok else "FAIL",
                    {"import": self.text(cp), "listed_in_b": bool(in_b), "listed_in_a": bool(in_a),
                     "a_shared_listed_in_b": bool(a_in_b),
                     "b_directory": in_b[0].get("directory") if in_b else None}, {})

    def s11_concurrent_import(self) -> None:
        """Two imports of one NEW fixture at once: exactly one process may
        claim creation; the other must see the conflict and delete nothing."""
        sid = "ses_synthconcurrent00007"
        fixture = self.fixtures / "10-concurrent.json"
        procs = [self.popen(["session", "import", str(fixture), "--standalone",
                             "--directory", str(self.project_a)], cwd=self.project_a)
                 for _ in range(2)]
        outs = []
        for p in procs:
            try:
                out, err = p.communicate(timeout=PER_COMMAND_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                p.kill()
                out, err = p.communicate()
            outs.append({"rc": p.returncode, "stdout": (out or "")[-300:], "stderr": (err or "")[-300:]})
        created = [o for o in outs if "Imported session:" in o["stdout"]]
        conflicts = [o for o in outs if "Session already exists" in o["stderr"]]
        exported = self.export(sid, self.project_a)
        count = len([s for s in self.list(self.project_a) if s.get("id") == sid])
        if len(created) == 1:
            self.created.add(sid)
        ok = len(created) == 1 and len(created) + len(conflicts) == 2 and count == 1 \
            and len(exported.get("messages") or []) == 2
        self.record("S11", "并发导入同一会话：仅一个进程确认创建，另一个得到冲突，最终只有一个会话",
                    EVIDENCE_LAYERS["REAL_CLI"], "PASS" if ok else "FAIL",
                    {"processes": outs, "created_claims": len(created), "conflict_claims": len(conflicts),
                     "list_entries_with_id": count, "messages": len(exported.get("messages") or []),
                     "attribution": "只有输出 Imported session 的进程被记为创建者"}, {})

    def s12_unattributable_ownership(self) -> None:
        """A session created OUTSIDE the wrapper's bookkeeping, then a wrapper
        call whose read-back would mismatch: creation cannot be attributed, so
        nothing may be deleted."""
        sys.path.insert(0, str(REPO_ROOT))
        from voyager.integrations import opencode_import as oci  # noqa: E402

        sid = "ses_synthowner0000000006"
        direct = self.import_fixture("09-owner-preexisting.json", self.project_a)
        if ("Imported session: %s" % sid) in (direct.stdout or ""):
            self.created.add(sid)
        payload = self.load_payload("09b-owner-preexisting-longer.json")
        result = oci.import_into_opencode(payload, directory=str(self.project_a), exe=self.exe,
                                          env=dict(self.env), work_dir=self.tmp)
        exported = self.export(sid, self.project_a)
        listed = [s for s in self.list(self.project_a) if s.get("id") == sid]
        observed = {"preexisting_import": self.text(direct), "wrapper_ok": result.get("ok"),
                    "rolled_back": result.get("rolled_back"), "rollback_skipped": result.get("rollback_skipped"),
                    "import_outcome": result.get("import_outcome"),
                    "error": (result.get("error") or "")[:200],
                    "session_still_listed": bool(listed),
                    "messages_after": len(exported.get("messages") or [])}
        ok = (result.get("ok") is False and result.get("rolled_back") is False
              and result.get("rollback_skipped") == "session_pre_existing"
              and observed["session_still_listed"] and observed["messages_after"] == 2)
        self.record("S12", "无法证明由本次创建的会话：回验不匹配也不删除",
                    EVIDENCE_LAYERS["REAL_CLI"], "PASS" if ok else "FAIL", observed, {})

    def s13_lease_pending_contract(self, shared_payload: Dict[str, Any]) -> None:
        """Adapter path on a synthetic sessionFlow index against the real host,
        then the REAL export is indexed and must attach to the same thread."""
        sys.path.insert(0, str(REPO_ROOT))
        from voyager import auto  # noqa: E402
        from voyager import project_identity as pid  # noqa: E402
        from voyager.host_adapters import opencode as native_opencode  # noqa: E402
        from voyager.integrations import opencode_import as oci  # noqa: E402
        from voyager.model import new_event, new_session  # noqa: E402
        from voyager.store import Store  # noqa: E402
        from voyager.verification_harness import ensure_schema  # noqa: E402

        db = self.root / "synthetic-voyager.db"
        st = Store(db)
        pid.init_project_schema(st)
        ensure_schema(st.con)
        events = self.load_source_events("01-shared-thread.source.jsonl")
        session_id = "claude:synthetic-shared-a1"
        src = self.root / "synthetic-source.jsonl"
        shutil.copyfile(self.fixtures / "01-shared-thread.source.jsonl", src)
        evs = [new_event(sid=session_id, seq=e["seq"], kind=e["kind"], role=e["role"], ts=e["ts"],
                         content=e["content"], origin="human") for e in events]
        s = new_session(id=session_id, provider="claude", native_session_id="synthetic-shared-a1",
                        title="合成来源聊天", started_at=events[0]["ts"], updated_at=events[-1]["ts"],
                        repo_root=str(self.project_a), cwd=str(self.project_a),
                        message_count=len(evs), can_resume=False)
        st.replace_session(s, evs, "claude", src)
        tid = st.thread_create(repo_root=str(self.project_a), title="合成共享会话 R47.3-A")
        assert st.thread_attach(tid, session_id)
        st.close()

        saved = dict(os.environ)
        try:
            # oci's default runner copies os.environ; scope the swap to this step.
            os.environ.clear()
            os.environ.update(self.env)
            res = native_opencode.import_native_chat(
                db, thread_id=tid, directory=str(self.project_a), execute=True, exe=self.exe)
        finally:
            os.environ.clear()
            os.environ.update(saved)

        sid = res.get("native_session_id") or ""
        if res.get("import_result", {}).get("import_outcome") == "created" and sid:
            self.created.add(sid)
        st = Store(db)
        leases = [dict(r) for r in st.q("SELECT * FROM thread_leases WHERE thread_id=?", (tid,))]
        pendings = [dict(r) for r in st.pending_open(thread_id=tid) if r["provider"] == "opencode"]
        lease_ok = bool(leases) and any(l.get("holder") == "opencode" and l.get("native_session_id") == sid
                                        for l in leases)
        pending_ok = bool(pendings) and all(p.get("native_session_id") == sid for p in pendings) \
            and Path(pendings[0].get("repo_root") or "").resolve() == self.project_a.resolve() \
            and pendings[0].get("source_provider") == "claude"
        st.close()

        # Index the REAL export as the scanner would and resolve the attach.
        exported = self.export(sid, self.project_a) if sid else {}
        oc_events = []
        for i, m in enumerate(exported.get("messages") or []):
            kind = m["type"]
            text = m.get("text") if kind == "user" else "\n".join(
                p.get("text", "") for p in m.get("content", []) if isinstance(p, dict))
            oc_events.append((kind, m["time"]["created"] / 1000.0, text, i))
        st = Store(db)
        oc_src = self.root / "synthetic-opencode-source.jsonl"
        oc_src.write_text("{}", encoding="utf-8")
        oc_sid = "opencode:" + sid
        evs = [new_event(sid=oc_sid, seq=i, kind=k, role=k, ts=ts, content=text, origin="human")
               for k, ts, text, i in oc_events]
        s = new_session(id=oc_sid, provider="opencode", native_session_id=sid, title="t",
                        started_at=oc_events[0][1] if oc_events else 0,
                        updated_at=oc_events[-1][1] if oc_events else 0,
                        repo_root=str(self.project_a), cwd=str(self.project_a),
                        message_count=len(evs), can_resume=False)
        st.replace_session(s, evs, "opencode", oc_src)
        stats = auto.resolve_pending_attaches(st)
        members = st.thread_member_ids(tid)
        # Next payload from the thread: the imported copy must not be copied again.
        events2, _ = oci.collect_thread_text_events(st, tid)
        payload2 = oci.build_import_payload(events2, session_id=oci.deterministic_session_id(tid, events2),
                                            title="t", directory=str(self.project_a))
        st.close()
        prepared = native_opencode.prepare_native_chat(db, thread_id=tid, directory=str(self.project_a))
        planned2 = prepared.get("planned_session_id") if prepared.get("ok") else None
        observed = {
            "host_confirmed": res.get("host_confirmed"), "pending_recorded": res.get("pending_recorded"),
            "identity_trust_reason": res.get("identity_trust_reason"), "native_session_id": sid,
            "lease_rows": len(leases), "lease_holder_is_opencode_with_native_id": lease_ok,
            "pending_rows": len(pendings), "pending_matches_native_id_repo_source": pending_ok,
            "real_export_indexed_events": len(oc_events), "attached_after_resolve": oc_sid in members,
            "resolve_stats": {k: v for k, v in stats.items() if k in ("attached", "ambiguous", "open")},
            "next_payload_messages": len(payload2["messages"]),
            "original_payload_messages": len(shared_payload["messages"]),
            "next_payload_same_planned_id": planned2 == sid,
        }
        st = Store(db)
        pendings_after = [r["native_session_id"] for r in st.pending_open(thread_id=tid) if r["provider"] == "opencode"]
        st.close()
        observed["pending_closed_after_attach"] = sid not in pendings_after
        ok = (res.get("host_confirmed") is True and res.get("pending_recorded") is True and lease_ok
              and pending_ok and oc_sid in members and observed["pending_closed_after_attach"]
              and len(payload2["messages"]) == len(shared_payload["messages"]) and planned2 == sid)
        self.record("S13", "lease 与 pending attach 符合既有交接契约；真实导出被索引后附着；副本不进入下一次载荷",
                    EVIDENCE_LAYERS["DET_ON_REAL"], "PASS" if ok else "FAIL", observed,
                    {"import_result": {k: res.get("import_result", {}).get(k) for k in (
                        "ok", "import_outcome", "verified_session_id", "verified_directory", "message_delta")}})

    def s10_scoped_delete(self) -> None:
        expected = sorted(self.created)
        deleted = []
        for sid in expected:
            cp = self.cli(["session", "delete", sid, "--standalone"], cwd=self.project_a)
            deleted.append({"id": sid, "rc": cp.returncode, "stderr": (cp.stderr or "")[-200:]})
        remaining_a = sorted(s.get("id") for s in self.list(self.project_a))
        remaining_b = sorted(s.get("id") for s in self.list(self.project_b)) if self.project_b.exists() else []
        ok = all(d["rc"] == 0 for d in deleted) and remaining_a == [] and remaining_b == []
        self.record("S10", "删除只作用于本轮确认创建的会话；隔离库最终为空（父删子随）",
                    EVIDENCE_LAYERS["REAL_CLI"], "PASS" if ok else "FAIL",
                    {"deleted": deleted, "created_set": expected, "remaining_in_a": remaining_a,
                     "remaining_in_b": remaining_b, "db_bytes_final": self.db_bytes()}, {})

    # -- orchestration ------------------------------------------------------
    def run(self) -> Dict[str, Any]:
        started = time.time()
        aborted = None
        try:
            if not self.s0_version():
                aborted = "version drift"
            if not aborted:
                self.s1_baseline()
                payload = self.s2_shared_thread_production_path()
                baseline = len(self.load_payload("01-shared-thread.json")["messages"])
                self.s3_repeat_import(payload)
                self.s4_same_id_continued(baseline)
                self.s5_same_id_foreign()
                self.s6_independent_and_large()
                self.s7_readback_failure_rollback()
                self.s8_child_hidden()
                self.s9_project_isolation()
                self.s11_concurrent_import()
                self.s12_unattributable_ownership()
                self.s13_lease_pending_contract(payload)
                self.s10_scoped_delete()
        except NetworkViolation as exc:
            aborted = str(exc)
        except subprocess.TimeoutExpired as exc:
            aborted = "timeout: %s" % (exc.cmd[-3:] if exc.cmd else exc)
        except Exception as exc:  # recorded, never hidden
            aborted = "%s: %s" % (type(exc).__name__, exc)
        return {
            "round": "R47.3-A",
            "kind": "REAL_HOST_ACCEPTANCE",
            "host_version_pinned": PINNED_VERSION,
            "model_invoked": False,
            "real_user_data_touched": False,
            "aborted": aborted,
            "status": ("ABORT" if aborted else "PASS" if not self._failed() else "FAIL"),
            "failed_steps": self._failed(),
            "steps": self.steps,
            "commands_executed": self.commands,
            "elapsed_s": round(time.time() - started, 2),
        }

    def _failed(self) -> List[str]:
        return [s["id"] for s in self.steps if s["status"] == "FAIL"]


# ---------------------------------------------------------------------------
# Cleanup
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


def _force_writable_then_retry(function, path, _exc):
    """``rmtree`` handler: clear the read-only attribute and retry once."""
    try:
        os.chmod(path, stat.S_IWRITE)
        function(path)
    except OSError:
        pass


def cleanup_root(root: Path, pre_existing: Set[int]) -> Dict[str, Any]:
    """Remove the scratch root and end ONLY the opencode processes this run
    spawned (pid not in the pre-existing set).  The user's own service is
    never touched.  Removal is retried and the outcome is reported as it is:
    leftover files are listed, never hidden."""
    freed = _dir_bytes(root)
    leftovers = [proc for proc in opencode_processes() if proc["pid"] not in pre_existing]
    terminated = []
    for proc in leftovers:
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command",
                            "Stop-Process -Id %d -Force -ErrorAction SilentlyContinue" % proc["pid"]],
                           capture_output=True, timeout=30, creationflags=CREATE_NO_WINDOW)
            terminated.append(proc["pid"])
        except (OSError, subprocess.SubprocessError):
            pass
    removed = False
    for _attempt in range(6):
        if not root.exists():
            removed = True
            break
        try:
            shutil.rmtree(root, onexc=_force_writable_then_retry)
        except TypeError:  # Python < 3.12
            shutil.rmtree(root, onerror=_force_writable_then_retry)
        except OSError:
            pass
        time.sleep(0.5)
    removed = not root.exists()
    leftover_files = ([str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()]
                      if root.exists() else [])
    return {"root": str(root), "bytes_freed": freed, "removed": removed,
            "leftover_files": leftover_files,
            "leftover_spawned_processes": leftovers, "terminated_pids": terminated,
            "pre_existing_pids_untouched": sorted(pre_existing)}


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def plan(exe: Optional[str]) -> Dict[str, Any]:
    return {
        "kind": "DRY_RUN_PLAN (nothing executed)",
        "binary": exe,
        "binary_sha256": binary_sha256(exe),
        "binary_package_version_on_disk": installed_package_version(exe),
        "pinned_version": PINNED_VERSION,
        "pinned_source_commit": PINNED_SOURCE_COMMIT,
        "authorised_commands": ["opencode --version", "session list", "session import",
                                "session export", "session delete"],
        "isolation_env": {
            "XDG_DATA_HOME / XDG_CACHE_HOME / XDG_CONFIG_HOME / XDG_STATE_HOME": "<root>/xdg/*",
            "HOME / USERPROFILE / APPDATA / LOCALAPPDATA": "<root>/home/*",
            "TMP / TEMP": "<root>/tmp",
            "OPENCODE_DB": "<root>/opencode-acceptance.db",
            "OPENCODE_CONFIG_DIR": "<root>/opencode-config (empty)",
            "OPENCODE_CONFIG_CONTENT": "built-in provider -> %s" % DEAD_LOOPBACK,
            "OPENCODE_DISABLE_*": OPENCODE_SETTINGS,
            "proxies": "%s -> %s ; %s -> %s" % (list(PROXY_VARS), DEAD_PROXY, list(NO_PROXY_VARS), NO_PROXY),
            "passthrough": list(PASSTHROUGH_VARS),
            "dropped": "every other inherited variable (keys, tokens, proxies, service parameters, OTEL_*)",
        },
        "network_isolation": "layered: switches + dead-loopback proxy + TCP monitor (rows ~20 Hz, pids 2 Hz)"
                             "(non-loopback or user-service port contact aborts the run)",
        "budgets": {"per_command_timeout_s": PER_COMMAND_TIMEOUT_S,
                    "overall_deadline_s": OVERALL_DEADLINE_S, "max_scratch_bytes": MAX_SCRATCH_BYTES},
        "steps": ["S0 版本", "S1 基线", "S2 导入→列表/id/目录/逐字回验/存储", "S3 重复导入",
                  "S4 同 ID 已续聊", "S5 同 ID 外来内容", "S6 独立聊天", "S6b 大历史完整导入",
                  "S7 回验失败回滚", "S8 子会话", "S9 项目隔离", "S11 并发导入归属",
                  "S12 无法归属不删除", "S13 lease/pending 契约与副本去重", "S10 限定删除"],
        "manual_steps_not_executed": MANUAL_STEPS,
        "evidence_layers": EVIDENCE_LAYERS,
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
    ap.add_argument("--out", help="write the JSON result here (default: next to the scratch root)")
    args = ap.parse_args(argv)

    exe = locate_binary()
    if args.dry_run:
        sys.stdout.write(json.dumps(plan(exe), ensure_ascii=False, indent=2) + "\n")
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

    # Gate facts recorded before the first command.
    pre_existing = {p["pid"] for p in opencode_processes()}
    user_service = [{"pid": p["pid"], "created": p["created"],
                     "listening_ports": listening_ports(p["pid"])}
                    for p in opencode_processes() if "serve --service" in (p.get("cmdline") or "")]
    guarded = {port for svc in user_service for port in svc["listening_ports"]}
    gate = {
        "binary": exe, "binary_sha256": binary_sha256(exe),
        "package_version_on_disk": installed_package_version(exe),
        "pinned": {"version": PINNED_VERSION, "source_commit": PINNED_SOURCE_COMMIT},
        "user_service_before": user_service,
        "pre_existing_opencode_pids": sorted(pre_existing),
        "env_keys": sorted(env),
    }

    sys.path.insert(0, str(ACCEPTANCE_DIR))
    import make_fixtures  # noqa: E402

    make_fixtures.build(root)
    (root / "tmp").mkdir(parents=True, exist_ok=True)
    monitor = NetworkMonitor(exclude_pids=pre_existing, guarded_ports=guarded)
    monitor.start()
    try:
        runner = Acceptance(root, exe, env, monitor)
        result = runner.run()
    finally:
        monitor.stop()
        monitor.join(timeout=5)
        cleanup = cleanup_root(root, pre_existing)
    after = opencode_processes()
    user_service_after = [{"pid": p["pid"], "created": p["created"],
                           "listening_ports": listening_ports(p["pid"])}
                          for p in after if "serve --service" in (p.get("cmdline") or "")]
    result.update({
        "gate": gate,
        "network": monitor.summary(),
        "resources": {"peak_scratch_bytes": runner.peak_scratch,
                      "scratch_budget_bytes": MAX_SCRATCH_BYTES},
        "cleanup": cleanup,
        "user_service_integrity": {
            "before": user_service, "after": user_service_after,
            "untouched": [(s["pid"], s["created"]) for s in user_service]
                         == [(s["pid"], s["created"]) for s in user_service_after]},
        "opencode_processes_after": after,
        "manual_steps_not_executed": MANUAL_STEPS,
        "evidence_layers": EVIDENCE_LAYERS,
        "gui_tui_end_to_end_verified": False,
    })
    out = Path(args.out) if args.out else root.parent / ("r473a-acceptance-result-%d.json" % int(time.time()))
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    sys.stdout.write(json.dumps({k: result[k] for k in ("status", "failed_steps", "aborted",
                                                        "commands_executed", "elapsed_s")},
                                ensure_ascii=False) + "\n")
    sys.stdout.write("network: %s\n" % json.dumps({k: result["network"][k] for k in (
        "row_polls", "pid_refreshes", "errors", "non_loopback_endpoints",
        "user_service_port_contacts", "violation")}, ensure_ascii=False))
    sys.stdout.write("user service untouched: %s\n" % result["user_service_integrity"]["untouched"])
    sys.stdout.write("result: %s\n" % out)
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
