"""Windows console suppression for Voyager's background subprocesses.

Voyager's hooks and watchers run from windowless parents (provider hook
dispatch, daemons, scheduled tasks).  On Windows, every console child of a
windowless parent pops up a new console window, so the background git probes
must be created with ``CREATE_NO_WINDOW``.

Capture, returncode, timeout and text/encoding semantics are unchanged --
this only controls the child's window visibility.  Non-Windows platforms
get no extra kwargs at all.
"""

from __future__ import annotations

import os


def background_subprocess_kwargs() -> dict:
    """Extra kwargs for ``subprocess.run`` of background child processes.

    On Windows returns ``{"creationflags": subprocess.CREATE_NO_WINDOW}``;
    everywhere else returns ``{}``.  Merge it into the call -- never pass it
    positionally.
    """
    if os.name == "nt":
        import subprocess
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


#: Characters whose meaning is re-parsed by ``cmd.exe`` when a .cmd/.bat
#: shim stands in for a native executable.  Even with ``shell=False``,
#: Windows executes batch shims through the command interpreter, which expands
#: %VAR% / !VAR! and splits on &, |, ^, quotes and redirection.
_UNSAFE_BATCH_CHARS = frozenset("%!&|^<>\r\n")


def batch_shim_unsafe(argv) -> bool:
    """True when a resolved Windows batch launcher would receive untrusted text.

    The boundary is deliberately conservative: any additional argument to a
    .cmd/.bat shim containing a cmd.exe metacharacter is refused rather than
    attempting shell escaping.  Direct .exe launchers use CreateProcessW with
    argv quoting and are not affected.
    """
    if os.name != "nt" or not argv:
        return False
    exe = str(argv[0] or "").lower()
    if not (exe.endswith(".cmd") or exe.endswith(".bat")):
        return False
    return any(any(ch in _UNSAFE_BATCH_CHARS for ch in str(a)) for a in argv[1:])
