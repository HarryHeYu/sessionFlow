"""ZCode integration: native SessionStart hook in ~/.zcode/cli/config.json.

Contract (documented by ZCode 3.14+ hooks doc and the ZCode handler docstring):
* The **user** config `~/.zcode/cli/config.json` is the one ZCode executes
  (project-level hook config is ignored by ZCode for security).
* Requires `hooks.enabled: true` and event handlers under
  `hooks.events.SessionStart` (Claude-compatible entries; nested
  `{matcher, hooks: [{type, command, timeout}]}` supported and preserved).
* Handler stdout envelope is `hookSpecificOutput.additionalContext`.

Replaces the R40 stub that reported `status="installed"` without writing a
single byte (and whose `verify()` always returned False).
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, Optional

from ._json_config import backup_corrupt_file, load_json_object, write_json_atomic

ENTRYPOINT_BASENAME = "zcode_session_start.py"


class ZCodeIntegration:
    """ZCode native SessionStart hook integration."""

    def __init__(self, home: Optional[Path] = None):
        self.home = home or Path.home()
        self._capabilities: Optional[Any] = None
        self.settings_file = self.home / ".zcode" / "cli" / "config.json"
        self.entrypoint = Path(__file__).resolve().with_name(ENTRYPOINT_BASENAME)

    def hook_command(self, interpreter: Optional[str] = None) -> str:
        interp = interpreter or sys.executable or "python"
        return f'"{interp}" "{self.entrypoint}"'

    @staticmethod
    def _is_voyager_entry(entry: Any) -> bool:
        if not isinstance(entry, dict):
            return False
        cmd = entry.get("command")
        if isinstance(cmd, str) and ENTRYPOINT_BASENAME in cmd:
            return True
        inner = entry.get("hooks")
        if isinstance(inner, list):
            return any(isinstance(h, dict) and
                       ENTRYPOINT_BASENAME in str(h.get("command", ""))
                       for h in inner)
        return False

    def install(self, interpreter: Optional[str] = None) -> Dict[str, Any]:
        cfg, err = load_json_object(self.settings_file)
        if err is not None or cfg is None:
            bak = backup_corrupt_file(self.settings_file)
            return {
                "provider": "zcode", "status": "error",
                "strategy": "FAILED_MALFORMED_CONFIG",
                "message": f"cannot parse {self.settings_file}: {err}; "
                           f"backed up to {bak}",
            }
        if not self.entrypoint.is_file():
            return {
                "provider": "zcode", "status": "error",
                "strategy": "FAILED_MISSING_ENTRYPOINT",
                "message": f"hook entrypoint missing: {self.entrypoint}",
            }
        hooks = cfg.get("hooks")
        if not isinstance(hooks, dict):
            hooks = {}
            cfg["hooks"] = hooks
        hooks["enabled"] = True
        events = hooks.get("events")
        if not isinstance(events, dict):
            events = {}
            hooks["events"] = events
        existing = events.get("SessionStart")
        if not isinstance(existing, list):
            existing = [existing] if existing is not None else []
        kept = [e for e in existing if not self._is_voyager_entry(e)]
        cmd = self.hook_command(interpreter)
        kept.append({
            "matcher": "",
            "hooks": [{"type": "command", "command": cmd, "timeout": 120}],
        })
        events["SessionStart"] = kept
        bak = write_json_atomic(self.settings_file, cfg)
        return {
            "provider": "zcode",
            "status": "installed",
            "strategy": "NATIVE_SESSIONSTART_HOOK",
            "settings_file": str(self.settings_file),
            "entrypoint": str(self.entrypoint),
            "command": cmd,
            "hook_event": "SessionStart",
            "backup": str(bak) if bak else None,
            "response_format": {"hookSpecificOutput": {"additionalContext": "..."}},
        }

    def remove(self) -> Dict[str, Any]:
        cfg, err = load_json_object(self.settings_file)
        if err is not None or cfg is None:
            return {"provider": "zcode", "status": "error",
                    "message": f"cannot parse {self.settings_file}: {err}"}
        removed = 0
        hooks = cfg.get("hooks")
        if isinstance(hooks, dict):
            events = hooks.get("events")
            if isinstance(events, dict) and "SessionStart" in events:
                entries = events["SessionStart"]
                if not isinstance(entries, list):
                    entries = [entries]
                kept = [e for e in entries if not self._is_voyager_entry(e)]
                removed = len(entries) - len(kept)
                if kept:
                    events["SessionStart"] = kept
                else:
                    events.pop("SessionStart", None)
        write_json_atomic(self.settings_file, cfg)
        return {"provider": "zcode", "status": "removed", "removed": removed,
                "settings_file": str(self.settings_file)}

    def verify(self) -> Dict[str, Any]:
        cfg, err = load_json_object(self.settings_file)
        enabled = False
        present = False
        if err is None and cfg is not None:
            hooks = cfg.get("hooks")
            if isinstance(hooks, dict):
                enabled = hooks.get("enabled") is True
                events = hooks.get("events")
                if isinstance(events, dict):
                    ss = events.get("SessionStart")
                    entries = ss if isinstance(ss, list) else ([ss] if ss else [])
                    present = any(self._is_voyager_entry(e) for e in entries)
        ok = bool(enabled and present and self.entrypoint.is_file())
        return {
            "verified": ok,
            "checks": {
                "settings_file_exists": self.settings_file.is_file(),
                "hooks_enabled": enabled,
                "voyager_entry_present": present,
                "entrypoint_exists": self.entrypoint.is_file(),
            },
            "strategy": "NATIVE_SESSIONSTART_HOOK" if ok else "INSTALLED_INCOMPLETE",
        }

    def capabilities(self) -> Any:
        from .capabilities import detect_capabilities
        if self._capabilities is None:
            self._capabilities = detect_capabilities("zcode", self.home)
        return self._capabilities
