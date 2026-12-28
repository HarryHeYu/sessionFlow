"""Voyager CLI — unified local session manager for AI coding agents."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

# Import provider config for integrate command output
from .skill import PROVIDER_CONFIG, uninstall_integration, check_integration_status
from .db_health import (cmd_db_backup, cmd_db_check, cmd_db_compact,
                        cmd_db_repair, cmd_db_storage)
from .paths import VoyagerPathError, resolve_db_path
from .adapters import load_all
from .adapters.base import enabled_adapters, git_info
from .auto import resolve_work_thread
from .scanner import (MAX_WRITE_FAILURES,
                      WRITE_FAILURE_GRACE_SECONDS, run_scan)
from .store import (IndexUnreadableError, Store, default_db_path,
                    lease_state, open_read)
from .integrations.hook import cmd_hook_startup
from .util import (fmt_ts, same_repo, same_repo_loose,
                   parse_when as _parse_when, force_utf8_stdio)
from ._version import get_version


# Argument names that carry a filesystem path.  They are expanded once, at the
# argv boundary, instead of at each call site.
_PATH_ARGS = ("db", "home", "output", "cwd")


def _expand_path_args(args) -> None:
    """Expand `~` in every path-ish argument, in place.

    These flags receive what a shell would normally have expanded already, and
    people do write `--home ~`.  Without `expanduser()` the `~` stays literal,
    `Path("~")` is *relative*, and the value silently resolves against the
    current working directory instead of the home directory -- so
    `voyager integrate install grok --home ~` wrote its launcher to
    `./~/.voyager/bin/grok` rather than `$HOME/.voyager/bin`.  A stray `~/`
    directory in a repo root is what that looks like.

    Done centrally because these values are consumed in three different
    modules (`cli`, `integrations.hook`, `launcher`), and "remember to convert
    it at every call site" is precisely the convention that was missed.
    """
    for name in _PATH_ARGS:
        value = getattr(args, name, None)
        if isinstance(value, str) and value:
            setattr(args, name, os.path.expanduser(value))


def _json_error_payload(code: str, message: str, details=None) -> dict:
    """The R21 CLI failure envelope.

    ``error`` deliberately stays a string: ``thread timeline --json`` and the
    bridge already expose that field, and clients read it as text.  ``ok``,
    ``error_code`` and ``details`` are additive machine-readable fields.  We do
    not add ``ok`` to successful responses, so success shapes are untouched.
    """
    payload = {"ok": False, "error": str(message), "error_code": code}
    if details:
        payload["details"] = details
    return payload


def _emit_json_error(code: str, message: str, details=None) -> None:
    print(json.dumps(_json_error_payload(code, message, details),
                     ensure_ascii=False, indent=2, default=str))


def _spawn_argv(argv):
    """Return `argv` with `argv[0]` replaced by the path it resolves to.

    Every `resume_cmd` is built as a friendly string with a *bare* provider
    name (`claude --resume <id>`, `codex resume <id>`, ...), and that string is
    also what gets printed and exported, so it has to stay readable.  But a
    bare name is not always launchable: on Windows these providers are usually
    installed by npm as `claude.CMD` shims, and `subprocess` does not consult
    `PATHEXT` the way a shell does, so spawning the bare name raises
    `FileNotFoundError` / WinError 2 even though the CLI is plainly on PATH.
    Detection already used `shutil.which()`; the launch has to agree with it.

    A name that cannot be resolved is passed through unchanged, so the
    existing `OSError` handling still reports it rather than hiding it.
    """
    if not argv:
        return argv
    resolved = shutil.which(argv[0])
    if resolved and resolved != argv[0]:
        return [resolved, *argv[1:]]
    return list(argv)


def _launch(argv):
    """Run a provider CLI, resolving `argv[0]` first (see `_spawn_argv`).

    Centralised so the resolution cannot be forgotten at one of the launch
    sites -- "remember to convert it at every call site" is exactly the
    convention that was missed for path expansion.

    R40-Final/C: Windows .cmd/.bat shims are re-parsed by cmd.exe even when
    ``shell=False``.  Never hand history-derived text to one; refuse the
    automatic launch and fall back to --no-launch + bundle/hook delivery.
    """
    from .winsubprocess import batch_shim_unsafe
    spawn = _spawn_argv(argv)
    if batch_shim_unsafe(spawn):
        print(
            "refusing automatic launch: the resolved Windows .cmd/.bat shim "
            "would parse untrusted context as shell input. Use --no-launch "
            "with the bundle/hook fallback, or configure a direct .exe launcher.",
            file=sys.stderr,
        )
        return 2
    return subprocess.call(spawn)


# ---------------------------------------------------------------------------
# scan
# ---------------------------------------------------------------------------

def _refresh_grok_rules(store: Store) -> None:
    """Refresh Grok's continuation rule for the repo this sync ran in.

    Grok's SessionStart hook cannot inject anything (the event is passive and
    its stdout is ignored), so the only channel into an interactive session is
    the rules file Grok loads before the first turn. The launcher writes it, but
    the launcher only runs when ``~/.voyager/bin`` precedes the real binary on
    ``PATH`` -- which is not the default -- so the sync also refreshes it. A scan
    is the last thing to run before a handoff in the documented flow.

    This belongs to the *command*, not to ``run_scan()``. ``run_scan()`` is a
    core primitive that context compilation calls back into
    (``auto.get_continuation_context(sync=True)``), and this write compiles
    context itself, so putting it in ``run_scan()`` made the two re-enter each
    other::

        run_scan -> write_context_rules -> startup_continuity -> compile
                 -> get_continuation_context -> run_scan -> ...

    With a stale cache that recursed until the stack ran out, which hung
    ``voyager scan`` and every Claude SessionStart that had to compile.

    ``clear=False`` because a sync is not a launch: ``voyager watch`` is started
    from the Startup folder, so its cwd is not the repo the user is in, and
    clearing on "no thread for *my* cwd" would delete the rule the handoff
    depends on once per interval. Only a caller that knows where the next
    session starts (the launcher) may remove the file.
    """
    try:
        from .integrations.grok_native import write_context_rules
        grok_ctx = write_context_rules(cwd=os.getcwd(), store=store,
                                       clear=False)
    except Exception:
        return
    if grok_ctx.get("status") == "written":
        print("  ↳ grok continuation rule refreshed ({0})".format(
            grok_ctx["path"]))


def _refresh_grok_rules_for(store: Store, repo_root: Optional[str]) -> None:
    """Refresh Grok's continuation rule for a known repository root.

    ``_refresh_grok_rules`` resolves the repo from the process cwd, which is
    right for ``scan`` but wrong for a command that names the repo it just
    bound (``thread create --repo ... --attach ...`` / ``thread attach``).
    Writing the rule here is what lets a *direct* ``grok`` launch -- the path
    most users take, bypassing the opt-in launcher -- pick up the WorkThread
    context the moment the thread exists. ``clear=False``: binding a thread is
    not a launch, so "no thread for this repo" must never delete a rule another
    surface wrote.
    """
    if not repo_root:
        return
    try:
        from .integrations.grok_native import write_context_rules
        grok_ctx = write_context_rules(cwd=repo_root, store=store,
                                       clear=False)
    except Exception:
        return
    if grok_ctx.get("status") == "written":
        print("  ↳ grok continuation rule refreshed ({0})".format(
            grok_ctx["path"]))


def cmd_scan(args) -> int:
    store = Store(args.db)
    run_scan(store,
             providers=args.platform.split(",") if args.platform else None,
             force=args.force, quiet=False)
    _refresh_grok_rules(store)
    return 0


def cmd_evidence(args) -> int:
    """Verify that an Evidence Reference still points at the same event."""
    if args.action != "verify":
        print("unknown evidence action: %s" % args.action, file=sys.stderr)
        return 2
    import json as _json

    from .evidence import EXIT_CODES, render, verify
    store = open_read(args.db)
    result = verify(store, args.session_id, args.seq, args.digest)
    store.close()
    if args.json:
        print(_json.dumps({k: v for k, v in result.items()
                           if k != "session"}, ensure_ascii=False, indent=2,
                          default=str))
    else:
        print(render(result))
    return EXIT_CODES[result["status"]]


def cmd_provenance(args) -> int:
    """Inspect provenance coverage, or deterministically fill NULL origins."""
    import json as _json

    from .provenance import coverage, enrich

    store = Store(args.db)
    providers = args.provider.split(",") if args.provider else None

    if args.action == "coverage":
        rows = coverage(store.con)
        if args.json:
            print(_json.dumps(rows, ensure_ascii=False, indent=2))
            return 0
        print("%-8s %10s %10s %10s %10s %9s"
              % ("provider", "user_evts", "enriched", "human", "unknown", "coverage"))
        for r in rows:
            print("%-8s %10d %10d %10d %10d %8.1f%%"
                  % (r["provider"], r["user_events"], r["enriched"], r["human"],
                     r["unknown"], r["coverage_pct"]))
        return 0

    report = enrich(store.con, dry_run=not args.apply, providers=providers)
    if args.json:
        print(_json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    mode = "APPLY" if args.apply else "DRY-RUN"
    print("provenance enrich [%s]" % mode)
    print("  candidates  : %d" % report["candidates"])
    print("  classified  : %d" % report["classified"])
    print("  left unknown: %d" % report["left_unknown"])
    print("  applied     : %d" % report["applied"])
    print("  %-8s %-11s %-11s %-10s" % ("provider", "user_evts", "classified", "coverage"))
    for prov, stat in sorted(report["per_provider"].items()):
        uc = stat.get("user_candidates", 0)
        uk = stat.get("user_classified", 0)
        print("    %-8s %-11d %-11d %s"
              % (prov, uc, uk, ("%.1f%%" % (100.0 * uk / uc)) if uc else "—"))
    if not args.apply and report["classified"]:
        print("  (dry run: nothing written; re-run with --apply)")
    return 0


def _ensure_fresh(args, store: Store, providers: Optional[List[str]] = None) -> dict:
    """Phase 1b: incremental scan before compiling/reading sessions.
    Never --force; prints one freshness line so stale bundles are explicable.
    Set VOYAGER_NO_SYNC=1 to skip (tests, offline inspection).

    The line is suppressed under ``--json``: a machine-readable stream must not
    be polluted by a human diagnostic, or the caller cannot parse it."""
    quiet = bool(getattr(args, "json", False))
    if os.environ.get("VOYAGER_NO_SYNC"):
        if not quiet:
            print("freshness: skipped (VOYAGER_NO_SYNC)")
        return {"changed_sources": 0, "elapsed": 0.0}
    res = run_scan(store, providers=providers, force=False, quiet=True)
    if not quiet:
        print(f"freshness: scanned in {res['elapsed']:.1f}s, "
              f"{res['changed_sources']} source(s) changed")
    return res


def _scan_scope_for_sessions(store: Store, refs) -> Optional[List[str]]:
    """Provider scope for the pre-compile scan, or ``None`` for "scan all".

    D12 requires a command to refresh the index before compiling from it, but
    it does not require refreshing *every* provider: when every session the
    command names is already indexed, the only providers whose files that
    command can read are those sessions' providers -- plus, for a session that
    belongs to a WorkThread, every member provider, because the engine
    compiles the whole thread.  Scoping there skips the filesystem walk and
    the ``git`` spawns of unrelated providers (the cost O1 measured).

    Scoping is an **optimisation, never a correctness change**: if any named
    ref is not resolvable -- a brand-new session that has not been scanned yet,
    which is exactly the case the pre-compile scan exists for -- the scope is
    unknown, so this returns ``None`` and the caller scans everything.  A scan
    can therefore never miss a source it would otherwise have refreshed.
    """
    if not refs:
        return None
    provs: set = set()
    for ref in refs:
        try:
            row, _ambiguous = store.session(ref)
        except Exception:
            return None
        if row is None:
            return None
        if row["provider"]:
            provs.add(row["provider"])
        try:
            tid = store.thread_find_containing({row["id"]})
        except Exception:
            return None
        if tid:
            try:
                for member in store.thread_members(tid):
                    if member["provider"]:
                        provs.add(member["provider"])
            except Exception:
                return None
    return sorted(provs) or None


def _sid_of_source(store: Store, provider: str, src: Path):
    row = store.con.execute(
        "SELECT sid FROM sources WHERE provider=? AND path=?",
        (provider, str(src)),
    ).fetchone()
    return row["sid"] if row else f"{provider}:{src.stem}"


# ---------------------------------------------------------------------------
# list / show / search / repo
# ---------------------------------------------------------------------------

def _short_ts(ts):
    from datetime import datetime
    if not ts:
        return "?"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _session_json(r) -> dict:
    """A stored session row for `--json`, with the resume answer re-derived.

    `list --json` and `search --json` used to print the stored columns, so an
    agent reading them was told a session was resumable right up until
    `voyager resume` refused it. Same contract here as everywhere else.
    """
    from .continuity import concrete_resume
    d = dict(r)
    can_resume, resume_cmd, resume_blocked = concrete_resume(r)
    d["can_resume"] = 1 if can_resume else 0
    d["resume_cmd"] = resume_cmd
    d["resume_blocked"] = resume_blocked
    return d


def cmd_list(args) -> int:
    store = open_read(args.db)
    rows = store.sessions(args.platform)
    if args.repo:
        rows = [r for r in rows if _repo_match(r, args.repo)]
    if args.since:
        import time
        cutoff = time.time() - args.since * 86400
        rows = [r for r in rows if (r["updated_at"] or 0) >= cutoff]
    if not rows:
        print("no sessions (run `voyager scan` first?)")
        return 0
    if args.json:
        print(json.dumps([_session_json(r) for r in rows], ensure_ascii=False,
                         indent=2, default=str))
        return 0
    print(f"{'ID':<44} {'PROV':<6} {'UPDATED':<17} {'MSG':>4} {'TOOL':>4}  TITLE")
    retained = 0
    for r in rows:
        native = r["native_id"] or ""
        nid = native if len(native) <= 36 else native[:33] + "..."
        # O2: mark, do not hide.  A retained session is real history, but it is
        # not resumable and not part of live continuity.
        mark = ""
        if r["source_state"] == "SOURCE_MISSING":
            mark = "[source missing] "
            retained += 1
        print(f"{nid:<44} {r['provider']:<6} {_short_ts(r['updated_at']):<17} "
              f"{r['message_count']:>4} {r['tool_count']:>4}  {mark}{(r['title'] or '')[:60]}")
    print(f"\n{len(rows)} session(s). Use `voyager show <native-id|prefix>` for details.")
    if retained:
        print(f"{retained} of them are retained history: every source file is gone, "
              f"so they stay searchable but are excluded from continuity "
              f"(`voyager doctor` reports the totals).")
    return 0


def _repo_match(row, pattern: str) -> bool:
    pat = pattern.lower().replace("\\", "/").rstrip("/")
    for field in ("repo_root", "cwd", "git_remote"):
        v = row[field]
        if v and pat in v.lower().replace("\\", "/"):
            return True
    return False


def _resolve(store: Store, ref: str, *, json_mode: bool = False):
    row, ambiguous = store.session(ref)
    if row is None and ambiguous:
        if json_mode:
            _emit_json_error(
                "AMBIGUOUS_SESSION",
                "'{0}' matches {1} sessions — use a longer prefix".format(
                    ref, len(ambiguous)),
                {"ref": ref,
                 "candidates": [r["native_id"] for r in ambiguous[:10]]})
            raise SystemExit(2)
        print(f"error: '{ref}' matches {len(ambiguous)} sessions:", file=sys.stderr)
        for r in ambiguous[:10]:
            print(f"  [{r['provider']}] {r['native_id']}  {(r['title'] or '')[:60]}",
                  file=sys.stderr)
        print("use a longer prefix", file=sys.stderr)
        sys.exit(2)
    if row is None:
        if json_mode:
            _emit_json_error("SESSION_NOT_FOUND",
                             "session not found: {0}".format(ref),
                             {"ref": ref})
            raise SystemExit(2)
        print(f"error: session not found: {ref}", file=sys.stderr)
        sys.exit(2)
    return row


def cmd_show(args) -> int:
    from .continuity import concrete_resume
    store = open_read(args.db)
    row = _resolve(store, args.session, json_mode=args.json)
    events = store.events(row["id"])
    # The row's resume claim is re-derived, not read: it is reported the same
    # way here as `voyager resume`, the planner and the bridge would act on it.
    can_resume, resume_cmd, resume_blocked = concrete_resume(row)
    if args.json:
        import json as j
        shown = dict(row)
        shown["can_resume"] = can_resume
        shown["resume_cmd"] = resume_cmd
        shown["resume_blocked"] = resume_blocked
        print(j.dumps({"session": shown, "events": [dict(e) for e in events]},
                      ensure_ascii=False, indent=2, default=str))
        return 0
    print(f"{row['provider']}:{row['native_id']}")
    print(f"  title   : {row['title']}")
    if row["source_state"] == "SOURCE_MISSING":
        # O2: say it here too — otherwise this looks like a resumable session.
        print(f"  source  : MISSING since {_short_ts(row['source_missing_since'])}"
              f"  — retained history: searchable, not resumable")
    print(f"  time    : {_short_ts(row['started_at'])} -> {_short_ts(row['updated_at'])}")
    print(f"  cwd     : {row['cwd']}")
    if row["repo_root"]:
        print(f"  repo    : {row['repo_root']}  branch={row['git_branch']} "
              f"commit={(row['git_commit'] or '')[:12]}")
    print(f"  model   : {row['model']}")
    print(f"  msgs    : {row['message_count']}   tools: {row['tool_count']}")
    if can_resume and resume_cmd:
        print(f"  resume  : {resume_cmd}")
    elif resume_blocked == "surface":
        print("  resume  : not established for this session's surface")
    print()
    from .util import event_digest as _digest

    for ev in events:
        t = _short_ts(ev["ts"])
        kind = ev["kind"]
        # A Continuation Bundle cites events as `seq N · #digest`.  Printing the
        # seq here is what makes that reference resolvable: without it a reader
        # holding "seq 3" has no way to find which line it means.  The digest
        # rides along so a stale reference can be spotted rather than trusted.
        ref = ""
        if ev["seq"] is not None:
            dg = _digest(ev["kind"], ev["content"], ev["command"],
                         ev["tool_output"], ev["tool_call_id"],
                         ev["exit_code"])
            ref = "#%s/%s " % (ev["seq"], dg)
        label = {"user": "USER", "assistant": "ASST", "reasoning": "think",
                 "tool_call": "TOOL>", "tool_result": "  out", "error": "ERR!",
                 "usage": "usage", "snapshot": "files", "file": "file",
                 "meta": "meta"}.get(kind, kind)
        body = ""
        if kind in ("user", "assistant", "reasoning", "error"):
            body = (ev["content"] or "").strip().replace("\n", " ")[:110]
        elif kind == "tool_call":
            body = f"{ev['tool_name']} " + ((ev["command"] or ev["tool_input"] or "")
                                            .strip().replace("\n", " ")[:90])
            if ev["file_path"]:
                body += f" [{ev['file_path']}]"
        elif kind == "tool_result":
            body = (ev["tool_output"] or ev["stdout"] or "").strip().replace("\n", " ")[:100]
            rc = f" exit={ev['exit_code']}" if ev["exit_code"] is not None else ""
            body = f"{rc} {body}"
        elif kind == "snapshot":
            try:
                snap_files = json.loads(ev["files_json"] or "[]")
            except json.JSONDecodeError:
                snap_files = []
            body = ", ".join(snap_files[:3])
        print(f"[{t}] {ref}{label:<5} {body}")
    return 0


def _search_filters(args) -> dict:
    return {
        "providers": [p.strip() for p in (getattr(args, "provider", None) or "").split(",") if p.strip()],
        "repo": getattr(args, "repo", None),
        "since": _parse_when(getattr(args, "since", None)),
        "until": _parse_when(getattr(args, "until", None)),
        "kinds": [k.strip() for k in (getattr(args, "kind", None) or "").split(",") if k.strip()],
        "tool": getattr(args, "tool", None),
        "file": getattr(args, "file", None),
        "origins": [o.strip() for o in (getattr(args, "origin", None) or "").split(",") if o.strip()],
        "human_only": bool(getattr(args, "human_only", False)),
        "thread_id": getattr(args, "thread", None),
    }


def cmd_search(args) -> int:
    store = open_read(args.db)
    try:
        rows = store.search(args.query, limit=args.limit,
                            filters=_search_filters(args))
    except Exception as e:
        if args.json:
            _emit_json_error("SEARCH_FAILED", "search error: {0}".format(e),
                             {"query": args.query})
        else:
            print(f"search error: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps([_session_json(r) for r in rows], ensure_ascii=False,
                         indent=2, default=str))
        return 0
    if not rows:
        print("no matches")
        return 0
    seen = {}
    for r in rows:
        key = r["id"]
        if key not in seen:
            seen[key] = r
        print(f"[{r['provider']}] {r['native_id'][:36]}  {_short_ts(r['updated_at'])}")
        sn = (r["snippet"] or "").replace("\n", " ")[:150]
        print(f"    {sn}")
    applied = {k: v for k, v in _search_filters(args).items() if v}
    if applied:
        print("  filters: %s" % ", ".join("%s=%s" % (k, v) for k, v in applied.items()))
    print(f"\n{len(rows)} hit(s) across {len(seen)} session(s). `voyager show <id>` for detail.")
    return 0


def cmd_repo(args) -> int:
    store = open_read(args.db)
    rows = [r for r in store.sessions() if _repo_match(r, args.repo)]
    if not rows:
        print(f"no sessions matched repo pattern: {args.repo}")
        return 0
    # group by resolved repo identity
    groups: dict = {}
    for r in rows:
        key = r["repo_root"] or r["cwd"] or r["git_remote"] or "?"
        groups.setdefault(key, []).append(r)
    for repo, sess in sorted(groups.items()):
        print(f"\n{repo}  ({len(sess)} sessions)")
        for r in sorted(sess, key=lambda x: x["updated_at"] or 0, reverse=True):
            print(f"  {_short_ts(r['updated_at'])}  {r['provider']:<7} "
                  f"\"{(r['title'] or '')[:60]}\"  "
                  f"{r['message_count']} msgs / {r['tool_count']} tools"
                  + (f"  branch:{r['git_branch']}" if r["git_branch"] else "")
                  + (f"  commit:{(r['git_commit'] or '')[:10]}" if r["git_commit"] else ""))
    return 0


# ---------------------------------------------------------------------------
# export / resume / diff / files
# ---------------------------------------------------------------------------

def cmd_export(args) -> int:
    from .export import write_export
    store = open_read(args.db)
    row = _resolve(store, args.session)
    fmt = args.format
    out = args.output or f"{row['provider']}-{row['native_id'][:20]}.{fmt}"
    path = write_export(store, row, out, fmt)
    print(f"exported: {path}")
    return 0


def cmd_resume(args) -> int:
    from .continuity import concrete_resume
    store = Store(args.db)
    row = _resolve(store, args.session)
    # Asked of the session as it is now. The stored `can_resume` outlives the
    # source file when retention marks a row SOURCE_MISSING, and for Codex it
    # may have been written under an earlier surface rule; either way the
    # provider cannot do what the column says.
    can_resume, cmd, reason = concrete_resume(row)
    if not can_resume or not cmd:
        native = row['native_id']
        if reason == "source_missing":
            print(f"Resume refused for session '{native}': its source is gone "
                  f"(SOURCE_MISSING), so {row['provider']} has nothing to "
                  f"resume. The retained history stays searchable.")
        elif reason == "surface":
            print(f"Resume is not established for this {row['provider']} "
                  f"session's surface. (native session: {native}; "
                  f"see `voyager verify --matrix`)")
        else:
            print(f"Resume unsupported for provider '{row['provider']}'. "
                  f"(native session: {native})")
        return 1
    if args.print:
        print(cmd)
        return 0
    # resume_cmd is built by our own adapters from the provider id, but the
    # id itself came from provider data files — never trust it with a shell.
    parts = cmd.split()
    print(f"$ {cmd}")
    try:
        return _launch(parts)
    except KeyboardInterrupt:
        return 130
    except OSError as e:
        print(f"failed to launch: {e}", file=sys.stderr)
        return 1


def cmd_files(args) -> int:
    store = Store(args.db)
    row = _resolve(store, args.session)
    rows = store.q("SELECT * FROM files WHERE sid=?", (row["id"],))
    snap_paths = []
    for ev in store.events(row["id"]):
        if ev["kind"] == "snapshot" and ev["files_json"]:
            snap_paths.extend(json.loads(ev["files_json"]))
        if ev["kind"] in ("tool_call", "file") and ev["file_path"]:
            snap_paths.append(ev["file_path"])
    for p in dict.fromkeys(snap_paths):
        print(p)
    for r in rows:
        if r["path"]:
            print(f"{r['path']}  (backup: {r['backup']})")
    if not rows and not snap_paths:
        print(f"no file history recorded for this session "
              f"(provider: {row['provider']})")
    return 0


def cmd_diff(args) -> int:
    """Best-effort: rebuild file diffs from Claude's file-history version chain."""
    store = Store(args.db)
    row = _resolve(store, args.session)
    import difflib
    fh_dir = Path.home() / ".claude" / "file-history" / (row["native_id"] or "")
    if not fh_dir.is_dir():
        print("no file-history for this session (only Claude Code sessions carry it)")
        return 1
    versions: dict = {}
    for f in sorted(fh_dir.iterdir()):
        if "@" not in f.name:
            continue
        base, ver = f.name.rsplit("@", 1)
        try:
            vnum = int(ver.lstrip("v"))
        except ValueError:
            continue
        versions.setdefault(base, []).append((vnum, f))
    if not versions:
        print("no versioned backups found")
        return 1
    shown = 0
    for base, vers in versions.items():
        if len(vers) < 2:
            continue
        vers.sort()
        a = vers[0][1].read_text(encoding="utf-8", errors="replace").splitlines()
        b = vers[-1][1].read_text(encoding="utf-8", errors="replace").splitlines()
        if a == b:
            continue
        if args.file and args.file not in base:
            continue
        diff = list(difflib.unified_diff(a, b, fromfile=f"{base}@v{vers[0][0]}",
                                         tofile=f"{base}@v{vers[-1][0]}", lineterm=""))[:400]
        print("\n".join(diff))
        shown += 1
    if not shown:
        print("no multi-version files to diff")
    return 0


def cmd_api(args) -> int:
    """Phase 7: local stdio JSON-lines API (the VS Code sidebar's client)."""
    from .api import serve
    serve(Path(args.db) if getattr(args, "db", None) else None)
    return 0


def cmd_integration_info(args) -> int:
    """Machine-readable version/capability probe for client integrations.

    A thin client (the DSH plugin, the VS Code extension) must fail clearly
    when the core is older than the interface it drives, so this reports the
    bridge ``schema_version`` alongside the package version.  Always JSON: the
    caller is a program, and a human can pipe it to ``jq``.
    """
    from .api import integration_info
    print(json.dumps(integration_info(), ensure_ascii=False, indent=2))
    return 0


def cmd_skill(args) -> int:
    """Legacy wrapper for backward compatibility."""
    from .skill import install_skills, skill_source

    results = install_skills(agent=args.agent, force=args.force,
                             home=Path(args.home) if args.home else None)
    print(f"skill source: {skill_source()}")
    for r in results:
        # Legacy install_skills uses 'agent' key; new integrate uses 'provider'
        agent_key = r.get('agent') or r.get('provider', 'unknown')
        line = f"  {agent_key:<8} {r['status']}"
        if r.get("path"):
            line += f"  ({r['path']})"
        if r.get("backup"):
            line += f"  backup={r['backup']}"
        print(line)
    return 0


def cmd_integrate(args) -> int:
    """Install full integration for a provider."""
    from .skill import install_integration

    result = install_integration(
        provider=args.provider,
        force=args.force,
        home=Path(args.home) if args.home else None,
    )

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    print(f"integrate: {PROVIDER_CONFIG.get(args.provider, {}).get('name', args.provider)}")
    print(f"  status: {result['status']}")

    skill = result.get("skill", {})
    print(f"  skill: {skill.get('status')}")
    if skill.get("path"):
        print(f"           {skill['path']}")

    mcp = result.get("mcp", {})
    print(f"  mcp: {mcp.get('status', 'unknown')}")
    if mcp.get("message"):
        print(f"       {mcp['message']}")

    bootstrap = result.get("bootstrap", {})
    if bootstrap.get("status") == "generated":
        print(f"  bootstrap: generated")
        print(f"             {bootstrap.get('path')}")
    elif bootstrap.get("status") == "error":
        print(f"  bootstrap: error - {bootstrap.get('error')}")

    hook = result.get("hook") or {}
    if hook.get("status") == "installed":
        print(f"  hook: installed (matcher={hook.get('matcher')})")
        print(f"        {hook.get('command')}")
    elif hook:
        print(f"  hook: {hook.get('status')} - {hook.get('message', '')}")

    if result.get("warnings"):
        print("  warnings:")
        for w in result["warnings"]:
            print(f"          {w}")

    print(f"\nverification: {result.get('verification', 'none')}")
    return 0 if result["status"] not in ("error",) else 1


def cmd_integrate_status(args) -> int:
    """Check integration status for providers."""
    from .skill import check_integration_status

    VALID_PROVIDERS = ["codex", "claude", "grok", "zcode", "cursor",
                       "kiro", "antigravity", "dsh", "opencode", "workbuddy"]
    
    # Validate provider arguments if any were provided
    if args.providers:
        for p in args.providers:
            if p not in VALID_PROVIDERS:
                print(f"voyager integrate status: error: argument providers: "
                      f"invalid choice: {p!r} (choose from {', '.join(repr(x) for x in VALID_PROVIDERS)})")
                return 2
    
    providers = args.providers if args.providers else None
    results = check_integration_status(providers=providers,
                                        home=Path(args.home) if args.home else None)
    # R40 Phase I: additive 8-stage health chain per provider. Read-only
    # (opens the index in SQLite mode=ro only when it already exists).
    from .health_chain import compute_chain
    _home_arg = Path(args.home) if args.home else None
    _db_arg = Path(getattr(args, "db", None)) if getattr(args, "db", None) else None
    for _r in results:
        if isinstance(_r, dict) and _r.get("provider"):
            _r["chain"] = compute_chain(_r["provider"], _r, home=_home_arg,
                                        db_path=_db_arg)

    if getattr(args, "deep", False):
        from .capability_matrix import DIMENSIONS, collect_evidence, resolve_cell
        deep = {}
        for p in (providers or ["codex", "claude", "grok", "zcode", "cursor",
                                "kiro", "antigravity", "dsh", "opencode", "workbuddy"]):
            ev = (collect_evidence(p, db_path=_db_arg)
                  if _db_arg is not None else collect_evidence(p))
            deep[p] = {d: resolve_cell(p, d, ev) for d in DIMENSIONS}
        if args.json:
            print(json.dumps({"integration": results, "capabilities": deep},
                             indent=2, ensure_ascii=False, default=str))
            return 0
        print("Capabilities (declared ceiling capped by what this machine observed)")
        for p, dims in deep.items():
            print("")
            print("  %s" % p)
            for d, (state, note) in dims.items():
                print("    %-30s %-26s %s" % (d, state, note[:54]))
        return 0

    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=False))
        return 0

    # Print table header (ASCII compatible)
    print(f"{'Provider':<15} {'Skill':<8} {'MCP':<10} {'Startup':<10} {'Auto':<6}")
    print("-" * 70)

    for r in results:
        skill_y = "Y" if r.get("skill", {}).get("installed") else "N"
        mcp_reg = "R" if r.get("mcp", {}).get("registered") else ("A" if r.get("mcp", {}).get("available") else "N")
        start_stat = r.get("startup_status", "N")  # Y=verified live, H=hook registered (unverified), A=assisted, N=none
        auto = "Y" if r.get("auto_attach") else "N"

        print(f"{r['installed']:<15} {skill_y:<8} {mcp_reg:<10} {start_stat:<10} {auto:<6}")
        hook_warning = (r.get("hook") or {}).get("warning")
        if hook_warning:
            print(f"  ! {r['installed']}: {hook_warning}")

    # Add notes section
    print("\nLegend:")
    print("  Skill: Y=installed, N=not found")
    print("  MCP:   R=registered, A=available(unsupported), N=no support")
    print("  Start: Y=zero-touch verified live, H=native hook registered (trigger unverified),")
    print("         A=startup-assisted, N=no hook")
    print("  Auto:  Y=core supports auto-attach")

    if results:
        print("\nHealth chain (installed -> configured -> running -> synced -> "
              "linked -> prepared -> delivered -> consumed):")
        for r in results:
            ch = r.get("chain") or {}
            label = r.get("provider") or r.get("installed")
            print(f"  {label}: {ch.get('line', 'n/a')}")
        print("  Legend: Y=yes N=no -=none P=prepared/pending launch "
              "U?=consumption unknown A/C?=session attached, consumption unconfirmed")

    print("\nNote: 'H' means the hook is registered in the provider's config and the handler is")
    print("      verified, but nothing has yet observed the provider firing it. Only 'Y' claims that.")
    return 0


def cmd_integrate_uninstall(args) -> int:
    """Remove Voyager integration for a provider (dry-run / backup / rollback)."""
    from .skill import uninstall_integration

    valid = ["codex", "claude", "grok", "zcode", "cursor", "kiro",
             "antigravity", "dsh", "opencode", "workbuddy"]
    if args.provider not in valid:
        print(f"voyager integrate uninstall: error: argument provider: "
              f"invalid choice: {args.provider!r} (choose from "
              f"{', '.join(repr(x) for x in valid)})")
        return 2

    result = uninstall_integration(
        provider=args.provider,
        force=getattr(args, "force", False),
        home=Path(args.home) if args.home else None,
        dry_run=getattr(args, "dry_run", False),
    )
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    else:
        print(f"integrate uninstall: {args.provider}  status={result['status']}")
        for action in result.get("actions", []):
            print(f"  action: {action}")
        for item in result.get("backups", []):
            print(f"  backup: {item['original']} -> {item['backup']}")
        for w in result.get("warnings", []):
            print(f"  warning: {w}")
        if result.get("rollback"):
            print(f"  rollback: {result['rollback']}")
    return 0 if result["status"] in ("removed", "dry-run") else 1


def cmd_dashboard(args) -> int:
    """Render the local dashboard: one self-contained HTML file."""
    from .dashboard import build, render_html, write

    store = Store(args.db)
    try:
        if getattr(args, "json", False):
            print(json.dumps(build(store, repo=getattr(args, "repo", None)),
                             indent=2, ensure_ascii=False, default=str))
            return 0
        out = getattr(args, "out", None)
        if out:
            path = write(store, Path(out), repo=getattr(args, "repo", None))
        else:
            from .store import default_db_path
            path = write(store, Path(default_db_path()).parent / "dashboard.html",
                         repo=getattr(args, "repo", None))
        print(str(path))
        return 0
    finally:
        store.close()


def _db_path_arg(args):
    """argparse hands us a string; the store-facing functions want a Path."""
    from pathlib import Path as _Path
    value = getattr(args, "db", None)
    return _Path(value) if value else None


def _cmd_verify(args) -> int:
    """`voyager verify` -- strictly read-only evidence view.

    The wrapper exists so the harness is imported on demand and so the command
    has exactly one entry point; the harness itself exposes no way to write from
    a read path.
    """
    from .verification_harness import cmd_verify

    provider = args.provider
    # --all or no provider means all providers
    if getattr(args, "all", False) or provider is None:
        provider = None

    return cmd_verify(provider=provider, verbose=args.verbose,
                      json_output=args.json, db_path=_db_path_arg(args),
                      matrix=getattr(args, "matrix", False))


def cmd_doctor(args) -> int:
    """Is this installation healthy, and what is still open?

    Reads the same canonical capability matrix the README does, so the two cannot
    disagree, and classifies everything it finds as blocking / external /
    non-blocking debt.

    O4: ``--fix`` runs only SAFE_DERIVED_REPAIR (currently: clearing stale
    cache entries).  ``--dry-run`` shows what ``--fix`` would do without doing
    it.  Plain ``doctor`` is always read-only.
    """
    from .doctor import render, run, apply_fix

    db_path = _db_path_arg(args)

    # O4.9: --fix runs only SAFE_DERIVED_REPAIR.  --dry-run is a plan only.
    if getattr(args, "fix", False):
        result = apply_fix(db_path=db_path,
                           dry_run=getattr(args, "dry_run", False))
        if args.json:
            print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
        else:
            if result.get("dry_run"):
                print("doctor --fix (dry run)")
            else:
                print("doctor --fix")
            print("=" * 62)
            print("safe repairs: %d fixable" % result.get("fixable", 0))
            for step in result.get("executed", []):
                mark = "WOULD" if result.get("dry_run") else (
                    "OK" if step.get("ok", True) else "FAIL")
                print("  [%s] %s: %s" % (mark, step.get("code", "?"),
                                         step.get("action", step.get("error", ""))))
            if not result.get("executed"):
                print("  nothing to fix")
        # O4: the exit code reflects the state AFTER fixing -- a failed
        # repair or a remaining blocking issue still means 1.
        report = run(repo=getattr(args, "repo", None), db_path=db_path)
        return 1 if report.get("blocking") else 0

    report = run(repo=getattr(args, "repo", None), db_path=db_path)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    else:
        print(render(report))
    # 0 = healthy, 1 = blocking issues found (useful for scripts, not an error)
    return 1 if report.get("blocking") else 0


def cmd_integrate_remove(args) -> int:
    """Remove integration for a provider."""
    from .skill import uninstall_integration

    result = uninstall_integration(
        provider=args.provider,
        home=Path(args.home) if args.home else None,
    )

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    print(f"remove: {args.provider}")
    print(f"  status: {result['status']}")

    skill = result.get("skill", {})
    print(f"  skill: {skill.get('status')}")
    if skill.get("path"):
        print(f"         {skill['path']}")

    if "mcp" in result:
        mcp = result["mcp"]
        print(f"  mcp: {mcp.get('status')}")
        if mcp.get("path"):
            print(f"       {mcp['path']}")

    if "bootstrap" in result:
        boot = result["bootstrap"]
        print(f"  bootstrap: {boot.get('status')}")
        if boot.get("paths"):
            for p in boot["paths"]:
                print(f"             {p}")

    hook = result.get("hook") or {}
    if hook:
        removed = hook.get("removed", 0)
        print(f"  hook: {hook.get('status')} ({removed} entr{'y' if removed == 1 else 'ies'} removed)")

    return 0 if result["status"] != "error" else 1


def _continuity_status_enum(disc: dict) -> str:
    """READY | PENDING_ATTACH | AMBIGUOUS | STALE | NO_THREAD.

    AMBIGUOUS comes first: more than one active WorkThread for the repo leaves
    ``continuity_available`` False too, and reporting that as NO_THREAD tells
    the user their threads are missing when the truth is they have a choice to
    make.  (The other AMBIGUOUS source, a pending attach, is checked below.)
    """
    if disc.get("status") == "ambiguous":
        return "AMBIGUOUS"
    if not disc.get("continuity_available"):
        return "NO_THREAD"
    pend = disc.get("pending_attach") or []
    if any(p.get("status") == "ambiguous" for p in pend):
        return "AMBIGUOUS"
    if pend:
        return "PENDING_ATTACH"
    lease = disc.get("lease_state") or {}
    if lease.get("held") and lease.get("expired"):
        return "STALE"
    return "READY"


def cmd_preview(args) -> int:
    """Read-only Handoff Preview for the three user questions.

    This is the CLI spelling of the API's ``continue_context`` op.  It compiles
    exactly the bundle ``continue`` would hand off, but deliberately performs
    none of ``continue``'s writes: no scan, no lease, no pending attach, no
    bundle file and no launch.  Ambiguity is surfaced rather than silently
    resolved, so a user can choose a WorkThread before committing to an act.
    """
    from .api import continue_context, thread_detail

    refs = None
    raw_refs = getattr(args, "from_sessions", None)
    if raw_refs:
        refs = [r.strip() for r in raw_refs.split(",") if r.strip()]
    out = continue_context(
        db=_db_path_arg(args),
        session_refs=refs,
        thread_id=getattr(args, "thread", None),
        repo=getattr(args, "repo", None),
        goal=getattr(args, "goal", None),
        budget=getattr(args, "budget", None),
        target=getattr(args, "to", None),
    )
    if not isinstance(out, dict) or out.get("error"):
        message = out.get("error") if isinstance(out, dict) else "preview failed"
        if args.json:
            _emit_json_error("PREVIEW_FAILED", message,
                             {"thread_requested": getattr(args, "thread", None)})
        else:
            print(message, file=sys.stderr)
        return 2

    # `continue_context` deliberately keeps its response shape stable: it
    # reports ambiguity and scope, not a second copy of thread metadata.  The
    # CLI preview needs that metadata to be a useful chooser, so read it from
    # the existing thread_detail op instead of changing the API contract.
    if getattr(args, "thread", None):
        detail = thread_detail(_db_path_arg(args), args.thread)
        if detail.get("thread"):
            out["selected_thread"] = detail["thread"]
            out.setdefault("members", detail.get("members", []))
            out.setdefault("lease", detail.get("lease"))

    out["read_only"] = True
    out["writes_if_committed"] = (
        "voyager continue will take a lease, write a bundle file, record a "
        "pending attach and (unless --no-launch is given) launch the target.")
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0

    print("READ ONLY Handoff Preview — no lease was taken, nothing was written or launched.")
    if out.get("repo_scope"):
        print("selection: " + str(out["repo_scope"].get("selection_reason", "")))
    if out.get("thread_ambiguous"):
        print("AMBIGUOUS: {0} active WorkThreads; the shown thread is only a "
              "default.".format(len(out.get("thread_candidates") or [])))
        for c in out.get("thread_candidates") or []:
            print("  {0}  {1}  {2}".format(c.get("id"), c.get("title"),
                                           c.get("goal") or ""))
        print("choose one with: voyager preview --thread <id>   (then continue --thread <id>)")
    chosen = out.get("thread") or out.get("selected_thread") or out.get("session") or {}
    if chosen:
        print("thread   : {0}".format(chosen.get("title") or chosen.get("id")))
        print("goal     : {0}".format(chosen.get("goal") or chosen.get("title") or "?"))
        print("repo     : {0}".format(chosen.get("repo_root") or chosen.get("repo") or "?"))
        print("target   : {0}".format(getattr(args, "to", None) or "default"))
    members = out.get("members") or []
    missing = [m for m in members if m.get("source_state") == "SOURCE_MISSING"]
    if missing:
        print("sources  : {0} retained session(s) are SOURCE_MISSING".format(len(missing)))
    print("budget   : {0} (est. {1} tokens)".format(
        out.get("budget"), out.get("estimated_tokens")))
    if out.get("dropped"):
        print("dropped  : {0}".format(", ".join(map(str, out["dropped"]))))
    if out.get("bundle"):
        print("\n" + out["bundle"])
    print("\n" + out["writes_if_committed"])
    return 0


def cmd_status(args) -> int:
    """Phase I: show the automatic-continuity state for the current repo."""
    import json as _json
    store = open_read(args.db)
    from .auto import discover_continuity
    user_typed = getattr(args, "repo", None)
    disc = discover_continuity(store, cwd=os.getcwd(),
                               repo=user_typed,
                               repo_strict=user_typed is None)
    enum = _continuity_status_enum(disc)
    if args.json:
        print(_json.dumps({**disc, "status": enum}, ensure_ascii=False,
                          indent=2, default=str))
        return 0
    t = disc.get("active_thread")
    if not t:
        if enum == "AMBIGUOUS":
            print("continuity: AMBIGUOUS — {0} active WorkThreads for this "
                  "repo; nothing was chosen".format(
                      len(disc.get("candidate_threads") or [])))
            for c in disc.get("candidate_threads") or []:
                print("  {0}  {1}".format(c["id"], (c["title"] or "")[:70]))
            print("  pick one: voyager continue --thread <id>")
            return 0
        print("continuity: NO_THREAD — no active WorkThread for this repo")
        print("  create one: voyager thread create --repo <path>")
        return 0
    print("continuity: {0}".format(enum))
    print("  thread : {0}  {1}".format(t["id"], (t["title"] or "")[:70]))
    print("  goal   : {0}".format(t.get("goal") or t.get("title") or "?"))
    print("  repo   : {0}".format(disc["repo_root"]))
    ls = disc.get("lease_state") or {}
    print("  lease  : {0}{1}".format(
        ls.get("holder") or "free",
        " (EXPIRED: " + ls.get("why", "") + ")" if ls.get("expired") else ""))
    for p in disc.get("pending_attach") or []:
        print("  pending: {0} continuation launched, awaiting session".format(
            p.get("provider")))
    print("  action : {0}".format(disc.get("recommended_action")))
    return 0


def cmd_stats(args) -> int:
    store = open_read(args.db)
    try:
        stats = store.stats()
    finally:
        store.close()
    if getattr(args, "storage", False):
        from .db_health import storage_diagnostics
        storage = storage_diagnostics(
            _db_path_arg(args),
            deep=bool(getattr(args, "deep", False)),
            budget_ms=int(getattr(args, "budget_ms", 1000)),
        )
        print(json.dumps({"stats": stats, "storage": storage},
                         ensure_ascii=False, indent=2, default=str))
        return 0
    print(json.dumps(stats, ensure_ascii=False, indent=2, default=str))
    return 0


def _run_launcher_prelaunch(args) -> int:
    """Wrapper for launcher prelaunch command."""
    from .launcher import main as launcher_main
    sys.exit(launcher_main(["prelaunch", f"--provider={args.provider}",
                           f"--cwd={args.cwd}"] + (["--json"] if args.json else [])))


def cmd_hook_grok_context(args) -> int:
    """Write Grok's continuation rule file before the launcher execs the CLI.

    Grok loads every ``*.md`` in ``$GROK_HOME/rules/`` into the system prompt at
    session start, before the first turn, which is the only verified way to get
    continuation context into an *interactive* Grok session. The launcher runs
    this first so the rule is on disk by the time Grok reads its rules.
    """
    from .integrations.grok_native import write_context_rules

    home = Path(args.home) if getattr(args, "home", None) else None
    store = open_read(args.db) if getattr(args, "db", None) else None
    try:
        result = write_context_rules(cwd=args.cwd, home=home, store=store)
    finally:
        if store is not None:
            store.close()

    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif not getattr(args, "quiet", False):
        status = result.get("status")
        if status == "written":
            print("Voyager: continuation context -> {0} ({1} chars, thread {2})"
                  .format(result["path"], result["chars"], result["thread"]))
        elif status == "ambiguous":
            print("Voyager: {0} active WorkThreads for this repo — no "
                  "continuation rule written (nothing was chosen)"
                  .format(len(result.get("candidates") or [])))
            if result.get("message"):
                print("  " + result["message"].replace("\n", "\n  "))
        elif status == "no_thread":
            print("Voyager: no active WorkThread for this repo; rules cleared")
        else:
            print("Voyager: could not write Grok rules: {0}"
                  .format(result.get("message", status)))
    return 0


def cmd_hook_grok_session_start(args) -> int:
    """Grok ``SessionStart`` hook body: record the pending attach.

    Grok passes ``GROK_SESSION_ID``/``GROK_WORKSPACE_ROOT`` in the environment,
    so the native id is known at startup and the later resolution is an identity
    match. Always exits 0: a hook must fail open.
    """
    from .integrations.grok_native import session_start

    home = Path(args.home) if getattr(args, "home", None) else None
    store = Store(args.db) if getattr(args, "db", None) else None
    try:
        result = session_start(
            session_id=getattr(args, "session_id", None),
            cwd=getattr(args, "cwd", None),
            home=home,
            store=store,
        )
    finally:
        if store is not None:
            store.close()
    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _watch_sleep(args, store) -> float:
    """Interval for the watch loop. Active thread leases pull it well under
    the D13 heartbeat expiry (120s) so holder leases never go stale between
    cycles, even with a slow scan in front of them."""
    interval = max(10, args.interval)
    if store.thread_lease_active_count() > 0:
        return min(interval, 30.0)
    return interval


def _watch_backoff(interval: float, failures: int) -> float:
    """Bounded exponential backoff for a failing watch loop."""
    base = max(10.0, float(interval))
    exponent = min(max(int(failures), 0), 6)
    return min(base * (2 ** exponent), 3600.0)


def cmd_watch(args) -> int:
    """Keep the index in sync automatically: scan on a fixed interval."""
    import time as _time
    from .watcher_lock import WatcherAlreadyRunning, WatcherLock
    store = Store(args.db)
    lock = WatcherLock(store.db_path)
    try:
        lock.acquire()
    except WatcherAlreadyRunning as e:
        store.close()
        print(f"watch already running: {e}", file=sys.stderr)
        return 1
    print(f"watching for agent session changes every {max(10, args.interval)}s "
          f"(Ctrl+C to stop)", flush=True)
    failures = 0
    try:
        while True:
            try:
                args.force = False
                before = store.stats()
                cmd_scan(args)
                after = store.stats()
                if after["sessions"] != before["sessions"]:
                    print(f"  ↳ {after['sessions'] - before['sessions']:+d} sessions")
                from .auto import continuity_cycle
                cyc = continuity_cycle(store, quiet=False)
                failures = 0
                _time.sleep(_watch_sleep(args, store))
            except Exception as e:
                failures += 1
                delay = _watch_backoff(args.interval, failures)
                print(f"  ! scan error: {e}; retrying in {delay:.0f}s",
                      file=sys.stderr)
                _time.sleep(delay)
    except KeyboardInterrupt:
        print("\nwatch stopped")
        return 0
    finally:
        lock.release()
        store.close()



def _continue_thread(store: Store, t, args) -> int:
    """Continue inside a WorkThread.

    The engine resumes the newest natively-resumable member when no `--to` is
    given (D7) and otherwise compiles the continuation bundle from the
    thread's members.  The banner is printed here because the engine is mute.
    """
    from .continuity import concrete_resume
    all_members = store.thread_members(t["id"])
    # O2: retained members (every source vanished) stay in the thread for
    # display and search, but continuity runs on the live ones only.
    members = store.live_thread_members(t["id"])
    retained = len(all_members) - len(members)
    if not members:
        message = ("thread " + t["id"] + " has no live member sessions"
                   + (" ({0} retained: every source vanished)".format(retained)
                      if retained else ""))
        if getattr(args, "json", False):
            _emit_json_error("NO_LIVE_MEMBERS", message,
                             {"thread_id": t["id"], "retained": retained})
        else:
            print(message, file=sys.stderr)
        store.close()
        return 1
    if not getattr(args, "json", False):
        print("thread {0}  [{1}]  {2} member(s){3}".format(
            t["id"], t["status"], len(members),
            ", {0} retained".format(retained) if retained else ""))
    target = getattr(args, "to", None)
    if not target:
        resumable = [m for m in members if concrete_resume(m)[0]]
        if resumable:
            target = max(resumable,
                         key=lambda x: x["updated_at"] or 0)["provider"]
        else:
            target = "claude"
            if not getattr(args, "json", False):
                print("no natively-resumable member — compiling continuation "
                      "bundle for claude (override with --to)")
    return _handoff_via_engine(store, args, "continue", thread=t, target=target)


def _print_thread_ambiguity(repo: str, resolved: dict) -> None:
    """Refuse to choose, and say exactly how to choose.

    Recency may suggest a default; it does not establish intent, so the
    commands that would act on one thread print every candidate and stop.
    """
    cands = resolved["candidates"]
    print("error: {0} active WorkThreads for this repo — refusing to guess "
          "which one you meant.".format(len(cands)), file=sys.stderr)
    print("repo: {0}".format(repo), file=sys.stderr)
    for c in cands:
        print("  {0}  {1}".format(c["id"], (c["title"] or "")[:70]),
              file=sys.stderr)
    if resolved.get("candidates_truncated"):
        print("  ... (truncated)", file=sys.stderr)
    print("Pick one explicitly: --thread <id>", file=sys.stderr)
    print("(The most recently active is {0}, but activity time is not a "
          "choice you made.)".format(cands[0]["id"]), file=sys.stderr)


def cmd_continue(args) -> int:
    """One command to pick work back up: native resume when possible,
    automatic cross-agent handoff otherwise.

    A thin adapter over continuity.handoff_thread(): WorkThread scope first
    (explicit --thread, else the newest active thread for this repo), then
    session scope (--from / one session / the newest session).
    """
    # R40 Phase F: resolve a natural-language phrase before touching the Store,
    # so a phrase that is not a continuation request has zero side effects.
    intent_text = getattr(args, "intent", None)
    if intent_text:
        from .intent import parse_intent
        parsed = parse_intent(intent_text)
        if parsed["intent"] == "none":
            message = ("not a continuation request ({0}): {1!r}".format(
                parsed["reason"], intent_text))
            if args.json:
                _emit_json_error("NOT_CONTINUATION", message,
                                 {"intent": parsed["intent"],
                                  "reason": parsed["reason"]})
            else:
                print("error: " + message, file=sys.stderr)
            return 2
        if parsed["intent"] == "switch":
            if not parsed["target"]:
                message = "switch intent did not name a target agent"
                if args.json:
                    _emit_json_error("BAD_ARGUMENT", message,
                                     {"intent": parsed["intent"]})
                else:
                    print("error: " + message, file=sys.stderr)
                return 2
            args.to = parsed["target"]
        if not args.json:
            print("intent: {0}{1}  ({2})".format(
                parsed["intent"],
                " -> " + parsed["target"] if parsed.get("target") else
                (" source=" + parsed["source_provider"]
                 if parsed.get("source_provider") else ""),
                intent_text))

    store = Store(args.db)
    # Phase 1b: the index is only as fresh as the last scan. R28 --plan is an
    # observation: it never scans to make the snapshot fresher.
    if not getattr(args, "plan", False):
        _ensure_fresh(args, store,
                      providers=[args.platform] if getattr(args, "platform", None) else None)

    # -- WorkThread scope --------------------------------------------------
    # Deterministic only: an explicit thread wins.  Otherwise the repo's active
    # threads are resolved by the shared resolver, and more than one is
    # AMBIGUOUS: this refuses rather than picking the newest, which is what
    # `voyager thread reopen` has always told users would happen.  Recency is
    # not evidence that the user chose that line of work.
    # Multi-signal auto-clustering is deliberately NOT implemented
    # (roadmap Deferred) — sessions are never silently swallowed.
    t = None
    if getattr(args, "thread", None):
        t = store.thread_get(args.thread)
        if not t:
            if args.json:
                _emit_json_error("THREAD_NOT_FOUND",
                                 "thread not found: " + args.thread,
                                 {"thread_requested": args.thread})
            else:
                print("thread not found: " + args.thread, file=sys.stderr)
                print("  run `voyager thread list` to see available WorkThreads",
                      file=sys.stderr)
            store.close()
            return 1
    elif not args.session and not getattr(args, "from_sessions", None):
        repo_ref = getattr(args, "repo", None)
        if repo_ref:
            repo = repo_ref
        else:
            repo = (git_info(os.getcwd()).get("repo_root")
                    or os.getcwd().replace("\\", "/"))
        resolved = resolve_work_thread(store, repo=repo,
                                       repo_strict=repo_ref is None)
        if resolved["status"] == "ambiguous":
            if args.json:
                _emit_json_error(
                    "AMBIGUOUS_THREAD",
                    "{0} active WorkThreads for this repo — refusing to guess".format(
                        len(resolved["candidates"])),
                    {"repo": repo,
                     "candidates": [c["id"] for c in resolved["candidates"]]})
            else:
                _print_thread_ambiguity(repo, resolved)
            store.close()
            return 2
        t = resolved["thread"]
        if t is not None and not args.json:
            print("active thread: {0}  ({1})".format(
                t["id"], (t["title"] or "")[:70]))
    if t is not None:
        return _continue_thread(store, t, args)

    # -- session scope -----------------------------------------------------
    from_sessions = getattr(args, "from_sessions", None)
    if from_sessions:
        refs = [s.strip() for s in from_sessions.split(",") if s.strip()]
        if not refs:
            if args.json:
                _emit_json_error("BAD_ARGUMENT",
                                 "--from requires at least one session id")
            else:
                print("error: --from requires at least one session id", file=sys.stderr)
            store.close()
            return 2
        rows = [_resolve(store, ref, json_mode=args.json) for ref in refs]
        target = getattr(args, "to", None)
        if not target:
            target = "claude"
            if not args.json:
                print("defaulting continuation target to 'claude' (override with --to)")
        return _handoff_via_engine(store, args, "continue",
                                   sessions=rows, target=target)

    if args.session:
        row = _resolve(store, args.session, json_mode=args.json)
    else:
        rows = store.sessions()
        if args.repo:
            rows = [r for r in rows if _repo_match(r, args.repo)]
        if args.platform:
            rows = [r for r in rows if r["provider"] == args.platform]
        rows = [r for r in rows if r["updated_at"]]
        if not rows:
            message = "no sessions to continue (run `voyager scan` first)"
            if args.json:
                _emit_json_error("NO_SESSIONS", message,
                                 {"repo": getattr(args, "repo", None)})
            else:
                print(message)
            store.close()
            return 1
        row = rows[0]
        if not args.json:
            print(f"latest session: [{row['provider']}] {(row['title'] or '')[:70]} "
                  f"({_short_ts(row['updated_at'])})")

    target = getattr(args, "to", None)
    if not target:
        from .continuity import concrete_resume
        if concrete_resume(row)[0]:
            target = row["provider"]        # native resume in place (D7)
        else:
            # native resume unsupported (e.g. ZCode): hand off instead
            target = "claude"
            if not args.json:
                print(f"native resume unsupported for '{row['provider']}' — "
                      f"falling back to cross-agent handoff")
    return _handoff_via_engine(store, args, "continue", source=row, target=target)


# ---------------------------------------------------------------------------
# Handoff rendering (P9)
#
# continuity.handoff_thread() owns every decision — source resolution, lease,
# native resume, the canonical context, the pending attach.  These helpers only
# choose words and exit codes, so `switch` / `continue` / `handoff` / `merge`
# cannot drift apart again: they are dialects of one engine, not four
# implementations.  `voyager_context` / `voyager_continue` (MCP) are the
# read-only *context* facet of the same evidence and deliberately do not come
# through here — they compile and return text without leasing or launching.
# ---------------------------------------------------------------------------

_DEFAULT_READY = "add --launch to start it now"

_HANDOFF_DIALECTS = {
    # `switch` launches by default, so its "not launching" lines explain what
    # to do next instead of repeating the generic hint.
    "switch": {
        "ready_resume": "native resume ready",
        "ready_transplant": "transplant ready",
        "ready_bundle": "switch ready (--no-launch); the target agent should read "
                        "the bundle, then `voyager thread attach {tid} <new-id>` "
                        "resolves the pending attach",
        "launched": "switch complete: after the target agent starts, run "
                    "`voyager thread attach {tid} <new-session-id>` to link the "
                    "continuation",
    },
    "continue": {"launched": ""},
    "merge": {"launched": ""},
    "handoff": {"launched": ""},
}


def _handoff_nouns(style: str) -> tuple:
    """(artifact, prompt, launch) nouns for the context shape actually used.

    Derived from the engine's *effective* style rather than from which command
    was typed: `continue` asks for a package but a multi-member source gets a
    Continuation Bundle, and the words have to follow the file, not the flag.
    """
    if style == "package":
        return "context package", "handoff prompt", "handoff"
    return "continuation bundle", "continuation prompt", "continuation"


def _wants_launch(kind: str, args) -> bool:
    """`switch` launches by default (`--no-launch` suppresses it); every other
    entry point is opt-in (`--launch`).  That asymmetry is deliberate and
    predates the convergence — it is kept, not silently normalised."""
    if kind == "switch":
        return not getattr(args, "no_launch", False)
    return bool(getattr(args, "launch", False))


def _handoff_launch(store: Store, res, lines: list) -> int:
    """Launch a handoff result's argv, releasing the WorkThread lease if the
    launch fails.

    A dangling live lease is worse than the failed launch itself: it blocks
    every later handoff of that thread until someone runs `thread unlock
    --steal`.  Centralised here so all four entry points share one policy
    (this block used to be copy-pasted three times inside `cmd_switch`).
    """
    tid, token = res.get("thread_id"), res.get("lease_token")

    def _release(reason: str) -> None:
        if tid and token:
            from .store import Store as _Store
            s = _Store(store.db_path)
            s.thread_lease_release(tid, token, reason=reason)
            s.close()

    try:
        argv = list(res["argv"])
        real_exe = res.get("launcher_executable")
        if real_exe and Path(real_exe).is_file():
            # e.g. Grok: bypass the Voyager shell wrapper that would rewrite the
            # global rules file before invoking the real binary.
            argv[0] = str(real_exe)
        rc = _launch(argv)
        if rc != 0:
            _release("launch-failed")
            lines.append("launch exited with code {0}; lease released".format(rc))
        return rc
    except KeyboardInterrupt:
        _release("launch-interrupted")
        lines.append("launch interrupted; lease released")
        return 130
    except OSError as e:
        _release("launch-failed")
        lines.append("launch failed ({0}); lease released".format(e))
        return 1


def _render_handoff(store: Store, res, args, kind: str) -> int:
    """Render a continuity.handoff_thread() result for a CLI entry point."""
    d = _HANDOFF_DIALECTS.get(kind, _HANDOFF_DIALECTS["continue"])
    lines: list = ["warning: {0}".format(w) for w in res.get("warnings", [])]
    if res.get("requested_context_mode") == "delta":
        lines.append("requested context mode: delta")
        lines.append("effective context mode: {0}".format(
            res.get("effective_context_mode") or "full"))
        if res.get("fallback_reason"):
            lines.append("delta unavailable: {0}".format(
                str(res["fallback_reason"]).replace("_", " ")))
    action = res["action"]

    if action in ("error", "invalid"):
        if lines:
            print("\n".join(lines))
        print("error: {0}".format(res.get("error")), file=sys.stderr)
        raise SystemExit(res.get("exit_code") or 2)
    if action == "refused":
        lines.append("refused: {0}".format(res.get("error")))
        print("\n".join(lines))
        return 1

    if res.get("budget_info"):
        info = res["budget_info"]
        lines.append("estimated tokens: ~{0}".format(info["estimated_tokens"])
                     + ("  (budget {0})".format(info["budget"])
                        if info["budget"] else ""))

    from .target_delivery import TARGET_PROFILES
    launchable = ", ".join(sorted(
        name for name, prof in TARGET_PROFILES.items() if prof.get("argv_style")))
    launch_now = _wants_launch(kind, args)
    tid = res.get("thread_id")
    noun, prompt, launch_noun = _handoff_nouns(res.get("style") or "")

    def _ready(key: str) -> str:
        return d.get(key) or _DEFAULT_READY

    if action == "native-resume":
        lines.append("$ {0}".format(" ".join(res["argv"])))
        if not launch_now:
            lines.append(_ready("ready_resume"))
            print("\n".join(lines))
            return 0
        rc = _handoff_launch(store, res, lines)
        print("\n".join(lines))
        return rc

    if action == "transcript":
        lines.append("transcript written: session id {0}".format(
            res.get("native_session_id", "unknown")))
        lines.append("$ {0}".format(" ".join(res["argv"])))
        if not launch_now:
            lines.append(_ready("ready_transplant"))
            print("\n".join(lines))
            return 0
        rc = _handoff_launch(store, res, lines)
        print("\n".join(lines))
        return rc

    # -- bundle (Continuation Bundle or handoff package) -------------------
    lines.append("{0}: {1} ({2} chars)".format(
        noun, res["context_path"], res["context_chars"]))

    if not res.get("target"):
        ref = (res.get("source_session") or "<session>").split(":")[-1][:16]
        lines.append("next: pick a target agent, e.g. `voyager {0} {1} --to "
                     "claude` (targets with direct launch: {2})".format(
                         kind, ref, launchable))
        print("\n".join(lines))
        return 0

    if not res.get("argv"):
        strategy = res.get("delivery_strategy") or "manual_bundle"
        channel = res.get("delivery_channel") or "manual"
        if res.get("context_prepared") and res.get("receiver_ready") and \
                channel in ("hook", "plugin"):
            lines.append("Delivery strategy: {0} (receiver ready)".format(strategy))
            lines.append("Open {0} and start a new session in the target project: "
                         "the Voyager {1} will inject this context automatically "
                         "and attach the new session to the WorkThread "
                         "(automatic injection; no session-id lookup needed).".format(
                             res["target"], channel))
            if _wants_launch(kind, args):
                lines.append("Note: '{0}' is a host-side {1} handoff; Voyager "
                             "does not pop open GUI windows automatically. "
                             "Launch is left to the user.".format(
                                 res["target"], channel))
            print("\n".join(lines))
            return 0
        lines.append("Delivery strategy: {0} (automatic receiver not ready)".format(
            strategy))
        if strategy in ("manual_bundle", "hook_requires_install",
                        "plugin_requires_install"):
            lines.append("Direct {0} launch is not supported for '{1}' "
                         "(automatic receiver not installed).".format(
                             launch_noun, res.get("target")))
        lines.append("Launch-capable / known targets: {0}.".format(launchable))
        if res.get("unsupported_reason"):
            lines.append("reason: {0}".format(res["unsupported_reason"]))
        lines.append("Context file is ready at {0} (it can be referenced in "
                     "{1}, or enable automatic delivery first).".format(
                         res["context_path"], res.get("target") or "the target"))
        print("\n".join(lines))
        return int(res.get("exit_code") or 1)

    lines.append("$ {0} \"<{1}>\"".format(res["argv"][0], prompt))
    if not launch_now:
        lines.append(_ready("ready_bundle").format(tid=tid))
        print("\n".join(lines))
        return 0
    rc = _handoff_launch(store, res, lines)
    if rc == 0 and d.get("launched"):
        lines.append(d["launched"].format(tid=tid))
    print("\n".join(lines))
    return rc


def _handoff_error_code(res: dict) -> str:
    if res.get("error_code"):
        return res["error_code"]
    message = str(res.get("error") or "").lower()
    if "leased to" in message:
        return "LEASE_HELD"
    if "budget" in message:
        return "BAD_ARGUMENT"
    if "cannot write bundle" in message or "cannot create bundle" in message:
        return "BUNDLE_WRITE_FAILED"
    if "thread not found" in message:
        return "THREAD_NOT_FOUND"
    if "session not found" in message:
        return "SESSION_NOT_FOUND"
    return "HANDOFF_FAILED"


def _planner_requested_action(args, kind: str) -> str:
    """Normalize the CLI's action intent without changing old flags."""
    strategy = getattr(args, "strategy", "auto") or "auto"
    if strategy != "auto":
        return strategy
    if getattr(args, "bundle", False) or kind == "handoff":
        return "bundle"
    if getattr(args, "mode", "bundle") == "transcript":
        return "transcript"
    return "auto"


def _planner_mode(args, strategy: str) -> str:
    if strategy == "transcript":
        return "transcript"
    if strategy in ("native-resume", "bundle"):
        return "bundle"
    return getattr(args, "mode", "bundle")


def _planner_force_bundle(args, kind: str, strategy: str) -> bool:
    return bool(getattr(args, "bundle", False)
                or strategy == "bundle"
                or (kind == "handoff" and strategy == "auto"))


def _planner_request(args, kind: str, **source):
    from .planner import PlanRequest

    target = source.get("target")
    thread = source.get("thread")
    if thread is None:
        thread_id = None
    else:
        try:
            thread_id = thread["id"]
        except (TypeError, IndexError, KeyError):
            thread_id = thread if isinstance(thread, str) else None

    strategy = getattr(args, "strategy", "auto") or "auto"
    requested = _planner_requested_action(args, kind)
    return PlanRequest(
        target_provider=target,
        thread_id=thread_id,
        requested_action=requested,
        requested_context_mode=("delta" if getattr(args, "delta", False) else "full"),
        preview=True,
        launch=_wants_launch(kind, args),
        steal=getattr(args, "steal", False),
        scan_scope=getattr(args, "platform", None),
        source=source.get("source"),
        sessions=tuple(source.get("sessions") or ()),
        mode=_planner_mode(args, strategy),
        force_bundle=_planner_force_bundle(args, kind, strategy),
        output=getattr(args, "output", None),
        budget=getattr(args, "budget", None),
    )


def _render_plan(plan, json_mode: bool = False) -> int:
    """Human or JSON rendering of a read-only SwitchPlan."""
    data = plan.as_dict()
    if json_mode:
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
        return 1 if data["effective_action"] == "refused" else 0
    lines = [
        "Plan",
        "----",
        "Thread:  {0}".format(data["thread_id"] or "(session scope)"),
        "Target:  {0}".format(data["target_provider"] or "(none)"),
        "Action:  {0}".format(data["effective_action"]),
        "Context: {0}".format(data["effective_context_mode"]),
        "Why:     {0}".format(data["reason_code"] or data["refusal_reason"] or "unknown"),
        "",
        "Before execution:",
        "  scan: {0}{1}".format(
            "yes" if data["scan_required"] else "no",
            " ({0})".format(data["scan_scope"]) if data["scan_scope"] else ""),
        "  lease: {0}".format("acquire" if data["lease_required"] else "none"),
        "  pending attach: {0}".format(
            "write" if data["pending_attach_would_be_written"] else "none"),
        # Preview side effects are all False by contract, so the "before
        # execution" lines read the predictions, not `side_effects`.
        "  bundle: {0}".format(
            "write" if data["effective_action"] == "bundle" else "none"),
        "  transcript: {0}".format(
            "write" if data["provider_write"] else "none"),
        "  provider write: {0}".format(
            "yes" if data["provider_write"] else "no"),
        # A preview never launches, so `side_effects.launch` is always False.
        # Report the execution path the plan selected instead; saying
        # `launch: no` here read as “execution will not launch”, which was the
        # old planner/execution truth mismatch in human-facing form.
        "  launch path: {0}".format(
            "supported" if data["launch_supported"] else "none"),
        "",
        "Preview is advisory; execution recomputes from current state.",
    ]
    if data["warnings"]:
        lines.append("")
        lines.append("Warnings:")
        for warning in data["warnings"]:
            lines.append("  {0}: {1}".format(warning["code"], warning["message"]))
    print("\n".join(lines))
    return 1 if data["effective_action"] == "refused" else 0


def _handoff_via_engine(store: Store, args, kind: str,
                        style: Optional[str] = None, *,
                        extra: Optional[dict] = None, **source) -> int:
    """Run the one engine and render it in this command's dialect.

    `source` carries the already-resolved entry point (`thread=`, `sessions=`,
    `source=`) plus `target=`; everything else is read off `args` so the four
    CLI commands cannot diverge in what they pass.

    `voyager handoff` is an *export*: it always compiles a package, because
    `--to` names the agent that will READ the package, not a session to
    resume.  `voyager resume` / `voyager continue` own native resume.  So
    `handoff` forces the bundle path even when the source provider happens to
    equal the target (which would otherwise hit the D7 shortcut).

    Style follows the *shape of the work*, which is also how the commands
    behaved before the convergence: a single session gets a Context Package
    (`handoff`, and `continue <session>`), while a WorkThread or a multi-session
    merge gets a Continuation Bundle (`switch`, `merge`).  Asking for
    `"package"` and handing the engine several members therefore degrades to
    the bundle, and the engine reports which one it actually used.
    """
    from .continuity import handoff_thread
    if style is None:
        style = "continuation" if kind in ("switch", "merge") else "package"
    source = dict(source)
    strategy = getattr(args, "strategy", "auto") or "auto"
    requested = _planner_requested_action(args, kind)
    mode = _planner_mode(args, strategy)
    force_bundle = _planner_force_bundle(args, kind, strategy)

    if getattr(args, "plan", False):
        from .planner import plan_continuation
        plan = plan_continuation(store, _planner_request(args, kind, **source))
        store.close()
        return _render_plan(plan, bool(getattr(args, "json", False)))

    res = handoff_thread(
        store=store,
        target=source.pop("target", None),
        goal=getattr(args, "goal", None),
        budget=getattr(args, "budget", None),
        mode=mode,
        steal=getattr(args, "steal", False),
        output=getattr(args, "output", None) or None,
        bundles_dir=getattr(args, "bundles_dir", None) or None,
        style=style,
        force_bundle=force_bundle,
        context_mode=("delta" if getattr(args, "delta", False) else "full"),
        requested_action=requested,
        export_only=(kind == "handoff"),
        will_launch=_wants_launch(kind, args),
        **source)
    if getattr(args, "json", False):
        # Machine-readable handoff: the engine already returns a dict, and the
        # compiled context is the whole point of the call, so include its text
        # rather than making a client re-open the file it just wrote.
        payload = dict(res)
        if extra:
            payload.update(extra)
        ctx_path = res.get("context_path") or res.get("bundle_path")
        if ctx_path:
            try:
                payload["context"] = Path(ctx_path).read_text(encoding="utf-8")
            except Exception:
                pass
        if res.get("action") in ("error", "invalid", "refused"):
            envelope = _json_error_payload(
                _handoff_error_code(res),
                res.get("error") or "handoff failed",
                {"action": res.get("action"),
                 "thread_id": res.get("thread_id"),
                 "target": res.get("target")})
            payload.update(envelope)
        store.close()
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        code = res.get("exit_code")
        if code is None and res.get("action") in ("error", "invalid", "refused"):
            code = 1
        return int(code) if code is not None else 0
    store.close()
    return _render_handoff(store, res, args, kind)


def cmd_switch(args) -> int:
    """Phase 6 / #7: one command to switch agent inside the active WorkThread.

    A thin adapter over continuity.handoff_thread(): scan → resolve the
    WorkThread → the unified engine → render. Returns 0 on success, non-zero
    on error/abort.
    """
    # R40 Phase F: a natural-language phrase may name the switch target
    # ("切换到 Codex").  Parse before touching the Store so a non-continuation
    # phrase has no side effects at all.
    intent_text = getattr(args, "intent", None)
    if intent_text:
        from .intent import parse_intent
        parsed = parse_intent(intent_text)
        if parsed["intent"] == "none":
            message = ("not a continuation request ({0}): {1!r}".format(
                parsed["reason"], intent_text))
            if getattr(args, "json", False):
                _emit_json_error("NOT_CONTINUATION", message,
                                 {"intent": parsed["intent"],
                                  "reason": parsed["reason"]})
            else:
                print("error: " + message, file=sys.stderr)
            return 2
        if parsed["intent"] != "switch" or not parsed["target"]:
            message = ("intent {0!r} does not name a switch target; "
                       "use `voyager continue --intent ...`".format(
                           parsed["intent"]))
            if getattr(args, "json", False):
                _emit_json_error("BAD_ARGUMENT", message,
                                 {"intent": parsed["intent"]})
            else:
                print("error: " + message, file=sys.stderr)
            return 2
        if args.agent and args.agent != parsed["target"]:
            message = ("conflicting targets: agent={0!r} intent={1!r}".format(
                args.agent, parsed["target"]))
            if getattr(args, "json", False):
                _emit_json_error("BAD_ARGUMENT", message,
                                 {"agent": args.agent,
                                  "intent_target": parsed["target"]})
            else:
                print("error: " + message, file=sys.stderr)
            return 2
        args.agent = parsed["target"]
        if not getattr(args, "json", False):
            print("intent: switch -> {0}  ({1})".format(
                args.agent, intent_text))
    if not args.agent:
        message = ("switch requires a target agent (claude, codex, grok, "
                   "antigravity, cursor, zcode, kiro, opencode, dsh, workbuddy) "
                   "or --intent")
        if getattr(args, "json", False):
            _emit_json_error("BAD_ARGUMENT", message)
        else:
            print("error: " + message, file=sys.stderr)
        return 2

    store = Store(args.db)
    if not getattr(args, "plan", False):
        _ensure_fresh(args, store)

    target = args.agent
    from .target_delivery import TARGET_PROFILES, is_known_target
    if not is_known_target(target):
        message = "switch target must be a known provider {0} (got '{1}')".format(
            sorted(TARGET_PROFILES), target)
        if getattr(args, "json", False):
            _emit_json_error("BAD_ARGUMENT", message, {"target": target})
        else:
            print("error: " + message, file=sys.stderr)
        store.close()
        return 2

    # -- resolve the WorkThread -------------------------------------------
    if getattr(args, "thread", None):
        t = store.thread_get(args.thread)
        if not t:
            if getattr(args, "json", False):
                _emit_json_error("THREAD_NOT_FOUND",
                                 "thread not found: " + args.thread,
                                 {"thread_requested": args.thread})
            else:
                print("thread not found: " + args.thread, file=sys.stderr)
                print("  run `voyager thread list` to see available WorkThreads",
                      file=sys.stderr)
            store.close()
            return 1
    else:
        repo_ref = getattr(args, "repo", None)
        from .adapters.base import git_info
        repo = repo_ref or (git_info(os.getcwd()).get("repo_root")
                            or os.getcwd().replace("\\", "/"))
        resolved = resolve_work_thread(store, repo=repo,
                                       repo_strict=repo_ref is None)
        if resolved["status"] == "no_thread":
            message = "no active WorkThread for this repo ({0}).".format(repo)
            if getattr(args, "json", False):
                _emit_json_error("NO_THREAD", message, {"repo": repo})
            else:
                print("error: " + message)
                print("Create one: voyager thread create --repo {0} --attach <ids>".format(repo))
                print("Or continue without switching: voyager continue")
            store.close()
            return 1
        if resolved["status"] == "ambiguous":
            # A handoff writes a package and takes a lease, so the wrong thread
            # is not a cosmetic mistake.  Refuse, and print every candidate.
            if getattr(args, "json", False):
                _emit_json_error(
                    "AMBIGUOUS_THREAD",
                    "{0} active WorkThreads for this repo — refusing to guess".format(
                        len(resolved["candidates"])),
                    {"repo": repo,
                     "candidates": [c["id"] for c in resolved["candidates"]]})
            else:
                _print_thread_ambiguity(repo, resolved)
            store.close()
            return 2
        # `t` used to be leaked from a comprehension here, so `voyager switch
        # <agent>` without --thread raised UnboundLocalError before that was
        # fixed.  Now the resolver is the only thing that picks.
        t = resolved["thread"]
        if not getattr(args, "json", False):
            print("active thread: {0}  ({1})".format(t["id"], (t["title"] or "")[:70]))

    return _handoff_via_engine(store, args, "switch", thread=t, target=target)



def _lease_age(lease) -> float:
    import time as _time
    return _time.time() - (lease["heartbeat_at"] or 0)


def cmd_brief(args) -> int:
    """Compact digest of what every agent has been doing recently —
    designed to be read by an agent in one shot."""
    import time as _time
    store = Store(args.db)
    cutoff = _time.time() - args.hours * 3600
    rows = [r for r in store.sessions() if (r["updated_at"] or 0) >= cutoff]
    if args.repo:
        rows = [r for r in rows if _repo_match(r, args.repo)]
    if not rows:
        print(f"no sessions updated in the last {args.hours}h")
        return 0
    print(f"agent activity, last {args.hours}h ({len(rows)} sessions, "
          f"newest first):\n")
    for r in sorted(rows, key=lambda x: x["updated_at"] or 0, reverse=True)[:args.limit]:
        # one-line "what is this session doing": last user message beats title
        last_user = ""
        for e in reversed(store.events(r["id"])):
            if e["kind"] == "user" and e["content"]:
                last_user = " ".join(e["content"].split())[:140]
                break
        line = last_user or (r["title"] or "")[:140]
        print(f"[{fmt_ts(r['updated_at'])}] {r['provider']:<7} {r['native_id'][:16]}")
        print(f"    {line}")
        print(f"    repo: {r['repo_root'] or r['cwd'] or '?'}"
              + (f"  branch:{r['git_branch']}" if r["git_branch"] else "")
              + f"  ({r['message_count']} msgs / {r['tool_count']} tools)\n")
    return 0


def cmd_handoff(args) -> int:
    """Export one session as a context package for another agent.

    A thin adapter over continuity.handoff_thread() with `style="package"`.
    When the session already belongs to a WorkThread the handoff now takes the
    single-writer lease and records the pending attach, so the target agent's
    new session is adopted by the next scan.  A WorkThread is never created
    implicitly — `voyager merge` is how you get one.
    """
    store = Store(args.db)
    if not getattr(args, "plan", False):
        _ensure_fresh(args, store,
                      providers=_scan_scope_for_sessions(store, [args.session]))
    row = _resolve(store, args.session)
    return _handoff_via_engine(store, args, "handoff",
                               source=row, target=getattr(args, "to", None))


def cmd_merge(args) -> int:
    """Synthesize multiple sessions into one Continuation Bundle + WorkThread."""
    store = Store(args.db)
    _ensure_fresh(args, store,
                  providers=_scan_scope_for_sessions(store, args.sessions))
    session_refs = args.sessions
    if not session_refs:
        print("error: at least one session id required", file=sys.stderr)
        store.close()
        return 2
    rows = [_resolve(store, ref, json_mode=args.json) for ref in session_refs]

    # The WorkThread comes first, so the engine can lease it and record the
    # pending attach: a merged handoff is then exactly as safe as a `switch`.
    # Q1-C2: --repo is an additive override for NEW threads only; the chosen
    # repo and any reuse warning are surfaced in both render paths.
    merge_info: dict = {}
    tid = _thread_from_merge(store, rows, args, info=merge_info)
    rc = _handoff_via_engine(store, args, "merge", thread=tid, sessions=rows,
                             target=getattr(args, "to", None), extra=merge_info)
    return rc


def _thread_from_merge(store: Store, rows: list, args, *, info: Optional[dict] = None) -> str:
    """Phase 2: a merge over N sessions yields (or updates) a WorkThread
    whose member set is exactly those N sessions.  Returns the thread id.

    Q1-C2 (ADR docs/audits/2026-11-q1-c2-explicit-repo.md): an explicit
    ``--repo`` overrides ``repo_root`` **only when a new thread is created**.
    Reusing an existing thread never rewrites its repo_root -- a differing
    explicit value is reported as a warning, not applied.  No command in this
    release changes an existing thread's repository.  No change to member set,
    `ord`, thread identity, Store schema or Bridge schema.  ``info`` is an
    optional out-dict used by the CLI renderers; it does not change the return
    contract.

    ``repo_source`` describes where the reported ``repo_root`` came from:
    ``explicit`` = a new thread used ``--repo``; ``derived`` = a new thread used
    the first usable session row (the old behaviour); ``existing`` = an already
    existing thread was reused and kept its stored root.  Path comparisons for
    the reuse warning use the project's strict :func:`same_repo` rule, so
    ``E:/repo/A``, ``E:\\repo\\A\\`` and ``e:/repo/a`` are the same repository.
    """
    sids = {r["id"] for r in rows}
    tid = store.thread_find_by_members(sids)
    derived_repo = next((r["repo_root"] or r["cwd"] for r in rows
                         if r["repo_root"] or r["cwd"]), None)
    explicit_repo = getattr(args, "repo", None)
    if isinstance(explicit_repo, str) and explicit_repo:
        # --repo is a repo root, not a substring filter like other commands'
        # --repo flags: expand `~` here rather than in the generic argv pass.
        explicit_repo = os.path.expanduser(explicit_repo)
    repo_root = derived_repo
    warning = None
    if tid:
        existing = store.thread_get(tid)
        action = "updated"
        # Reuse: never rewrite repo_root. A differing explicit value is a
        # warning only; changing an existing thread's repository is a separate
        # persisted-identity decision and is not available in this release.
        repo_root = existing["repo_root"] if existing else None
        if explicit_repo and existing and not same_repo(existing["repo_root"],
                                                         explicit_repo):
            warning = ("thread {0} kept repo_root={1!r}; --repo {2!r} was "
                       "ignored because the thread already exists; this merge "
                       "does not change an existing thread's repository").format(
                           tid, existing["repo_root"], explicit_repo)
        store.thread_touch(tid)
    else:
        if explicit_repo:
            repo_root = explicit_repo
        action = "created"
        tid = store.thread_create(repo_root=repo_root,
                                  title=getattr(args, "thread_title", None) or getattr(args, "goal", None)
                                  or "merge: " + " + ".join(
                                      "{0}:{1}".format(r["provider"], (r["native_id"] or "")[:10])
                                      for r in rows),
                                  goal=getattr(args, "goal", None))
    if info is not None:
        info.update({
            "thread_id": tid,
            "thread_action": action,
            "repo_root": repo_root,
            "repo_source": ("explicit" if (explicit_repo and action == "created")
                            else "existing" if action == "updated" else "derived"),
        })
        if warning:
            info["repo_warning"] = warning
    if warning and not getattr(args, "json", False):
        print("warning: " + warning, file=sys.stderr)
    # Attach in the order the caller listed the sessions, deduplicated.  `sids`
    # is a set, and iterating it here would hand `thread_sessions.ord` whatever
    # order the set happened to have -- which varies between processes, and now
    # that the bundle follows `ord` (D20) that would make the merged order and
    # its headline nondeterministic run to run.  An existing thread keeps the
    # ords it already has; attaching again is a no-op.
    seen: set = set()
    for r in rows:
        if r["id"] in seen:
            continue
        seen.add(r["id"])
        store.thread_attach(tid, r["id"])
    if not getattr(args, "json", False):
        print("Thread {0} {1}".format(tid, action))
        print("repo: " + (repo_root or "?"))
        print("members:")
        for r in rows:
            print("  {0} {1}".format(r["provider"], r["native_id"]))
    return tid


def _print_lease(store: Store, tid: str) -> None:
    """One human-readable line about a thread's writer lease (D13)."""
    import time as _time
    lease = store.thread_lease_get(tid)
    st = lease_state(lease)
    if not st["held"]:
        print("lease: free")
        return
    holder = "{0} pid={1}".format(lease["holder"], lease["pid"])
    if st["expired"]:
        print("lease: EXPIRED — {0} ({1})".format(holder, st["why"]))
        print("       clear it with: voyager thread unlock " + tid)
    else:
        print("lease: held by {0}, heartbeat {1:.0f}s ago".format(
            holder, _time.time() - (lease["heartbeat_at"] or 0)))


def cmd_project(args) -> int:
    """`voyager project`: project identity, relocation, default-thread switches.

    ``status`` is read-only.  ``confirm``/``bind`` are the user's say-so that a
    directory is a known project (the only thing that settles a cross-volume
    non-Git move).  ``continuity`` holds the experimental default project
    thread's authorization: off unless the user turns it on, globally once or
    per project, and per project it can be turned back off.
    """
    import json as _json
    from . import project_identity as pid

    action = args.project_cmd
    cwd = getattr(args, "cwd", None) or os.getcwd()
    sub = getattr(args, "continuity_cmd", None)
    read_only = action == "status" or (action == "continuity" and sub == "status")
    store = open_read(args.db) if read_only else Store(args.db)
    try:
        if action == "status":
            res = pid.resolve_project(store, cwd, allow_auto_alias=False,
                                      init_schema=False)
            defaults = []
            if res.get("project_id"):
                defaults = store.q(
                    "SELECT id, status, title FROM threads WHERE project_id=? "
                    "AND origin='project' ORDER BY created_at", (res["project_id"],))
            threads = store.q(
                "SELECT id, status, origin, title FROM threads WHERE project_id=? "
                "ORDER BY updated_at DESC", (res.get("project_id"),)) \
                if res.get("project_id") else []
            bound_aliases = []
            if res.get("project_id"):
                bound_aliases = [dict(a) for a in store.q(
                    "SELECT path, bound_thread_id FROM project_aliases "
                    "WHERE active=1 AND project_id=? ORDER BY path LIMIT 50",
                    (res["project_id"],))]
            out = {
                "cwd": cwd,
                "project": {k: res.get(k) for k in ("status", "project_id",
                                                      "match_kind", "reason",
                                                      "requires_confirmation",
                                                      "bound_thread_id")},
                "bound_aliases": bound_aliases,
                "candidates": res.get("candidate_project_ids") or [],
                "threads": [dict(t) for t in threads],
                "default_project_thread": [dict(d) for d in defaults],
                "continuity": {
                    "global": pid.global_auto_thread_enabled(store),
                    "project": pid.project_auto_thread_setting(store, res.get("project_id")),
                },
                "eligible": pid.default_thread_eligibility(
                    cwd, res.get("anchors") or {})[1],
            }
            if getattr(args, "json", False):
                print(_json.dumps(out, indent=2, ensure_ascii=False, default=str))
                return 0
            p = out["project"]
            print("project:   {0}".format(p["project_id"] or "(none)"))
            if p.get("bound_thread_id"):
                print("pinned thread: {0}".format(p["bound_thread_id"]))
            print("matched by:{0}{1}".format(
                " " + str(p["match_kind"]) if p["project_id"] else "",
                "  [" + str(p["reason"]) + "]" if p["reason"] else ""))
            if p["status"] == "needs_confirmation":
                print("candidates: {0}".format(", ".join(out["candidates"])))
                print("this looks like a moved project; confirm it with: "
                      "voyager project confirm --path \"{0}\" --project <id> "
                      "(or --thread <id>)".format(cwd))
            for t in out["threads"]:
                kind = "default project thread" if t["origin"] == "project" else "explicit"
                print("thread:    {0} [{1}] ({2}) {3}".format(
                    t["id"], t["status"], kind, (t["title"] or "")[:60]))
            c = out["continuity"]
            print("continuity: global {0}; project {1}; directory: {2}".format(
                "on" if c["global"] else "off",
                c["project"] or "follows global", out["eligible"]))
            if pid.explain_skipped_default_thread(out["eligible"])[1] == "bind_project_directory":
                # e.g. a Codex ChatGPT Project: its sessions run from a folder
                # inside .codex, not from the user's project folder.
                print("note: this is a provider's own state directory, so no default "
                      "project thread is made here. If a project's sessions run "
                      "from it, join it to that project once:\n"
                      "  voyager project bind --path \"{0}\" --project <project id>".format(cwd))
            return 0

        if action == "unbind":
            path = getattr(args, "path", None) or cwd
            try:
                res = pid.unbind_project_path(store, path)
            except ValueError as e:
                print("project unbind failed: {0}".format(e), file=sys.stderr)
                return 1
            print("project unbind: {0} ({1}, deactivated {2})".format(
                path, res["status"], res["deactivated"]))
            return 0

        if action in ("confirm", "bind"):
            path = getattr(args, "path", None) or cwd
            if action == "bind" and not (getattr(args, "thread", None) or getattr(args, "project", None)):
                print("project bind needs --thread or --project", file=sys.stderr)
                return 2
            try:
                if action == "bind":
                    res = pid.bind_project(
                        store, path, project_id=getattr(args, "project", None),
                        thread_id=getattr(args, "thread", None))
                else:
                    res = pid.confirm_relocation(
                        store, path, project_id_hint=getattr(args, "project", None),
                        thread_id=getattr(args, "thread", None))
            except ValueError as e:
                print("project {0} failed: {1}".format(action, e), file=sys.stderr)
                return 1
            extra = (" (pinned thread {0})".format(res["bound_thread_id"])
                     if res.get("bound_thread_id") else "")
            print("project {0}: {1} is now a location of {2}{3}".format(
                action, path, res["project_id"], extra))
            return 0

        if action == "continuity":
            if sub == "enable":
                res = pid.set_global_auto_thread(store, True)
                print("default project threads: ON (global)")
                print("a project with no explicit WorkThread gets one default "
                      "thread when an agent first starts in it; explicit "
                      "threads always take precedence")
            elif sub == "disable":
                pid.set_global_auto_thread(store, False)
                print("default project threads: OFF (global); existing default "
                      "threads stay (archive them with `voyager thread archive`)")
            elif sub == "on":
                res = pid.set_project_auto_thread(store, cwd, True)
                if res["status"] != "enabled":
                    print("could not enable: {0}".format(res.get("reason")), file=sys.stderr)
                    return 1
                print("project continuity ON for {0}; default thread {1}".format(
                    cwd, res["thread_id"]))
            elif sub == "off":
                res = pid.set_project_auto_thread(store, cwd, False)
                if res["status"] != "disabled":
                    print("could not disable: {0}".format(res.get("reason")),
                          file=sys.stderr)
                    return 1
                print("project continuity OFF for {0} (project {1}){2}".format(
                    cwd, res["project_id"],
                    "; archived default thread " + res["retired_thread"]
                    if res.get("retired_thread") else ""))
            else:  # status
                res = pid.resolve_project(store, cwd, allow_auto_alias=False,
                                          init_schema=False)
                setting = pid.project_auto_thread_setting(store, res.get("project_id"))
                print("global: {0}".format("on" if pid.global_auto_thread_enabled(store) else "off"))
                print("project: {0}".format(setting or "follows global"))
                return 0
            return 0

        print("unknown project action: {0}".format(action), file=sys.stderr)
        return 2
    finally:
        store.close()


def cmd_thread(args) -> int:
    action = args.thread_cmd
    # Read-only thread surfaces must honour the same guarantee as every other
    # read path: when the index is absent the caller gets an empty in-memory
    # store and nothing is written to disk (issue #35 -- `thread list` used to
    # create an empty index.db in a fresh home). Only the mutating subcommands
    # open the read-write constructor.
    read_only = action in ("list", "show", "activity", "summarize", "timeline",
                           "stale", "status")
    store = open_read(args.db) if read_only else Store(args.db)
    if action == "list":
        status = getattr(args, "status", "active")
        rows = store.thread_list(status)
        if not rows:
            print("no {0} threads".format(status))
            return 0
        for t in rows:
            origin = "  (default project thread)" if t["origin"] == "project" else ""
            print("{0}  [{1}]  members:{2}  repo: {3}{4}".format(
                t["id"], t["status"], t["members"], t["repo_root"] or "?", origin))
            print("    " + (t["title"] or "")[:100])
        return 0
    if action == "timeline":
        # O3: one canonical timeline (voyager/timeline.py).  This command is a
        # renderer, not a second aggregation.
        from .timeline import build_thread_timeline, render_text

        kinds = [k.strip() for k in (getattr(args, "kind", None) or "").split(",")
                 if k.strip()]
        if getattr(args, "retained_only", False):
            state = "retained"
        elif getattr(args, "live_only", False):
            state = "live"
        else:
            state = None
        tl = build_thread_timeline(
            store, args.thread, limit=getattr(args, "limit", None),
            kinds=kinds or None, provider=getattr(args, "provider", None),
            state=state)
        if getattr(args, "json", False):
            # the stable contract the UIs consume; they never parse the prose
            print(json.dumps(tl, indent=2, ensure_ascii=False, default=str))
            return 0 if "error" not in tl else 1
        if "error" in tl:
            print(tl["error"], file=sys.stderr)
            return 1
        print(render_text(tl, show_ids=True))
        return 0
    if action in ("activity", "summarize"):
        # One WorkThread, every agent that touched it.  A brief is a derivation
        # over the canonical thread -- never a concatenation of transcripts.
        from .thread_brief import activity, render, summarize

        t = store.thread_get(args.thread)
        if not t:
            print("thread not found: " + args.thread, file=sys.stderr)
            return 1
        tid = t["id"]
        if action == "activity":
            data = activity(store, tid, limit=getattr(args, "limit", 20))
            if getattr(args, "json", False):
                print(json.dumps(data, indent=2, ensure_ascii=False, default=str))
                return 0 if "error" not in data else 1
            print("WorkThread %s  %s" % (tid, data.get("title") or ""))
            print("providers: %s   members: %s"
                  % (", ".join(data.get("providers") or []) or "-",
                     data.get("member_count")))
            for c in data["contributions"]:
                print("  %-9s %-8s events=%-6d human=%-4d last=%s"
                      % (c["provider"], c["band"], c["events"], c["human_turns"],
                         int(c["last_ts"]) if c["last_ts"] else "-"))
                if c.get("last_line"):
                    print("      " + c["last_line"])
            return 0

        brief = summarize(store, tid, turns=getattr(args, "turns", 3))
        if getattr(args, "json", False):
            print(json.dumps(brief.to_dict(), indent=2, ensure_ascii=False,
                             default=str))
            return 0
        print(render(brief))
        return 0
    if action == "status":
        from . import checkpoint_state as cs
        t = store.thread_get(args.thread)
        if not t:
            if getattr(args, "json", False):
                _emit_json_error("THREAD_NOT_FOUND",
                                 "thread not found: " + args.thread)
            else:
                print("thread not found: " + args.thread, file=sys.stderr)
            return 1
        tid = t["id"]
        cid, state, meta = cs.latest_checkpoint_state(store, tid)
        runtime = cs.derive_runtime_state(store, tid)
        from .delta import latest_delta_context
        delta = latest_delta_context(store, tid)
        delta_info = {
            "available": delta["available"],
            "events": len(delta["events"]),
            "sessions": len({e.get("sid") for e in delta["events"] if e.get("sid")}),
            "fallback_reason": delta["fallback_reason"],
        }
        if getattr(args, "json", False):
            print(json.dumps({
                "thread": {"id": tid, "title": t["title"], "goal": t["goal"],
                           "status": t["status"]},
                "checkpoint": None if cid is None else {
                    "id": cid, "created_at": meta.get("created_at"),
                    "through": meta.get("through")},
                "state": state,
                "runtime": runtime,
                "delta_since_checkpoint": delta_info,
            }, indent=2, ensure_ascii=False, default=str))
            return 0
        status_text = cs.render_status(dict(t), state, meta, runtime)
        status_text += "\nDELTA SINCE CHECKPOINT\n"
        status_text += "  available: {0}\n".format(delta_info["available"])
        status_text += "  events: {0}\n".format(delta_info["events"])
        status_text += "  sessions: {0}\n".format(delta_info["sessions"])
        if delta_info["fallback_reason"]:
            status_text += "  fallback reason: {0}\n".format(
                delta_info["fallback_reason"])
        print(status_text)
        return 0
    if action == "show":
        t = store.thread_get(args.thread)
        if not t:
            print("thread not found: " + args.thread, file=sys.stderr)
            return 1
        args.thread = t["id"]          # resolve prefix to the real id
        members = store.thread_members(args.thread)
        print("Thread {0}  [{1}]".format(t["id"], t["status"]))
        print("repo: " + (t["repo_root"] or "?"))
        print("title: " + (t["title"] or "?"))
        if t["goal"]:
            print("goal: " + t["goal"])
        _print_lease(store, t["id"])
        pending = store.thread_pending_list(t["id"])
        for pend in pending:
            print("pending: {0} continuation launched, new session id unknown"
                  " ({1})".format(pend["provider"], pend["note"] or ""))
        print("members:")
        for m in members:
            print("  {0:<8} {1}  ({2} msgs)  {3}".format(
                m["provider"], m["native_id"], m["message_count"],
                (m["title"] or "")[:60]))
        return 0
    if action == "create":
        tid = store.thread_create(repo_root=getattr(args, "repo", None),
                                  title=getattr(args, "title", None),
                                  goal=getattr(args, "goal", None))
        attached = 0
        for ref in (getattr(args, "attach", None) or []):
            for part in ref.split(","):
                part = part.strip()
                if not part:
                    continue
                row, amb = store.session(part)
                if row is None:
                    print("  ! cannot attach '{0}': not found".format(part),
                          file=sys.stderr)
                    continue
                store.thread_attach(tid, row["id"])
                attached += 1
        if attached:
            t = store.thread_get(tid)
            _refresh_grok_rules_for(store, t["repo_root"] if t else None)
        print("Thread {0} created".format(tid))
        return 0
    if action == "attach":
        t = store.thread_get(args.thread)
        if not t:
            print("thread not found: " + args.thread, file=sys.stderr)
            return 1
        args.thread = t["id"]          # resolve prefix to the real id
        attached = skipped = 0
        for ref in (args.sessions or []):
            for part in ref.split(","):
                part = part.strip()
                if not part:
                    continue
                row, amb = store.session(part)
                if row is None:
                    print("  ! skip '{0}': not found".format(part), file=sys.stderr)
                    skipped += 1
                    continue
                if store.thread_attach(args.thread, row["id"]):
                    attached += 1
                    # a newly attached session resolves a pending continuation
                    store.thread_pending_clear(args.thread, row["provider"])
                else:
                    skipped += 1
        if attached:
            _refresh_grok_rules_for(store, t["repo_root"])
        print("attached {0} session(s)".format(attached)
              + (", {0} skipped/duplicate".format(skipped) if skipped else ""))
        return 0
    if action in ("reopen", "archive"):
        t = store.thread_get(args.thread)
        if not t:
            print("thread not found: " + args.thread, file=sys.stderr)
            return 1
        tid = t["id"]
        if action == "archive":
            store.thread_set_status(tid, "archived")
            print("thread {0} archived (sessions untouched)".format(tid))
            return 0
        # Reopening is an explicit act, and it can create the ambiguity the core
        # refuses to resolve on its own: two active WorkThreads for one repo.
        # Timestamps must never settle that, so say it out loud instead.
        repo = t["repo_root"]
        peers = []
        if repo:
            peers = [r for r in store.thread_list("active")
                     if r["id"] != tid and r["repo_root"] == repo]
        store.thread_set_status(tid, "active")
        print("thread {0} reopened".format(tid))
        if peers:
            print("WARNING: {0} other active WorkThread(s) for {1}: {2}".format(
                len(peers), repo, ", ".join(r["id"] for r in peers)))
            print("         automatic continuation will now report AMBIGUOUS and")
            print("         refuse to choose; close one, or pick explicitly with")
            print("         `voyager continue --thread <id>`.")
        return 0
    if action == "stale":
        import time as _time
        days = float(getattr(args, "days", 14) or 14)
        cutoff = _time.time() - days * 86400
        rows = []
        for r in store.thread_list("active"):
            last = r["updated_at"] or r["created_at"] or 0
            if last < cutoff:
                rows.append({"id": r["id"], "title": r["title"],
                             "repo_root": r["repo_root"],
                             "last_activity": last,
                             "age_days": round((_time.time() - last) / 86400, 1),
                             "members": r["members"]})
        if getattr(args, "json", False):
            print(json.dumps({"days": days, "stale": rows}, indent=2,
                             ensure_ascii=False, default=str))
            return 0
        if not rows:
            print("no active thread is stale (> {0:g} days idle)".format(days))
            return 0
        for r in rows:
            print("{0}  idle {1:g}d  members:{2}  {3}".format(
                r["id"], r["age_days"], r["members"], r["title"] or ""))
            print("    repo: {0}".format(r["repo_root"] or "?"))
        print("")
        print("A stale thread is still active: close or archive it explicitly.")
        return 0
    if action == "close":
        t = store.thread_get(args.thread)
        if not t:
            print("thread not found: " + args.thread, file=sys.stderr)
            return 1
        store.thread_set_status(t["id"], "closed")
        print("thread {0} closed (sessions untouched)".format(args.thread))
        return 0
    if action == "unlock":
        import time as _time
        t = store.thread_get(args.thread)
        if not t:
            print("thread not found: " + args.thread, file=sys.stderr)
            return 1
        lease = store.thread_lease_get(t["id"])
        if lease is None:
            print("thread {0} holds no lease".format(t["id"]))
            return 0
        st = lease_state(lease)
        holder = "{0} pid={1}".format(lease["holder"], lease["pid"])
        if st["expired"]:
            store.thread_lease_release(t["id"], lease["lease_token"],
                                       reason="expired")
            print("cleared EXPIRED lease on {0} (was {1}, {2})".format(
                t["id"], holder, st["why"]))
            return 0
        if not getattr(args, "steal", False):
            print("thread {0} is leased to {1}, heartbeat {2:.0f}s ago".format(
                t["id"], holder, _time.time() - (lease["heartbeat_at"] or 0)))
            print("refusing to unlock a live lease (D13); "
                  "pass --steal to take it (logged)")
            return 1
        if store.thread_lease_release(t["id"], lease["lease_token"],
                                      reason="steal"):
            print("stole lease on {0} from {1} (logged to {2})".format(
                t["id"], holder, store.db_path.parent / "leases.log"))
        else:
            print("lease vanished while unlocking", file=sys.stderr)
        return 0
    print("unknown thread action: " + action, file=sys.stderr)
    return 1


def cmd_checkpoint(args) -> int:
    """WorkThread checkpoint management commands."""
    from .checkpoint import (
        init_checkpoint_schema, init_checkpoint_schema_for_read,
        checkpoint_create, checkpoint_list,
        checkpoint_get, checkpoint_update, checkpoint_export, checkpoint_import,
        get_latest_checkpoint, checkpoint_summary,
    )
    from . import checkpoint_state as cs

    action = args.checkpoint_cmd
    # Read paths honour the same guarantee as every other read (issue #42,
    # the same class as #35): no index file -> an in-memory store whose
    # checkpoint schema is created in memory only, so nothing lands on disk;
    # a file-backed db is read as it is, and one predating checkpoints
    # degrades to the empty answer instead of being migrated by a read.
    # Mutating subcommands keep the read-write constructor and the real
    # schema initialisation.
    read_only = action in ("list", "show", "export")
    store = open_read(args.db) if read_only else Store(args.db)
    if read_only:
        init_checkpoint_schema_for_read(store)
    else:
        init_checkpoint_schema(store)

    # Explicit positional/flag thread first, then cwd auto-detection.
    thread_id = (getattr(args, "thread", None)
                 or getattr(args, "thread_flag", None))
    if thread_id is not None and store.thread_get(thread_id) is None:
        if getattr(args, "json", False):
            _emit_json_error("THREAD_NOT_FOUND",
                             "thread not found: " + thread_id)
        else:
            print("thread not found: " + thread_id, file=sys.stderr)
        return 1

    # If no thread specified, try to detect from current continuity state
    if not thread_id:
        from .auto import discover_continuity
        disc = discover_continuity(store, cwd=os.getcwd(), repo_strict=True)
        thread = disc.get("active_thread")
        if thread:
            thread_id = thread["id"]
            print(f"auto-detected thread: {thread_id}")

    if action == "create":
        if not thread_id:
            if getattr(args, "json", False):
                _emit_json_error("THREAD_NOT_FOUND",
                                 "need WORKING DIRECTORY or --thread flag")
            else:
                print("error: need WORKING DIRECTORY or --thread flag",
                      file=sys.stderr)
            return 1
        try:
            state = cs.build_current_state(
                store, thread_id,
                goal=getattr(args, "goal", None),
                decisions=getattr(args, "decision", None) or (),
                constraints=getattr(args, "constraint", None) or (),
                todo=getattr(args, "todo", None) or (),
                blockers=getattr(args, "blocker", None) or (),
                notes=getattr(args, "note", None) or (),
            )
        except cs.StateTooLargeError as e:
            if getattr(args, "json", False):
                _emit_json_error("STATE_TOO_LARGE", str(e))
            else:
                print("error: " + str(e), file=sys.stderr)
            return 1
        except ValueError as e:
            code = ("THREAD_NOT_FOUND" if str(e).startswith("thread_not_found")
                    else "INVALID_CHECKPOINT_STATE")
            if getattr(args, "json", False):
                _emit_json_error(code, str(e))
            else:
                print("error: " + str(e), file=sys.stderr)
            return 1
        tid = store.thread_get(thread_id)["id"]
        from .delta import build_frontier
        frontier = build_frontier(store, tid)
        cid = checkpoint_create(
            store,
            thread_id=tid,
            goal=state.get("goal") or "",
            phase=getattr(args, "phase", "analysis"),
            state=state,
            through_ts=state.get("through_ts"),
            frontier=frontier,
        )
        if getattr(args, "json", False):
            print(json.dumps({
                "ok": True, "checkpoint_id": cid, "thread_id": tid,
                "created_at": state.get("through_ts"),
                "through": state.get("through_ts"), "state": state,
                "frontier": frontier,
            }, indent=2, ensure_ascii=False, default=str))
        else:
            print("checkpoint created:", cid)
        return 0

    if action == "list":
        checkpoints = checkpoint_list(store, thread_id=thread_id,
                                     phase=getattr(args, "phase", None),
                                     limit=getattr(args, "limit", 10))
        if not checkpoints:
            print("no checkpoints found")
            return 0
        for cid, ckpt in checkpoints[:getattr(args, "limit", 10)]:
            lines = checkpoint_summary(ckpt).split("\n")
            print(f"\n[{cid}]")
            for line in lines[:3]:  # First few lines only
                print(f"  {line}")
        return 0

    if action == "show":
        checkpoint = checkpoint_get(store, args.checkpoint)
        if not checkpoint:
            print("checkpoint not found:", args.checkpoint, file=sys.stderr)
            return 1
        print(checkpoint_summary(checkpoint))
        return 0

    if action == "update":
        if not thread_id:
            print("error: need WORKING DIRECTORY or --checkpoint ID", file=sys.stderr)
            return 1

        # Get latest checkpoint if not specified
        checkpoint_id = getattr(args, "checkpoint", None)
        if not checkpoint_id:
            ckpts = checkpoint_list(store, thread_id=thread_id, limit=1)
            if not ckpts:
                print("no checkpoints to update", file=sys.stderr)
                return 1
            checkpoint_id = ckpts[0][0]

        cid = checkpoint_update(
            store,
            checkpoint_id,
            add_blocker=getattr(args, "add_blocker", None),
            severity=getattr(args, "severity", "medium"),
            add_decision={
                "topic": getattr(args, "add_decision_topic", ""),
                "rationale": getattr(args, "decision_rationale", ""),
            } if getattr(args, "add_decision_topic", None) else None,
            add_next_action=getattr(args, "add_next_action", None),
            record_git_state=getattr(args, "record_git", False),
        )
        print("checkpoint updated:", cid)
        return 0

    if action == "export":
        success = checkpoint_export(store, args.checkpoint, Path(args.output))
        if not success:
            print("failed to export checkpoint:", args.checkpoint, file=sys.stderr)
            return 1
        print("exported:", args.output)
        return 0

    if action == "restore":
        # For now, just show what would be restored
        checkpoint = checkpoint_get(store, args.checkpoint)
        if not checkpoint:
            print("checkpoint not found:", args.checkpoint, file=sys.stderr)
            return 1
        print(f"would restore from checkpoint: {args.checkpoint}")
        print(checkpoint_summary(checkpoint))
        if not getattr(args, "merge", False):
            print("\nnote: restore replaces current WorkThread goal/phase with checkpoint state")
        else:
            print("\nnote: restore merges checkpoint data with current state")
        return 0

    print("unknown checkpoint action:", action, file=sys.stderr)
    return 1


# NOTE (P9): `_merge_and_handoff` and `_handoff_from_row` used to live here.
# Both were a second, weaker implementation of the handoff pipeline — no
# lease, no pending attach, no D7 native-resume priority, and their own
# budget/launch/error handling — so `continue --thread T --to X` behaved
# differently from `switch T --to X` on the same thread.  They are gone:
# continuity.handoff_thread() is now the single engine, and `_render_handoff`
# is the only place that turns its result into words.



# ---------------------------------------------------------------------------

_CHECKPOINT_SUBCOMMANDS = {
    "create", "list", "show", "update", "export", "restore",
}


def _normalise_thread_checkpoint_argv(argv):
    """Rewrite ``thread checkpoint <thread>`` to the legacy create grammar.

    The existing checkpoint parser keeps its required subcommand so all six
    documented forms stay unambiguous. This narrow rewrite only fires when the
    token after ``checkpoint`` is neither an option nor a known subcommand.
    """
    if argv is None:
        argv = sys.argv[1:]
    args = list(argv)
    for i, token in enumerate(args[:-2]):
        if token != "thread" or args[i + 1] != "checkpoint":
            continue
        candidate = args[i + 2]
        if candidate.startswith("-") or candidate in _CHECKPOINT_SUBCOMMANDS:
            return args
        return (args[:i + 2] + ["create", "--thread", candidate]
                + args[i + 3:])
    return args


def build_parser() -> argparse.ArgumentParser:
    """The CLI grammar, on its own so a document can be checked against it.

    Every `voyager ...` command shown in the README or the Skill has to be
    accepted by this parser; `tests/test_r301_docs_truth.py` runs them through
    it. A command that reads well and exits 2 is a documentation defect.
    """
    p = argparse.ArgumentParser(
        prog="voyager",
        description="Unified local session manager for AI coding agents",
    )
    # Static help: parsing `--help` / `--version` must not validate (or create)
    # a data path. The effective path is reported by `voyager stats --storage`.
    p.add_argument("--db", help="index db path (default ~/.voyager/index.db)")
    # `--version` has to answer without touching the index: it is the first
    # thing anyone runs after installing, and it must work before `voyager scan`
    # has ever created a database.  argparse's `version` action exits 0 on its
    # own, before any Store is opened.
    p.add_argument("--version", action="version",
                   version="%(prog)s {0}".format(get_version()))
    # `--db` is accepted on either side of the subcommand: `voyager --db X stats`
    # and `voyager stats --db X` both work. The subparser copy needs
    # default=SUPPRESS, otherwise argparse's sub-namespace would overwrite a
    # value given before the subcommand with its own default (None) — which
    # silently redirects the whole command to ~/.voyager/index.db.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    # Not `required=True`: a bare `voyager` is the most likely first command a
    # new user types, and answering it with an argparse error plus the full
    # 30-command usage dump is a poor introduction.  The no-subcommand case is
    # handled in `main` with a short landing; every other parsing behaviour
    # (unknown subcommand, bad flag) is unchanged.
    sub = p.add_subparsers(dest="cmd")

    sp = sub.add_parser("scan", help="discover and index agent sessions",
                        parents=[common])
    sp.add_argument("--platform",
                    help="comma list: codex, claude, grok, zcode, cursor, kiro, "
                         "antigravity, opencode, workbuddy, dsh")
    sp.add_argument("--force", action="store_true", help="re-parse even if unchanged")
    sp.set_defaults(func=cmd_scan)

    # provenance: structural origin of each event (who really produced it).
    # Read-only by default; `enrich` only ever fills NULLs and only on --apply.
    sp = sub.add_parser(
        "evidence",
        help="verify a bundle's Evidence Reference",
        # The five outcomes and their exit codes are the contract a script
        # branches on, so they belong in --help and not only in the README.
        # tests/test_evidence_help.py compares this text with
        # evidence.EXIT_CODES, so the two cannot drift.
        description=(
            "Check whether an Evidence Reference still lands on the event it "
            "cites.\n"
            "\n"
            "Outcomes (exit code):\n"
            "  MATCH (0)              the event at that position is the one cited\n"
            "  MISMATCH (1)           something else is there now\n"
            "  NOT_FOUND (2)          no event at that position\n"
            "  UNVERIFIABLE (3)       no digest given; only the position was checked\n"
            "  INVALID_REFERENCE (4)  the reference itself is malformed\n"
            "\n"
            "MATCH means the reference is consistent. It does not mean the claim "
            "is true: the fingerprint is 8 hex characters, not a signature, and "
            "the source check compares mtime and size rather than bytes."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sp.add_argument("action", nargs="?", default="verify",
                    choices=["verify"],
                    help="what to do with the reference")
    sp.add_argument("session_id",
                    help="session the reference was taken from")
    sp.add_argument("seq",
                    help="event sequence number cited by the reference")
    sp.add_argument("digest", nargs="?", default=None,
                    help="the 8 hex characters the reference cited")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_evidence)

    sp = sub.add_parser("provenance",
                        help="inspect or fill per-event provenance (origin)")
    sp.add_argument("action", nargs="?", default="coverage",
                    choices=["coverage", "enrich"])
    sp.add_argument("--apply", action="store_true",
                    help="write the enrichment (default is a dry run)")
    sp.add_argument("--provider", default=None,
                    help="comma-separated provider filter")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_provenance)

    sp = sub.add_parser("list", help="list sessions", parents=[common])
    sp.add_argument("--platform")
    sp.add_argument("--repo", help="filter by repo/cwd substring")
    sp.add_argument("--since", type=float, help="only sessions updated in last N days")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_list)

    sp = sub.add_parser("show", help="show one session's timeline", parents=[common])
    sp.add_argument("session")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_show)

    sp = sub.add_parser("search", help="full-text search across all sessions",
                        parents=[common])
    sp.add_argument("query")
    sp.add_argument("--limit", type=int, default=50)
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--provider", help="comma list: codex,claude,grok,...")
    sp.add_argument("--repo", help="substring of the session's repo/cwd")
    sp.add_argument("--since", help="2026-09-30, 2026-09-30T12:00, or 7d")
    sp.add_argument("--until", help="same forms as --since")
    sp.add_argument("--kind", help="comma list: user,assistant,tool_call,...")
    sp.add_argument("--tool", help="substring of the tool name")
    sp.add_argument("--file", help="substring of a touched file path")
    sp.add_argument("--origin", help="comma list: human,provider_bootstrap,...")
    sp.add_argument("--human-only", dest="human_only", action="store_true",
                    help="only turns a human actually wrote")
    sp.add_argument("--thread", help="only sessions attached to this WorkThread id")
    sp.set_defaults(func=cmd_search)

    sp = sub.add_parser("repo", help="timeline of all agent sessions for a repo",
                        parents=[common])
    sp.add_argument("repo", help="repo root / remote / cwd substring")
    sp.set_defaults(func=cmd_repo)

    sp = sub.add_parser("export", help="export a session", parents=[common])
    sp.add_argument("session")
    sp.add_argument("--format", choices=["md", "json"], default="md")
    sp.add_argument("--output", "-o")
    sp.set_defaults(func=cmd_export)

    sp = sub.add_parser("resume", help="resume a session in its native agent",
                        parents=[common])
    sp.add_argument("session")
    sp.add_argument("--print", action="store_true", help="print command instead of running")
    sp.set_defaults(func=cmd_resume)

    sp = sub.add_parser("files", help="list files touched by a session",
                        parents=[common])
    sp.add_argument("session")
    sp.set_defaults(func=cmd_files)

    sp = sub.add_parser("diff", help="rebuild file diffs (Claude file-history)",
                        parents=[common])
    sp.add_argument("session")
    sp.add_argument("--file", help="filter by path substring")
    sp.set_defaults(func=cmd_diff)

    sp = sub.add_parser("handoff", parents=[common],
                        help="export a session as a context package for another agent")
    sp.add_argument("session")
    sp.add_argument("--to", help="target agent (claude, codex, grok)")
    sp.add_argument("--goal", help="rank the evidence against this goal")
    sp.add_argument("--output", "-o", help="package file path (default ~/.voyager/bundles/...)")
    sp.add_argument("--bundles-dir",
                    help="directory for the default output instead of "
                         "~/.voyager/bundles/ (an explicit --output wins)")
    sp.add_argument("--budget", help="context budget: compact|balanced|full|auto|Nk|<int>")
    sp.add_argument("--delta", action="store_true",
                    help="use checkpoint-based incremental context (falls back to full if unavailable)")
    sp.add_argument("--strategy", choices=["auto", "native-resume", "transcript", "bundle"],
                    default="auto", help="planner action intent (default: auto)")
    sp.add_argument("--plan", action="store_true",
                    help="read-only preview of the planner decision; no scan/write/launch")
    sp.add_argument("--json", action="store_true",
                    help="machine-readable result, including the compiled context")
    sp.add_argument("--launch", action="store_true", help="launch the target agent with the package")
    sp.set_defaults(func=cmd_handoff)

    sp = sub.add_parser("merge", parents=[common],
                        help="synthesize multiple sessions into a continuation bundle")
    sp.add_argument("sessions", nargs="+", help="session ids/prefixes to merge")
    sp.add_argument("--repo",
                    help="explicit repo_root for a NEW WorkThread (ignored with a "
                         "warning when reusing an existing thread; no Store/Bridge schema change)")
    sp.add_argument("--thread-title")
    sp.add_argument("--goal", help="explicit primary goal for the next agent")
    sp.add_argument("--to", help="target agent (claude, codex, grok)")
    sp.add_argument("--output", "-o", help="bundle file path (default ~/.voyager/bundles/...)")
    sp.add_argument("--bundles-dir",
                    help="directory for the default output instead of "
                         "~/.voyager/bundles/ (an explicit --output wins)")
    sp.add_argument("--launch", action="store_true", help="launch the target agent with the bundle")
    sp.add_argument("--budget", help="context budget: compact|balanced|full|auto|Nk|<int>")
    sp.add_argument("--json", action="store_true",
                    help="machine-readable result, including the compiled context")
    sp.set_defaults(func=cmd_merge)

    sp = sub.add_parser("watch", help="keep the index in sync automatically",
                        parents=[common])
    sp.add_argument("--interval", type=int, default=300, help="seconds between scans (default 300)")
    sp.add_argument("--platform", help="limit to these providers (comma list)")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(func=cmd_watch)

    sp = sub.add_parser("switch", parents=[common],
                        help="switch the active WorkThread to another agent (Phase 6)")
    sp.add_argument("agent", nargs="?",
                    help="target agent (claude|codex|grok)")
    sp.add_argument("--intent", metavar="TEXT",
                    help="natural-language switch request, e.g. "
                         "'切换到 Codex' (parsed deterministically; a phrase "
                         "that is not a continuation request is refused)")
    sp.add_argument("--thread", help="explicit WorkThread id/prefix")
    sp.add_argument("--repo", help="resolve the thread by repo")
    sp.add_argument("--goal", help="primary goal for the continuation bundle")
    sp.add_argument("--budget", help="context budget: compact|balanced|full|auto|Nk|<int>")
    sp.add_argument("--delta", action="store_true",
                    help="use checkpoint-based incremental context (falls back to full if unavailable)")
    sp.add_argument("--bundle", action="store_true",
                    help="force a continuation bundle even for same-provider members")
    sp.add_argument("--steal", action="store_true",
                    help="take over a LIVE lease held by another provider (logged)")
    sp.add_argument("--mode", choices=["bundle", "transcript"], default="bundle",
                    help="continuation mode: bundle (default) or opt-in "
                         "transcript transplant (codex/grok only, writes a NEW "
                         "native session id under the lease)")
    sp.add_argument("--no-launch", action="store_true",
                    help="print what would be launched instead of launching")
    sp.add_argument("--strategy", choices=["auto", "native-resume", "transcript", "bundle"],
                    default="auto", help="planner action intent (default: auto)")
    sp.add_argument("--plan", action="store_true",
                    help="read-only preview of the planner decision; no scan/write/launch")
    sp.add_argument("--json", action="store_true",
                    help="machine-readable result, including the compiled context")
    sp.add_argument("--output", "-o",
                    help="bundle file path (when compiling a continuation)")
    sp.add_argument("--bundles-dir",
                    help="directory for the default bundle instead of "
                         "~/.voyager/bundles/ (an explicit --output wins)")
    sp.set_defaults(func=cmd_switch)

    prj_sp = sub.add_parser(
        "project", help="Project Identity: status / confirm / bind / continuity")
    prj_sub = prj_sp.add_subparsers(dest="project_cmd")
    prj_p = prj_sub.add_parser(
        "status", parents=[common],
        help="which project this directory is, and its threads")
    prj_p.add_argument("--cwd", help="directory to inspect (default: current directory)")
    prj_p.add_argument("--json", action="store_true")
    for prj_name, prj_help in (
            ("confirm", "confirm that a directory continues a known project "
                        "(the only thing that settles a cross-volume non-Git move)"),
            ("bind", "bind a directory to a WorkThread or a project"),
            ("unbind", "unbind a directory from its project/thread (keeps history)")):
        prj_p = prj_sub.add_parser(prj_name, parents=[common], help=prj_help)
        prj_p.add_argument("--path", help="directory (default: current directory)")
        prj_p.add_argument("--thread", help="WorkThread the directory belongs to")
        prj_p.add_argument("--project", help="project id")
    prj_p = prj_sub.add_parser(
        "continuity",
        help="default project thread (experimental, off by default): a project "
             "with no explicit WorkThread gets one when an agent first starts "
             "in it; explicit threads always take precedence", parents=[common])
    prj_csub = prj_p.add_subparsers(dest="continuity_cmd")
    prj_csub.add_parser("enable", parents=[common],
                        help="turn on globally (one-time authorization)")
    prj_csub.add_parser("disable", parents=[common],
                        help="turn off globally (existing default threads stay)")
    prj_c = prj_csub.add_parser("status", parents=[common],
                               help="show the global and the project setting")
    prj_c.add_argument("--cwd", help="project directory (default: current directory)")
    for prj_name, prj_help in (
            ("on", "turn on for this project and make sure its default thread exists"),
            ("off", "turn off for this project and archive its default thread")):
        prj_c = prj_csub.add_parser(prj_name, parents=[common], help=prj_help)
        prj_c.add_argument("--cwd", help="project directory (default: current directory)")
    prj_sp.set_defaults(func=cmd_project)

    sp = sub.add_parser("thread", help="WorkThread: list/show/create/attach/close/unlock")
    tsub = sp.add_subparsers(dest="thread_cmd", required=True)
    tsp = tsub.add_parser("list", parents=[common], help="list active threads")
    tsp.add_argument("--status", default="active")
    tsp.set_defaults(func=cmd_thread)
    tsp = tsub.add_parser("activity", parents=[common],
                          help="per-agent contribution to a WorkThread")
    tsp.add_argument("thread")
    tsp.add_argument("--limit", type=int, default=20)
    tsp.add_argument("--json", action="store_true")
    tsp.set_defaults(func=cmd_thread)
    tsp = tsub.add_parser("summarize", parents=[common],
                          help="one continuous-task brief across every agent")
    tsp.add_argument("thread")
    tsp.add_argument("--turns", type=int, default=3,
                     help="recent turns to quote per agent")
    tsp.add_argument("--json", action="store_true")
    tsp.set_defaults(func=cmd_thread)
    tsp = tsub.add_parser("timeline", parents=[common],
                          help="lifecycle/milestone timeline for a WorkThread")
    tsp.add_argument("thread")
    tsp.add_argument("--limit", type=int, default=None,
                     help="keep the newest N events (first screen, not a dump)")
    tsp.add_argument("--kind", help="comma list: HANDOFF,CHECKPOINT_CREATED,...")
    tsp.add_argument("--provider", help="only events for this provider")
    g = tsp.add_mutually_exclusive_group()
    g.add_argument("--live-only", dest="live_only", action="store_true",
                   help="only events from sessions that are still live")
    g.add_argument("--retained-only", dest="retained_only", action="store_true",
                   help="only events from retained (source-missing) history")
    tsp.add_argument("--json", action="store_true",
                     help="the stable contract the UIs consume")
    tsp.set_defaults(func=cmd_thread)
    tsp = tsub.add_parser("status", parents=[common],
                          help="show the current structured state of one WorkThread")
    tsp.add_argument("thread")
    tsp.add_argument("--json", action="store_true")
    tsp.set_defaults(func=cmd_thread)
    tsp = tsub.add_parser("show", parents=[common], help="show one thread and its members")
    tsp.add_argument("thread")
    tsp.set_defaults(func=cmd_thread)
    tsp = tsub.add_parser("create", parents=[common], help="create an empty thread")
    tsp.add_argument("--repo")
    tsp.add_argument("--title")
    tsp.add_argument("--goal")
    tsp.add_argument("--attach", action="append",
                     help="session id/prefix to attach (repeatable, comma-ok)")
    tsp.set_defaults(func=cmd_thread)
    tsp = tsub.add_parser("attach", parents=[common], help="attach sessions to a thread")
    tsp.add_argument("thread")
    tsp.add_argument("sessions", nargs="+",
                     help="session id/prefix (repeatable, comma-ok)")
    tsp.set_defaults(func=cmd_thread)

    # voyager thread checkpoint <subcommand>
    tch = tsub.add_parser("checkpoint", help="WorkThread checkpoint management")
    tcsub = tch.add_subparsers(dest="checkpoint_cmd", required=True)

    tsp = tcsub.add_parser("create", parents=[common],
                           help="create a new checkpoint for this WorkThread")
    tsp.add_argument("thread", nargs="?", help="thread ID (default: auto-detect)")
    tsp.add_argument("--thread", dest="thread_flag",
                     help="thread ID (alternative to the positional form)")
    tsp.add_argument("--goal", help="primary objective for this checkpoint only")
    tsp.add_argument("--phase", choices=["analysis", "design", "implementation",
                                        "testing", "review", "complete"],
                     default="analysis", help="development phase")
    tsp.add_argument("--from-session", dest="from_session",
                     help="copy milestones/blockers from this session ID prefix")
    for flag in ("decision", "constraint", "todo", "blocker", "note"):
        tsp.add_argument("--" + flag, action="append", default=None,
                         help="repeatable explicit {0} state".format(flag))
    tsp.add_argument("--json", action="store_true",
                     help="emit the normalized checkpoint response")
    tsp.set_defaults(func=cmd_checkpoint)

    tsp = tcsub.add_parser("list", parents=[common],
                           help="list checkpoints for a WorkThread")
    tsp.add_argument("thread", nargs="?", help="thread ID (default: auto-detect)")
    tsp.add_argument("--status", dest="phase",
                     choices=["analysis", "design", "implementation",
                             "testing", "review", "complete"],
                     help="filter by phase")
    tsp.add_argument("--limit", type=int, default=10)
    tsp.set_defaults(func=cmd_checkpoint)

    tsp = tcsub.add_parser("show", parents=[common],
                           help="show detailed checkpoint summary")
    tsp.add_argument("checkpoint", help="checkpoint ID or prefix")
    tsp.set_defaults(func=cmd_checkpoint)

    tsp = tcsub.add_parser("update", parents=[common],
                           help="update last checkpoint with new information")
    tsp.add_argument("--checkpoint", help="checkpoint ID (default: latest)")
    tsp.add_argument("--add-blocker", dest="add_blocker",
                     help="add a blocker description")
    tsp.add_argument("--severity", choices=["high", "medium", "low"],
                     default="medium", help="blocker severity")
    tsp.add_argument("--decision", dest="add_decision_topic",
                     help="record a decision topic")
    tsp.add_argument("--decision-rationale", dest="decision_rationale",
                     help="rationale for the decision")
    tsp.add_argument("--next-action", dest="add_next_action",
                     help="add immediate next action")
    tsp.add_argument("--record-git", action="store_true",
                     help="record current git state (branch/HEAD)")
    tsp.set_defaults(func=cmd_checkpoint)

    tsp = tcsub.add_parser("export", parents=[common],
                           help="export checkpoint to JSON file")
    tsp.add_argument("checkpoint", help="checkpoint ID")
    tsp.add_argument("--output", "-o", required=True, help="output file path")
    tsp.set_defaults(func=cmd_checkpoint)

    tsp = tcsub.add_parser("restore", parents=[common],
                           help="restore checkpoint to current WorkThread state")
    tsp.add_argument("checkpoint", help="checkpoint ID")
    tsp.add_argument("--merge", action="store_true",
                     help="merge with current state rather than replace")
    tsp.set_defaults(func=cmd_checkpoint)

    tsp = tsub.add_parser("reopen", parents=[common],
                          help="reopen a closed thread (warns if it creates ambiguity)")
    tsp.add_argument("thread")
    tsp.set_defaults(func=cmd_thread)
    tsp = tsub.add_parser("archive", parents=[common],
                          help="archive a thread (terminal, sessions untouched)")
    tsp.add_argument("thread")
    tsp.set_defaults(func=cmd_thread)
    tsp = tsub.add_parser("stale", parents=[common],
                          help="active threads with no recent activity")
    tsp.add_argument("--days", type=float, default=14)
    tsp.add_argument("--json", action="store_true")
    tsp.set_defaults(func=cmd_thread)
    tsp = tsub.add_parser("close", parents=[common], help="mark a thread closed (sessions untouched)")
    tsp.add_argument("thread")
    tsp.set_defaults(func=cmd_thread)
    tsp = tsub.add_parser("unlock", parents=[common],
                          help="release a thread's writer lease (--steal for a live one)")
    tsp.add_argument("thread")
    tsp.add_argument("--steal", action="store_true",
                     help="force-release a LIVE lease (expired ones clear freely; "
                          "steals are logged)")
    tsp.set_defaults(func=cmd_thread)

    sp = sub.add_parser("continue", parents=[common],
                        help="pick work back up in one command (native resume, or auto-handoff)")
    sp.add_argument("session", nargs="?", help="session id/prefix (default: newest session)")
    sp.add_argument("--intent", metavar="TEXT",
                    help="natural-language continuation request, e.g. "
                         "'继续上一个 Agent 的工作' / '切换到 Codex' / "
                         "'接续 Grok 中未完成的任务' (deterministic; a normal "
                         "new task is refused with NOT_CONTINUATION)")
    sp.add_argument("--from", dest="from_sessions",
                    help="comma-separated session ids to synthesize and continue from")
    sp.add_argument("--goal", help="explicit primary goal for the continuation bundle")
    sp.add_argument("--repo", help="pick the newest session of this repo")
    sp.add_argument("--platform", help="pick the newest session of this provider")
    sp.add_argument("--thread", help="continue from a WorkThread's members")
    sp.add_argument("--to", help="force cross-agent handoff to this target")
    sp.add_argument("--bundle", action="store_true",
                    help="force a continuation bundle even for same-provider members")
    sp.add_argument("--output", "-o", help="bundle file path (when continuing via handoff/merge)")
    sp.add_argument("--bundles-dir",
                    help="directory for the default bundle instead of "
                         "~/.voyager/bundles/ (an explicit --output wins)")
    sp.add_argument("--budget", help="context budget: compact|balanced|full|auto|Nk|<int>")
    sp.add_argument("--delta", action="store_true",
                    help="use checkpoint-based incremental context (falls back to full if unavailable)")
    sp.add_argument("--launch", action="store_true", help="launch immediately (default: print)")
    sp.add_argument("--no-launch", action="store_true",
                    help="print what would be launched instead of launching")
    sp.add_argument("--strategy", choices=["auto", "native-resume", "transcript", "bundle"],
                    default="auto", help="planner action intent (default: auto)")
    sp.add_argument("--plan", action="store_true",
                    help="read-only preview of the planner decision; no scan/write/launch")
    sp.add_argument("--json", action="store_true",
                    help="machine-readable result, including the compiled context")
    sp.set_defaults(func=cmd_continue)

    sp = sub.add_parser("brief", parents=[common],
                        help="compact digest of recent agent activity (agent-friendly)")
    sp.add_argument("--hours", type=float, default=48, help="look-back window (default 48h)")
    sp.add_argument("--repo", help="filter by repo/cwd substring")
    sp.add_argument("--limit", type=int, default=15)
    sp.set_defaults(func=cmd_brief)

    # New integrate command group replacing basic skill install
    sp = sub.add_parser("integrate", help="install Voyager integration for a provider",
                        parents=[common])
    isp = sp.add_subparsers(dest="int_cmd", required=True)

    # voyager integrate install <provider>
    iisp = isp.add_parser("install", help="install full integration for provider")
    iisp.add_argument("provider", choices=["codex", "claude", "grok", "dsh",
                                           "antigravity", "zcode", "cursor", "kiro",
                                           "opencode", "workbuddy"],
                      help="target provider to integrate")
    iisp.add_argument("--force", action="store_true",
                      help="overwrite modified files and re-generate bootstraps")
    iisp.add_argument("--home", help="override HOME for paths (testing)")
    iisp.add_argument("--json", action="store_true",
                      help="output results as JSON")
    iisp.set_defaults(func=cmd_integrate)

    # voyager integrate status
    istp = isp.add_parser("status", help="check integration status for providers")
    istp.add_argument("providers", nargs="*", default=None,
                      help="providers to check (codex/claude/grok/zcode/cursor/"
                           "kiro/antigravity/dsh/opencode/workbuddy); omit for the 4 "
                           "integrate-install providers")
    istp.add_argument("--home", help="override HOME for paths (testing)")
    istp.add_argument("--json", action="store_true")
    istp.add_argument("--deep", action="store_true",
                      help="also report each capability dimension with its evidence")
    istp.set_defaults(func=cmd_integrate_status)

    iusp = isp.add_parser("uninstall",
                          help="remove Voyager integration for a provider (backed up)")
    iusp.add_argument("provider")
    iusp.add_argument("--home", help="override HOME for paths (testing)")
    iusp.add_argument("--force", action="store_true",
                      help="also remove a user-modified Voyager skill file")
    iusp.add_argument("--dry-run", action="store_true",
                      help="show what would be removed without touching files")
    iusp.add_argument("--json", action="store_true")
    iusp.set_defaults(func=cmd_integrate_uninstall)

    # voyager dashboard [--out PATH] [--json]
    sp = sub.add_parser("dashboard",
                        help="render a local dashboard (one self-contained HTML file)")
    sp.add_argument("--out", help="output path (default: ~/.voyager/dashboard.html)")
    sp.add_argument("--repo", help="focus this repository")
    sp.add_argument("--json", action="store_true", help="emit the data, not the page")
    sp.set_defaults(func=cmd_dashboard)

    # voyager doctor [--json] [--fix] [--dry-run]
    sp = sub.add_parser("doctor", help="is this installation healthy?")
    sp.add_argument("--json", action="store_true", help="machine-readable report")
    sp.add_argument("--fix", action="store_true",
                    help="run only SAFE_DERIVED_REPAIR (stale cache, FTS); "
                         "never touches leases, ambiguity, or retained history")
    sp.add_argument("--dry-run", action="store_true",
                    help="with --fix: show what would be done, do nothing")
    sp.add_argument("--repo", help="limit continuity checks to this repository")
    sp.set_defaults(func=cmd_doctor)

    # voyager demo — synthetic five-minute first run (no real agents needed)
    sp = sub.add_parser(
        "demo", help="seed a synthetic demo index and show what to try next",
        parents=[common])
    def _cmd_demo(args) -> int:
        from .demo import main as demo_main
        return demo_main(getattr(args, "db", None))
    sp.set_defaults(func=_cmd_demo)

    # voyager verify [provider] [--all] [--verbose] [--json] [--matrix]
    sp = sub.add_parser("verify", help="view automatic verification status for providers")
    sp.add_argument("provider", nargs="?", default=None,
                    choices=["codex", "claude", "grok", "zcode", "cursor",
                            "kiro", "antigravity", "opencode", "workbuddy", "dsh"],
                    help="provider to check; omit or use --all for all providers")
    sp.add_argument("--all", action="store_true",
                    help="show all providers (default when no provider given)")
    sp.add_argument("--verbose", "-v", action="store_true",
                    help="show evidence details (chains, events, last_live_event)")
    sp.add_argument("--json", action="store_true",
                    help="machine-readable JSON output")
    sp.add_argument("--matrix", action="store_true",
                    help="show full provider-by-dimension matrix")
    sp.set_defaults(func=lambda args: _cmd_verify(args))

    # voyager integration-info  (machine-readable version/capability probe)
    sp = sub.add_parser("integration-info",
                        help="machine-readable version/capability probe for integrations")
    sp.add_argument("--json", action="store_true",
                    help="accepted for symmetry; the output is always JSON")
    sp.set_defaults(func=cmd_integration_info)

    # voyager integrate remove <provider>
    irmp = isp.add_parser("remove", help="remove integration for provider")
    irmp.add_argument("provider", choices=["codex", "claude", "grok", "dsh",
                                           "antigravity", "zcode", "cursor", "kiro",
                                           "opencode", "workbuddy"],
                      help="provider to remove integration for")
    irmp.add_argument("--home", help="override HOME for paths (testing)")
    irmp.add_argument("--json", action="store_true",
                      help="output results as JSON")
    irmp.set_defaults(func=cmd_integrate_remove)

    # voyager hook startup - provider lifecycle hook handler
    sp = sub.add_parser("hook", help="Voyager lifecycle hooks for native provider integration")
    hksub = sp.add_subparsers(dest="hook_cmd", required=True)

    hks = hksub.add_parser("startup", help="handle startup continuity for a provider session")
    hks.add_argument("--provider", required=True,
                     help="target provider (claude|codex|grok|...)")
    hks.add_argument("--cwd", required=True, help="current working directory")
    hks.add_argument("--session-id", help="native session ID (if available at startup)")
    hks.add_argument("--goal", help="primary goal for context ranking")
    hks.add_argument("--compact", action="store_true", help="use compact budget")
    hks.set_defaults(func=cmd_hook_startup)

    # Grok native surfaces (verified against Grok CLI 1.0.41). Kept as separate
    # subcommands rather than folded into `hook startup`, whose status/context
    # contract other callers depend on.
    hkgc = hksub.add_parser(
        "grok-context",
        help="write Grok's continuation rule file (run by the launcher)")
    hkgc.add_argument("--cwd", required=True, help="current working directory")
    hkgc.add_argument("--home", help="override HOME (testing)")
    hkgc.add_argument("--db", help="index db path")
    hkgc.add_argument("--json", action="store_true")
    hkgc.add_argument("--quiet", action="store_true")
    hkgc.set_defaults(func=cmd_hook_grok_context)

    hkgs = hksub.add_parser(
        "grok-session-start",
        help="Grok SessionStart hook body (records the pending attach)")
    hkgs.add_argument("--session-id",
                      help="native session id (defaults to $GROK_SESSION_ID)")
    hkgs.add_argument("--cwd",
                      help="working dir (defaults to $GROK_WORKSPACE_ROOT)")
    hkgs.add_argument("--home", help="override HOME (testing)")
    hkgs.add_argument("--db", help="index db path")
    hkgs.add_argument("--json", action="store_true")
    hkgs.set_defaults(func=cmd_hook_grok_session_start)

    # Legacy skill install still supported
    sp = sub.add_parser("skill", help="(legacy) install the voyager skill into known agents",
                        parents=[common], aliases=["skills"])
    lsp = sp.add_subparsers(dest="skill_cmd", required=True)
    lisp = lsp.add_parser("install", help="copy SKILL.md into agent skill dirs")
    lisp.add_argument("--agent", help="single agent (codex|claude|grok); "
                                      "unknown agents get a manual path")
    lisp.add_argument("--force", action="store_true",
                     help="overwrite a user-modified SKILL.md (backs it up first)")
    lisp.add_argument("--home", help="override HOME for skill roots (testing)")
    lisp.set_defaults(func=cmd_skill)

    sp = sub.add_parser("api", help="local stdio JSON-lines API (VS Code client)",
                        parents=[common])
    # `voyager api serve` is what docs/API.md documents and what every caller
    # of this command was told to type; the subparser only ever accepted a bare
    # `voyager api`, so the documented invocation died with "unrecognized
    # arguments: serve" before reading a request.  The verb is a no-op -- `api`
    # already means serve -- accepted so the documented form works.
    sp.add_argument("verb", nargs="?", choices=["serve"], help=argparse.SUPPRESS)
    sp.set_defaults(func=cmd_api)

    sp = sub.add_parser("preview", parents=[common],
                        help="read-only Handoff Preview: show what would be handed off")
    sp.add_argument("--thread", help="preview a specific WorkThread")
    sp.add_argument("--from", dest="from_sessions",
                    help="comma-separated session ids/prefixes to preview")
    sp.add_argument("--repo", help="resolve the current WorkThread by repo")
    sp.add_argument("--goal", help="goal used to rank the previewed evidence")
    sp.add_argument("--to", help="target agent for the preview")
    sp.add_argument("--budget", help="compact|balanced|full|auto|Nk|<int>")
    sp.add_argument("--json", action="store_true", help="machine-readable preview")
    sp.set_defaults(func=cmd_preview)

    sp = sub.add_parser("status", parents=[common],
                        help="automatic-continuity state for the current repo")
    sp.add_argument("--repo", help="resolve by repo instead of cwd")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_status)

    # voyager launcher prelaunch
    sp = sub.add_parser("launcher", help="Voyager launcher hook utilities")
    lsub = sp.add_subparsers(dest="launcher_cmd", required=True)

    lsp = lsub.add_parser("prelaunch", help="run prelaunch hook for wrapper scripts")
    lsp.add_argument("--provider", required=True, help="target provider")
    lsp.add_argument("--cwd", required=True, help="current working directory")
    lsp.add_argument("--db", help="index db path")
    lsp.add_argument("--json", action="store_true")
    lsp.set_defaults(func=lambda args: _run_launcher_prelaunch(args))

    sp = sub.add_parser("stats", help="index statistics", parents=[common])
    sp.add_argument("--storage", action="store_true",
                    help="include read-only storage diagnostics")
    sp.add_argument("--deep", action="store_true",
                    help="with --storage, opt into dbstat space attribution")
    sp.add_argument("--budget-ms", type=int, default=1000,
                    help="deep-analysis time budget in milliseconds")
    sp.set_defaults(func=cmd_stats)

    # voyager db <subcommand>
    dbsub = sub.add_parser("db", help="database maintenance: check/backup/repair/storage")
    dbsub = dbsub.add_subparsers(dest="db_cmd", required=True)

    # voyager db check
    dbcheck = dbsub.add_parser("check", help="run integrity checks (read-only)")
    dbcheck.add_argument("--verbose", "-v", action="store_true")
    dbcheck.add_argument("--json", action="store_true")
    dbcheck.set_defaults(func=lambda a: cmd_db_check(db_path=_db_path_arg(a), verbose=a.verbose,
                                                      json_output=a.json))

    # voyager db backup
    dbbackup = dbsub.add_parser("backup", help="consistent snapshot via SQLite's backup API")
    dbbackup.add_argument("--output-dir", help="backup destination directory")
    dbbackup.add_argument("--json", action="store_true")
    dbbackup.set_defaults(func=lambda a: cmd_db_backup(db_path=_db_path_arg(a), output_dir=a.output_dir,
                                                        json_output=a.json))

    # voyager db repair -- plan by default; --apply authorises the safe steps
    dbrepair = dbsub.add_parser("repair", help="plan, and optionally apply, safe repairs")
    dbrepair.add_argument("--apply", action="store_true",
                          help="execute the SAFE_DERIVED_REPAIR steps (no confirmation bypass)")
    dbrepair.add_argument("--json", action="store_true")
    dbrepair.set_defaults(func=lambda a: cmd_db_repair(db_path=_db_path_arg(a), apply=a.apply, json_output=a.json))

    # voyager db compact -- VACUUM, separate on purpose
    dbcompact = dbsub.add_parser("compact", help="VACUUM the database (maintenance, not repair)")
    dbcompact.add_argument("--json", action="store_true")
    dbcompact.set_defaults(func=lambda a: cmd_db_compact(db_path=_db_path_arg(a), json_output=a.json))

    # voyager db storage -- read-only operational visibility; --deep is opt-in
    dbstorage = dbsub.add_parser("storage", help="read-only storage diagnostics")
    dbstorage.add_argument("--json", action="store_true")
    dbstorage.add_argument("--deep", action="store_true",
                           help="opt into dbstat space attribution")
    dbstorage.add_argument("--budget-ms", type=int, default=1000,
                           help="deep-analysis time budget in milliseconds")
    dbstorage.set_defaults(func=lambda a: cmd_db_storage(
        db_path=_db_path_arg(a), json_output=a.json, deep=a.deep,
        budget_ms=a.budget_ms))

    return p


def main(argv=None) -> int:
    # Every subcommand inherits this.  On Windows the default stdout encoding
    # is the ANSI code page, while the DSH bridge and the VS Code client decode
    # as UTF-8 -- without this, every non-ASCII title arrives as U+FFFD and the
    # user blames the index.  Single entry point, no environment variable.
    force_utf8_stdio()
    argv = _normalise_thread_checkpoint_argv(argv)
    args = build_parser().parse_args(argv)
    _expand_path_args(args)
    if getattr(args, "db", None) is not None:
        # Freeze an explicit relative path at the invocation boundary. A
        # long-lived process that chdirs must not silently move to a second
        # database; env paths are handled by the same resolver when a default
        # is needed.
        try:
            args.db = resolve_db_path(args.db)
        except VoyagerPathError as e:
            _emit_json_error("DB_PATH_INVALID", str(e),
                             {"suggested_action": "use an absolute --db path"})
            return 2
    if not getattr(args, "cmd", None):
        return _print_onboarding()
    try:
        return args.func(args)
    except VoyagerPathError as e:
        # R38/E: an invalid data path is a configuration error, not a missing
        # index. Give it a stable code instead of a traceback or a silent
        # fallback to the default database.
        if getattr(args, "json", False):
            _emit_json_error("DB_PATH_INVALID", str(e),
                             {"suggested_action": "unset or correct VOYAGER_DB/VOYAGER_HOME"})
        else:
            print("error: {0}".format(e), file=sys.stderr)
        return 2
    except IndexUnreadableError as e:
        # A corrupt/unusable index: the situation `doctor` and `db check`
        # already render as a clean error. Every command that merely opens
        # the store lands here instead of a traceback (#34). The corrupt
        # file is not modified and is not removed here -- recovery is
        # `db check` / a backup restore, by hand.
        if getattr(args, "json", False):
            _emit_json_error("DB_UNREADABLE", str(e),
                             {"suggested_action": "db check; restore from backup"})
        else:
            print("error: {0}".format(e), file=sys.stderr)
            print("  run `voyager db check` for details and restore from a"
                  " backup (`voyager db backup`).", file=sys.stderr)
        return 1
    except sqlite3.OperationalError as e:
        # R21: a locked or read-only index is an expected operating condition,
        # not a programmer error.  A bare OperationalError used to reach the
        # console as a traceback on ordinary `continue` commands.
        text = str(e).lower()
        if ("database or disk is full" in text or "sqlite_full" in text
                or "no space left" in text or "enospc" in text):
            code = "DB_FULL"
            message = ("index database or disk is full; free disk space before "
                       "retrying (no partial transaction was committed)")
        elif "readonly" in text or "read-only" in text:
            code = "DB_READ_ONLY"
            message = ("index database is read-only; restore write permission "
                       "or use a writable --db path")
        elif "locked" in text or "busy" in text:
            code = "DB_LOCKED"
            message = ("index database is busy because another sessionFlow "
                       "operation is using it; retry shortly")
        else:
            code = "DB_ERROR"
            message = "index database operation failed: {0}".format(e)
        if getattr(args, "json", False):
            _emit_json_error(code, message, {"sqlite_error": str(e)})
        else:
            print("error: " + message, file=sys.stderr)
            if code == "DB_LOCKED":
                print("  no state was changed; wait for the other operation "
                      "to finish, then retry.", file=sys.stderr)
        return 1


def _print_onboarding() -> int:
    """The landing page for a bare `voyager`.

    Deliberately short: a new user needs one command to try right now (the demo
    needs no agents and no index), then the two that bring in their own history,
    then the door to everything else.  Not an interactive wizard — this prints
    and returns.
    """
    print("voyager {0} — local session manager for AI coding agents".format(
        get_version()))
    print()
    print("Local-first: no account, no telemetry. Start with synthetic data:")
    print()
    print("    voyager demo")
    print()
    print("Check the install, then index your own history explicitly:")
    print()
    print("    voyager scan")
    print("    voyager doctor")
    print()
    print("All commands:")
    print()
    print("    voyager --help")
    return 0


if __name__ == "__main__":
    sys.exit(main())
