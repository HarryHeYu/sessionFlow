"""WorkBuddy Desktop integration: MCP-assisted continuation (R43/C4).

Public local configuration contract (verified against the installed WorkBuddy
5.13.4 app bundle and the running user environment):

* ``getMcpConfigPath()`` resolves to
  ``$WORKBUDDY_CONFIG_DIR/mcp.json`` (or ``$CODEBUDDY_CONFIG_DIR/mcp.json``,
  else ``~/.workbuddy/mcp.json``), with shape ``{"mcpServers": {...}}``.
  The running desktop sets ``WORKBUDDY_CONFIG_DIR`` to ``~/.workbuddy-ai``.
* User skills are read from ``<config_dir>/skills/<name>/SKILL.md``.

WorkBuddy has no documented user-level session-start hook or official session
import surface.  This integration therefore registers the shared Core MCP
server and a reversible Skill that tells the model when to fetch a
Continuation; it never writes WorkBuddy's private database, never injects UI,
and never claims zero-touch.  Real model consumption remains NOT VERIFIED
without provider execution.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

from .. import paths

from ._json_config import backup_corrupt_file, write_json_atomic

SERVER_NAME = "voyager"
SKILL_NAME = "voyager-continuity"
MANAGED_BEGIN = "<!-- voyager:managed-block begin -->"
MANAGED_END = "<!-- voyager:managed-block end -->"
HOST_CONSUMPTION = "NOT VERIFIED — REAL PROVIDER EXECUTION PROHIBITED"

SKILL_HEADER = """---
name: voyager-continuity
description: Continue an existing cross-agent WorkThread in WorkBuddy Desktop via Voyager MCP.
---

# Voyager 跨 Agent 工作接续（MCP-assisted）

"""
SKILL_BODY = """本 Skill 由 `voyager integrate install workbuddy` 托管，仅使用受支持的 MCP 工具，
不读写 WorkBuddy 私有数据库，不注入宿主 UI。WorkBuddy Desktop 没有公开的
session-start hook，因此本接入是 **MCP-assisted**，不是 zero-touch。

严格区分五个动作：项目发现（voyager_projects）、只读历史浏览
（voyager_list / voyager_show / voyager_search / voyager_thread_show /
voyager_shared_timeline）、接续预览与上下文编译（voyager_context，只读）、
自动上下文交付（宿主未验证，不宣称）、会话成员修改（voyager_thread_attach，
仅唯一确认的 session id）。共享历史（原始事件）与 Continuation（编译上下文）
必须分开；不得把摘要、系统注入文本或 Continuation 当成原始聊天。

当用户想“看看当前项目在其他 Agent 里有哪些历史聊天”“查看某个共享会话的
完整原始历史”“选择接续哪段历史”时：
1. 调用 `voyager_projects(repo=...)` 发现项目，展示路径、Provider 分布、
   会话数量、身份状态与 WorkThread 数量；只读，不创建 Project 或 WorkThread。
2. 用 `voyager_list(platform=..., repo=...)` 列出各 Agent 的独立原生会话，
   用 `voyager_show(session_id=...)` 按需浏览单个原始聊天；不要默认把同一
   项目全部会话当作一个聊天。
3. 用 `voyager_thread_list` / `voyager_thread_show` 查看已有 WorkThread；
   用 `voyager_shared_timeline(thread_id=..., limit=..., offset=...)` 分页浏览
   跨 Provider 原始消息、切换边界、事件来源与内容版本；`parallel` 分支只表示
   确定性展示顺序，不声称真实因果。若缺失、压缩或不可读，明确标注，不伪造。
4. 用户明确选择某个历史聊天或共享会话后，才创建/选择 WorkThread 并调用
   `voyager_context(thread_id=<id>)` 取得接续上下文；不要把多个项目或多个
   未授权会话历史一次注入对话。

当用户表达“继续/接续/接着上次/继续既有工作”等已知 cwd 意图时：
1. 调用 `voyager_context(cwd=<当前工作目录>)` 一次，取得编译好的
   Continuation（目标、最近真实对话与工作、仓库状态）。
2. 若返回多个 active WorkThread，不要猜测：调用 `voyager_thread_list` /
   `voyager_thread_show` 列出候选并请用户指定，然后把 `thread_id` 传给
   `voyager_context`。
3. 若上下文已在本轮对话中，不重复调用；需要更早原始历史时才用
   `voyager_shared_timeline` / `voyager_show` / `voyager_search` / `voyager_brief`。
4. 新会话回流原 WorkThread：继续把同一 `thread_id` 传给后续
   `voyager_context` 调用即可；若要把当前 WorkBuddy 会话写入 WorkThread 成员，
   仅在能从 `voyager_list` / `voyager_show` 唯一识别已索引的 WorkBuddy
   原生会话 ID（或用户明确给出）时调用
   `voyager_thread_attach(thread_id=<id>, session_ids=[<workbuddy:...>])`。
   不得凭 cwd、最近时间或唯一活动项目猜测当前 provider session ID；未唯一
   识别时保持 pending/未关联状态，并告知用户确认路径，不做猜测性 attach。
5. 若工具列表没有 Voyager MCP 工具，说明尚未配置；不要等待自动注入，
   可让用户运行 `voyager integrate install workbuddy` 后重开会话。

不宣称 WorkBuddy 原生聊天列表同步；真实宿主消费与模型理解：
NOT VERIFIED — REAL PROVIDER EXECUTION PROHIBITED。
"""


def _resolve_config_dir(home: Path) -> Path:
    """Resolve WorkBuddy's config root; explicit isolated `home` wins over env."""
    if home != Path.home():
        return Path(home)
    for key in ("WORKBUDDY_CONFIG_DIR", "CODEBUDDY_CONFIG_DIR"):
        val = os.environ.get(key)
        if val and val.strip():
            return Path(val).expanduser().absolute()
    ai = Path.home() / ".workbuddy-ai"
    if ai.is_dir():
        return ai
    return Path.home() / ".workbuddy"


class WorkBuddyIntegration:
    """Install / verify / remove the reversible WorkBuddy MCP + Skill hook-in."""

    def __init__(self, home: Optional[Path] = None,
                 config_dir: Optional[Path] = None):
        self.home = Path(home) if home else Path.home()
        self.config_dir = (Path(config_dir).expanduser().absolute()
                           if config_dir else _resolve_config_dir(self.home))
        self.mcp_config = self.config_dir / "mcp.json"
        self.skill_dir = self.config_dir / "skills" / SKILL_NAME
        self.skill_file = self.skill_dir / "SKILL.md"

    @staticmethod
    def expected_db(db_path: Optional[Any] = None) -> str:
        """Resolve the one index path CLI and MCP should share (R45.1/E1)."""
        explicit = Path(db_path) if db_path is not None else None
        return str(paths.resolve_db_path(explicit))

    def mcp_entry(self, interpreter: Optional[str] = None,
                  db_path: Optional[Any] = None) -> Dict[str, Any]:
        interp = interpreter or sys.executable or "python"
        # Windows-shaped interpreter paths report the same forward-slash
        # command on every platform (Path.as_posix only splits them on Windows).
        interp_cmd = str(Path(str(interp).replace("\\", "/")).as_posix())
        entry: Dict[str, Any] = {
            "type": "stdio",
            "command": interp_cmd,
            "args": ["-m", "voyager.mcp_server"],
            "timeout": 600,
            "env": {"VOYAGER_DB": self.expected_db(db_path)},
        }
        return entry

    def hook_command(self, interpreter: Optional[str] = None) -> str:
        """Descriptive command for unified status reporting (no native hook)."""
        entry = self.mcp_entry(interpreter)
        return "MCP stdio: %s %s" % (entry["command"], " ".join(entry["args"]))

    def _load(self) -> tuple:
        if not self.mcp_config.exists():
            return {}, None
        try:
            data = json.loads(self.mcp_config.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return None, str(exc)
        if not isinstance(data, dict):
            return None, "mcp.json root is not an object"
        return data, None

    @staticmethod
    def _expected_managed_block() -> str:
        return MANAGED_BEGIN + "\n" + SKILL_BODY.rstrip() + "\n" + MANAGED_END

    @staticmethod
    def _managed_block_span(text: str) -> Optional[tuple]:
        if MANAGED_BEGIN in text and MANAGED_END in text:
            a = text.index(MANAGED_BEGIN)
            b = text.index(MANAGED_END, a) + len(MANAGED_END)
            return a, b
        return None

    def _managed_block_text(self, text: str) -> Optional[str]:
        span = self._managed_block_span(text)
        return text[span[0]:span[1]] if span else None

    def _skill_content(self, existing: Optional[str] = None) -> str:
        block = self._expected_managed_block()
        text = existing or ""
        span = self._managed_block_span(text)
        if span:
            return text[:span[0]] + block + text[span[1]:]
        if text.strip():
            return text.rstrip() + "\n\n" + block + "\n"
        return SKILL_HEADER + block + "\n"

    def install(self, interpreter: Optional[str] = None,
                force: bool = False) -> Dict[str, Any]:
        cfg, err = self._load()
        if err is not None or cfg is None:
            bak = backup_corrupt_file(self.mcp_config)
            return {"provider": "workbuddy", "status": "error",
                    "strategy": "FAILED_MALFORMED_CONFIG",
                    "message": f"cannot parse {self.mcp_config}: {err}; "
                               f"backed up to {bak}"}
        entry = self.mcp_entry(interpreter)
        servers = cfg.get("mcpServers")
        if servers is None:
            servers = {}
        elif not isinstance(servers, dict):
            return {"provider": "workbuddy", "status": "error",
                    "strategy": "FAILED_MALFORMED_CONFIG",
                    "message": "mcpServers is not an object"}
        existing_skill = (self.skill_file.read_text(encoding="utf-8")
                          if self.skill_file.is_file() else None)
        new_skill = self._skill_content(existing_skill)
        skill_ok = bool(existing_skill is not None
                        and self._managed_block_text(existing_skill)
                        == self._expected_managed_block())
        if (servers.get(SERVER_NAME) == entry and skill_ok
                and not force):
            return {
                "provider": "workbuddy", "status": "already_installed",
                "strategy": "MCP_ASSISTED", "mode": "MCP_ASSISTED",
                "zero_touch": False, "mcp_config": str(self.mcp_config),
                "skill_file": str(self.skill_file), "backup": None,
                "host_consumption": HOST_CONSUMPTION,
                "warnings": [],
            }

        cfg["mcpServers"] = servers
        cfg["mcpServers"][SERVER_NAME] = entry
        bak = write_json_atomic(self.mcp_config, cfg)
        self.skill_dir.mkdir(parents=True, exist_ok=True)
        if self.skill_file.is_file():
            bak_skill = self.skill_file.with_name(
                self.skill_file.name + f".bak-{time.strftime('%Y%m%d-%H%M%S')}")
            shutil.copy2(self.skill_file, bak_skill)
        else:
            bak_skill = None
        self.skill_file.write_text(new_skill, encoding="utf-8")
        return {
            "provider": "workbuddy", "status": "installed",
            "strategy": "MCP_ASSISTED", "mode": "MCP_ASSISTED",
            "zero_touch": False, "mcp_config": str(self.mcp_config),
            "skill_file": str(self.skill_file),
            "backup": str(bak) if bak else None,
            "skill_backup": str(bak_skill) if bak_skill else None,
            "host_consumption": HOST_CONSUMPTION,
            "warnings": [
                "WorkBuddy Desktop has no public startup hook; this is "
                "MCP-assisted continuation, not zero-touch.",
                "Restart WorkBuddy or approve the new MCP server so mcp.json "
                "is loaded into the tool catalog.",
                "Real host consumption remains NOT VERIFIED without provider "
                "execution.",
            ],
        }

    @staticmethod
    def _probe_core_version(interpreter: str) -> tuple:
        """Bounded read-only probe of the configured interpreter (no Agent calls)."""
        found = (interpreter if Path(interpreter).is_file()
                 else shutil.which(interpreter))
        if not found:
            return False, None, None, "interpreter_not_found"
        try:
            proc = subprocess.run(
                [found, "-c",
                 "import voyager; print(getattr(voyager, '__version__', 'unknown'))"],
                capture_output=True, text=True, timeout=8,
                env={**os.environ, "VOYAGER_NO_SYNC": "1"})
        except Exception as exc:
            return True, None, None, "core_probe_failed:%s" % type(exc).__name__
        if proc.returncode != 0:
            return True, None, None, "core_import_failed"
        lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        version = lines[-1] if lines else None
        if not version:
            return True, None, None, "core_version_unknown"
        return True, True, version, None

    def verify(self) -> Dict[str, Any]:
        cfg, err = self._load()
        servers = (cfg.get("mcpServers") if isinstance(cfg, dict) else None) or {}
        entry = servers.get(SERVER_NAME) if isinstance(servers, dict) else None
        skill_text = (self.skill_file.read_text(encoding="utf-8")
                      if self.skill_file.is_file() else "")
        entry_ok = (isinstance(entry, dict)
                    and entry.get("command")
                    and "voyager.mcp_server" in " ".join(
                        [str(entry.get("command"))]
                        + [str(a) for a in (entry.get("args") or [])]))
        skill_ok = bool(MANAGED_BEGIN in skill_text and MANAGED_END in skill_text)
        skill_current = (self._managed_block_text(skill_text)
                         == self._expected_managed_block())
        configured_command = (
            " ".join([str(entry.get("command") or "")]
                     + [str(a) for a in (entry.get("args") or [])]).strip()
            if isinstance(entry, dict) else "")
        expected_db = self.expected_db()
        configured_db = ((entry.get("env") or {}).get("VOYAGER_DB")
                         if isinstance(entry, dict) else None)
        db_consistent = bool(configured_db and os.path.normcase(
            os.path.abspath(str(configured_db))) == os.path.normcase(
            os.path.abspath(expected_db)))
        interp_exists, core_ok, core_version, probe_error = (
            self._probe_core_version(str(entry.get("command") or ""))
            if isinstance(entry, dict) and entry.get("command")
            else (False, None, None, "missing_command"))
        static_ok = all((self.mcp_config.is_file(), err is None,
                         bool(entry_ok), skill_ok))
        runtime_ok = bool(interp_exists and core_ok and db_consistent
                          and skill_current)
        checks = {
            "mcp_config_exists": self.mcp_config.is_file(),
            "mcp_config_valid": err is None,
            "voyager_mcp_registered": bool(entry_ok),
            "skill_managed_block": skill_ok,
            "skill_managed_current": skill_current,
            "interpreter_exists": bool(interp_exists),
            "core_version_loadable": bool(core_ok),
            "db_config_consistent": db_consistent,
            "static_config_valid": static_ok,
            "runtime_env_valid": runtime_ok,
        }
        ok = static_ok and runtime_ok
        return {
            "provider": "workbuddy",
            "verified": ok,
            "checks": checks,
            "command": configured_command or self.hook_command(),
            "configured_command": configured_command,
            "expected_db": expected_db,
            "configured_db": configured_db,
            "core_version": core_version,
            "probe_error": probe_error,
            "layers": {
                "static_config_valid": static_ok,
                "runtime_env_valid": runtime_ok,
                "mcp_protocol_response": "NOT_PROBED",
                "host_loaded": "NOT_VERIFIED",
                "real_model_consumption": HOST_CONSUMPTION,
            },
            "mode": "MCP_ASSISTED",
            "zero_touch": False,
            "new_session_reassociation": (
                "MCP-assisted: voyager_projects / voyager_context(thread_id=...) "
                "and voyager_thread_attach(...); no native startup hook"),
            "host_consumption": HOST_CONSUMPTION,
            "strategy": "MCP_ASSISTED" if ok else "INSTALLED_INCOMPLETE",
        }

    def remove(self) -> Dict[str, Any]:
        cfg, err = self._load()
        if err is not None or cfg is None:
            return {"provider": "workbuddy", "status": "error",
                    "message": f"cannot parse {self.mcp_config}: {err}"}
        removed_mcp = 0
        bak = None
        servers = cfg.get("mcpServers")
        if isinstance(servers, dict) and SERVER_NAME in servers:
            new_cfg = dict(cfg)
            new_servers = dict(servers)
            del new_servers[SERVER_NAME]
            new_cfg["mcpServers"] = new_servers
            bak = write_json_atomic(self.mcp_config, new_cfg)
            removed_mcp = 1
        removed_skill = 0
        bak_skill = None
        if self.skill_file.is_file():
            text = self.skill_file.read_text(encoding="utf-8")
            if MANAGED_BEGIN in text and MANAGED_END in text:
                bak_skill = self.skill_file.with_name(
                    self.skill_file.name + f".bak-{time.strftime('%Y%m%d-%H%M%S')}")
                shutil.copy2(self.skill_file, bak_skill)
                a = text.index(MANAGED_BEGIN)
                b = text.index(MANAGED_END, a) + len(MANAGED_END)
                kept = (text[:a] + text[b:]).strip()
                if kept and kept != "---":
                    self.skill_file.write_text(kept + "\n", encoding="utf-8")
                else:
                    self.skill_file.unlink()
                removed_skill = 1
        return {"provider": "workbuddy", "status": "removed",
                "removed": removed_mcp + removed_skill,
                "mcp_config": str(self.mcp_config),
                "skill_file": str(self.skill_file),
                "backup": str(bak) if bak else None,
                "skill_backup": str(bak_skill) if bak_skill else None}

    def diagnose(self, cwd: Optional[str] = None,
                 db_path: Optional[Any] = None) -> Dict[str, Any]:
        """Read-only status of the MCP-assisted continuation chain."""
        import os
        from .. import project_identity as pid
        from ..store import open_read

        vr = self.verify()
        cwd = cwd or os.getcwd()
        out: Dict[str, Any] = {
            "cwd": cwd,
            "mode": "MCP_ASSISTED",
            "zero_touch": False,
            "mcp_registered": bool(vr["checks"]["voyager_mcp_registered"]),
            "skill_installed": bool(vr["checks"]["skill_managed_block"]),
            "project_bound": False,
            "project_id": None,
            "continuity_authorized": False,
            "active_thread": "none",
            "thread_id": None,
            "host_consumption": HOST_CONSUMPTION,
            "first_gap": None,
            "next_action": None,
        }
        if not out["mcp_registered"] or not out["skill_installed"]:
            out["first_gap"] = "mcp_or_skill_not_installed"
            out["next_action"] = "voyager integrate install workbuddy"
            return out

        st = open_read(db_path)
        try:
            st.con.execute("PRAGMA query_only=ON")
            res = pid.resolve_project(st, cwd, allow_auto_alias=False,
                                      init_schema=False)
            pid_val = res.get("project_id")
            out["project_bound"] = bool(pid_val and res.get("status") == "matched")
            out["project_id"] = pid_val
            out["continuity_authorized"] = bool(pid_val and (
                pid.project_auto_thread_setting(st, pid_val) != "off"
                and pid._authorized_anywhere(st)))
            pinned = res.get("bound_thread_id")
            rows = []
            if pinned:
                trow = st.thread_get(pinned)
                if trow is not None and (trow["status"] or "active") == "active":
                    rows = [trow]
            elif pid_val:
                rows = st.q("SELECT id FROM threads WHERE project_id=? "
                            "AND status='active'", (pid_val,))
            else:
                try:
                    rows = st.q("SELECT id FROM threads WHERE repo_root=? "
                                "AND status='active'", (cwd.replace("\\", "/"),))
                except Exception:
                    rows = []
            if len(rows) > 1:
                out["active_thread"] = "ambiguous"
            elif len(rows) == 1:
                out["active_thread"] = "single"
                out["thread_id"] = rows[0]["id"]
        finally:
            st.close()

        if not out["project_bound"]:
            out["first_gap"] = "project_unbound"
            out["next_action"] = (
                'voyager project bind --path "%s" --project <id> (or --thread <id>)'
                % cwd)
        elif not out["continuity_authorized"]:
            out["first_gap"] = "continuity_unauthorized"
            out["next_action"] = "voyager project continuity enable"
        elif out["active_thread"] == "none":
            out["first_gap"] = "no_active_thread"
            out["next_action"] = "voyager project continuity on --cwd <repo>"
        elif out["active_thread"] == "ambiguous":
            out["first_gap"] = "ambiguous_threads"
            out["next_action"] = "voyager thread list; pass thread_id to voyager_context"
        else:
            out["first_gap"] = None
            out["next_action"] = (
                "In a new WorkBuddy session, call voyager_context(cwd=...) "
                "when continuing existing work; real host consumption NOT VERIFIED")
        return out
