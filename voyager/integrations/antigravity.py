"""Antigravity integration: native SessionStart hook (CLI `agy` + shared IDE/TUI).

Verified against the official `hooks.md` embedded in the local `agy.exe`:
* Config lives in `hooks.json` under the customization root
  (`~/.gemini/config/hooks.json` is shared by CLI/TUI/App).
* Top level is an object mapping **hook names** to hook specs, e.g.:
    {
      "voyager": {
        "enabled": true,
        "SessionStart": [
          {"type": "command", "command": "<cmd>", "timeout": 30}
        ]
      }
    }
* `SessionStart` uses a **flat** list of handler objects directly (no matcher,
  no `hooks` wrapper) and fires once when a new conversation starts.
* Its `injectSteps` accepts `systemMessage` (nested object, persists across
  turns) — see `antigravity_session_start.py`.

Installation is explicit (`install()` / `integrate install antigravity`), atomic,
backed up, idempotent and preserves every other named hook in the file.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, Optional

from ._json_config import backup_corrupt_file, load_json_object, write_json_atomic

HOOK_NAME = "voyager"
#: Shipped by the earlier pilot and still in daily use on some machines:
#: ``{"voyager-continuity": {"PreInvocation": [...]}}``.  R43/C3 accepts it in
#: verify/remove/install without forcing a rewrite of a working configuration.
LEGACY_HOOK_NAME = "voyager-continuity"
ENTRYPOINT_BASENAME = "antigravity_session_start.py"


class AntigravityIntegration:
    """Antigravity native SessionStart hook integration."""

    def __init__(self, home: Optional[Path] = None):
        self.home = home or Path.home()
        self._capabilities: Optional[Any] = None
        self.settings_file = self.home / ".gemini" / "config" / "hooks.json"
        self.entrypoint = Path(__file__).resolve().with_name(ENTRYPOINT_BASENAME)

    def hook_command(self, interpreter: Optional[str] = None) -> str:
        interp = interpreter or sys.executable or "python"
        return f'"{interp}" "{self.entrypoint}"'

    def _load(self) -> tuple:
        return load_json_object(self.settings_file)

    def install(self, interpreter: Optional[str] = None,
                force: bool = False) -> Dict[str, Any]:
        cfg, err = self._load()
        if err is not None or cfg is None:
            bak = backup_corrupt_file(self.settings_file)
            return {
                "provider": "antigravity", "status": "error",
                "strategy": "FAILED_MALFORMED_CONFIG",
                "message": f"cannot parse {self.settings_file}: {err}; "
                           f"backed up to {bak}",
            }
        if not self.entrypoint.is_file():
            return {
                "provider": "antigravity", "status": "error",
                "strategy": "FAILED_MISSING_ENTRYPOINT",
                "message": f"hook entrypoint missing: {self.entrypoint}",
            }
        cmd = self.hook_command(interpreter)
        legacy = cfg.get(LEGACY_HOOK_NAME)
        current = cfg.get(HOOK_NAME)
        legacy_present = self._is_voyager_spec(legacy)
        current_present = self._is_voyager_spec(current)

        # R43/C3: never register Voyager twice.  An existing legacy
        # `voyager-continuity.PreInvocation` entry is already a working hook;
        # preserve it verbatim unless the user explicitly asks to migrate.
        if legacy_present and not force:
            if current_present:
                # Both shapes present -> remove only our duplicate legacy entry.
                cfg.pop(LEGACY_HOOK_NAME, None)
                bak = write_json_atomic(self.settings_file, cfg)
                return {
                    "provider": "antigravity", "status": "installed",
                    "strategy": "NATIVE_SESSIONSTART_HOOK",
                    "settings_file": str(self.settings_file),
                    "entrypoint": str(self.entrypoint),
                    "command": cmd,
                    "backup": str(bak) if bak else None,
                    "warnings": ["Removed duplicate legacy Voyager hook entry."],
                }
            return {
                "provider": "antigravity", "status": "already_installed_legacy",
                "strategy": "NATIVE_PREINVOCATION_HOOK",
                "settings_file": str(self.settings_file),
                "entrypoint": str(self.entrypoint),
                "command": self._first_command(legacy),
                "backup": None,
                "warnings": [
                    "Existing legacy `voyager-continuity.PreInvocation` hook "
                    "preserved; no duplicate registration. Use force=True to "
                    "migrate to `voyager.SessionStart + PreInvocation`.",
                ],
            }

        if current_present and self._first_command(current) == cmd and not force:
            return {
                "provider": "antigravity", "status": "already_installed",
                "strategy": "NATIVE_SESSIONSTART_HOOK",
                "settings_file": str(self.settings_file),
                "entrypoint": str(self.entrypoint),
                "command": cmd,
                "backup": None,
                "warnings": [],
            }

        # Remove only our legacy entry before installing the current shape, so
        # the two never fire on the same PreInvocation.
        if legacy_present:
            cfg.pop(LEGACY_HOOK_NAME, None)
        # Preserve every unrelated named hook in the file.
        cfg[HOOK_NAME] = {
            "enabled": True,
            "SessionStart": [{
                "type": "command",
                "command": cmd,
                "timeout": 30,
            }],
            # R41/C2: without PreInvocation registered, later turns of an open
            # Antigravity conversation never receive other agents' new work.
            # The handler deduplicates invocationNum=0 (120s stamp) and only
            # emits undelivered receiver deltas on later turns.
            "PreInvocation": [{
                "type": "command",
                "command": cmd,
                "timeout": 30,
            }],
        }
        bak = write_json_atomic(self.settings_file, cfg)
        return {
            "provider": "antigravity",
            "status": "installed",
            "strategy": "NATIVE_SESSIONSTART_HOOK",
            "settings_file": str(self.settings_file),
            "entrypoint": str(self.entrypoint),
            "command": cmd,
            "backup": str(bak) if bak else None,
            "response_format": {"injectSteps": [{"systemMessage": {"systemMessage": "..."}}]},
            "warnings": [
                "Start a new Antigravity CLI (`agy`) or IDE session to load the hook.",
                "Context is injected via persistent systemMessage (survives later turns).",
            ],
        }

    def remove(self) -> Dict[str, Any]:
        cfg, err = self._load()
        if err is not None or cfg is None:
            return {"provider": "antigravity", "status": "error",
                    "message": f"cannot parse {self.settings_file}: {err}"}
        removed = 0
        for name in (HOOK_NAME, LEGACY_HOOK_NAME):
            entry = cfg.get(name)
            if entry is not None and self._is_voyager_spec(entry):
                cfg.pop(name, None)
                removed += 1
        if removed or self.settings_file.exists():
            write_json_atomic(self.settings_file, cfg)
        return {"provider": "antigravity", "status": "removed", "removed": removed,
                "settings_file": str(self.settings_file)}

    @classmethod
    def _first_command(cls, entry: Any) -> Optional[str]:
        if not isinstance(entry, dict):
            return None
        for event in ("SessionStart", "PreInvocation"):
            handlers = entry.get(event)
            if isinstance(handlers, list):
                for h in handlers:
                    if isinstance(h, dict) and ENTRYPOINT_BASENAME in str(h.get("command", "")):
                        return str(h.get("command"))
        return None

    @classmethod
    def _is_voyager_spec(cls, entry: Any) -> bool:
        """True for both current `SessionStart` and legacy `PreInvocation` shapes."""
        return cls._first_command(entry) is not None

    def verify(self) -> Dict[str, Any]:
        cfg, err = self._load()
        present = False
        enabled = False
        legacy_shape = False
        duplicates = False
        command = None
        if err is None and cfg is not None:
            current = self._is_voyager_spec(cfg.get(HOOK_NAME))
            legacy = self._is_voyager_spec(cfg.get(LEGACY_HOOK_NAME))
            present = bool(current or legacy)
            duplicates = bool(current and legacy)
            legacy_shape = bool(legacy and not current)
            spec = cfg.get(HOOK_NAME) if current else cfg.get(LEGACY_HOOK_NAME)
            enabled = bool(isinstance(spec, dict) and spec.get("enabled", True) is not False)
            command = self._first_command(spec)
        ok = bool(present and enabled and self.entrypoint.is_file())
        return {
            "verified": ok,
            "checks": {
                "settings_file_exists": self.settings_file.is_file(),
                "voyager_entry_present": present,
                "enabled": enabled,
                "entrypoint_exists": self.entrypoint.is_file(),
                "legacy_preinvocation_shape": legacy_shape,
                "duplicate_voyager_registration": duplicates,
            },
            "command": command,
            "strategy": ("NATIVE_PREINVOCATION_HOOK" if (ok and legacy_shape)
                         else "NATIVE_SESSIONSTART_HOOK" if ok
                         else "INSTALLED_INCOMPLETE"),
        }

    def capabilities(self) -> Any:
        from .capabilities import detect_capabilities
        if self._capabilities is None:
            self._capabilities = detect_capabilities("antigravity", self.home)
        return self._capabilities
