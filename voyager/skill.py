"""Voyager Skill installer (roadmap Phase 5 / issue #6).

Copies the packaged SKILL.md into the skill directories of known agents
so they can route natural-language requests through voyager. The skill is
pure routing documentation — it contains no core logic and never writes
provider session directories.

Behavior on an existing, user-modified target: refuse unless --force,
in which case the previous file is backed up next to itself first.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Known agent skill roots (relative to HOME — resolved per call so tests
# and isolated machines redirect cleanly). An absent root means the agent
# is not installed and we must not fabricate its directory tree.
SKILL_AGENT_ROOTS = {
    "codex": Path(".codex") / "skills",
    "claude": Path(".claude") / "skills",
    "grok": Path(".grok") / "skills",
}

# Provider configuration with their integration capabilities
PROVIDER_CONFIG = {
    "codex": {
        "name": "Codex",
        "skill_enabled": True,
        "mcp_enabled": True,
        # Codex 0.15x+ ships Claude-compatible lifecycle hooks; the Voyager
        # SessionStart hook is registered and was live-verified end to end
        # in G3-A/G3-B (dispatch, delivery, identity, model recitation).
        "has_startup_hook": True,
        "config_file": ".codex/config.toml",
        "mcp_config": ".codex/config.toml",
    },
    "claude": {
        "name": "Claude Code",
        "skill_enabled": True,
        "mcp_enabled": True,
        "has_startup_hook": True,
        "config_file": ".claude/settings.json",
        "mcp_config": ".claude/mcp.json",
    },
    "grok": {
        "name": "Grok CLI",
        "skill_enabled": True,
        "mcp_enabled": False,
        # Grok has a native SessionStart hook (live-verified 2026-09-25); this
        # flag was False only because the hook had not been implemented yet.
        "has_startup_hook": True,
        "config_file": None,
        "mcp_config": None,
    },
    "dsh": {
        "name": "DSH",
        "skill_enabled": True,
        "mcp_enabled": False,
        "has_startup_hook": False,
        "config_file": None,
        "mcp_config": None,
    },
}

SKILL_REL = Path("voyager") / "SKILL.md"


def skill_roots(home: Path) -> Dict[str, Path]:
    return {name: home / rel for name, rel in SKILL_AGENT_ROOTS.items()}


def skill_source() -> Path:
    """The packaged SKILL.md (single source of truth)."""
    return Path(__file__).parent / "SKILL.md"


def resolve_roots(agent: Optional[str] = None,
                  home: Optional[Path] = None) -> Dict[str, Path]:
    """Skill roots for the requested agents, or all known ones."""
    home = home or Path.home()
    roots = skill_roots(home)
    if agent:
        if agent not in roots:
            return {agent: None}  # type: ignore[dict-item]
        return {agent: roots[agent]}
    return roots


def _agent_installed(name: str, home: Path) -> bool:
    """The agent counts as installed when its config/home root exists."""
    roots = {"codex": home / ".codex", "claude": home / ".claude",
             "grok": home / ".grok", "dsh": home / ".dsh"}
    return roots.get(name, home).is_dir()


def _find_executable(name: str) -> Optional[Path]:
    """Find executable in PATH using platform-independent method."""
    import shutil
    which_path = shutil.which(name)
    if which_path:
        exe_path = Path(which_path)
        if exe_path.exists():
            return exe_path
    return None


def _check_mcp_support(provider: str, home: Optional[Path] = None) -> Tuple[bool, str]:
    """Check if provider supports MCP integration.

    `home` must be threaded through from the caller.  This used to hardcode
    `Path.home()`, which silently ignored the CLI's `--home` flag, so every
    `--home`-scoped run reported on the *real* user profile instead of the one
    it was pointed at.
    """
    if not PROVIDER_CONFIG[provider]["mcp_enabled"]:
        return False, PROVIDER_CONFIG[provider]["name"] + " does not support MCP"
    
    # For Codex/Claude, check if Voyager MCP is actually registered
    home = home or Path.home()
    
    if provider == "codex":
        mcp_config = home / ".codex/config.toml"
        if mcp_config.exists():
            try:
                content = mcp_config.read_text(encoding="utf-8")
                # Check for Voyager in TOML format [mcp_servers.voyager]
                if "[mcp_servers.voyager]" in content:
                    return True, "Voyager MCP already registered"
                return True, "Codex supports MCP but Voyager not yet registered"
            except OSError:
                pass
    
    elif provider == "claude":
        mcp_config = home / ".claude/mcp.json"
        if mcp_config.exists():
            try:
                with open(mcp_config, 'r') as f:
                    config = json.load(f)
                voyager_found = any(
                    "voyager" in entry.lower() 
                    for entry in config.get("MCP_SERVERS", [])
                )
                if voyager_found:
                    return True, "Voyager MCP already registered"
                return True, "Claude supports MCP but Voyager not yet registered"
            except (json.JSONDecodeError, IOError):
                pass
    
    return True, "Provider supports MCP; Voyager not yet registered"


def _register_codex_mcp(home: Path) -> Tuple[str, Optional[str]]:
    """Register Voyager MCP in Codex config.toml, creating file if needed."""
    
    config_file = home / ".codex/config.toml"
    
    # Create parent directory if it doesn't exist
    config_file.parent.mkdir(parents=True, exist_ok=True)
    
    # Read existing content or start fresh
    content = ""
    if config_file.exists():
        try:
            content = config_file.read_text(encoding="utf-8")
        except OSError:
            pass
    
    # Check if Voyager already configured (TOML table format)
    if "[mcp_servers.voyager]" not in content:
        # Append Voyager MCP config using proper TOML syntax
        voyager_entry = "\n[mcp_servers.voyager]\ncommand = \"python\"\nargs = [\"-m\", \"voyager.mcp_server\"]\nenv = {}\n"
        
        if content and not content.rstrip().endswith("\n"):
            content += "\n"
        content += voyager_entry
        
        try:
            config_file.write_text(content, encoding="utf-8")
            return "registered", str(config_file)
        except OSError:
            pass
    
    return "up-to-date", str(config_file)


def _is_real_home(home: Path) -> bool:
    """True when `home` is the profile the provider CLIs would write to.

    Provider CLIs (`claude mcp add`, ...) have no `--home` of their own: they
    write wherever the provider is configured to look, which is the real
    profile.  So they may only be used when that is what the caller asked for;
    otherwise `integrate install --home <scratch>` would mutate the real
    profile and spawn a provider process as a side effect of a config write.
    """
    try:
        return Path(home).resolve() == Path.home().resolve()
    except OSError:
        return False


def _register_claude_mcp(home: Path) -> Tuple[str, Optional[str]]:
    """Register Voyager MCP for Claude Code.
    
    Prefers the provider CLI when operating on the real profile (it produces a
    validated config), and falls back to writing `mcp.json` directly otherwise.
    """
    
    mcp_file = home / ".claude/mcp.json"
    
    # Only shell out when `home` really is the profile the CLI would write to.
    if _is_real_home(home):
        try:
            result = subprocess.run(
                ["claude", "mcp", "add", "voyager", "--", "python", "-m", "voyager.mcp_server"],
                capture_output=True,
                text=True,
                timeout=10
            )
            if result.returncode == 0:
                return "registered", str(mcp_file)
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            # OSError also covers Windows' WinError 193, raised when the
            # provider ships as a `.cmd`/`.bat` shim that CreateProcess cannot
            # execute directly.
            pass
    
    # CLI not available or failed - check if we can write directly
    # Create parent directory if it doesn't exist
    mcp_file.parent.mkdir(parents=True, exist_ok=True)
    
    # Check if already registered
    existing_config = {}
    if mcp_file.exists():
        try:
            with open(mcp_file, 'r') as f:
                existing_config = json.load(f)
            
            voyagers = [
                s for s in existing_config.get("MCP_SERVERS", [])
                if isinstance(s, str) and "voyager" in s.lower()
            ]
            
            if voyagers:
                return "up-to-date", str(mcp_file)
        except (json.JSONDecodeError, IOError):
            pass
    
    # Add Voyager entry using verified MCP_SERVERS array format
    existing_config.setdefault("MCP_SERVERS", [])
    
    voyager_entry = "python -m voyager.mcp_server"
    
    # Only add if not already present
    if voyager_entry not in existing_config["MCP_SERVERS"]:
        existing_config["MCP_SERVERS"].append(voyager_entry)
    
    try:
        with open(mcp_file, 'w', encoding='utf-8') as f:
            json.dump(existing_config, f, indent=2)
        
        return "registered", str(mcp_file)
    except OSError:
        pass
    
    # If we get here, file creation failed - provide manual instructions
    return "manual_required", "Use: claude mcp add voyager -- python -m voyager.mcp_server"


def startup_guidance(provider: str) -> str:
    """What an agent of ``provider`` should do at session start.

    Whether the active WorkThread's context is already in the agent's context
    depends on the agent: only a provider with a startup injection contract
    gets it before the first turn. Every bootstrap used to say the same thing
    -- the hook already injected it, do not recover -- which left DSH (no hook
    at all) waiting for a block that never arrives. The text follows
    ``has_startup_hook`` so it cannot drift from the install path again.
    """
    name = PROVIDER_CONFIG[provider]["name"]
    if PROVIDER_CONFIG[provider]["has_startup_hook"]:
        return (
            "Voyager puts the active WorkThread's context in your context\n"
            "before your first turn. You can recognise it by its\n"
            "`[L0 Thread State]` section (the document is `format: tiered-v1`).\n"
            "\n"
            "If that block is present, startup context is the hook's job:\n"
            "Do NOT call voyager_startup, `voyager continue`, or any other\n"
            "Voyager command at session start to \"recover\" context --\n"
            "continue the work.\n"
            "If it is absent (no active WorkThread for this repository, or\n"
            "the hook is not registered / the workspace is not bound), nothing\n"
            "will arrive later. On-demand MCP-assisted fallback (only now):\n"
            "if `voyager_context` is among your MCP tools, call it once with\n"
            "the current cwd to fetch the compiled Continuation; otherwise\n"
            "read the index yourself: `voyager status`, `voyager preview`,\n"
            "`voyager search \"<topic>\"`, `voyager show <id>`,\n"
            "`voyager brief`, or `voyager continue --plan` (read-only).\n"
            "Over the `voyager api` bridge the read-only ops are `current_work`,\n"
            "`continue_context`, `search`, `recent` and `session`.\n"
        )
    return (
        "Nothing is injected before your first turn: {0} has no Voyager\n"
        "startup hook, so do not wait for context to appear -- ask the index.\n"
        "These commands are read-only, and they are allowed at session start:\n"
        "\n"
        "  voyager status             # the active WorkThread for this repo\n"
        "  voyager preview            # the context `continue` would hand off\n"
        "  voyager search \"<topic>\"    # older history\n"
        "  voyager show <id>          # one session timeline\n"
        "  voyager brief              # recent cross-agent activity\n"
        "\n"
        "An agent with the `voyager api` bridge (the DSH plugin) gets the same\n"
        "reads as the `current_work`, `continue_context`, `search`, `recent`\n"
        "and `session` ops.\n"
    ).format(name)


def _install_codex_bootstrap(target_dir: Path,
                             home: Optional[Path] = None) -> Tuple[str, Optional[str]]:
    """Generate the Codex bootstrap doc for the native-hook era (G3-B).

    The hook injects the tiered-v1 context before the first turn, so this
    document contains no first-turn startup instructions beyond the shared
    "is the block there?" check -- only retrieval guidance for history older
    than the injected window.
    """
    bootstrap_content = """# Voyager Startup Continuity for Codex

Status: H (native SessionStart hook; registered by `voyager integrate install codex`)

Codex 0.15x+ reads Claude-compatible hooks from ~/.codex/hooks.json.
Voyager registers a SessionStart hook there whose additionalContext is the
tiered-v1 document (WorkThread state + repository runtime state + a
retrieval hint + the recent working window), injected before the first
turn. The native session id from the hook payload also drives the
automatic WorkThread attach. Whether the hook has fired on this machine is
answered only by evidence: `voyager verify codex`.

{guidance}
For history older than the injected window, use the retrieval surfaces
documented in the Voyager Skill (search / show / brief).
""".format(guidance=startup_guidance("codex"))
    try:
        bootstrap_file = target_dir / "voyager_codex_bootstrap.md"
        bootstrap_file.write_text(bootstrap_content, encoding="utf-8")
        return "generated", str(bootstrap_file)
    except OSError as e:
        return "error", str(e)


def _install_claude_bootstrap(target_dir: Path,
                              home: Optional[Path] = None) -> Tuple[str, Optional[str]]:
    """Generate the Claude Code bootstrap doc.

    MCP registration itself belongs to `_register_claude_mcp`; this function
    only produces the bootstrap file.  The provider CLI is consulted only when
    we are on the real profile, for the same isolation reason as there: it
    writes wherever the provider looks, not where the caller asked.
    """
    home = home or Path.home()
    mcp_file = home / ".claude/mcp.json"

    if _is_real_home(home):
        try:
            result = subprocess.run(
                ["claude", "mcp", "add", "voyager", "python", "-m", "voyager.mcp_server"],
                capture_output=True,
                text=True,
                timeout=5
            )
            if result.returncode == 0:
                return "registered", str(mcp_file)
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            pass
    
    # Fall back to manual instruction file
    bootstrap_content = """# Voyager Startup Continuity for Claude Code

Status: NATIVE_SESSIONSTART_HOOK (registered by `voyager integrate install claude`)

Claude Code reads `SessionStart` hooks from ~/.claude/settings.json, and
Voyager registers one there. It fires without the model having to follow an
instruction. Whether it has actually fired on this machine is a separate
question, and only the evidence can answer it: `voyager verify claude`.

{guidance}
Install or repair the hook:
   voyager integrate install claude

Verify the trigger:
   claude --debug hooks --init-only
   # expect: Found 1 hook matchers in settings

MCP registration is still useful for in-session tool calls:
   claude mcp add voyager python -m voyager.mcp_server

Restart Claude Code after changing settings.json.
""".format(guidance=startup_guidance("claude"))
    try:
        bootstrap_file = target_dir / "voyager_claude_bootstrap.md"
        bootstrap_file.write_text(bootstrap_content, encoding="utf-8")
        return "generated", str(bootstrap_file)
    except OSError as e:
        return "error", str(e)


def _install_grok_bootstrap(target_dir: Path,
                            home: Optional[Path] = None) -> Tuple[str, Optional[str]]:
    """Generate Grok CLI bootstrap instructions (best-effort)."""
    bootstrap_content = """# Voyager Startup Continuity for Grok CLI

Status: H (launcher shim + rules file; registered by `voyager integrate install grok`)

Grok has no hook that can inject context, and no MCP integration Voyager can
register. Its startup contract is the launcher shim: starting Grok through
`~/.voyager/bin/grok` (or `grok.cmd` on Windows) writes the active
WorkThread's context into `~/.grok/rules/voyager-continuation.md` first, and
Grok reads that file as a rule at session start.

{guidance}
SKILL.md is installed at ~/.grok/skills/voyager/SKILL.md for retrieval of
older history.
""".format(guidance=startup_guidance("grok"))
    try:
        bootstrap_file = target_dir / "voyager_grok_bootstrap.md"
        bootstrap_file.write_text(bootstrap_content, encoding="utf-8")
        return "generated", str(bootstrap_file)
    except OSError as e:
        return "error", str(e)


def _install_dsh_bootstrap(target_dir: Path,
                           home: Optional[Path] = None) -> Tuple[str, Optional[str]]:
    """Generate DSH bootstrap instructions (best-effort)."""
    bootstrap_content = """# Voyager Startup Continuity for DSH

Status: N (no startup hook; pull-only)

DSH characteristics:
- No native session resume: `dsh --resume` needs a `--profile` that a session
  does not record, so Voyager does not build one. `voyager resume` refuses.
- Storage: zstd-compressed JSONL in ~/.dsh/sessions
- No startup hook and no MCP support that Voyager can register

{guidance}
SKILL.md is installed at ~/.dsh/skills/voyager/SKILL.md.

Continuity into DSH is bundle-level: `voyager continue <id> --to dsh` writes
the continuation bundle and records the pending attach, but there is no
launch path, so the bundle is pasted into DSH by hand.
""".format(guidance=startup_guidance("dsh"))
    try:
        bootstrap_file = target_dir / "voyager_dsh_bootstrap.md"
        bootstrap_file.write_text(bootstrap_content, encoding="utf-8")
        return "generated", str(bootstrap_file)
    except OSError as e:
        return "error", str(e)


def _install_receiver_extension(provider: str, home: Path,
                                force: bool = False) -> Dict[str, Any]:
    """Receiver-only integration install for hook/plugin providers outside the
    legacy 4-provider Skill/MCP install matrix (antigravity/zcode/cursor/opencode).

    Only touches the specific hook/plugin config after explicit user invocation
    (`integrate install <provider>`), never installs a Skill to a guessed path.
    """
    result: Dict[str, Any] = {
        "provider": provider, "status": "pending", "auto_attach": True,
        "skill": {"status": "not-applicable (receiver-only install)"},
        "mcp": {"status": "unsupported"},
        "verified": "pending_real_provider_test",
    }
    home = Path(home)
    if provider == "antigravity":
        from .integrations.antigravity import AntigravityIntegration
        r = AntigravityIntegration(home=home).install()
        result["hook"] = r
    elif provider == "zcode":
        from .integrations.zcode import ZCodeIntegration
        r = ZCodeIntegration(home=home).install()
        result["hook"] = r
    elif provider == "cursor":
        from .integrations.cursor import CursorIntegration
        r = CursorIntegration(home=home).install()
        result["hook"] = r
    elif provider == "kiro":
        from .integrations.kiro import KiroIntegration
        kr = KiroIntegration(home=home).install_receivers()
        result["hook"] = kr if kr.get("status") == "installed" else {
            "status": kr.get("status", "error"),
            "command": kr.get("command"),
            "message": kr.get("message"),
        }
        result["agent_profile"] = kr.get("agent_file")
    elif provider == "opencode":
        from .integrations.opencode_plugin import install_opencode_plugin
        r = install_opencode_plugin(config_dir=home / ".config" / "opencode")
        result["plugin"] = r
        # Surface registration state through `hook` too so integrate status and
        # uninstall have one place to read receiver registration.
        r_ok = r.get("status") == "installed"
        result["hook"] = {
            "status": "installed" if r_ok else r.get("status", "error"),
            "command": "OpenCode local plugin context hook (session.hook('context'))",
            "plugin_file": r.get("plugin_file"),
            "message": r.get("message"),
        }
    else:
        return {"provider": provider, "status": "error",
                "warnings": [f"Unsupported receiver provider: {provider}"]}

    rc_ok = result.get("hook", {}).get("status") == "installed"
    result["status"] = "installed" if rc_ok else "error"
    result["startup_status"] = "H" if rc_ok else "N"
    if not rc_ok and result["hook"].get("message"):
        result["warnings"] = [str(result["hook"]["message"])]
    return result


def _install_workbuddy_integration(home: Path, force: bool = False) -> Dict[str, Any]:
    """MCP-assisted install into WorkBuddy Desktop's public config contract.

    WorkBuddy has no user-level session-start hook, so this never claims
    ``startup_status="H"`` or ``"Y"``.  It writes only ``mcp.json`` and a
    reversible Skill managed block.
    """
    from .integrations.workbuddy import HOST_CONSUMPTION, WorkBuddyIntegration

    wb = WorkBuddyIntegration(home=home)
    r = wb.install(force=force)
    if r.get("status") == "error":
        return {
            "provider": "workbuddy", "status": "error",
            "hook": r, "warnings": [str(r.get("message"))],
            "startup_status": "N", "auto_attach": False,
            "host_consumption": HOST_CONSUMPTION,
        }
    diag = None
    try:
        diag = wb.diagnose()
    except Exception:
        pass
    return {
        "provider": "workbuddy",
        "status": "success",
        "skill": {"status": "installed", "path": r["skill_file"]},
        "mcp": {
            "status": "registered",
            "path": r["mcp_config"],
            "message": "Voyager MCP registered (stdio, MCP-assisted)",
        },
        "hook": r,
        "bootstrap": {"status": "not-applicable"},
        "startup_status": "A",  # assisted only; never H/Y without a native hook
        "auto_attach": False,
        "verified": "pending_real_provider_test",
        "mode": "MCP_ASSISTED",
        "zero_touch": False,
        "host_consumption": HOST_CONSUMPTION,
        "desktop_diagnosis": diag,
        "warnings": list(r.get("warnings") or []),
    }


def install_integration(provider: str, force: bool = False,
                        home: Optional[Path] = None) -> Dict[str, Any]:
    """Install complete integration for a provider.
    
    Returns status dict with fields:
      {provider, skill:installed|up-to-date|error, mcp:registered|available/manual, 
       bootstrap:installed|generated, startup_status:Y/H/A/N, auto_attach:bool,
       verified:string}
    """
    home = home or Path.home()
    if provider == "workbuddy":
        return _install_workbuddy_integration(home=home, force=force)
    if provider in ("antigravity", "zcode", "cursor", "kiro", "opencode"):
        return _install_receiver_extension(provider, home=home, force=force)
    result: Dict[str, Any] = {"provider": provider, "status": "pending"}
    
    if provider not in PROVIDER_CONFIG:
        result.update({"status": "error", "warnings": [f"Unknown provider: {provider}"]})
        return result
    
    if not _agent_installed(provider, home):
        result.update({"status": "skipped",
                       "warnings": [f"{provider} not installed ({home / ('.' + provider)})"]})
        return result
    
    # Step 1: Install Skill (always attempted)
    skill_root = home / SKILL_AGENT_ROOTS.get(provider, Path(f".{provider}/skills"))
    target = skill_root / SKILL_REL
    
    try:
        src_text = skill_source().read_text(encoding="utf-8")
        target.parent.mkdir(parents=True, exist_ok=True)
        
        if target.exists():
            current = target.read_text(encoding="utf-8")
            if current != src_text:
                if not force:
                    result.update({
                        "status": "refused",
                        "skill": {"status": "refused", "path": str(target)},
                        "warnings": ["Existing skill file modified; use --force to update"]
                    })
                    return result
                
                backup = target.with_name(
                    f"SKILL.md.bak-{time.strftime('%Y%m%d-%H%M%S')}")
                shutil.copy2(target, backup)
        
        shutil.copy2(skill_source(), target)
        result["skill"] = {"status": "installed", "path": str(target)}
    except Exception as e:
        result["skill"] = {"status": "error", "path": str(target), "error": str(e)}
        result["status"] = "error"
        return result
    
    # Step 2: Register MCP where supported
    has_mcp = PROVIDER_CONFIG[provider]["mcp_enabled"]
    mcp_result = {"status": "unsupported"}
    
    if has_mcp:
        mcp_support, mcp_msg = _check_mcp_support(provider, home)

        if mcp_support and "already registered" in mcp_msg.lower():
            # Idempotent re-run.  This still has to count as *registered*:
            # otherwise a second `integrate install` reported `N` for a provider
            # that `integrate status` happily reported as `A`.
            mcp_result = {"status": "registered", "path": None, "message": mcp_msg}
        elif mcp_support and "not yet registered" in mcp_msg.lower():
            # Attempt registration based on provider
            if provider == "codex":
                reg_status, reg_path = _register_codex_mcp(home)
                mcp_result = {
                    "status": "registered" if reg_status in ("registered", "up-to-date") else "manual_required",
                    "path": reg_path,
                    "message": "Voyager MCP configured" if reg_status in ("registered", "up-to-date") else mcp_msg
                }
            elif provider == "claude":
                reg_status, reg_path = _register_claude_mcp(home)
                mcp_result = {
                    "status": "registered" if reg_status in ("registered", "up-to-date") else "manual_required",
                    "path": reg_path,
                    "message": "Voyager MCP configured" if reg_status in ("registered", "up-to-date") else mcp_msg
                }
        else:
            mcp_result = {"status": "available", "message": mcp_msg}
    
    result["mcp"] = mcp_result

    # Step 2b: Native lifecycle hook.  Claude Code reads `SessionStart` hooks
    # from ~/.claude/settings.json, which is the only mechanism that fires
    # without the model having to follow an instruction.  Registration here
    # used to be skipped entirely, which is why the hook had to be added by
    # hand and the CLI's own install looked like it had done nothing.
    if provider == "claude":
        from .integrations.claude import ClaudeIntegration

        hook_result = ClaudeIntegration(home=home).install()
        result["hook"] = hook_result
        if hook_result.get("status") != "installed":
            result.setdefault("warnings", []).append(
                "native SessionStart hook not installed: "
                + str(hook_result.get("message") or hook_result.get("status"))
            )
    elif provider == "grok":
        # Grok's native SessionStart hook is what records the pending attach, so
        # registering it is the same class of step as Claude's -- and the reason
        # Grok stops reporting `N`.  `install()` also writes the launcher shim,
        # which needs the real binary on PATH; both install and status key off
        # the hook files, so they cannot disagree about the letter.
        from .integrations.grok import GrokIntegration

        hook_result = GrokIntegration(home=home).install()
        result["hook"] = hook_result
        if hook_result.get("status") != "installed":
            result.setdefault("warnings", []).append(
                "native SessionStart hook not installed: "
                + str(hook_result.get("message") or hook_result.get("status"))
            )
    elif provider == "codex":
        # G3-B: Codex gained a native SessionStart hook (Claude-compatible
        # hooks.json + hookSpecificOutput.additionalContext, live-verified).
        # Registering it here is what moves Codex from `A` (startup-assisted)
        # to `H` (native hook), the same as the Claude and Grok branches.
        from .integrations.codex import CodexIntegration

        hook_result = CodexIntegration(home=home).install()
        result["hook"] = hook_result
        if hook_result.get("status") != "installed":
            result.setdefault("warnings", []).append(
                "native SessionStart hook not installed: "
                + str(hook_result.get("message") or hook_result.get("status"))
            )

    # Step 3: Generate startup instructions
    bootstrap_funcs = {
        "codex": _install_codex_bootstrap,
        "claude": _install_claude_bootstrap,
        "grok": _install_grok_bootstrap,
        "dsh": _install_dsh_bootstrap,
    }
    
    bootstrap_func = bootstrap_funcs.get(provider)
    if bootstrap_func:
        bs_status, bs_path = bootstrap_func(target.parent, home)
        result["bootstrap"] = {"status": bs_status, "path": bs_path}
    
    # Step 4: Determine startup status.
    #   Y = platform fires the hook automatically AND that was verified live
    #   H = native hook registered; the live trigger is not verified yet
    #   A = no hook, but MCP-assisted startup is available
    #   N = no mechanism
    #
    # This MUST agree with `check_integration_status()`.  The two used to key off
    # different fields -- install off `has_startup_hook`, status off `mcp_enabled`
    # -- so `voyager integrate install codex` reported `N` while
    # `voyager integrate status` reported `A` for the very same machine.
    hook_ok = result.get("hook", {}).get("status") == "installed"
    if hook_ok:
        # Registration is proven; the trigger firing is not, so this is
        # deliberately not "Y".
        result["startup_status"] = "H"
    elif not has_mcp:
        result["startup_status"] = "N"  # No hook and no MCP surface
    elif mcp_result["status"] == "registered":
        result["startup_status"] = "A"  # Assisted via instruction following
    else:
        result["startup_status"] = "N"  # Not registered
    
    # Step 5: Auto-attach capability (core always supports this)
    result["auto_attach"] = True
    
    # Step 6: Mark verification status
    result["verified"] = "pending_real_provider_test"
    result["status"] = "success" if result["skill"]["status"] == "installed" else "partial"
    
    return result


KNOWN_UNINSTALL_PROVIDERS = (
    "codex", "claude", "grok", "zcode", "cursor", "kiro", "antigravity", "dsh",
    "opencode", "workbuddy",
)


def uninstall_integration(provider: str, home: Optional[Path] = None,
                           force: bool = False,
                           dry_run: bool = False) -> Dict[str, Any]:
    """Remove integration for a provider without destroying user data.

    Safety contract (R40 Phase I):
    - Only Voyager's own unmodified skill file is removed by default. A
      user-modified SKILL.md is KEPT (``status: kept_modified``) unless
      ``force=True``.
    - Every file we edit or unlink is first backed up into
      ``<home>/.voyager-uninstall-backups/<provider>-<timestamp>/`` and reported under
      ``backups`` so a mistaken uninstall can be rolled back by hand.
    - ``dry_run=True`` reports every action and touches nothing on disk.
    - Native hooks are removed for claude, codex AND grok (grok used to be
      silently skipped).
    """
    home = Path(home) if home else Path.home()
    result: Dict[str, Any] = {"provider": provider, "status": "removed",
                              "dry_run": dry_run, "backups": [],
                              "actions": [], "warnings": []}

    if provider not in KNOWN_UNINSTALL_PROVIDERS:
        result.update({"status": "error",
                       "warnings": [f"Unknown provider: {provider}"]})
        return result

    cfg = PROVIDER_CONFIG.get(provider, {})
    has_mcp = bool(cfg.get("mcp_enabled"))

    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_root = home / ".voyager-uninstall-backups" / f"{provider}-{stamp}"

    def _backup(path: Path) -> None:
        try:
            rel = str(path.relative_to(home))
        except ValueError:
            rel = path.name
        dest = backup_root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
        result["backups"].append({"original": str(path), "backup": str(dest)})

    # WorkBuddy's public config root is <config_dir>/mcp.json and
    # <config_dir>/skills/<name>/SKILL.md, not <home>/.workbuddy/skills/...
    if provider == "workbuddy":
        from .integrations.workbuddy import WorkBuddyIntegration
        wb = WorkBuddyIntegration(home=home)
        if dry_run:
            result["status"] = "dry-run"
            result["mcp"] = {"status": "would-remove", "path": str(wb.mcp_config)}
            result["skill"] = {"status": "would-remove", "path": str(wb.skill_file)}
            result["actions"].append(f"remove Voyager MCP entry from {wb.mcp_config}")
            result["actions"].append(f"remove Voyager managed block from {wb.skill_file}")
        else:
            if wb.mcp_config.is_file():
                _backup(wb.mcp_config)
            if wb.skill_file.is_file():
                _backup(wb.skill_file)
            rr = wb.remove()
            result["status"] = rr["status"] if rr.get("status") != "error" else "error"
            result["mcp"] = {"status": "removed" if rr.get("removed") else "not-found",
                             "path": str(wb.mcp_config)}
            result["skill"] = {"status": "removed" if rr.get("removed") else "not-found",
                               "path": str(wb.skill_file)}
            result["hook"] = rr
            result["actions"].append(f"remove Voyager MCP entry from {wb.mcp_config}")
            result["actions"].append(f"remove Voyager managed block from {wb.skill_file}")
            if rr.get("status") == "error":
                result["warnings"].append(str(rr.get("message")))
        if result["backups"]:
            result["rollback"] = ("Restore each entry in `backups` from its "
                                  "`backup` path to `original` to undo file changes.")
        return result

    # Step 1: Skill file — never delete a file the user has edited unless forced.
    skill_root = home / SKILL_AGENT_ROOTS.get(provider, Path(f".{provider}/skills"))
    target = skill_root / SKILL_REL
    if target.exists():
        try:
            is_voyager_owned = (
                target.read_text(encoding="utf-8")
                == skill_source().read_text(encoding="utf-8"))
        except OSError:
            is_voyager_owned = False
        result["actions"].append(f"remove skill {target}"
                                 if (is_voyager_owned or force)
                                 else f"keep user-modified skill {target}")
        if dry_run:
            result["skill"] = {"status": "would-remove" if (is_voyager_owned or force)
                               else "would-keep-modified", "path": str(target)}
        elif is_voyager_owned or force:
            try:
                _backup(target)
                target.unlink()
                result["skill"] = {"status": "removed", "path": str(target)}
            except OSError as e:
                result["skill"] = {"status": "error", "path": str(target),
                                   "error": str(e)}
                result["status"] = "error"
                return result
        else:
            result["skill"] = {"status": "kept_modified", "path": str(target)}
            result["warnings"].append(
                "SKILL.md differs from Voyager's file; kept (pass --force to remove anyway)")
            result["status"] = "partial"
    else:
        result["skill"] = {"status": "not-found", "path": str(target)}

    # Step 2: MCP registration where supported — back up before editing.
    if has_mcp and provider == "codex":
        config_file = home / ".codex/config.toml"
        mcp_result = {"status": "not-found", "path": str(config_file)}
        if config_file.exists():
            try:
                content = config_file.read_text(encoding="utf-8")
                if "[mcp_servers.voyager]" in content:
                    lines = content.split("\n")
                    new_lines = []
                    skip_until_next_table = False
                    for line in lines:
                        if "[mcp_servers.voyager]" in line:
                            skip_until_next_table = True
                            continue
                        if skip_until_next_table:
                            if line.strip().startswith("["):
                                skip_until_next_table = False
                                new_lines.append(line)
                            continue
                        new_lines.append(line)
                    result["actions"].append(f"remove voyager MCP from {config_file}")
                    if dry_run:
                        mcp_result = {"status": "would-remove", "path": str(config_file)}
                    else:
                        _backup(config_file)
                        config_file.write_text("\n".join(new_lines), encoding="utf-8")
                        mcp_result = {"status": "removed", "path": str(config_file)}
            except OSError as e:
                mcp_result = {"status": "error", "path": str(config_file), "error": str(e)}
                result["status"] = "error"
        result["mcp"] = mcp_result

    elif has_mcp and provider == "claude":
        mcp_file = home / ".claude/mcp.json"
        mcp_result = {"status": "not-found", "path": str(mcp_file)}
        if mcp_file.exists():
            try:
                with open(mcp_file, 'r', encoding="utf-8") as f:
                    config = json.load(f)
                servers = config.get("MCP_SERVERS")
                if isinstance(servers, list):
                    kept = [s for s in servers
                            if not (isinstance(s, str) and "voyager" in s.lower())]
                    if len(kept) < len(servers):
                        result["actions"].append(f"remove voyager MCP from {mcp_file}")
                        if dry_run:
                            mcp_result = {"status": "would-remove", "path": str(mcp_file)}
                        else:
                            config["MCP_SERVERS"] = kept
                            _backup(mcp_file)
                            mcp_file.write_text(json.dumps(config, indent=2),
                                                encoding="utf-8")
                            mcp_result = {"status": "removed", "path": str(mcp_file)}
            except (json.JSONDecodeError, IOError) as e:
                mcp_result = {"status": "error", "path": str(mcp_file), "error": str(e)}
                result["status"] = "error"
        result["mcp"] = mcp_result

    # Step 2b: Native lifecycle hooks.  Grok used to be omitted here, so
    # uninstall left its hook behind.
    hook_removers = {
        "claude": (".integrations.claude", "ClaudeIntegration"),
        "codex": (".integrations.codex", "CodexIntegration"),
        "grok": (".integrations.grok", "GrokIntegration"),
    }
    if provider == "opencode":
        from .integrations.opencode_plugin import (
            remove_opencode_plugin, verify_opencode_plugin, plugin_file_path)
        pfile = plugin_file_path(home / ".config" / "opencode")
        if dry_run:
            result["hook"] = {"status": "would-remove", "plugin_file": str(pfile)}
        else:
            if pfile.is_file():
                _backup(pfile)
            rem = remove_opencode_plugin(config_dir=home / ".config" / "opencode")
            result["hook"] = {"status": rem.get("status"), "removed": rem.get("removed"),
                              "plugin_file": str(pfile)}
            result["actions"].append(f"remove OpenCode plugin {pfile}")
    elif provider == "kiro":
        from .integrations.kiro import KiroIntegration
        agent_file = KiroIntegration(home=home).cli_agent_file
        if dry_run:
            result["hook"] = {"status": "would-remove", "agent_file": str(agent_file)}
        else:
            if agent_file.is_file():
                _backup(agent_file)
            kr = KiroIntegration(home=home).remove_receivers()
            result["hook"] = {"status": kr.get("status"),
                              "agent_file": str(agent_file),
                              "backup": kr.get("backup")}
            result["actions"].append(f"remove {provider} CLI agent profile")
    elif provider in ("antigravity", "zcode", "cursor"):
        mod_map = {
            "antigravity": (".integrations.antigravity", "AntigravityIntegration",
                            home / ".gemini" / "config" / "hooks.json"),
            "zcode": (".integrations.zcode", "ZCodeIntegration",
                      home / ".zcode" / "cli" / "config.json"),
            "cursor": (".integrations.cursor", "CursorIntegration",
                       home / ".cursor" / "hooks.json"),
        }
        mod_name, cls_name, cfg_file = mod_map[provider]
        if dry_run:
            result["hook"] = {"status": "would-remove"}
        else:
            import importlib
            if cfg_file.is_file():
                _backup(cfg_file)
            inst = getattr(importlib.import_module(mod_name, __package__), cls_name)(home=home)
            hr = inst.remove()
            result["hook"] = hr if isinstance(hr, dict) else {"status": "removed"}
            if result["hook"].get("status") == "removed":
                result["hook"].setdefault("removed", 1)
            result["actions"].append(f"remove {provider} native hook")
    elif provider in hook_removers:
        mod_name, cls_name = hook_removers[provider]
        if dry_run:
            result["hook"] = {"status": "would-remove"}
        else:
            # Pre-backup the hook configs/rules that remove() edits or unlinks.
            # GrokIntegration.remove() unlinks voyager.json and clears the
            # generated rules file without backing them up itself; Claude/Codex
            # keep their own internal .bak too, but reporting originals here
            # makes `result["backups"]` sufficient for one-place rollback.
            if provider == "claude":
                pre_hook_files = [home / ".claude" / "settings.json"]
            elif provider == "codex":
                pre_hook_files = [home / ".codex" / "hooks.json",
                                  home / ".codex" / "AGENTS.md"]
            else:  # grok
                from .integrations.grok_native import RULES_FILENAME, rules_dir
                pre_hook_files = [
                    home / ".grok" / "hooks" / "voyager.json",
                    home / ".grok" / "hooks" / "voyager-session-start.cmd",
                    rules_dir(home) / RULES_FILENAME,
                ]
            for hf in pre_hook_files:
                if hf.is_file():
                    _backup(hf)
            import importlib
            mod = importlib.import_module(mod_name, __package__)
            inst = getattr(mod, cls_name)(home=home)
            result["hook"] = inst.remove()

    # Step 3: Bootstrap files — backed up before unlink.
    boot_marker = target.parent / f"voyager_{provider}_bootstrap.*"
    if boot_marker.parent.exists():
        boot_files = list(boot_marker.parent.glob("voyager_*_bootstrap.*"))
        removed_bootstraps = []
        for bf in boot_files:
            result["actions"].append(f"remove bootstrap {bf}")
            if dry_run:
                removed_bootstraps.append(str(bf))
                continue
            try:
                _backup(bf)
                bf.unlink()
                removed_bootstraps.append(str(bf))
            except OSError:
                pass
        if removed_bootstraps:
            result["bootstrap"] = {
                "status": "would-remove" if dry_run else "removed",
                "paths": removed_bootstraps}
        else:
            result["bootstrap"] = {"status": "not-found"}

    if dry_run and result["status"] == "removed":
        result["status"] = "dry-run"
    if result["backups"]:
        result["rollback"] = ("Restore each entry in `backups` from its "
                              "`backup` path to `original` to undo file changes.")
    return result


def check_integration_status(providers: Optional[List[str]] = None,
                              home: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Check integration status for specified providers or all known ones."""
    home = home or Path.home()
    targets = providers or list(PROVIDER_CONFIG.keys())
    results = []
    
    for provider in targets:
        # `cmd_integrate_status` accepts eight providers but `integrate
        # install` only exists for the four in PROVIDER_CONFIG.  Asking about
        # the other four must answer "nothing registered", not KeyError.
        cfg = PROVIDER_CONFIG.get(provider, {})
        status = {
            "provider": provider,
            "installed": cfg.get("name", provider),
            "skill": {"available": False, "installed": False, "path": None},
            "mcp": {"available": False, "registered": False, "message": ""},
            "bootstrap": {"available": False, "status": None},
            "auto_attach": False,
            "startup_status": "N",  # Y=verified live, H=hook registered (unverified), A=assisted, N=none
            "verified": "not_tested",
        }
        
        # Check skill installation
        skill_root = home / SKILL_AGENT_ROOTS.get(provider, Path(f".{provider}/skills"))
        target = skill_root / SKILL_REL
        
        if skill_root.exists() and target.exists():
            status["skill"]["available"] = True
            status["skill"]["installed"] = True
            status["skill"]["path"] = str(target)
        
        # Check MCP registration
        has_mcp = bool(cfg.get("mcp_enabled"))
        if has_mcp:
            status["mcp"]["available"] = True
            mcp_support, mcp_msg = _check_mcp_support(provider, home)
            
            if provider == "codex":
                mcp_config = home / ".codex/config.toml"
                if mcp_config.exists():
                    try:
                        content = mcp_config.read_text(encoding="utf-8")
                        if "[mcp_servers.voyager]" in content:
                            status["mcp"]["registered"] = True
                            status["mcp"]["message"] = "Voyager MCP registered"
                        else:
                            status["mcp"]["message"] = "Requires manual registration"
                    except (OSError, IOError):
                        pass
            
            elif provider == "claude":
                mcp_file = home / ".claude/mcp.json"
                if mcp_file.exists():
                    try:
                        with open(mcp_file, 'r') as f:
                            config = json.load(f)
                        voyagers = [
                            s for s in config.get("MCP_SERVERS", [])
                            if isinstance(s, str) and "voyager" in s.lower()
                        ]
                        if voyagers:
                            status["mcp"]["registered"] = True
                            status["mcp"]["message"] = "Voyager MCP registered"
                        else:
                            status["mcp"]["message"] = "Requires manual registration"
                    except (json.JSONDecodeError, IOError):
                        pass
        
        # Check bootstrap files
        boot_marker = target.parent / f"voyager_{provider}_bootstrap.*"
        if boot_marker.parent.exists():
            boot_files = list(boot_marker.parent.glob("voyager_*_bootstrap.*"))
            if boot_files:
                status["bootstrap"]["available"] = True
                status["bootstrap"]["status"] = "instructions_generated"
        
        # Native lifecycle hook registration (Claude Code and Grok CLI).
        status["hook"] = {"registered": False, "command": None}
        if provider == "claude":
            from .integrations.claude import ClaudeIntegration

            hook_verify = ClaudeIntegration(home=home).verify()
            checks = hook_verify.get("checks", {})
            # The letter answers "is the native hook registered?" -- not "is the
            # installation clean?".  `verify()["verified"]` bundles
            # `legacy_wrapper_absent`, so a stale wrapper from the previous
            # mechanism made a real home read `A` while the hook was in fact
            # registered.  The wrapper still surfaces, under `next_steps`.
            # Mirrors the Grok branch below.
            status["hook"]["registered"] = bool(
                checks.get("settings_file_exists")
                and checks.get("entrypoint_exists")
                and checks.get("voyager_entry_present")
                and checks.get("command_uses_entrypoint"))
            status["hook"]["command"] = hook_verify.get("command")
            # R41/C10: an entry whose matcher misses resume/clear/compact reaches
            # the session only at startup.  The hook IS registered, so the letter
            # stands; the warning says what is wrong and how to repair it.
            if (status["hook"]["registered"]
                    and checks.get("matcher_reaches_required_sources") is False):
                status["hook"]["matcher"] = hook_verify.get("matcher")
                status["hook"]["warning"] = "; ".join(
                    hook_verify.get("next_steps") or [])
        elif provider == "grok":
            from .integrations.grok import GrokIntegration

            gi = GrokIntegration(home=home)
            checks = gi.verify().get("checks", {})
            # The letter is about the native hook, not the launcher shim: the
            # shim needs the real binary on PATH, the hook does not.
            status["hook"]["registered"] = bool(
                checks.get("hook_installed") and checks.get("hook_script"))
            status["hook"]["command"] = str(gi.hook_cmd)
        elif provider == "codex":
            from .integrations.codex import CodexIntegration

            ci = CodexIntegration(home=home)
            checks = ci.verify().get("checks", {})
            status["hook"]["registered"] = bool(
                checks.get("hook_entrypoint_exists")
                and checks.get("hooks_json_has_voyager"))
            status["hook"]["command"] = str(ci.hook_command())
            # R43/C2: "hook installed" is not "Desktop continuity works".
            # Expose the eight-state diagnosis without changing the legacy
            # startup_status letter consumed by existing callers.
            try:
                status["desktop_diagnosis"] = ci.diagnose()
            except Exception as exc:
                status["desktop_diagnosis"] = {
                    "error": str(exc),
                    "host_consumption": (
                        "NOT VERIFIED — REAL PROVIDER EXECUTION PROHIBITED"),
                }
        elif provider in ("antigravity", "zcode", "cursor"):
            import importlib
            mod_map = {
                "antigravity": (".integrations.antigravity", "AntigravityIntegration"),
                "zcode": (".integrations.zcode", "ZCodeIntegration"),
                "cursor": (".integrations.cursor", "CursorIntegration"),
            }
            mod_name, cls_name = mod_map[provider]
            inst = getattr(
                importlib.import_module(mod_name, __package__), cls_name)(home=home)
            status["hook"]["registered"] = bool(inst.verify().get("verified"))
            status["hook"]["command"] = inst.hook_command() if hasattr(inst, "hook_command") else None
        elif provider == "kiro":
            from .integrations.kiro import KiroIntegration
            vr = KiroIntegration(home=home).verify_receivers()
            status["hook"]["registered"] = bool(vr.get("verified"))
            status["hook"]["command"] = vr.get("command")
            status["agent_profile"] = vr.get("agent_file")
        elif provider == "opencode":
            from .integrations.opencode_plugin import verify_opencode_plugin
            vr = verify_opencode_plugin(config_dir=home / ".config" / "opencode")
            status["hook"]["registered"] = bool(vr.get("verified"))
            status["hook"]["command"] = "OpenCode plugin context hook" if vr.get("verified") else None
            status["plugin"] = vr
        elif provider == "workbuddy":
            from .integrations.workbuddy import HOST_CONSUMPTION, WorkBuddyIntegration
            wb = WorkBuddyIntegration(home=home)
            vr = wb.verify()
            status["skill"]["available"] = True
            status["skill"]["installed"] = bool(vr["checks"]["skill_managed_block"])
            status["skill"]["path"] = str(wb.skill_file)
            status["mcp"]["available"] = True
            status["mcp"]["registered"] = bool(vr["checks"]["voyager_mcp_registered"])
            status["mcp"]["message"] = (
                "Voyager MCP registered (stdio, MCP-assisted)"
                if status["mcp"]["registered"] else "Voyager MCP not registered")
            status["hook"]["registered"] = False  # no public session-start hook
            status["hook"]["command"] = None
            status["workbuddy"] = vr
            # R43/C4: report the MCP-assisted chain honestly, never H/Y.
            try:
                status["desktop_diagnosis"] = wb.diagnose()
            except Exception as exc:
                status["desktop_diagnosis"] = {
                    "error": str(exc),
                    "host_consumption": HOST_CONSUMPTION,
                }

        # Determine startup_status based on platform capabilities
        if status["hook"]["registered"]:
            status["startup_status"] = "H"  # registered; live trigger unverified
        elif not has_mcp:
            status["startup_status"] = "N"  # No hook support
        elif status["mcp"]["registered"]:
            status["startup_status"] = "A"  # Assisted via instruction following
        else:
            status["startup_status"] = "N"  # Not registered
        
        # Auto-attach capability (core always supports this)
        status["auto_attach"] = True
        if provider == "workbuddy":
            # MCP-assisted only: the model must call voyager_context; no
            # zero-touch auto-attach exists in WorkBuddy Desktop.
            status["auto_attach"] = False
            status["startup_status"] = "A" if status["mcp"]["registered"] else "N"

        results.append(status)
    
    return results


def install_skills(agent: Optional[str] = None, force: bool = False,
                   home: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Legacy wrapper maintaining backward-compatible return format."""
    results = []
    home = home or Path.home()
    
    # Resolve which agents to process (backward compatible)
    if agent:
        roots = resolve_roots(agent, home=home)
    else:
        roots = resolve_roots(home=home)
    
    for name, root in roots.items():
        if root is None:
            results.append({"agent": name, "status": "unknown-agent",
                            "path": "install manually into "
                                    "<agent skill dir>/voyager/SKILL.md"})
            continue
        if not _agent_installed(name, home):
            results.append({"agent": name, "status": "skipped",
                            "path": "agent not installed "
                                    f"({root})"})
            continue
        target = root / SKILL_REL
        try:
            src_text = skill_source().read_text(encoding="utf-8")
            target.parent.mkdir(parents=True, exist_ok=True)
            
            if target.exists():
                current = target.read_text(encoding="utf-8")
                if current == src_text:
                    results.append({"agent": name, "status": "up-to-date",
                                    "path": str(target)})
                    continue
                if not force:
                    results.append({"agent": name, "status": "refused",
                                    "path": str(target)})
                    continue
                backup = target.with_name(
                    "SKILL.md.bak-" + time.strftime("%Y%m%d-%H%M%S"))
                shutil.copy2(target, backup)
                shutil.copy2(skill_source(), target)
                results.append({"agent": name, "status": "updated",
                                "path": str(target),
                                "backup": str(backup)})
            else:
                shutil.copy2(skill_source(), target)
                results.append({"agent": name, "status": "installed",
                                "path": str(target)})
        except OSError as e:
            results.append({"agent": name, "status": "error",
                            "path": str(target), "error": str(e)})
    return results
