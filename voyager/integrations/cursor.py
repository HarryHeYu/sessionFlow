"""Cursor IDE integration - sessionStart zero-touch implementation."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional


class CursorIntegration:
    """Cursor IDE sessionStart lifecycle integration.
    
    Strategy: SESSION_START_ZERO_TOUCH via official hooks system.
    
    Cursor's sessionStart hook can return additional_context which is
    automatically injected into the agent context.
    """
    
    def __init__(self, home: Optional[Path] = None):
        self.home = home or Path.home()
        self.capabilities: Optional[Any] = None
        # Cursor reads hooks from hooks.json, not settings.json:
        # user scope is ~/.cursor/hooks.json (relative paths resolve against
        # ~/.cursor/), project scope is <project>/.cursor/hooks.json.
        self.global_settings = self.home / ".cursor/hooks.json"
        self.project_settings = Path.cwd() / ".cursor/hooks.json" if Path.cwd().exists() else None
    
    def install(self) -> Dict[str, Any]:
        """Install Cursor sessionStart hook.
        
        Adds hook configuration that invokes Voyager on session start.
        The hook returns JSON with additional_context field.
        """
        result = {
            "provider": "cursor",
            "status": "installed",
            "strategy": "SESSION_START_ZERO_TOUCH",
        }
        
        try:
            # Step 1: Always install to the user-level hooks.json. Falling back
            # to `Path.cwd()/.cursor/hooks.json` polluted whatever directory
            # `voyager integrate install cursor` happened to run in, and made
            # install/verify/remove disagree on the target file.
            target_file = self.global_settings
            
            # Step 2: Load existing config or create new
            config = {}
            if target_file.exists():
                try:
                    config = json.loads(target_file.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    backup = target_file.with_suffix(".json.backup")
                    try:
                        import shutil as sh
                        sh.copy2(target_file, backup)
                        return {
                            "provider": "cursor",
                            "status": "error",
                            "message": f"Malformed settings backed up to {backup}",
                            "strategy": "FAILED_MALFORMED_CONFIG",
                        }
                    except OSError:
                        pass
            
            # Step 3: Add hooks section if needed
            if "hooks" not in config:
                config["hooks"] = {}
            
            hooks = config["hooks"]
            
            # Step 4: Remove old Voyager entry if present
            if "sessionStart" in hooks:
                session_hooks = hooks["sessionStart"]
                if isinstance(session_hooks, list):
                    hooks["sessionStart"] = [
                        h for h in session_hooks
                        if not (isinstance(h, dict)
                                and "cursor_session_start.py" in str(h.get("command", "")))
                    ]
            
            # Step 5: Add the Voyager sessionStart hook in Cursor's real schema.
            #
            # Cursor's per-hook fields are exactly: command (a shell string),
            # type ("command"|"prompt"), timeout (seconds), failClosed,
            # loop_limit, matcher.  Anything else is ignored, so an invented
            # shape would silently never run.
            handler = (Path(__file__).resolve().parent / "cursor_session_start.py")
            python = sys.executable or "python"
            voyager_entry = {
                "command": '"%s" "%s"' % (python, handler),
                "type": "command",
                "timeout": 30,
            }

            # Ensure sessionStart list exists
            if "sessionStart" not in hooks:
                hooks["sessionStart"] = []

            if not isinstance(hooks["sessionStart"], list):
                hooks["sessionStart"] = [hooks["sessionStart"]]
            
            hooks["sessionStart"].append(voyager_entry)
            
            # Step 6: Write back atomically (with one-time original backup).
            # `version` is required by Cursor's schema; a file without it is
            # not loaded at all.
            config.setdefault("version", 1)
            from ._json_config import write_json_atomic
            write_json_atomic(target_file, config)
            
            result["settings_file"] = str(target_file)
            result["hooks_added"] = 1
            result["hook_event"] = "sessionStart"
            result["response_format"] = {"additional_context": "<markdown continuation>"}
            result["warnings"] = [
                "SessionStart hook installed successfully",
                "Restart Cursor for changes to take effect",
                "Test by opening a new file without mentioning 'Voyager'",
            ]
            
            return result
            
        except Exception as e:
            return {
                "provider": "cursor",
                "status": "error",
                "message": str(e),
                "strategy": "INSTALLATION_FAILED",
            }
    
    @staticmethod
    def _is_ours(h: Any) -> bool:
        if not isinstance(h, dict):
            return False
        if h.get("name") == "voyager-session-start":
            return True
        return "cursor_session_start.py" in str(h.get("command", ""))

    def remove(self) -> Dict[str, Any]:
        """Remove Cursor hook artifacts (only our own entries, by command)."""
        result = {"provider": "cursor", "status": "removed"}
        target_file = self.global_settings
        try:
            if target_file.exists():
                try:
                    config = json.loads(target_file.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    config = None
                if isinstance(config, dict):
                    hooks = config.get("hooks")
                    if isinstance(hooks, dict) and isinstance(hooks.get("sessionStart"), list):
                        entries = hooks["sessionStart"]
                        kept = [h for h in entries if not self._is_ours(h)]
                        if len(kept) != len(entries):
                            hooks["sessionStart"] = kept
                            from ._json_config import write_json_atomic
                            write_json_atomic(target_file, config)
            return result
        except OSError as e:
            result["status"] = "error"
            result["message"] = str(e)
            return result

    def verify(self) -> Dict[str, Any]:
        """Verify sessionStart hook is correctly installed."""
        checks = {
            "global_settings_exists": self.global_settings.exists(),
            "project_settings_exists": bool(self.project_settings) and self.project_settings.exists() if self.project_settings else False,
            "voyager_entry_present": False,
        }

        target_file = self.global_settings
        if target_file and target_file.exists():
            try:
                config = json.loads(target_file.read_text(encoding="utf-8"))
                if "hooks" in config and "sessionStart" in config["hooks"]:
                    hooks = config["hooks"]["sessionStart"]
                    if isinstance(hooks, list):
                        if any(self._is_ours(h) for h in hooks):
                            checks["voyager_entry_present"] = True
                            checks["settings_file_used"] = str(target_file)
            except (json.JSONDecodeError, OSError):
                pass
        
        all_ok = checks["voyager_entry_present"]
        return {
            "verified": all_ok,
            "checks": checks,
            "strategy": "SESSION_START_ZERO_TOUCH" if all_ok else "INSTALLED_INCOMPLETE",
            "next_steps": [
                "Restart Cursor IDE",
                "Open a new editor tab WITHOUT typing 'Voyager'",
                "Check if continuation appears in agent context",
            ] if all_ok else ["Fix installation issues first"],
        }
