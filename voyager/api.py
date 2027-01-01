"""Voyager local API (roadmap Phase 7 / issue #8) — the thin client surface.

Every function here is a JSON-able wrapper over the SAME core the CLI uses
(store + ranker + budget + continuity). No business logic lives here, no
direct SQLite access, no second implementation — the VS Code extension (and
any other UI) talks to this surface, over stdio JSON-lines via
`voyager api serve` or by importing these functions directly.

All three stdio entry points — `voyager api`, `voyager api serve` and
`python -m voyager.api [serve]` — converge on :func:`serve`, which is therefore
where the stream setup belongs.  ``serve`` accepts the ``serve`` verb as a
no-op: it is the form this docstring, ``docs/API.md``, the CHANGELOG and the
shipped ``vscode-extension/extension.js`` all use, and it is what a caller
following the docs will type.

Read-only by design: the only "write-ish" op is bundle_preview, which
writes nothing (it renders a bundle in memory).

Boundary (P9): this is the *read-only context* facet — it compiles and
returns text, and never leases, records a pending attach or launches. The
*handoff* facet (one WorkThread changing hands between agents) is
`continuity.handoff_thread()`, which the CLI and MCP share. A UI that wants
to hand work over must call that engine through the CLI/MCP surface rather
than growing a second pipeline here.

Exception (R41.1 Phase E): ``dsh_session_start`` and ``dsh_sync`` are the two
explicit DSH-runtime lifecycle ops.  They are called by the mounted
``dsh-sessionflow`` plugin from native Cordis events, and only perform Core's
own index/delivery bookkeeping (pending attach, incremental DSH scan, delivery
cache, Grok rule refresh) — never a model call, network request, or write to
DSH's native artifacts.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import chat_sidebar
from .host_adapters import base as native_hosts
from .host_adapters import opencode as native_opencode
from .budget import apply_budget, parse_budget, resolve_auto_budget
from .integrations import dsh_runtime
from .continuity import (build_continuation_bundle, build_delta_bundle,
                         concrete_resume)
from .evidence import verify
from .ranker import extract_candidate_facts, rank_candidates
from .store import default_db_path, open_read, Store
from .util import force_utf8_stdio, parse_when, same_repo_loose


def _row(r) -> Dict[str, Any]:
    d = {k: r[k] for k in r.keys()}
    # The resume answer is re-derived for the row as it is now, so a client
    # of the bridge is told exactly what `voyager resume` would do. The stored
    # columns can outlive the source file or predate a corrected surface rule.
    can_resume, resume_cmd, resume_blocked = concrete_resume(r)
    d["can_resume"] = can_resume
    d["resume_cmd"] = resume_cmd
    d["resume_blocked"] = resume_blocked
    d["can_fork"] = bool(d.get("can_fork"))
    for key in ("metadata_json", "raw_metadata_json"):
        if d.get(key):
            try:
                d[key.replace("_json", "")] = json.loads(d[key])
            except json.JSONDecodeError:
                pass
        d.pop(key, None)
    return d


def overview(db: Optional[Path] = None, repo: Optional[str] = None,
             hours: float = 48.0, limit: int = 12) -> Dict[str, Any]:
    """Everything a sidebar needs on one screen: index stats, active
    threads, recent sessions."""
    import time
    store = open_read(db)
    stats = store.stats()
    threads = [
        {k: t[k] for k in ("id", "title", "repo_root", "status", "members",
                           "updated_at")}
        for t in store.thread_list("active")
    ]
    if repo:
        threads = [t for t in threads
                   if t["repo_root"] and same_repo_loose(t["repo_root"], repo)]
    cutoff = time.time() - hours * 3600
    # Filter and order the cheap columns first, truncate, and only then read
    # events for the rows that are actually returned.  Reading events inside
    # the candidate loop made this an N+1 (OVERVIEW_RECENT_SESSIONS_N1): on the
    # 10k benchmark dataset it issued 10,016 statements to produce 12 rows,
    # with subprocess = 0, so the recorded reason for leaving it alone — that
    # the cost was sandbox spawn overhead rather than the query — did not hold.
    candidates = [
        r for r in store.sessions()
        if (r["updated_at"] or 0) >= cutoff
        and not (repo and not same_repo_loose(r["repo_root"] or r["cwd"] or "", repo))
    ]
    candidates.sort(key=lambda x: x["updated_at"] or 0, reverse=True)
    recent = []
    for r in candidates[:limit]:
        last_user = ""
        for e in reversed(store.events(r["id"])):
            if e["kind"] == "user" and e["content"]:
                last_user = " ".join(e["content"].split())[:160]
                break
        recent.append({
            "id": r["id"], "provider": r["provider"],
            "native_session_id": r["native_id"],
            "updated_at": r["updated_at"], "title": r["title"],
            "last_user": last_user,
            "message_count": r["message_count"], "tool_count": r["tool_count"],
            # O2: machine-readable retention state, so a UI can mark
            # "[source missing]" instead of silently hiding the row.
            "source_state": r["source_state"],
        })
    store.close()
    return {"stats": stats, "threads": threads[:limit],
            "recent_sessions": recent}


def thread_detail(db: Optional[Path] = None, thread_id: str = "") -> Dict[str, Any]:
    """Thread + members + lease + pending attaches for the detail view."""
    from .store import lease_state
    store = open_read(db)
    t = store.thread_get(thread_id)
    if not t:
        store.close()
        return {"error": f"thread not found: {thread_id}"}
    lease = store.thread_lease_get(t["id"])
    st = lease_state(lease)
    members = [
        {k: m[k] for k in ("id", "provider", "native_id", "title",
                           "message_count", "tool_count", "updated_at",
                           "can_resume", "source_state",
                           "source_missing_since")}
        for m in store.thread_members(t["id"])
    ]
    pending = [dict(p) for p in store.thread_pending_list(t["id"])]
    store.close()
    return {"thread": {k: t[k] for k in t.keys()}, "members": members,
            "lease": {"held": st["held"], "expired": st["expired"],
                      "why": st["why"],
                      "holder": lease["holder"] if lease else None,
                      "pid": lease["pid"] if lease else None},
            "pending": pending}


def thread_status(db: Optional[Path] = None,
                  thread_id: str = "") -> Dict[str, Any]:
    """Additive read projection: latest checkpoint + lightweight runtime."""
    from .checkpoint_state import (
        derive_runtime_state, latest_checkpoint_state,
    )
    store = open_read(db)
    t = store.thread_get(thread_id)
    if not t:
        store.close()
        return {"error": "thread not found: {0}".format(thread_id),
                "error_code": "THREAD_NOT_FOUND"}
    tid = t["id"]
    cp_id, state, meta = latest_checkpoint_state(store, tid)
    runtime = derive_runtime_state(store, tid)
    from .delta import latest_delta_context
    delta = latest_delta_context(store, tid)
    store.close()
    delta_info = {
        "available": delta["available"],
        "events": len(delta["events"]),
        "sessions": len({e.get("sid") for e in delta["events"] if e.get("sid")}),
        "fallback_reason": delta["fallback_reason"],
    }
    return {
        "thread": {k: t[k] for k in ("id", "title", "goal", "status")},
        "checkpoint": None if cp_id is None else {
            "id": cp_id, "created_at": meta.get("created_at"),
            "through": meta.get("through")},
        "state": state,
        "runtime": runtime,
        "delta_since_checkpoint": delta_info,
    }


def sessions(db: Optional[Path] = None, repo: Optional[str] = None,
             platform: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    store = open_read(db)
    rows = store.sessions(platform)
    if repo:
        rows = [r for r in rows
                if same_repo_loose(r["repo_root"] or r["cwd"] or "", repo)]
    out = [_row(r) for r in rows[:limit]]
    store.close()
    return out


def bundle_preview(db: Optional[Path] = None,
                   session_refs: Optional[List[str]] = None,
                   goal: Optional[str] = None,
                   budget: Optional[str] = None,
                   target: Optional[str] = None,
                   thread_id: Optional[str] = None,
                   delta: bool = False) -> Dict[str, Any]:
    """Render a Continuation Bundle in memory (Phase 3 ranker + Phase 4
    budget) and return it with the token estimate. Writes nothing.

    R31: ``delta=True`` with an explicit ``thread_id`` compiles the same
    checkpoint-based delta bundle `handoff_thread(context_mode="delta")`
    compiles. Without a usable frontier it degrades observably to full and
    reports why. The old full-mode return shape is unchanged; delta metadata
    is additive and only present when delta was requested.
    """
    store = open_read(db)
    rows: List[Any] = []
    for ref in session_refs or []:
        row, ambiguous = store.session(ref)
        if row is None:
            store.close()
            return {"error": f"session not found: {ref}"}
        if ambiguous:
            store.close()
            return {"error": "ambiguous session ref: " + ref,
                    "candidates": [r["native_id"] for r in ambiguous[:10]]}
        rows.append(row)
    try:
        tokens = parse_budget(budget)
        if tokens is None and budget and budget.strip().lower() == "auto":
            # Use provider-aware auto budget resolution
            tokens = resolve_auto_budget(target)
    except ValueError as e:
        store.close()
        return {"error": str(e)}

    # Same canonical order as every other renderer: if the caller named
    # sessions that all belong to one active WorkThread, the bundle follows
    # that thread's handoff order rather than the clock.  When they belong to
    # no thread, the activity order stands (issue #15).
    tid = store.thread_find_containing({r["id"] for r in rows}) if rows else None

    delta_meta: Dict[str, Any] = {}
    delta_info = None
    delta_thread_id = thread_id or tid
    if delta and delta_thread_id:
        from .delta import latest_delta_context

        delta_info = latest_delta_context(store, delta_thread_id)
        delta_meta = {
            "delta_available": delta_info["available"],
            "delta_event_count": len(delta_info["events"]),
            "checkpoint_id": delta_info["checkpoint_id"],
            "fallback_reason": delta_info["fallback_reason"],
        }
    if delta_info is not None and delta_info["available"]:
        thread = store.thread_get(delta_thread_id) or delta_thread_id
        bundle = build_delta_bundle(
            store, rows, thread,
            checkpoint_id=delta_info["checkpoint_id"],
            state=delta_info["state"],
            delta_events=delta_info["events"],
            goal=goal,
            frontier=delta_info.get("frontier"))
        delta_meta["effective_context_mode"] = "delta"
    else:
        bundle = build_continuation_bundle(store, rows, goal=goal, thread=tid)
        if delta_info is not None:
            reason = str(delta_info.get("fallback_reason") or "unavailable").replace("_", " ")
            bundle = ("Context mode: full\n"
                      "Delta unavailable: {0}\n\n".format(reason) + bundle)
            delta_meta["effective_context_mode"] = "full"
    packed, info = apply_budget(bundle, tokens, target=target)
    store.close()
    out = {"bundle": packed, "estimated_tokens": info["estimated_tokens"],
           "budget": info["budget"], "dropped": info["dropped"],
           "trimmed": info["trimmed"]}
    out.update(delta_meta)
    return out


def thread_timeline(db: Optional[Path] = None, thread_id: str = "",
                    limit: Optional[int] = None,
                    kinds: Optional[List[str]] = None,
                    provider: Optional[str] = None,
                    state: Optional[str] = None) -> Dict[str, Any]:
    """O3: one WorkThread's lifecycle, as the canonical timeline.

    Thin pass-through to :func:`voyager.timeline.build_thread_timeline` — the
    same function the CLI and the dashboard call.  A UI must never aggregate
    its own timeline, because two aggregations drift and the drift is
    invisible.  Read-only: it opens no transaction and writes nothing.
    """
    from .timeline import build_thread_timeline
    store = open_read(db)
    try:
        return build_thread_timeline(store, thread_id, limit=limit,
                                     kinds=kinds, provider=provider,
                                     state=state)
    finally:
        store.close()


# ---------------------------------------------------------------------------
# machine-readable ops for thin client integrations (DSH plugin, VS Code)
#
# These are the *only* additions a client needs from the core, and each is a
# thin pass-through to a function the CLI already uses -- a second
# implementation is how the two surfaces drift.
# ---------------------------------------------------------------------------

#: Bumped only when an op's request or response shape changes.  A client must
#: fail clearly against an older core instead of misreading a field.
BRIDGE_SCHEMA_VERSION = 1


def _package_version() -> str:
    """Report the Core version without trusting the occupied `voyager` name.

    `voyager._version` identifies the installed distribution by the location of
    this module first, so an unrelated PyPI project also named `voyager` cannot
    answer for us.
    """
    try:
        from voyager._version import get_version
        return get_version()
    except Exception:
        return "unknown"


def _search_row(r) -> Dict[str, Any]:
    d = dict(r)
    return {
        "id": d.get("id"),
        "provider": d.get("provider"),
        "native_session_id": d.get("native_id"),
        "title": d.get("title"),
        "repo": d.get("repo_root") or d.get("cwd"),
        "updated_at": d.get("updated_at"),
        # the matching turn, not just the session: a client shows the excerpt
        "matched_at": d.get("_ts"),
        "matched_kind": d.get("_kind"),
        "matched_tool": d.get("_tool"),
        "matched_file": d.get("_file"),
        "excerpt": (d.get("snippet") or "").strip(),
    }


def search(db: Optional[Path] = None, query: str = "", provider: Optional[str] = None,
           repo: Optional[str] = None, since: Optional[str] = None,
           until: Optional[str] = None, limit: int = 20,
           thread_id: Optional[str] = None) -> Dict[str, Any]:
    """Substring search over every indexed session.  Read-only.

    Runs the same :meth:`Store.search` the CLI runs, with the same time parser
    (:func:`voyager.util.parse_when`), so `voyager search --json` and this op
    cannot return different rows for one query.  ``provider`` is a comma list;
    ``since`` / ``until`` accept ``2026-09-30`` or ``7d``.  ``thread_id``
    restricts hits to sessions attached to that WorkThread; an unknown id
    matches nothing (a filter, never a fallback selector).
    """
    # R20/Q: a NUL in a JSON string reaches SQLite FTS and kills the whole
    # `voyager api` JSON-lines process. Reject it before opening the index.
    if not isinstance(query, str):
        raise TypeError("query must be a string")
    if "\x00" in query:
        raise ValueError("query must not contain NUL")
    store = open_read(db)
    try:
        providers = [p.strip() for p in (provider or "").split(",") if p.strip()]
        rows = store.search(query, limit=int(limit or 20), filters={
            "providers": providers or None,
            "repo": repo,
            "since": parse_when(since),
            "until": parse_when(until),
            "thread_id": thread_id,
        })
        return {"query": query, "count": len(rows),
                "results": [_search_row(r) for r in rows]}
    finally:
        store.close()


def _resolve_thread(store: Store, repo: Optional[str] = None,
                    thread_id: Optional[str] = None,
                    repo_strict: bool = False) -> Dict[str, Any]:
    """The shared WorkThread resolution.

    Delegates to :func:`voyager.auto.resolve_work_thread` so the session-start
    hook, the MCP surface and this API cannot answer "which thread is this
    repo's current work?" differently.  Imported lazily to keep this module's
    import graph as thin as it was.
    """
    from .auto import resolve_work_thread
    # R41: a real directory also brings its verified project into scope, so
    # a moved project resolves here as it does for the session-start hook.
    # Read-only: no schema work, no alias written.
    project_id = None
    if repo and not thread_id and os.path.isdir(repo):
        try:
            from . import project_identity as _pid
            res = _pid.resolve_project(store, repo, allow_auto_alias=False,
                                       init_schema=False)
            project_id = res.get("project_id") if res.get("status") == "matched" else None
        except Exception:
            project_id = None
    return resolve_work_thread(store, repo=repo, thread_id=thread_id,
                               repo_strict=repo_strict, project_id=project_id)


def _maybe_default_project_thread(store: Store, repo: Optional[str]) -> None:
    """Never raises; see :func:`voyager.project_identity.ensure_default_project_thread`."""
    if not repo or not os.path.isdir(repo):
        return
    try:
        from . import project_identity as _pid
        from .adapters.base import git_info
        _pid.ensure_default_project_thread(
            store, repo, repo_root=git_info(repo).get("repo_root") or repo)
    except Exception:
        pass


def _newest_thread_for_repo(store: Store, repo: Optional[str]):
    """The default thread for a repo.

    Kept for callers that only need the row; new code should call
    :func:`_resolve_thread`, which also reports that a default is all it is.
    """
    return _resolve_thread(store, repo=repo)["thread"]


def _newest_session_for_repo(store: Store, repo: Optional[str]):
    rows = list(store.sessions())
    if repo:
        rows = [r for r in rows
                if same_repo_loose(r["repo_root"] or r["cwd"] or "", repo)]
    rows.sort(key=lambda r: r["updated_at"] or 0, reverse=True)
    return rows[0] if rows else None


#: How many sessions a repo-scope continuation may compile from when nothing
#: links them.  Bounded because "the whole repo" is not a task: a repo with 100
#: sessions must not produce a 100-session bundle, and the reader still has to
#: fit the result in a context window.
MAX_REPO_SCOPE_SESSIONS = 5


def _sessions_for_repo_scope(store: Store, repo: Optional[str]):
    """The bounded session set a repo-scoped continuation compiles from.

    Returns ``(selected, considered)``.  ``considered`` is how many sessions the
    repo actually has, so the caller can say what it left out instead of
    silently narrowing.

    Selection is **the newest few**, and that is a default, not a task match:
    two sessions sharing a repo path are not necessarily the same piece of work.
    Recency is used because it is deterministic, explainable and cheap; the reply
    reports that it is a default so a caller can ask for something better rather
    than inherit a guess.

    Why more than one: cross-agent continuity is the point.  A task routinely
    runs Codex → Claude → another agent, and picking only the newest session
    drops the earlier agents' open items and the evidence that contradicts the
    latest claim.  One session per task is not the same as one session per repo.
    """
    rows = list(store.sessions())
    if repo:
        rows = [r for r in rows
                if same_repo_loose(r["repo_root"] or r["cwd"] or "", repo)]
    rows.sort(key=lambda r: r["updated_at"] or 0, reverse=True)
    return rows[:MAX_REPO_SCOPE_SESSIONS], len(rows)


def _continuation_plan(store: Store, *, thread_id: Optional[str],
                       sessions: List[str], target: Optional[str],
                       goal: Optional[str], budget: Optional[str],
                       delta: bool,
                       thread_ambiguous: bool = False,
                       thread_not_found: bool = False) -> Dict[str, Any]:
    """Project the canonical read-only planner into an API-safe dict.

    This is a thin adapter, not a second planner: the only decision engine is
    ``voyager.planner.plan_continuation`` and the only shape is
    ``SwitchPlan.as_dict()``.  ``preview=True`` and ``launch=False`` keep the
    projection strictly read-only.
    """
    from .planner import PlanRequest, plan_continuation

    request = PlanRequest(
        target_provider=target,
        thread_id=thread_id,
        requested_action="auto",
        requested_context_mode=("delta" if delta else "full"),
        preview=True,
        launch=False,
        steal=False,
        scan_scope=None,
        # `source` is a session-ref slot in the planner, not a label.  This
        # adapter always supplies an explicit thread or session list.
        source=None,
        sessions=tuple(sessions),
        mode="bundle",
        force_bundle=False,
        output=None,
        budget=budget,
        thread_ambiguous=thread_ambiguous,
        thread_not_found=thread_not_found,
    )
    return plan_continuation(store, request).as_dict()


def _checkpoint_summary(store: Store, thread_id: Optional[str]) -> Optional[Dict[str, Any]]:
    """A compact current-state summary, never a full checkpoint state dump."""
    if not thread_id:
        return None
    from .checkpoint_state import latest_checkpoint_state

    checkpoint_id, state, meta = latest_checkpoint_state(store, thread_id)
    if not checkpoint_id or not isinstance(state, dict):
        return None
    meta = meta or {}

    def texts(key: str) -> List[str]:
        values = state.get(key) or []
        out: List[str] = []
        for item in values[:10]:
            text = item.get("text", "") if isinstance(item, dict) else str(item)
            out.append(str(text or "")[:240])
        return out

    return {
        "id": checkpoint_id,
        "created_at": meta.get("created_at"),
        "through": meta.get("through"),
        "phase": meta.get("phase"),
        "goal": state.get("goal"),
        "decisions": texts("decisions"),
        "constraints": texts("constraints"),
        "todo": texts("todo"),
        "blockers": texts("blockers"),
    }


def current_work(db: Optional[Path] = None, repo: Optional[str] = None,
                 goal: Optional[str] = None, budget: Optional[str] = None,
                 target: Optional[str] = None,
                 thread_id: Optional[str] = None,
                 delta: bool = False) -> Dict[str, Any]:
    """What is the current work for this repo?  Read-only.

    The ``sessionflow_current_work`` endpoint: the active WorkThread (if any),
    its members, the lease, and a continuation preview, in one round trip --
    so a client does not stitch several calls together and drift from what the
    CLI would have chosen.  Falls back to the newest session when there is no
    WorkThread.

    **Recency may suggest a default; it does not establish intent.**  When a
    repo has more than one active WorkThread the reply carries
    ``thread_ambiguous: true`` and every candidate (``thread_candidates``), and
    the ``thread`` field is labelled as a default rather than presented as the
    answer.  No continuation preview is compiled in that case: the plan refuses
    with ``thread_ambiguous`` and a caller must retry with an explicit
    ``thread_id``.  With exactly one thread nothing is added, so the common case stays
    quiet.  Naming ``thread_id`` is an explicit choice: it is honoured even if
    it belongs to another repo (reported as ``thread_out_of_scope``), and a
    ``thread_id`` that does not exist is reported as ``thread_not_found``
    instead of silently falling back to some other thread.

    All fields are additive; ``schema_version`` stays 1.  R30 adds a lightweight
    ``checkpoint_summary`` and a read-only canonical ``plan`` projection.  The
    projection reuses ``plan_continuation`` with ``preview=True``: it never
    scans, leases, records a pending attach, writes a bundle/transcript, writes
    provider state or launches an agent.
    """
    store = open_read(db)
    try:
        # The bridge's repo is machine-derived (cwd / git toplevel), so the
        # strict scope applies: a sibling directory's thread must not be
        # adopted as this repo's current work (#31).
        resolved = _resolve_thread(store, repo=repo, thread_id=thread_id,
                                   repo_strict=True)
        thread = resolved["thread"]
        ambiguous = bool(resolved.get("status") == "ambiguous")
        out: Dict[str, Any] = {"repo": repo, "has_thread": thread is not None}

        if resolved["explicit"]:
            out["thread_requested"] = thread_id
            if resolved["not_found"]:
                out["thread_not_found"] = True
            elif resolved["out_of_scope"]:
                out["thread_out_of_scope"] = True
        elif resolved["status"] == "ambiguous":
            out["thread_ambiguous"] = True
            out["thread_candidates"] = resolved["candidates"]
            if resolved["candidates_truncated"]:
                out["candidates_truncated"] = True
            out["thread_default_reason"] = (
                "{0} active WorkThreads in scope; `thread` is the most "
                "recently active one, which is a default and not a choice "
                "anyone made".format(len(resolved["candidates"])))

        refs: List[str] = []
        if thread:
            out["thread"] = {k: thread[k] for k in
                             ("id", "title", "repo_root", "status", "goal",
                              "members", "updated_at")}
            detail = thread_detail(db, thread["id"])
            out["members"] = detail.get("members", [])
            out["lease"] = detail.get("lease")
            refs = [m["id"] for m in out["members"]]
        elif resolved["not_found"]:
            # The caller named a thread and it is not there.  Falling back to
            # "the newest session of this repo" would answer a question nobody
            # asked, and the continuation bundle would look authoritative while
            # `thread_not_found` sat next to it.  Report, do not substitute.
            pass
        else:
            row = _newest_session_for_repo(store, repo)
            if row is not None:
                out["session"] = _row(row)
                refs = [row["id"]]
        out["scope"] = refs
        # Ambiguity is a verdict, not a default choice. The planner refuses in
        # this case; compiling a preview anyway would hand a client a bundle
        # that contradicts the plan and can be mistaken for the selected thread.
        # Display-only fields (thread/candidates/default reason) stay present.
        if refs and not ambiguous:
            out["continuation"] = bundle_preview(
                db, session_refs=refs, goal=goal or (thread["goal"] if thread else None),
                budget=budget, target=target,
                thread_id=(thread["id"] if thread else None), delta=delta)
        out["checkpoint_summary"] = _checkpoint_summary(
            store, thread["id"] if thread else None)
        out["plan"] = _continuation_plan(
            store,
            thread_id=(thread["id"] if thread else None),
            sessions=refs,
            target=target,
            goal=goal,
            budget=budget,
            delta=delta,
            thread_ambiguous=bool(resolved.get("status") == "ambiguous"),
            thread_not_found=bool(resolved.get("not_found")),
        )
        return out
    finally:
        store.close()


def continue_context(db: Optional[Path] = None,
                     session_refs: Optional[List[str]] = None,
                     thread_id: Optional[str] = None,
                     repo: Optional[str] = None,
                     goal: Optional[str] = None,
                     budget: Optional[str] = None,
                     target: Optional[str] = None,
                     delta: bool = False) -> Dict[str, Any]:
    """The continuation bundle for a scope, chosen the way the CLI chooses it.

    Scope precedence: explicit ``session_refs``, else ``thread_id``, else the
    newest active WorkThread for ``repo``, else the newest session of ``repo``,
    else the newest session.  Compilation is
    :func:`voyager.continuity.build_continuation_bundle` via
    :func:`bundle_preview` -- the plugin must not grow a second continuation
    algorithm.  Read-only.  R30 adds an additive ``plan`` field: the canonical
    read-only ``SwitchPlan`` projection, computed once from the same scope and
    never recomputed in the client.  It never scans, leases, records a pending
    attach, writes a bundle/transcript, writes provider state or launches.

    A named ``thread_id`` that does not exist is an error, not a cue to fall
    back to some other thread: the caller asked for a specific one.  When the
    repo scope resolves to more than one active thread the bundle is still
    compiled (this is a read), but the reply says so -- ``thread_ambiguous``
    plus ``thread_candidates`` -- and labels the one it used as a default.
    """
    store = open_read(db)
    resolved: Optional[Dict[str, Any]] = None
    # Set only when the fallback had to pick sessions itself; stays None when the
    # caller named a thread or explicit refs, where no default was invented.
    repo_scope: Optional[Dict[str, Any]] = None
    try:
        refs = list(session_refs or [])
        if not refs:
            # R41: a caller that named a directory may establish the project's
            # default thread exactly as the session-start hook does -- and only
            # under the same prior authorization.  An unscoped or read-only
            # call never creates anything.
            _maybe_default_project_thread(store, repo)
            resolved = _resolve_thread(store, repo=repo, thread_id=thread_id,
                                       repo_strict=True)
            if resolved["not_found"]:
                return {"error": "no such WorkThread: %s" % thread_id,
                        "thread_requested": thread_id, "thread_not_found": True}
            thread = resolved["thread"]
            if thread:
                refs = [m["id"] for m in store.thread_members(thread["id"])]
        if not refs:
            # No thread links these sessions, so nothing establishes that they
            # are the same piece of work.  Compile from the newest few instead of
            # the newest one -- a cross-agent task is routinely several sessions,
            # and taking only the latest drops earlier open items and the
            # evidence that contradicts the latest claim -- but say plainly that
            # recency is a default, and how much was left out.
            picked, considered = _sessions_for_repo_scope(store, repo)
            if picked:
                refs = [r["id"] for r in picked]
                repo_scope = {
                    "selection_scope": "repo_recent",
                    "selected_session_ids": list(refs),
                    "selection_reason": (
                        "no WorkThread links these sessions; the newest {0} of {1} "
                        "session(s) in this repo were compiled, so recency is a "
                        "default rather than a task match".format(len(refs), considered)
                    ),
                    "scope_ambiguous": considered > len(refs),
                    "excluded_session_count": max(considered - len(refs), 0),
                }
        if not refs:
            return {"error": "no sessions to continue from"}
        resolved_thread = (resolved or {}).get("thread") or {}
        plan = _continuation_plan(
            store,
            thread_id=(thread_id or resolved_thread.get("id")),
            sessions=refs,
            target=target,
            goal=goal,
            budget=budget,
            delta=delta,
            thread_ambiguous=bool((resolved or {}).get("status") == "ambiguous"),
            thread_not_found=bool((resolved or {}).get("not_found")),
        )
    finally:
        store.close()
    out = bundle_preview(db, session_refs=refs, goal=goal, budget=budget,
                         target=target,
                         thread_id=(thread_id or resolved_thread.get("id")),
                         delta=delta)
    if isinstance(out, dict):
        out.setdefault("scope", refs)
        if repo_scope is not None:
            # Additive only: existing callers read `scope`, new ones can explain
            # the choice.  Nothing already present changes meaning.
            out.update(repo_scope)
        if resolved is not None:
            if resolved["explicit"]:
                out["thread_requested"] = thread_id
                if resolved["out_of_scope"]:
                    out["thread_out_of_scope"] = True
            elif resolved["status"] == "ambiguous":
                out["thread_ambiguous"] = True
                out["thread_candidates"] = resolved["candidates"]
                if resolved["candidates_truncated"]:
                    out["candidates_truncated"] = True
                out["thread_default_reason"] = (
                    "{0} active WorkThreads in scope; the bundle was compiled "
                    "from the most recently active one, which is a default and "
                    "not a choice anyone made".format(
                        len(resolved["candidates"])))
        out["plan"] = plan
    return out


def evidence_verify(db: Optional[Path] = None, session_id: str = "",
                    seq: Any = None,
                    digest: Optional[str] = None) -> Dict[str, Any]:
    """Check one Evidence Reference against the index, for machine clients.

    A thin, read-only pass-through to :func:`evidence.verify` — the SAME
    verification the CLI uses.  No second implementation of the five states
    lives here: the verdict is returned in ``result.status`` (and
    ``result.exit_code`` is a *field*, not the process exit status), so a
    ``callOp()`` client keeps ``MISMATCH`` / ``NOT_FOUND`` / ``UNVERIFIABLE`` /
    ``INVALID_REFERENCE`` instead of seeing them flattened into a generic
    ``CLI_FAILED``.  The dict is returned verbatim; nothing is reinterpreted.

    This is an additive op: ``BRIDGE_SCHEMA_VERSION`` stays 1, and
    ``integration_info()`` derives ``ops``/``capabilities`` from ``_OPS`` so
    the new name is discoverable without version sniffing.  An older Core that
    lacks the op answers ``unknown op: ...`` — a capability error, *not* an
    evidence ``NOT_FOUND`` and certainly not a ``MATCH``.
    """
    store = open_read(db)
    try:
        return verify(store, session_id, seq, digest)
    finally:
        store.close()


def integration_info() -> Dict[str, Any]:
    """Version / capability probe for client integrations.  Read-only.

    A thin client must fail clearly when the core is older than the interface
    it drives, so the bridge ``schema_version`` is reported separately from the
    package version: the former changes only when an op's shape changes.
    ``ops`` is the dispatchable op list.  ``capabilities`` keeps every op name
    and adds param-level tokens (``continue_context.delta``,
    ``current_work.delta``, ``search.thread_id``) so a thin client can tell
    whether an optional parameter is honoured before sending it; older cores
    simply omit the tokens.
    """
    capabilities = sorted(set(_OPS) | {
        "continue_context.delta",
        "current_work.delta",
        "search.thread_id",
        "sidebar.read_only",
        "sidebar.execution.unconnected",
        "sidebar.execution.simulated_adapter",
        "native_host.matrix",
        "native_host.opencode.sidebar_slot",
        "native_host.opencode.official_session_import",
    } | ({"dsh_runtime.session_start", "dsh_runtime.sync"}
         if "dsh_session_start" in _OPS and "dsh_sync" in _OPS else set()))
    return {
        "name": "sessionFlow",
        "package": "voyager",
        "version": _package_version(),
        "schema_version": BRIDGE_SCHEMA_VERSION,
        "ops": sorted(_OPS),
        "capabilities": capabilities,
    }


# ---------------------------------------------------------------------------
# stdio JSON-lines bridge: {"id": N, "op": "...", "params": {...}} per line
# ---------------------------------------------------------------------------

_OPS = {
    "overview": overview,
    "thread_detail": thread_detail,
    "thread_status": thread_status,
    "sessions": sessions,
    "bundle_preview": bundle_preview,
    "thread_timeline": thread_timeline,
    "search": search,
    "current_work": current_work,
    "continue_context": continue_context,
    "evidence_verify": evidence_verify,
    "integration_info": integration_info,
    "dsh_session_start": dsh_runtime.dsh_session_start,
    "dsh_sync": dsh_runtime.dsh_sync,
    # R47.1 additive Chinese sidebar ops (read-only; execution unconnected)
    "sidebar_meta": chat_sidebar.meta,
    "sidebar_projects": chat_sidebar.projects,
    "sidebar_chats": chat_sidebar.chats,
    "sidebar_session": chat_sidebar.session,
    "sidebar_shared": chat_sidebar.shared,
    "sidebar_execution_status": chat_sidebar.execution_status,
    "sidebar_execution_simulate": chat_sidebar.simulate_turn,
    # R47.2 additive native-host entry ops (read-only; no model calls)
    "native_host_matrix": native_hosts.host_matrix_json,
    "native_host_projects": native_opencode.projects,
    "native_host_chats": native_opencode.chats,
    "native_host_prepare": native_opencode.prepare_native_chat,
    "native_host_import": native_opencode.import_native_chat,
}


def handle_request(req: Dict[str, Any], db: Optional[Path] = None) -> Dict[str, Any]:
    # Validate the envelope BEFORE touching the op registry. A malformed JSON
    # line is still a request: it must get an error response, not kill the
    # long-lived stdio loop used by the VS Code client. `_OPS.get()` with an
    # unhashable `op` (a list or dict) raises before the old try block.
    if not isinstance(req, dict):
        return {"id": None, "error": "request must be a JSON object"}
    rid = req.get("id")
    op = req.get("op")
    if not isinstance(op, str):
        return {"id": rid,
                "error": "invalid op: expected a string, got {0}".format(
                    type(op).__name__)}
    params = req.get("params", {})
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return {"id": rid,
                "error": "invalid params: expected a JSON object, got {0}".format(
                    type(params).__name__)}
    fn = _OPS.get(op)
    if fn is None:
        return {"id": rid, "error": f"unknown op: {op!r} (ops: {sorted(_OPS)})"}
    try:
        if "db" in fn.__code__.co_varnames:
            params = dict(params)
            params.setdefault("db", params.pop("_db", None) or db)
        return {"id": rid, "result": fn(**params)}
    except (TypeError, ValueError) as e:
        return {"id": rid, "error": str(e)}
    except Exception as e:  # R20/O: one bad request must not kill the stream
        return {"id": rid,
                "error": "{0}: {1}".format(type(e).__name__, e)}


def serve(db: Optional[Path] = None) -> None:
    """JSON-lines stdio loop: one request per line, one response per line.

    The stream setup lives *here*, not only in ``cli.main()``, because this is
    the one place that reads stdin: ``voyager api``, ``python -m voyager.api``
    and the VS Code extension's ``python -m voyager.api serve`` all converge on
    it.  A client writes UTF-8; on a Chinese Windows install stdin defaults to
    the ANSI code page (cp936), so the bytes would be decoded through GBK
    without an error and ``{"query": "会话记录"}`` would answer ``count: 0`` --
    indistinguishable from "no such session".  ``force_utf8_stdio`` is
    idempotent, so calling it again from an entry point that already did is
    free.
    """
    force_utf8_stdio()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as e:
            print(json.dumps({"id": None, "error": f"bad json: {e}"}), flush=True)
            continue
        print(json.dumps(handle_request(req, db=db), ensure_ascii=False),
              flush=True)


def main() -> None:
    import argparse
    p = argparse.ArgumentParser(prog="voyager-api",
                                description="Voyager local API (stdio JSON-lines)")
    p.add_argument("--db", help="index db path (default ~/.voyager/index.db)")
    # `serve` is the documented verb -- docs/API.md and CHANGELOG both say
    # `voyager api serve`, and the shipped VS Code extension spawns exactly
    # `python -m voyager.api serve` (extension.js).  This parser never accepted
    # it, so that client exited 2 before reading a single request: "unrecognized
    # arguments: serve".  Accepted here as a no-op verb so the documented form
    # works instead of breaking callers that were written to the docs.
    p.add_argument("verb", nargs="?", choices=["serve"], help=argparse.SUPPRESS)
    args = p.parse_args()
    serve(Path(args.db) if args.db else None)


if __name__ == "__main__":
    main()
