"""Voyager MCP server — exposes the unified agent-session index as MCP tools.

Run:  python -m voyager.mcp_server        (stdio transport)
      or the `voyager-mcp` console script (installed with `pip install -e ".[mcp]"`).

Register with an agent, e.g.:
  Codex  (~/.codex/config.toml):
    [mcp_servers.voyager]
    command = "python"
    args = ["-m", "voyager.mcp_server"]
  Claude Code:
    claude mcp add --scope user voyager -- python -m voyager.mcp_server
"""

from __future__ import annotations

import json

_MISSING_MCP = (
    "voyager: the MCP server needs the optional 'mcp' package.\n"
    "  pip install -e \".[mcp]\"     (from a checkout)\n"
    "  pip install \"voyager[mcp]\"   (from PyPI)\n"
    "Core CLI commands (scan/list/show/search/export/handoff) work without it."
)

class _UnavailableServer:
    """Stand-in server used when the optional `mcp` extra is not installed.

    Keeps the module importable (the tool functions below still exist, so
    tests and introspection work) and refuses to start with the install hint
    instead of a bare ModuleNotFoundError — both for
    `python -m voyager.mcp_server` and for the `voyager-mcp` console script.
    """

    def __init__(self, *args, **kwargs):
        pass

    def tool(self, *args, **kwargs):
        def decorate(fn):
            return fn
        return decorate

    def run(self):
        raise SystemExit(_MISSING_MCP)


try:
    # mcp >= 2.x
    from mcp.server.mcpserver import MCPServer as _Server
    MCP_AVAILABLE = True
except ImportError:  # pragma: no cover - mcp 1.x fallback
    try:
        from mcp.server.fastmcp import FastMCP as _Server
        MCP_AVAILABLE = True
    except ImportError:
        MCP_AVAILABLE = False
        _Server = _UnavailableServer      # type: ignore[assignment]

from .continuity import concrete_resume
from .store import Store

mcp = _Server("voyager", instructions=(
    "Unified local index of the user's AI coding agent sessions across 8 "
    "platforms (Codex, Claude Code, ZCode, DSH, Grok, Cursor, Kiro, "
    "Antigravity). Use these tools whenever the user refers to past work, "
    "other agents, previous sessions, or needs context from earlier tasks."
))


def _row(r) -> dict:
    d = {k: r[k] for k in r.keys()}
    # Same answer the CLI, the planner and the bridge give for this session
    # now; the stored columns are not read directly.
    can_resume, resume_cmd, resume_blocked = concrete_resume(r)
    d["can_resume"] = can_resume
    d["resume_cmd"] = resume_cmd
    d["resume_blocked"] = resume_blocked
    if d.get("metadata_json"):
        try:
            d["metadata"] = json.loads(d["metadata_json"])
        except json.JSONDecodeError:
            pass
    d.pop("metadata_json", None)
    d.pop("raw_metadata_json", None)
    return d


@mcp.tool()
def voyager_brief(hours: float = 48, limit: int = 10) -> str:
    """What have ALL my agents been doing recently? Compact digest of the
    last `hours` hours across every platform, newest first. Call this when
    the user asks about recent activity or past work in general."""
    import time
    store = Store()
    cutoff = time.time() - hours * 3600
    rows = [r for r in store.sessions() if (r["updated_at"] or 0) >= cutoff]
    rows.sort(key=lambda x: x["updated_at"] or 0, reverse=True)
    out = [f"{len(rows)} sessions active in the last {hours}h:"]
    for r in rows[:limit]:
        last_user = ""
        for e in reversed(store.events(r["id"])):
            if e["kind"] == "user" and e["content"]:
                last_user = " ".join(e["content"].split())[:160]
                break
        out.append(f"[{r['provider']}] {r['native_id']}  "
                   f"repo={r['repo_root'] or r['cwd']}  "
                   f"{r['message_count']} msgs / {r['tool_count']} tools\n"
                   f"  last user: {last_user or (r['title'] or '')[:160]}")
    store.close()
    return "\n".join(out)


@mcp.tool()
def voyager_search(query: str, limit: int = 10, thread_id: str = "") -> str:
    """Full-text search across ALL agents' session content (messages, tool
    calls, commands, file paths). Chinese and English both work. Use when
    hunting for where something was said/done.

    Pass ``thread_id`` to search only the sessions attached to that
    WorkThread; an unknown id matches nothing (it is a filter, not a selector)."""
    store = Store()
    try:
        filters = {"thread_id": thread_id} if thread_id else None
        rows = store.search(query, limit=limit, filters=filters)
    except Exception as e:
        store.close()
        return f"search error: {e}"
    out = []
    for r in rows:
        out.append(f"[{r['provider']}] {r['native_id']}  {r['title'] or ''}\n"
                   f"  …{(r['snippet'] or '').strip()[:200]}…")
    store.close()
    return "\n\n".join(out) or "no matches"


@mcp.tool()
def voyager_list(platform: str = "", repo: str = "", limit: int = 15) -> str:
    """List indexed sessions, newest first. Optionally filter by platform
    (codex/claude/zcode/dsh/grok/cursor/kiro/antigravity) or a repo/cwd
    substring.

    ``repo`` accepts a Windows or POSIX path: a value containing a path
    separator is matched as an exact canonical project path (same
    normalization as project discovery: ``E:\\code\\x`` equals ``e:/code/x``
    and junctions resolve to their target), never as a substring of a sibling
    project.  A bare token without a separator keeps the substring behavior.
    """
    from . import project_identity as pid
    store = Store()
    rows = store.sessions(platform or None)
    if repo and repo.strip():
        raw = repo.strip()
        needle = raw.replace("\\", "/").lower()
        exact_key = None
        if "/" in raw or "\\" in raw:
            try:
                exact_key = pid.norm_key(raw)
            except (OSError, ValueError):
                exact_key = None

        def _match(r):
            path = r["repo_root"] or r["cwd"] or ""
            if exact_key is not None:
                if not path:
                    return False
                try:
                    key = pid.norm_key(path)
                except (OSError, ValueError):
                    return False
                # Exact canonical match, plus the documented case-variant
                # alias; canonical keys stay case-sensitive on POSIX, so
                # case-differing directories are never merged.
                return key == exact_key or key.lower() == exact_key.lower()
            return needle in path.replace("\\", "/").lower()

        rows = [r for r in rows if _match(r)]
    out = []
    for r in rows[:limit]:
        out.append(f"[{r['provider']}] {r['native_id']}  "
                   f"({r['message_count']} msgs / {r['tool_count']} tools)\n"
                   f"  {(r['title'] or '')[:150]}")
    n = len(rows)
    store.close()
    return "\n".join(out) + f"\n\n({n} session(s) total)"


@mcp.tool()
def voyager_show(session_id: str, max_events: int = 60) -> str:
    """Full timeline of one session: user/assistant messages, reasoning,
    tool calls with commands and exit codes. Accepts a prefix of the id.
    Use after voyager_search/voyager_list to dive into a session."""
    store = Store()
    row, ambiguous = store.session(session_id)
    if row is None and ambiguous:
        store.close()
        return ("ambiguous id, candidates:\n" +
                "\n".join(f"  [{r['provider']}] {r['native_id']}  "
                          f"{(r['title'] or '')[:60]}"
                          for r in ambiguous[:10]))
    if row is None:
        store.close()
        return f"session not found: {session_id}"
    evs = store.events(row["id"])
    out = [f"[{row['provider']}] {row['native_id']}  "
           f"repo={row['repo_root'] or row['cwd']}  model={row['model']}"]
    for e in evs[:max_events]:
        kind = e["kind"]
        if kind in ("user", "assistant"):
            out.append(f"USER/ASSISTANT {kind}: {(e['content'] or '')[:600]}")
        elif kind == "tool_call":
            out.append(f"TOOL {e['tool_name']}: "
                       f"{(e['command'] or e['tool_input'] or '')[:300]}")
        elif kind == "tool_result":
            rc = f" exit={e['exit_code']}" if e["exit_code"] is not None else ""
            out.append(f"RESULT{rc}: {(e['tool_output'] or e['stdout'] or '')[:300]}")
        elif kind == "error":
            out.append(f"ERROR: {(e['content'] or '')[:300]}")
    if len(evs) > max_events:
        out.append(f"... ({len(evs) - max_events} more events; "
                   f"increase max_events to see more)")
    store.close()
    return "\n\n".join(out)


@mcp.tool()
def voyager_handoff(session_id: str, target: str = "claude",
                    goal: str = "") -> str:
    """Generate a Context Package (goal, instructions, files, commands,
    errors, where work stopped) from a session, for handing the task to a
    DIFFERENT agent. Returns the package file path — the target agent
    should read that file and continue the task."""
    from .continuity import handoff_thread
    store = Store()
    row, ambiguous = store.session(session_id)
    if row is None and ambiguous:
        store.close()
        return ("ambiguous id, candidates:\n" +
                "\n".join(f"  [{r['provider']}] {r['native_id']}"
                          for r in ambiguous[:10]))
    if row is None:
        store.close()
        return f"session not found: {session_id}"
    # Same engine as `voyager switch` / the CLI, in "package" style.  No
    # target is claimed here: this tool returns a file path for the caller to
    # act on, so nothing changes hands yet and no lease/pending is taken.
    # The output path is explicit because the engine's default for a package
    # is the *current directory* (right for a CLI export) — a server process
    # must never drop files into whatever cwd it happens to have.
    from .continuity import get_bundles_dir
    from .handoff import default_package_name
    res = handoff_thread(store, source=row, target=None, goal=goal or None,
                         style="package",
                         output=get_bundles_dir() / default_package_name(row))
    store.close()
    if res["action"] != "bundle":
        return "handoff failed: {0}".format(res.get("error"))
    return (f"Context package written to {res['context_path']}. "
            f"Target agent ({target}) should read this file and continue "
            f"the task described inside.")


@mcp.tool()
def voyager_merge(session_ids: list[str], target: str = "claude", goal: str = "") -> str:
    """Synthesize multiple sessions (from any agents) into a single Continuation
    Bundle, resolving chronological conflicts, deduplicating files/commands/errors,
    and capturing live git state. Returns the bundle file path — the target agent
    should read that file and continue work."""
    from .continuity import handoff_thread
    store = Store()
    rows = []
    for sid in session_ids:
        row, ambiguous = store.session(sid)
        if row is None and ambiguous:
            store.close()
            return f"ambiguous id '{sid}', candidates: " + ", ".join(r['native_id'] for r in ambiguous[:5])
        if row is None:
            store.close()
            return f"session not found: {sid}"
        rows.append(row)
    if not rows:
        store.close()
        return "error: no valid sessions provided"
    res = handoff_thread(store, sessions=rows, target=None, goal=goal or None)
    store.close()
    if res["action"] != "bundle":
        return "merge failed: {0}".format(res.get("error"))
    return (f"Continuation bundle written to {res['context_path']} "
            f"({res['context_chars']} chars). Target agent ({target}) should "
            f"read this file and continue the task.")


@mcp.tool()
def voyager_projects(repo: str = "", provider: str = "", name: str = "",
                     identity: str = "", limit: int = 50,
                     offset: int = 0) -> str:
    """Discover indexed projects across all Agents (read-only).

    Returns a bounded inventory of historically discovered project directories
    with provider distribution, session counts, last activity, persisted
    identity status, continuity status and WorkThread summaries.  Never creates
    a Project or WorkThread, never reads full history text, never delivers
    context.  Use voyager_thread_show / voyager_context after the user picks a
    project and (when ambiguous) a thread_id.
    """
    from .project_discovery import discover_projects
    store = Store()
    try:
        res = discover_projects(store, repo=repo, provider=provider,
                                name=name, identity=identity,
                                limit=limit, offset=offset)
    finally:
        store.close()
    compact = []
    for p in res["projects"]:
        compact.append({
            "name": p["name"],
            "path": p["path"],
            "providers": p["providers"],
            "session_count": p["session_count"],
            "last_activity": p["last_activity"],
            "identity_status": p["identity_status"],
            "project_id": p["project_id"],
            "candidate_project_ids": p["candidate_project_ids"],
            "path_exists": p["path_exists"],
            "continuity_enabled": p["continuity_enabled"],
            "continuity_status": p["continuity_status"],
            "thread_count": p["thread_count"],
            "active_thread_count": p["active_thread_count"],
            "ambiguous_threads": p["ambiguous_threads"],
            "threads": [
                {k: t[k] for k in ("id", "title", "status", "members")}
                for t in p["threads"][:5]
            ],
        })
    return json.dumps({
        "total": res["total"],
        "returned": res["returned"],
        "limit": res["limit"],
        "offset": res["offset"],
        "truncated": res["truncated"],
        "projects": compact,
    }, ensure_ascii=False, indent=2, default=str)


@mcp.tool()
def voyager_shared_timeline(thread_id: str, limit: int = 100, offset: int = 0,
                            cursor: str = "",
                            include_tools: bool = True,
                            include_system: bool = False) -> str:
    """Browse one WorkThread's raw shared history (bounded, read-only).

    Returns canonical raw events with Provider, native session id,
    ``logical_event_id``, ``content_version``, provenance and confirmed switch
    boundaries in stable pages.  Pass the opaque ``next_cursor`` from the
    previous page as ``cursor`` for consistent paging across tail appends; if
    history at or before the cursor was inserted/rewritten/deleted the call
    returns ``stale_cursor`` with ``refresh_required=true`` (restart without a
    cursor).  ``offset`` is kept for compatibility and is stable only on
    static history.  Compiled Continuation text, hook injections and summaries
    are NEVER presented as raw chat (system injections are excluded unless
    ``include_system=True``).  This tool does not create, attach or modify any
    Project, WorkThread or membership, and does not send anything to a model.
    """
    from .shared_timeline import build_shared_timeline
    store = Store()
    try:
        res = build_shared_timeline(
            store, thread_id, limit=limit, offset=offset, cursor=cursor,
            include_tools=include_tools, include_system=include_system)
    finally:
        store.close()
    if res.get("error"):
        if str(res.get("error")).startswith("no such WorkThread"):
            return res["error"]
        return json.dumps(res, ensure_ascii=False, indent=2, default=str)
    max_chars = 1200
    compact_entries = []
    for e in res["entries"]:
        ce = dict(e)
        for key in ("content", "tool_output", "command", "detail"):
            val = ce.get(key)
            if isinstance(val, str) and len(val) > max_chars:
                ce[key] = val[:max_chars]
                ce[key + "_truncated"] = True
        compact_entries.append(ce)
    res["entries"] = compact_entries
    return json.dumps(res, ensure_ascii=False, indent=2, default=str)


@mcp.tool()
def voyager_thread_list(status: str = "active") -> str:
    """List WorkThreads (task-centric groups of sessions that span agents).
    Use when the user refers to a task/thread rather than a single session."""
    store = Store()
    rows = store.thread_list(status)
    store.close()
    if not rows:
        return f"no {status} threads"
    out = []
    for t in rows:
        out.append("{0}  [{1}]  members:{2}  repo: {3}\n    {4}".format(
            t["id"], t["status"], t["members"], t["repo_root"] or "?",
            (t["title"] or "")[:150]))
    return "\n".join(out)


@mcp.tool()
def voyager_thread_show(thread_id: str) -> str:
    """One WorkThread in detail: status, repo, goal, writer lease state and
    its member sessions (provider, message counts, titles). Accepts a
    prefix of the thread id."""
    from .store import lease_state
    store = Store()
    t = store.thread_get(thread_id)
    if not t:
        store.close()
        return f"thread not found: {thread_id}"
    members = store.thread_members(t["id"])
    lease = store.thread_lease_get(t["id"])
    st = lease_state(lease)
    if st["held"]:
        lease_line = ("held by {0} pid={1}".format(
            lease["holder"], lease["pid"]))
        if st["expired"]:
            lease_line += " (EXPIRED: " + st["why"] + ")"
    else:
        lease_line = "free"
    out = ["Thread {0}  [{1}]".format(t["id"], t["status"]),
           "repo: " + (t["repo_root"] or "?"),
           "title: " + (t["title"] or "?")]
    if t["goal"]:
        out.append("goal: " + t["goal"])
    out.append("lease: " + lease_line)
    out.append("members:")
    for m in members:
        out.append("  {0:<8} {1}  ({2} msgs)  {3}".format(
            m["provider"], m["native_id"], m["message_count"],
            (m["title"] or "")[:80]))
    store.close()
    return "\n".join(out)


@mcp.tool()
def voyager_thread_attach(thread_id: str, session_ids: list[str]) -> str:
    """Attach sessions (any agents) to a WorkThread. Duplicates are
    ignored; unknown ids are reported. Returns per-id results."""
    store = Store()
    t = store.thread_get(thread_id)
    if not t:
        store.close()
        return f"thread not found: {thread_id}"
    results = []
    for ref in session_ids:
        row, ambiguous = store.session(ref)
        if row is None and ambiguous:
            results.append(f"  ! {ref}: ambiguous ({len(ambiguous)} matches)")
            continue
        if row is None:
            results.append(f"  ! {ref}: not found")
            continue
        ok = store.thread_attach(t["id"], row["id"])
        results.append(("  + attached " if ok else "  = already in ") +
                       f"{row['id']}")
    store.close()
    return "\n".join(results)


@mcp.tool()
def voyager_thread_close(thread_id: str) -> str:
    """Mark a WorkThread closed. Sessions are never deleted."""
    store = Store()
    t = store.thread_get(thread_id)
    if not t:
        store.close()
        return f"thread not found: {thread_id}"
    store.thread_set_status(t["id"], "closed")
    store.close()
    return f"thread {t['id']} closed (sessions untouched)"


@mcp.tool()
def voyager_current(cwd: str = "", provider: str = "",
                    native_session_id: str = "") -> str:
    """Which WorkThread covers the current repo? What's the lease, holder,
    pending attach and recommended action? Call this at session start."""
    from .auto import discover_continuity
    store = Store()
    disc = discover_continuity(store, cwd=cwd or None, provider=provider or None,
                               repo_strict=True,
                               native_session_id=native_session_id or None)
    store.close()
    if disc["status"] == "ambiguous":
        # Not "no active WorkThread" — there are several.  The JSON carries the
        # candidates and the recommended action, so return it rather than a
        # sentence that would be untrue.
        return json.dumps(disc, ensure_ascii=False, indent=2, default=str)
    if not disc["continuity_available"]:
        return "no active WorkThread for this repo"
    return json.dumps(disc, ensure_ascii=False, indent=2, default=str)


@mcp.tool()
def voyager_context(cwd: str = "", provider: str = "",
                    native_session_id: str = "", goal: str = "",
                    budget: str = "", thread_id: str = "") -> str:
    """Compile a ready-to-use continuation context (goal, state, decisions,
    failures, next steps) for the active WorkThread. Returns the bundle
    text — read it and continue the work.

    Pass ``thread_id`` when the repo has more than one active WorkThread;
    without it an ambiguous repo lists the candidates rather than picking one.

    This is the read-only *context* facet of continuity: it compiles and
    returns text, and never leases, records a pending attach or launches. The
    *handoff* facet — one WorkThread changing hands between agents — is
    `voyager_switch` / `voyager_handoff`, which share one engine with the CLI
    (`continuity.handoff_thread`)."""
    from .api import continue_context as api_continue_context
    from .store import default_db_path
    from .auto import get_continuation_context
    if not (cwd or "").strip() and not (thread_id or "").strip():
        return ("no cwd or thread_id: pass cwd=<project path> or "
                "thread_id=<id>; call voyager_projects to discover projects. "
                "Unscoped automatic continuation is refused so one project's "
                "context is never delivered to another by accident.")
    store = Store()

    if thread_id:
        # A named thread that does not exist is an error, not a cue to pick
        # another one: the caller asked for a specific piece of work.
        if store.thread_get(thread_id) is None:
            store.close()
            return "no such WorkThread: {0}".format(thread_id)

    res = get_continuation_context(store=store, cwd=cwd or None,
                                   provider=provider or None,
                                   native_session_id=native_session_id or None,
                                   thread_id=thread_id or None,
                                   goal=goal or None, budget=budget or None)
    # `get_continuation_context` reports the discovery under `discovery` and has
    # no top-level status; ambiguity arrives as continuity_available=False.
    disc = res.get("discovery") or {}
    if disc.get("status") == "ambiguous":
        # "no active WorkThread" would be false here: there are several, and
        # saying otherwise sends the caller looking for a problem that is not
        # there.  Name them and let the caller choose.
        cands = disc.get("candidate_threads") or []
        lines = ["{0} active WorkThreads for this repo — nothing was chosen; "
                 "pick one before continuing:".format(len(cands))]
        for c in cands:
            lines.append("  {0}  {1}".format(c["id"], (c["title"] or "")[:70]))
        if cands:
            lines.append("(The most recently active is {0}, but activity time "
                         "is not a decision anyone made.)".format(cands[0]["id"]))
            lines.append("Pick one by passing its id as thread_id.")
        store.close()
        return "\n".join(lines)

    if not res["continuity_available"]:
        # No WorkThread anywhere near this repo.  Fall through to the *same*
        # repo-scope selection the CLI and the JSON API use (bounded to the
        # newest few sessions), rather than answering "nothing to continue" --
        # that was the contradiction: `voyager continue` produced a bundle from
        # the same index this path called empty.  The selection metadata comes
        # along in the text so the caller can see it is a default.
        store.close()
        if thread_id:
            return "no active WorkThread: {0}".format(thread_id)
        out = api_continue_context(db=default_db_path(), repo=cwd or None,
                                   goal=goal or None, budget=budget or None)
        if out.get("error"):
            return out["error"]
        head = []
        if out.get("selection_reason"):
            head.append("selection: {0}".format(out["selection_reason"]))
            if out.get("scope_ambiguous"):
                head.append("scope_ambiguous: {0} session(s) in this repo were "
                            "excluded, so this is a subset".format(
                                out.get("excluded_session_count")))
                if out.get("selected_session_ids"):
                    head.append("compiled: {0}".format(
                        ", ".join(out["selected_session_ids"])))
            if out.get("candidate_session_ids"):
                head.append("candidates: {0}".format(
                    ", ".join(out["candidate_session_ids"])))
        text = "\n".join(head)
        return (text + "\n\n" + out["bundle"]) if text else out["bundle"]

    store.close()
    return res["context"]


@mcp.tool()
def voyager_continue(cwd: str = "", goal: str = "", budget: str = "",
                     thread_id: str = "") -> str:
    """Discover the active WorkThread for the current repo, compile a
    continuation bundle, and return it. Same as voyager_context but with
    automatic session discovery — no manual session ids needed."""
    return voyager_context(cwd=cwd, provider="", native_session_id="",
                           goal=goal, budget=budget, thread_id=thread_id)


@mcp.tool()
def voyager_switch(target: str, cwd: str = "", goal: str = "",
                   budget: str = "", steal: bool = False,
                   force_bundle: bool = False, thread_id: str = "") -> str:
    """Switch the active WorkThread to another agent. Compiles the
    continuation bundle (or native resume if same provider). Returns
    instructions for the target agent.

    Pass ``thread_id`` when the repo has more than one active WorkThread.
    Without it, an ambiguous repo refuses and lists the candidates instead of
    choosing: this call takes a lease and records a pending attach, so picking
    the most recently active thread would be deciding on the caller's behalf.

    Uses the same engine as the CLI (`continuity.handoff_thread`): lease →
    same-provider native resume → continuation bundle + pending attach."""
    from .auto import discover_continuity
    from .continuity import handoff_thread
    store = Store()
    disc = discover_continuity(store, cwd=cwd or None, repo_strict=True)

    if thread_id:
        t = store.thread_get(thread_id)
        if t is None:
            store.close()
            return "no such WorkThread: {0}".format(thread_id)
    elif not disc["continuity_available"]:
        # `continuity_available` is False for *two* different states: no thread
        # at all, and several with no way to tell them apart.  Reporting the
        # second as "nothing to switch" is false -- the caller has two -- and
        # this call has side effects, so it must not pick one silently.
        cands = disc.get("candidate_threads") or []
        ambiguous = disc.get("status") == "ambiguous"
        store.close()
        if ambiguous and cands:
            lines = ["{0} active WorkThreads for this repo — pass thread_id to "
                     "say which one:".format(len(cands))]
            for c in cands:
                lines.append("  {0}  {1}".format(c["id"], (c["title"] or "")[:70]))
            return "\n".join(lines)
        return "no active WorkThread — nothing to switch"
    else:
        t = store.thread_get(disc["active_thread"]["id"])

    res = handoff_thread(
        store=store,
        thread=t,
        target=target,
        goal=goal or None,
        budget=budget or None,
        mode="bundle",
        steal=steal,
        force_bundle=force_bundle,
    )
    store.close()

    if res["action"] in ("refused", "invalid", "error"):
        return "{0}: {1}".format(res["action"], res.get("error", "unknown"))
    if res["warnings"]:
        warnings = "\n".join(["warning: {0}".format(w) for w in res["warnings"]])
    else:
        warnings = ""

    if res["action"] == "native-resume":
        return ("same provider ({0}) — native resume ready:\n\n{1}".format(
            target, "\n".join(res["argv"]))) + ("\n\n" + warnings if warnings else "")
    elif res["action"] == "transcript":
        return ("transplant written; session id {0}.\n\n{1}".format(
            res.get("native_session_id", "unknown"), warnings))
    elif res["action"] == "bundle":
        if not res.get("argv"):
            return ("Continuation bundle ready: {0}\n\n{1}No direct launch path "
                    "for '{2}' — paste the bundle into that agent."
                    .format(res["context_path"], warnings, target))
        return ("Continuation bundle ready: {0}\n\n{1} Target agent ({2}) should "
                "read the bundle and continue.".format(
                    res["context_path"], warnings, target))

    else:
        return "unexpected action: {0}".format(res["action"])


@mcp.tool()
def voyager_startup(provider: str, cwd: str = "", native_session_id: str = "",
                    auto_attach: bool = True, budget: str = "auto") -> str:
    """Zero-touch startup continuity for agent launch.
    
    Call this at the very start of an agent session to discover whether there's
    an active WorkThread for the current repository. If so, automatically attach
    the current session and get a concise continuation context.
    
    This is the single entry point for startup integration via Skill/MCP/bootstrap.
    Returns comprehensive state about continuity availability, attach status,
    and recommended next steps.
    
    Args:
        provider: The agent provider name (codex/claude/grok/etc.)
        cwd: Current working directory (defaults to current process dir)
        native_session_id: Current session ID from the agent (optional but recommended)
        auto_attach: Whether to automatically attach session to existing thread (default True)
        budget: Context budget mode - compact/balanced/full/auto/Nk (default auto)
    
    Returns:
        JSON string with fields:
        - continuity_available: Is there work to continue?
        - thread_id: ID of discovered thread
        - repo_root: Repository path
        - goal: Primary goal from thread
        - previous_provider/session: Last worked on this task
        - attach_status: already_attached/auto_attached/no_auto_attach/pending_resolve
        - context: Compiled continuation context (if available)
        - context_stale: True when the returned context came from a cache that
          was known-stale (a fresh recompile happened, or a recompile failed and
          the previous bundle was reused); False when served from a cache still
          inside its TTL. Stale does not mean unusable.
        - context_source: fresh_compile / cached / none
        - compiled_at: Timestamp of the compile, or None when no context exists
        - recommended_action: none/use_context/continue/pick_thread
        - ambiguity_error: Present if multiple threads exist (error)
    """
    import json
    
    try:
        from .startup import startup_continuity
        result = startup_continuity(
            provider=provider,
            cwd=cwd or None,
            native_session_id=native_session_id or None,
            auto_attach=auto_attach,
            budget=budget,
        )
        
        # Convert to serializable dict
        data = result.to_dict()
        
        if data["attach_status"].startswith("ERROR_"):
            return json.dumps({
                "error": True,
                "status_code": data["attach_status"],
                "message": data.get("ambiguity_error", "Continuity error"),
                "continuity_available": data["continuity_available"],
                "recommended_action": data["recommended_action"]
            }, ensure_ascii=False, indent=2)
        
        return json.dumps(data, ensure_ascii=False, indent=2)
    
    except Exception as e:
        return json.dumps({
            "error": True,
            "status_code": "ERROR_STARTUP_FAILED",
            "message": str(e),
            "continuity_available": False
        }, ensure_ascii=False, indent=2)


def main() -> None:
    if not MCP_AVAILABLE:
        raise SystemExit(_MISSING_MCP)
    # JSON-RPC over stdio is UTF-8 by spec; on Windows the default stream
    # encoding is the ANSI code page, which turns every non-ASCII title into
    # U+FFFD before the client ever sees it.
    from .util import force_utf8_stdio
    force_utf8_stdio()
    mcp.run()


if __name__ == "__main__":
    main()
