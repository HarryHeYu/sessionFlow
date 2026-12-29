"""Target delivery capability registry and launch/delivery strategy builder.

R40 gated ``switch`` (and ``continue --intent`` through the engine's ``argv``)
on ``PROMPT_TARGETS = {"claude", "codex", "grok"}``.  That single allow-list
conflated four orthogonal facts:

* whether session history can be read from a provider;
* whether the target has a receiving mechanism (hook, plugin, system-prompt
  flag, native import, prompt argv) once context is compiled;
* whether Voyager can/should spawn a terminal launcher (IDE hosts must not be
  popped open as a side effect of a CLI command);
* whether a native session id can be preallocated / bound up front.

This module separates those dimensions.  It never edits user hook/plugin/rules
configuration by itself (installing a receiver stays an explicit user action,
``voyager integrate install <provider>``) and never claims automatic delivery
when the required receiver is not installed.
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional


#: Canonical receiving + launching facts per provider (all 10 indexed providers).
#: ``launcher_args`` is a callable-free declarative spec built by
#: :func:`build_launch_argv`; ``prompt_bin`` is what gets printed in argv[0]
#: when a bare command name is used.
TARGET_PROFILES: Dict[str, Dict[str, Any]] = {
    "claude": {
        "provider": "claude",
        "label": "Claude Code",
        "hook_provider": "claude",
        "hook_basename": "claude_session_start.py",
        "hook_config_rel": ".claude/settings.json",
        "launchers": ["claude"],
        "argv_style": "claude_system_prompt_session_id",
        "supports_preallocated_session": True,
        "native_import": False,
    },
    "codex": {
        "provider": "codex",
        "label": "Codex CLI",
        "hook_provider": "codex",
        "hook_basename": "codex_session_start.py",
        "hook_config_rel": ".codex/hooks.json",
        "launchers": ["codex"],
        "argv_style": "codex_inline_prompt",
        "supports_preallocated_session": False,
        "native_import": False,
    },
    "grok": {
        "provider": "grok",
        "label": "Grok CLI",
        "hook_provider": "grok",
        "hook_basename": "grok_session_start.py",
        "hook_config_rel": ".grok/hooks.json",
        "launchers": ["grok"],
        # Process-scoped `--rules` (alias --append-system-prompt) + preallocated
        # `--session-id` avoid the global ~/.grok/rules file entirely.
        "argv_style": "grok_process_rules_session_id",
        "supports_preallocated_session": True,
        "native_import": False,
    },
    "antigravity": {
        "provider": "antigravity",
        "label": "Antigravity (agy CLI / IDE)",
        "hook_provider": "antigravity",
        "hook_basename": "antigravity_session_start.py",
        "hook_config_rel": ".gemini/config/hooks.json",
        # Only `agy` is the terminal CLI; `antigravity` launches the IDE GUI.
        "launchers": ["agy"],
        "argv_style": "agy_prompt_interactive",
        "supports_preallocated_session": False,
        "native_import": False,
    },
    "cursor": {
        "provider": "cursor",
        "label": "Cursor IDE",
        "hook_provider": "cursor",
        "hook_basename": "cursor_session_start.py",
        "hook_config_rel": ".cursor/hooks.json",
        # IDE host: never auto-pop a GUI window from `switch`.
        "launchers": [],
        "argv_style": None,
        "supports_preallocated_session": False,
        "native_import": False,
    },
    "zcode": {
        "provider": "zcode",
        "label": "ZCode CLI",
        "hook_provider": "zcode",
        "hook_basename": "zcode_session_start.py",
        "hook_config_rel": ".zcode/cli/config.json",
        # `zcode` CLI launch/prompt syntax is not verified on this host; do not
        # invent flags.  SessionStart hook is the proven receiver.
        "launchers": [],
        "argv_style": None,
        "supports_preallocated_session": False,
        "native_import": False,
    },
    "kiro": {
        "provider": "kiro",
        "label": "Kiro (CLI / IDE)",
        "hook_provider": "kiro",
        "hook_basename": "kiro_session_start.py",
        "hook_config_rel": ".kiro/agents/voyager.json",
        "launchers": ["kiro-cli"],
        # `kiro-cli chat [INPUT]` positional prompt (verified on kiro-cli --help).
        "argv_style": "kiro_cli_chat_prompt",
        "supports_preallocated_session": False,
        "native_import": False,
    },
    "opencode": {
        "provider": "opencode",
        "label": "OpenCode",
        "hook_provider": None,
        "hook_basename": None,
        # OpenCode V2 local plugin `context` hook (system prompt parts).
        "plugin_file_rel": ".config/opencode/plugins/sessionflow.js",
        "launchers": ["opencode"],
        "argv_style": "opencode_positional_prompt",
        "supports_preallocated_session": False,
        "native_import": True,
    },
    "dsh": {
        "provider": "dsh",
        "label": "DSH (DeepSeek Harness)",
        "hook_provider": None,
        "hook_basename": None,
        # DSH receives via the sessionflow DSH plugin (tools + systemPrompt
        # section); terminal prompt argv is not relied upon for context.
        "launchers": [],
        "argv_style": None,
        "supports_preallocated_session": False,
        "native_import": False,
    },
    "workbuddy": {
        "provider": "workbuddy",
        "label": "WorkBuddy AI",
        "hook_provider": None,
        "hook_basename": None,
        # No documented local session-start hook or official session import
        # surface verified for WorkBuddy desktop.  Manual delivery only.
        "launchers": [],
        "argv_style": None,
        "supports_preallocated_session": False,
        "native_import": False,
    },
}

#: Max inline characters placed in a single command-line argument.  Windows
#: cmd.exe batch lines cap around 8191 chars and CreateProcess around 32767;
#: keeping inline context <= 6000 plus paths/flags stays well inside both and
#: never contains a newline (the first newline kills a .cmd shim's tail).
MAX_INLINE_CHARS = 6000


def is_known_target(provider: Optional[str]) -> bool:
    return bool(provider) and provider in TARGET_PROFILES


def flatten_inline(text: str, max_chars: int = MAX_INLINE_CHARS) -> str:
    """Collapse all line breaks/whitespace runs to single spaces and cap length."""
    flat = re.sub(r"\s+", " ", text or "").strip()
    if len(flat) > max_chars:
        flat = flat[:max_chars - 3].rstrip() + "..."
    return flat


def find_launcher(profile: Dict[str, Any]) -> Optional[str]:
    """Return a launchable executable path/name for the profile, or None."""
    for name in profile.get("launchers") or []:
        found = shutil.which(name)
        if found:
            return found
    return None


def resolve_real_grok_binary() -> Optional[str]:
    """Prefer the real Grok binary over the Voyager shell wrapper.

    The opt-in wrapper at ``~/.voyager/bin/grok`` runs ``voyager hook grok-context``
    on every launch, which rewrites the *global* rules file — re-introducing the
    cross-project / multi-instance clobbering that ``--rules`` avoids.  When the
    real binary exists, launching it directly keeps Grok context process-local.
    """
    override = os.environ.get("VOYAGER_GROK_REAL_EXE")
    if override and Path(override).is_file():
        return override
    candidates = [
        Path.home() / ".grok" / "bin" / "grok.exe",
        Path.home() / ".grok" / "bin" / "grok.EXE",
        Path.home() / ".grok" / "bin" / "grok",
    ]
    for cand in candidates:
        try:
            if cand.is_file():
                return str(cand)
        except OSError:
            continue
    return None


def _bundle_posix(bundle_path: Path) -> str:
    return str(Path(bundle_path).resolve()).replace("\\", "/")


def build_launch_argv(
    provider: str,
    bundle_path: Path,
    *,
    context_text: Optional[str] = None,
    session_id: Optional[str] = None,
    exe_override: Optional[str] = None,
) -> Optional[List[str]]:
    """Construct a newline-free argv that carries context into a target CLI.

    Returns ``None`` when the provider has no verified terminal prompt launcher
    in this registry (the caller then falls back to hook/plugin/manual delivery).
    """
    profile = TARGET_PROFILES.get(provider)
    if not profile or not profile.get("argv_style"):
        return None
    style = profile["argv_style"]
    default_bins = {
        "claude_system_prompt_session_id": "claude",
        "codex_inline_prompt": "codex",
        "grok_process_rules_session_id": "grok",
        "agy_prompt_interactive": "agy",
        "kiro_cli_chat_prompt": "kiro-cli",
        "opencode_positional_prompt": "opencode",
    }
    exe = exe_override or default_bins[style]
    posix_path = _bundle_posix(bundle_path)
    pointer = "Full continuation bundle (read for untruncated detail): " + posix_path

    if style == "claude_system_prompt_session_id":
        body = flatten_inline(context_text or "") if context_text else ""
        system_part = (
            "Voyager continuation context from previous agent session(s). "
            + (body + " " if body else "")
            + pointer
        )
        argv = [exe]
        if session_id:
            argv += ["--session-id", session_id]
        argv += ["--append-system-prompt", system_part]
        argv.append("Continue the task from the Voyager context above.")
        return argv

    if style == "grok_process_rules_session_id":
        body = flatten_inline(context_text or "") if context_text else ""
        rules = (
            "Voyager cross-agent continuation context: "
            + (body + " " if body else "")
            + pointer
        )
        argv = [exe]
        if session_id:
            argv += ["--session-id", session_id]
        argv += ["--rules", rules]
        argv.append("Continue the task from the Voyager context in your system rules.")
        return argv

    if style == "codex_inline_prompt":
        body = flatten_inline(context_text or "") if context_text else ""
        prompt = (
            "The following is a Voyager continuation bundle compiled from "
            "previous AI agent sessions. Honor the goal, verified state, "
            "decisions and constraints and continue the task without redoing "
            "completed work. " + body + " " + pointer
        )
        return [exe, prompt]

    if style == "agy_prompt_interactive":
        body = flatten_inline(context_text or "") if context_text else ""
        prompt = (
            "Voyager continuation: read and continue this task (honor goal and "
            "verified state). " + body + " " + pointer
        )
        return [exe, "--prompt-interactive", prompt]

    if style == "kiro_cli_chat_prompt":
        body = flatten_inline(context_text or "") if context_text else ""
        prompt = "Voyager continuation context: " + (body + " " if body else "") + pointer
        return [exe, "chat", prompt]

    if style == "opencode_positional_prompt":
        # Positional prompt to `opencode` TUI; newline-free so the npm .cmd shim
        # does not drop it.  Plugin `context` hook is the primary channel.
        body = flatten_inline(context_text or "") if context_text else ""
        prompt = "Voyager continuation context: " + (body + " " if body else "") + pointer
        return [exe, prompt]

    return None


def preview_launch_argv(
    provider: str,
    bundle_path: Path,
    *,
    context_text: Optional[str] = None,
    session_id: Optional[str] = None,
) -> Optional[List[str]]:
    """Read-only preview of the launcher argv ``apply_target_delivery`` would use.

    Mirrors the same environment checks (plugin precedence, launcher discovery,
    Windows batch-shim safety) without writing state or launching anything.  A
    planner must not claim ``launch_supported`` when the executor will return
    ``argv=None`` (for example when no verified launcher is installed).
    """
    profile = TARGET_PROFILES.get(provider)
    if not profile:
        return None
    if provider == "opencode" and plugin_receiver_installed(provider):
        return None
    style = profile.get("argv_style")
    if not style:
        return None
    exe_name = (profile.get("launchers") or [None])[0]
    real_bin = resolve_real_grok_binary() if provider == "grok" else None
    if provider == "grok":
        exe_name = "grok"
    launcher_found = real_bin or find_launcher(profile) or (
        exe_name if exe_name and shutil.which(exe_name) else None)
    if not launcher_found:
        return None
    launcher_str = str(real_bin or launcher_found)
    is_batch_shim = bool(
        os.name == "nt" and launcher_str.lower().endswith((".cmd", ".bat")))
    default_bins = {
        "claude_system_prompt_session_id": "claude",
        "codex_inline_prompt": "codex",
        "grok_process_rules_session_id": "grok",
        "agy_prompt_interactive": "agy",
        "kiro_cli_chat_prompt": "kiro-cli",
        "opencode_positional_prompt": "opencode",
    }
    argv_exe = (Path(real_bin).name if real_bin
                else default_bins.get(style, exe_name))
    argv = build_launch_argv(
        provider, bundle_path,
        context_text=None if is_batch_shim else context_text,
        session_id=session_id,
        exe_override=argv_exe or provider,
    )
    if not argv:
        return None
    from .winsubprocess import batch_shim_unsafe
    if batch_shim_unsafe([launcher_str] + list(argv[1:])):
        return None
    return argv


def hook_receiver_installed(provider: str, home: Optional[Path] = None) -> bool:
    """Check whether the target's hook config currently registers Voyager's handler.

    Read-only inspection; never modifies config.  Uses the same config file the
    integration installer writes to, so install -> check round-trips cleanly.
    """
    profile = TARGET_PROFILES.get(provider) or {}
    rel = profile.get("hook_config_rel")
    basename = profile.get("hook_basename")
    if not rel or not basename:
        return False
    base = home or Path(os.environ.get("HOME") or str(Path.home()))
    cfg = Path(base) / rel
    try:
        if not cfg.is_file():
            return False
        return basename in cfg.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False


def _dsh_scope_is_unique(store: Any, thread_id: Optional[str],
                         repo_root: Optional[str]) -> bool:
    """False when several active WorkThreads share this repo.

    The DSH plugin's section callback only sees ``process.cwd()`` (no thread
    id), so a directory-scoped payload is ambiguous when two WorkThreads share
    the same repo.  Refusing the directory scope avoids leaking one task's
    context into the other task's system prompt (R40.2/D6).
    """
    if not store or not repo_root:
        return True
    try:
        from .util import same_repo
        active = [t for t in store.thread_list("active")
                  if dict(t).get("repo_root")
                  and same_repo(dict(t)["repo_root"], repo_root)]
        return len(active) <= 1
    except Exception:
        return False


def plugin_receiver_installed(provider: str, home: Optional[Path] = None) -> bool:
    profile = TARGET_PROFILES.get(provider) or {}
    rel = profile.get("plugin_file_rel")
    if not rel:
        return False
    base = home or Path(os.environ.get("HOME") or str(Path.home()))
    p = Path(base) / rel
    try:
        return p.is_file() and "sessionflow" in p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False


def apply_target_delivery(
    store: Any,
    target: str,
    res: Dict[str, Any],
    bundle_out: Path,
    packed_text: str,
    *,
    members: Optional[List[Any]] = None,
    repo_root: Optional[str] = None,
    goal: Optional[str] = None,
    preallocate_session: bool = True,
) -> None:
    """Populate delivery strategy/argv/pending fields on a bundle result.

    Called by ``continuity.handoff_thread`` (the single engine) after the bundle
    has been atomically written.  Mutates ``res`` in place and never launches.
    """
    profile = TARGET_PROFILES.get(target)
    tid = res.get("thread_id")
    members = members or []
    source_provider = res.get("source_provider")
    source_session = res.get("source_session")
    lease_token = res.get("lease_token")

    def _record_pending(native_sid: Optional[str] = None) -> None:
        if tid and target:
            store.pending_record(
                tid, target,
                native_session_id=native_sid,
                note="handoff continuation: " + Path(bundle_out).name,
                repo_root=repo_root,
                cwd=(members[0].get("cwd") if members and isinstance(members[0], dict) and "cwd" in members[0].keys() else None),
                source_provider=source_provider,
                source_session=source_session,
                goal=goal,
                lease_token=lease_token)
            res["pending_recorded"] = True

    def _record_receiver(strategy: str, channel: str, *,
                         target_session_id: Optional[str] = None,
                         inline_delivered: bool = False,
                         pending_delivery: bool = False,
                         mark_delivered: bool = False,
                         native_session_id: Optional[str] = None) -> None:
        """Persist this receiver's independent prepared/delivered frontier.

        A bundle merely written on disk NEVER advances ``delivered_frontier``:
        nor does a published plugin cache that no host has read yet (R40.2/C2).
        Only an argv payload actually handed to the launcher or a hook emission
        advances ``delivered_frontier``.
        """
        if not tid:
            return
        from .receiver_state import record_receiver_prepared
        record_receiver_prepared(
            store, tid, target, strategy=strategy, channel=channel,
            target_session_id=target_session_id,
            inline_delivered=inline_delivered,
            bundle_path=str(bundle_out),
            pending_delivery=pending_delivery,
            mark_delivered=mark_delivered,
            native_session_id=native_session_id)

    res["context_prepared"] = True
    res["delivery_channel"] = "manual"
    res["delivery_strategy"] = "manual_bundle"
    res["receiver_ready"] = False
    res["host_open_required"] = True

    if profile is None:
        res["argv"] = None
        res["launch_supported"] = False
        res["unsupported_reason"] = (
            f"unknown target provider '{target}'; bundle written for manual use")
        _record_pending()
        _record_receiver(res["delivery_strategy"], res["delivery_channel"])
        _maybe_release_lease(store, res, target, keep=False)
        return

    # 0. OpenCode V2 local plugin context hook: when installed, publish the
    # compiled context into the plugin's on-disk delivery cache so the target
    # session's `context` hook injects it automatically into system parts.
    if target == "opencode" and plugin_receiver_installed(target):
        from .integrations.opencode_plugin import publish_opencode_delivery
        cwd0 = (members[0].get("cwd") if members and isinstance(members[0], dict)
                and "cwd" in members[0].keys() else None)
        pub = publish_opencode_delivery(
            packed_text, thread_id=tid, repo_root=repo_root or cwd0, cwd=cwd0)
        res["delivery_channel"] = "plugin"
        res["delivery_strategy"] = "plugin_context_inject"
        res["receiver_ready"] = True
        res["argv"] = None
        res["launch_supported"] = False
        res["host_open_required"] = True
        res["opencode_delivery_id"] = pub["delivery_id"]
        _record_pending()
        # R40.2/C2: cache written != host read.  Keep pending_delivery True
        # and delivered_frontier unset until a real runtime ack arrives.
        _record_receiver("plugin_context_inject", "plugin",
                         mark_delivered=False, pending_delivery=True)
        _maybe_release_lease(store, res, target, keep=False)
        res["warnings"].append(
            "context published for OpenCode plugin; open opencode in the project "
            "and start a session (context enters system prompt automatically)")
        return

    # 1. Verified terminal launcher path (works without any hook pre-installed).
    if profile.get("argv_style"):
        exe_name = (profile.get("launchers") or [None])[0]
        real_bin = None
        if target == "grok":
            real_bin = resolve_real_grok_binary()
            exe_name = "grok"
        launcher_found = real_bin or find_launcher(profile) or (
            exe_name if exe_name and shutil.which(exe_name) else None)
        if launcher_found:
            import os as _os
            from .winsubprocess import batch_shim_unsafe
            launcher_str = str(real_bin or launcher_found)
            is_batch_shim = bool(
                _os.name == "nt" and launcher_str.lower().endswith((".cmd", ".bat")))
            # R40-Final/C: cmd.exe re-parses %* of a .cmd/.bat shim.  Untrusted
            # session bodies (which contain & | % ! ^ etc.) must NEVER be placed
            # inline on a batch argv.  Instead pass a static instruction +
            # bundle file path pointer, and re-verify the final argv; direct
            # .exe binaries (no cmd.exe) keep full inline context.
            preallocated = None
            if profile.get("supports_preallocated_session") and preallocate_session:
                import uuid
                preallocated = str(uuid.uuid4())
            argv_exe = (Path(real_bin).name if real_bin else
                        (profile["argv_style"] and {
                            "claude_system_prompt_session_id": "claude",
                            "codex_inline_prompt": "codex",
                            "grok_process_rules_session_id": "grok",
                            "agy_prompt_interactive": "agy",
                            "kiro_cli_chat_prompt": "kiro-cli",
                            "opencode_positional_prompt": "opencode",
                        }.get(profile["argv_style"], exe_name)))
            argv = build_launch_argv(
                target, bundle_out,
                context_text=None if is_batch_shim else packed_text,
                session_id=preallocated,
                exe_override=argv_exe or target,
            )
            if batch_shim_unsafe([launcher_str] + list(argv[1:])):
                # Even the bundle path carries cmd.exe metacharacters: refuse
                # automatic launch entirely and fall through to hook/bundle.
                # No preallocated UUID is recorded for a refused launch.
                preallocated = None
                res["native_session_id"] = None
                res["warnings"].append(
                    "Windows .cmd/.bat launcher arguments are unsafe for cmd.exe; "
                    "automatic argv launch is disabled. Use --no-launch with "
                    "the bundle/hook fallback or configure a direct .exe launcher.")
            else:
                if preallocated:
                    res["native_session_id"] = preallocated
                if is_batch_shim:
                    res["warnings"].append(
                        "Windows .cmd/.bat shim: launch argv carries only a safe "
                        "bundle-path pointer (untrusted context body is never "
                        "passed inline to cmd.exe); full body is read from the "
                        "bundle file or delivered by the SessionStart hook.")
                res["argv"] = argv
                res["launch_supported"] = True
                res["delivery_channel"] = "argv"
                res["delivery_strategy"] = (
                    "process_system_prompt_inject" if target in ("claude", "grok")
                    else "launcher_prompt_argv"
                )
                res["receiver_ready"] = True
                res["host_open_required"] = False
                res["launcher_executable"] = real_bin or launcher_found
                if target == "grok":
                    res["rules_scope"] = "process_system_prompt"
                _record_pending(native_sid=preallocated)
                _record_receiver(res["delivery_strategy"], "argv",
                                 target_session_id=preallocated,
                                 native_session_id=preallocated,
                                 inline_delivered=bool(preallocated) and not is_batch_shim,
                                 mark_delivered=bool(preallocated) and not is_batch_shim,
                                 pending_delivery=bool(is_batch_shim))
                # Lease stays held when `argv` is returned so the caller launching
                # the target owns it (released on launch failure by the caller).
                return

    # 2. Hook channel (no launcher available / not verified): automatic on
    #    session start IF the user previously installed the receiver.
    if profile.get("hook_provider"):
        installed = hook_receiver_installed(target)
        res["delivery_channel"] = "hook"
        if installed:
            res["delivery_strategy"] = "hook_inject"
            res["receiver_ready"] = True
            res["host_open_required"] = True
            res["argv"] = None
            res["launch_supported"] = False
            _record_pending()
            _record_receiver("hook_inject", "hook", pending_delivery=True)
            _maybe_release_lease(store, res, target, keep=False)
            res["warnings"].append(
                f"context prepared; {target} SessionStart hook will inject on "
                "next session start (native session auto-bound via pending)")
            return
        res["delivery_strategy"] = "hook_requires_install"
        res["receiver_ready"] = False
        res["argv"] = None
        res["launch_supported"] = False
        res["unsupported_reason"] = (
            f"no verified terminal prompt launcher found for '{target}' and its "
            f"session hook is not installed; run `voyager integrate install {target}` "
            "once to enable automatic hook injection, or open the bundle manually")
        _record_pending()
        _record_receiver(res["delivery_strategy"], res["delivery_channel"])
        _maybe_release_lease(store, res, target, keep=False)
        return

    # 3. Plugin channel (OpenCode / DSH).
    if profile.get("plugin_file_rel") or target == "dsh":
        if target == "dsh":
            from .integrations.dsh_delivery import (
                build_dsh_launch_argv, build_patch_overlay, dsh_plugin_available,
                publish_dsh_delivery)
            res["delivery_channel"] = "plugin"
            if dsh_plugin_available():
                pub = publish_dsh_delivery(
                    packed_text, thread_id=tid, repo_root=repo_root,
                    target_session_id=res.get("native_session_id"),
                    allow_directory_scope=_dsh_scope_is_unique(
                        store, tid, repo_root))
                res["delivery_strategy"] = "dsh_plugin_context_inject"
                res["receiver_ready"] = True
                res["host_open_required"] = True
                res["dsh_delivery_id"] = pub["delivery_id"]
                res["argv"] = None
                res["launch_supported"] = False
                dsh_profile = os.environ.get("VOYAGER_DSH_PROFILE")
                exe = shutil.which("dsh")
                if dsh_profile and exe:
                    from .winsubprocess import batch_shim_unsafe
                    overlay = build_patch_overlay(
                        Path(bundle_out).parent / "dsh-sessionflow-overlay.yml")
                    # Keep the bundle pointer BEFORE any optional body so a
                    # length cap can never truncate the file path away, and
                    # never inline untrusted context into a Windows .cmd/.bat
                    # (e.g. npm dsh.cmd re-parses %* in cmd.exe).  Full context
                    # is already in the sessionflow systemPrompt cache above.
                    pointer = ("Full continuation bundle (read for untruncated "
                               "detail): " + _bundle_posix(bundle_out))
                    is_dsh_batch = bool(
                        os.name == "nt" and str(exe).lower().endswith((".cmd", ".bat")))
                    prompt = (
                        "Voyager continuation context is injected by the "
                        "sessionflow systemPrompt section. " + pointer
                        + ("" if is_dsh_batch else (
                            " " + flatten_inline(packed_text or "", max_chars=2000))))
                    args = build_dsh_launch_argv(
                        "dsh", dsh_profile, overlay, prompt,
                        resume_session=res.get("native_session_id"))
                    args[0] = exe
                    if batch_shim_unsafe(args):
                        res["warnings"].append(
                            "DSH launcher .cmd/.bat arguments are unsafe for cmd.exe; "
                            "automatic argv launch disabled, use plugin cache or hook.")
                    else:
                        res["argv"] = args
                        res["launch_supported"] = True
                        res["host_open_required"] = False
                        res["launcher_executable"] = exe
                        res["patch_overlay"] = str(overlay)
                _record_pending()
                # R40.2/C2 + D5/D6: publishing a cache is not a runtime ack.
                _record_receiver("dsh_plugin_context_inject", "plugin",
                                 mark_delivered=False, pending_delivery=True)
                if not _dsh_scope_is_unique(store, tid, repo_root):
                    res["warnings"].append(
                        "multiple active WorkThreads share this repo; DSH "
                        "directory-scoped injection is refused to avoid "
                        "cross-task context leakage")
                _maybe_release_lease(store, res, target, keep=False)
                return
            res["delivery_strategy"] = "plugin_requires_install"
            res["receiver_ready"] = False
            res["argv"] = None
            res["launch_supported"] = False
            res["unsupported_reason"] = (
                "dsh-sessionflow plugin with systemPrompt section is not installed "
                "in any DSH profile; install it or boot with --patch to enable "
                "automatic context injection")
            _record_pending()
            _record_receiver("plugin_requires_install", "plugin")
            _maybe_release_lease(store, res, target, keep=False)
            return
        installed = plugin_receiver_installed(target)
        res["delivery_channel"] = "plugin"
        if installed:
            res["delivery_strategy"] = "plugin_context_inject"
            res["receiver_ready"] = True
            res["host_open_required"] = True
            res["argv"] = None
            res["launch_supported"] = False
            _record_pending()
            _record_receiver("plugin_context_inject", "plugin",
                             mark_delivered=True, pending_delivery=False)
            _maybe_release_lease(store, res, target, keep=False)
            return
        res["delivery_strategy"] = "plugin_requires_install"
        res["receiver_ready"] = False
        res["argv"] = None
        res["launch_supported"] = False
        res["unsupported_reason"] = (
            f"plugin context receiver for '{target}' is not installed; "
            "install the plugin once to enable automatic context injection")
        _record_pending()
        _record_receiver(res["delivery_strategy"], res["delivery_channel"])
        _maybe_release_lease(store, res, target, keep=False)
        return

    # 4. Honest manual fallback.
    res["delivery_channel"] = "manual"
    res["delivery_strategy"] = "manual_bundle"
    res["receiver_ready"] = False
    res["argv"] = None
    res["launch_supported"] = False
    if not res.get("unsupported_reason"):
        res["unsupported_reason"] = (
            f"{profile['label']} has no verified automatic local delivery "
            "surface in this environment; the bundle was written and can be "
            "referenced or pasted into a new session manually")
    _record_pending()
    _record_receiver("manual_bundle", "manual")
    _maybe_release_lease(store, res, target, keep=False)


def _maybe_release_lease(store: Any, res: Dict[str, Any], target: str,
                        keep: bool) -> None:
    tid, token = res.get("thread_id"), res.get("lease_token")
    if tid and token and not keep:
        store.thread_lease_release(tid, token, reason=f"delivery:{res.get('delivery_strategy')}")
        res["lease_token"] = res["lease_holder"] = None
