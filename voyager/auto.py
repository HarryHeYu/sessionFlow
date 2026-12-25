"""Automatic Continuity engine (post-0.3.0).

The point: the user should not have to remember `handoff` / `continue` /
`switch` / `thread attach`. This module provides the automatic half:

- **pending attach auto-resolution** — after a switch/handoff launches a
  target agent, the next scan matches the newly indexed session against
  the pending-attach record (provider + repo/cwd + born-after-launch +
  unattached) and attaches it automatically. Ambiguities are never
  guessed: they stay open and surface as AMBIGUOUS.
- **continuity discovery** — one deterministic lookup answering "is there
  an active WorkThread for the repo I'm in, and what state is it in?"
- **continuation context** — the compiled, budget-aware context for the
  next agent, built by the SAME core the CLI uses (Phase 3 ranker +
  Phase 4 budget). Deterministic, offline, provenance-bound.

Everything here is read-only toward provider files.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .store import Store
from .util import same_repo, same_repo_loose

# A pending attach older than this is marked stale (the continuation it
# waited for was either abandoned or already handled manually).
PENDING_TTL = 7 * 86400.0

# Tolerance when matching "session born after the switch launched":
# filesystem timestamps and provider clocks drift; two minutes is safe.
LAUNCH_TIME_SLACK = 120.0


def _now() -> float:
    return time.time()


def _repo_of(row) -> str:
    return (row["repo_root"] or row["cwd"] or "") if "repo_root" in row.keys() \
        else (row["cwd"] or "")


# ---------------------------------------------------------------------------
# Phase A — pending attach auto-resolution
# ---------------------------------------------------------------------------

def resolve_pending_attaches(store: Store, now: Optional[float] = None,
                             quiet: bool = True) -> Dict[str, Any]:
    """Match open pending-attach records against newly indexed sessions.

    Match requirements (ALL must hold for an auto-attach):
    - provider matches the pending's target provider
    - the session is not attached to ANY thread (no silent swallowing)
    - session repo_root/cwd matches the pending's repo/cwd
    - the session was born after the pending was recorded (with slack)
    - if the pending carries a `native_session_id`, the session's native id must
      equal it (identity match)
    - exactly one such candidate exists (0 → keep waiting; >1 → AMBIGUOUS)

    A pending recorded by a native session start carries a native id, so it
    matches by identity; one recorded by a switch launch does not, and falls
    back to the uniqueness rule. A pending past its TTL is marked stale.
    Returns a stats dict; every auto-attach is written to the continuity audit
    log.
    """
    now = _now() if now is None else now
    stats: Dict[str, Any] = {"checked": 0, "attached": [], "ambiguous": [],
                             "stale": [], "open": 0}
    open_rows = store.pending_open()
    stats["checked"] = len(open_rows)

    claims: Dict[str, List[Dict[str, Any]]] = {}   # session sid -> pendings
    plans: List[Tuple[Any, List[Any]]] = []

    for pend in open_rows:
        stats["checked"] = stats.get("checked", 0) + 0
        launched = pend["created_at"] or 0
        if now - launched > PENDING_TTL:
            store.pending_mark(pend["rid"], "stale")
            stats["stale"].append({"thread": pend["thread_id"],
                                   "provider": pend["provider"]})
            continue
        repo_ref = pend["repo_root"] or pend["cwd"]
        # A recorder that already knew the native session id (a native session
        # start does; a switch launch does not) narrows the match to that exact
        # session. `provider` + `native_id` is unique, so this removes the
        # reliance on the "exactly one candidate" heuristic without loosening
        # any of the safety conditions below.
        expected_native = pend["native_session_id"]
        cands = []
        for s in store.q(
            """SELECT * FROM sessions
               WHERE provider=?
                 AND id NOT IN (SELECT session_id FROM thread_sessions)
                 AND COALESCE(started_at, updated_at, 0) >= ?""",
            (pend["provider"], launched - LAUNCH_TIME_SLACK),
        ):
            if expected_native and s["native_id"] != expected_native:
                continue
            if repo_ref and same_repo_loose(
                    s["repo_root"] or s["cwd"] or "", repo_ref):
                cands.append(s)
        plans.append((pend, cands))
        for c in cands:
            claims.setdefault(c["id"], []).append(pend)

    for pend, cands in plans:
        # cross-pending conflict: a session claimed by more than one
        # pending must not be silently attached to either
        cands = [c for c in cands
                 if len(claims.get(c["id"], [])) == 1]
        if len(cands) == 1:
            c = cands[0]
            # R20/C5: one transaction, not two commits.  A crash between the
            # old calls left an open pending row pointing at an attached
            # session, and the candidate query excludes attached sessions, so
            # the record was unrecoverable until TTL expiry.
            if not store.thread_attach_resolve_pending(
                    pend["thread_id"], c["id"], pend["rid"]):
                stats["open"] += 1
                continue
            # Evidence for the *second* half of the lifecycle.  The hook opened a
            # chain when the provider started; the resolution happens here, in a
            # scan, so the chain is recovered from the session id.  Without this
            # the canonical Codex path (hook -> pending -> resolved) could never
            # promote a provider past LIVE_VERIFIED.
            try:
                from .verification_harness import note_attach_resolved_for_session
                note_attach_resolved_for_session(
                    pend["provider"], c["native_id"],
                    thread_id=pend["thread_id"], source_session_id=c["id"])
            except Exception:
                pass
            store._continuity_log("auto-attach", thread=pend["thread_id"],
                                  session=c["id"], provider=pend["provider"])
            stats["attached"].append({"thread": pend["thread_id"],
                                      "session": c["id"]})
        elif len(cands) > 1:
            store.pending_mark(pend["rid"], "ambiguous")
            stats["ambiguous"].append({"thread": pend["thread_id"],
                                       "candidates": [c["id"] for c in cands]})
        else:
            stats["open"] += 1
    return stats


# ---------------------------------------------------------------------------
# Phase B — continuity discovery (shared core primitive)
# ---------------------------------------------------------------------------

#: Upper bound on reported candidates.  A repo normally has a handful of active
#: threads; an unscoped query (`repo=None`) can see every thread in the index,
#: and a caller that has to read 300 of them to learn there is an ambiguity has
#: been told nothing useful.  Truncation is always reported.
MAX_THREAD_CANDIDATES = 20


def resolve_work_thread(store: Store, repo: Optional[str] = None,
                        thread_id: Optional[str] = None,
                        *, repo_strict: bool = False) -> Dict[str, Any]:
    """Which WorkThread is the current work for this repo?  The one answer.

    Recency may suggest a **default**; it never establishes **intent**.  This is
    the single resolver behind ``discover_continuity`` (the session-start and MCP
    surface), ``api.current_work`` and ``api.continue_context``, so those three
    cannot drift into three different answers to the same question.

    Returns a dict with:

    * ``status`` — ``"no_thread"``, ``"success"`` or ``"ambiguous"``.  The last
      one means "there is more than one candidate and nothing here chose
      between them"; the callers that must act on a single thread are expected
      to stop and ask, not to take ``thread`` as the answer.
    * ``thread`` — the row, or ``None``.  Under ``"ambiguous"`` this is the most
      recently active candidate, offered so a caller can show *a* default; it
      must be labelled as a default wherever it is displayed.
    * ``candidates`` — every active thread in scope, newest first, as
      ``{id, title, updated_at, goal, repo_root}``.  Ordered by
      ``(updated_at, id)`` descending: equal timestamps must order the same way
      on every run, and SQLite's ``GROUP BY`` order is not a contract.
    * ``candidates_truncated`` — True when the list was capped at
      :data:`MAX_THREAD_CANDIDATES`.
    * ``explicit`` — the caller named ``thread_id``.
    * ``not_found`` — the caller named a ``thread_id`` that does not exist.
    * ``out_of_scope`` — the named thread exists but belongs to another repo.
      The named thread is still honoured: the caller asked for it by name.

    ``repo_strict`` selects how ``repo`` matches a thread's ``repo_root``:
    strict path-suffix matching (``same_repo``) when the caller's repo was
    **machine-derived** (cwd fallback, git toplevel, the bridge), loose
    matching (``same_repo_loose``, raw substring) when a **human typed** it
    on a command line (D19's reason for loose to exist). Default False keeps
    every existing caller's behaviour; issue #31 is the defect this fixes —
    a sibling directory's thread used to enter scope via substring matching
    and could even be presented as the only current thread.
    """
    match = same_repo if repo_strict else same_repo_loose

    def _row(t) -> Dict[str, Any]:
        """A thread row that always carries `members`.

        ``thread_list`` adds it with a COUNT; ``thread_get`` (the explicit-id
        path) does not, and every caller that renders a thread reads it.  Rows
        are normalised here so the two paths cannot differ.
        """
        d = dict(t)
        if "members" not in d:
            d["members"] = len(store.thread_member_ids(d["id"]))
        return d

    def _cand(t) -> Dict[str, Any]:
        return {"id": t["id"], "title": t["title"],
                "updated_at": t["updated_at"], "goal": t["goal"],
                "repo_root": t["repo_root"]}

    if thread_id:
        t = store.thread_get(thread_id)
        if t is None:
            return {"status": "no_thread", "thread": None, "candidates": [],
                    "candidates_truncated": False, "explicit": True,
                    "not_found": True, "out_of_scope": False}
        t = _row(t)
        out_of_scope = bool(repo and t["repo_root"]
                            and not match(t["repo_root"], repo))
        return {"status": "success", "thread": t, "candidates": [_cand(t)],
                "candidates_truncated": False, "explicit": True,
                "not_found": False, "out_of_scope": out_of_scope}

    cands = [t for t in store.thread_list("active")
             if not repo or (t["repo_root"] and match(t["repo_root"], repo))]
    cands.sort(key=lambda t: (t["updated_at"] or 0, t["id"] or ""), reverse=True)
    truncated = len(cands) > MAX_THREAD_CANDIDATES
    shown = cands[:MAX_THREAD_CANDIDATES]

    if not cands:
        return {"status": "no_thread", "thread": None, "candidates": [],
                "candidates_truncated": False, "explicit": False,
                "not_found": False, "out_of_scope": False}
    if len(cands) == 1:
        return {"status": "success", "thread": _row(cands[0]),
                "candidates": [_cand(cands[0])], "candidates_truncated": False,
                "explicit": False, "not_found": False, "out_of_scope": False}
    return {"status": "ambiguous", "thread": _row(cands[0]),
            "candidates": [_cand(t) for t in shown],
            "candidates_truncated": truncated, "explicit": False,
            "not_found": False, "out_of_scope": False}


def discover_continuity(store: Store, cwd: Optional[str] = None,
                        provider: Optional[str] = None,
                        native_session_id: Optional[str] = None,
                        thread_id: Optional[str] = None,
                        repo: Optional[str] = None,
                        repo_strict: bool = False) -> Dict[str, Any]:
    """Deterministic continuity lookup for "I'm an agent, sitting in this
    repo — is there work to continue?".

    Resolution order: explicit thread → exact repo_root of the active
    WorkThread (via cwd git toplevel) → cwd fallback. No silent
    multi-signal clustering: if there is no persisted WorkThread, the
    answer is continuity_available=False.

    SECURITY INVARIANT: multiple active WorkThreads in same repo → AMBIGUOUS.
    Never silently pick one by updated_at. This prevents accidentally resuming
    wrong context which could overwrite work or cause data loss.
    """
    from .adapters.base import git_info
    from .store import lease_state

    repo = repo or (git_info(cwd or os.getcwd()).get("repo_root")
                    or (cwd or os.getcwd()).replace("\\", "/"))

    # One resolver for the whole codebase: see resolve_work_thread.
    resolved = resolve_work_thread(store, repo=repo, thread_id=thread_id,
                                   repo_strict=repo_strict)

    result: Dict[str, Any] = {
        "repo_root": repo,
        "continuity_available": False,
        "status": "no_thread",  # default
        "active_thread": None,
        "current_goal": None,
        "candidate_threads": [],  # for ambiguity diagnostics
        "candidates_truncated": resolved["candidates_truncated"],
        "thread_out_of_scope": resolved["out_of_scope"],
        "latest_holder": None,
        "latest_session": None,
        "lease_state": {"held": False, "expired": False, "why": "free",
                        "holder": None, "pid": None},
        "pending_attach": [],
        "recommended_action": "none",
    }

    # SECURITY CHECK: multiple active threads = ambiguous
    if resolved["status"] == "no_thread":
        result["thread_not_found"] = resolved["not_found"]
        return result

    if resolved["status"] == "ambiguous":
        # AMBIGUOUS - do not auto-select
        result["status"] = "ambiguous"
        result["candidate_threads"] = resolved["candidates"]
        result["continuity_available"] = False
        result["recommended_action"] = "resolve-ambiguity"
        return result

    # Exactly one active thread - safe to use
    thread = resolved["thread"]
    result["status"] = "success"
    result["continuity_available"] = True
    result["active_thread"] = dict(thread)
    result["current_goal"] = thread["goal"] or thread["title"]

    lease = store.thread_lease_get(thread["id"])
    lst = lease_state(lease)
    result["lease_state"] = {"held": lst["held"], "expired": lst["expired"],
                             "why": lst["why"],
                             "holder": lease["holder"] if lease else None,
                             "pid": lease["pid"] if lease else None}

    # O2: "latest holder" is an active-provider statement, so it comes from
    # live members; retained history is counted and reported separately.
    all_members = store.thread_members(thread["id"])
    members = store.live_thread_members(thread["id"])
    result["retained_members"] = len(all_members) - len(members)
    if members:
        newest = max(members, key=lambda m: m["updated_at"] or 0)
        result["latest_holder"] = newest["provider"]
        result["latest_session"] = dict(newest)

    pend = store.pending_open(thread_id=thread["id"])
    if pend:
        result["pending_attach"] = [
            {"provider": p["provider"], "created_at": p["created_at"],
             "note": p["note"]} for p in pend]

    # the caller's own session: already a member of this thread?
    unattached = None
    if native_session_id:
        own = f"{provider}:{native_session_id}"
        row = store.q("SELECT id FROM sessions WHERE id=?", (own,))
        if row and not store.attached_to_any_thread(own):
            unattached = own

    if unattached:
        result["recommended_action"] = "attach"
        result["unattached_session"] = unattached
    elif result["latest_holder"] == provider and provider:
        result["recommended_action"] = "native-resume"
    elif members:
        result["recommended_action"] = "compile-continuation"
    return result


# ---------------------------------------------------------------------------
# Phase 3 — shared continuation context (CLI / MCP / Skill / API)
# ---------------------------------------------------------------------------

def get_continuation_context(store: Optional[Store] = None,
                             db: Optional[Path] = None,
                             cwd: Optional[str] = None,
                             provider: Optional[str] = None,
                             native_session_id: Optional[str] = None,
                             thread_id: Optional[str] = None,
                             repo: Optional[str] = None,
                             goal: Optional[str] = None,
                             budget: Optional[str] = None,
                             target: Optional[str] = None,
                             sync: bool = True,
                             context_format: str = "flat",
                             l1_hard_max: Optional[int] = None) -> Dict[str, Any]:
    """Compile the continuation context for the work in `cwd`/`thread`.

    Shared core surface for CLI / MCP / Skill / local API. Deterministic:
    scan (D12) → discover → rank (Phase 3) → budget (Phase 4) → context.
    No LLM, no network. Provenance is preserved end to end.

    ``context_format`` selects the document shape: ``flat`` is the historical
    full-evidence bundle; ``tiered-v1`` is L0 + Runtime State + retrieval
    hint + a bounded L1.  The format must ride into the context cache key so
    a flat document is never served for a tiered request (or the reverse).
    """
    from .budget import apply_budget, parse_budget, resolve_auto_budget
    from .ranker import extract_candidate_facts, rank_candidates

    own_store = store is None
    store = store or Store(db)
    try:
        if sync and not os.environ.get("VOYAGER_NO_SYNC"):
            # D12: incremental scan before compiling (never --force);
            # tests set VOYAGER_NO_SYNC to skip real-adapter scanning.
            #
            # Imported here, not at module scope: this used to be
            # `from .cli import run_scan`, which made the engine depend on the
            # command layer for a core operation and needed a function-local
            # import to dodge the cycle that created.  The scan pipeline now
            # lives in voyager.scanner, so the layering is right; the import
            # stays local only because pulling in every adapter at import time
            # is a real startup cost for callers that never sync.
            from .scanner import run_scan
            run_scan(store, force=False, quiet=True)

        disc = discover_continuity(store, cwd=cwd, provider=provider,
                                   repo_strict=True,
                                   native_session_id=native_session_id,
                                   thread_id=thread_id, repo=repo)
        thread = disc.get("active_thread")
        if not thread:
            return {"continuity_available": False, "discovery": disc,
                    "context": None}

        tid = thread["id"]
        # O2: continuity is compiled from LIVE members only.  A session whose
        # sources have all vanished is retained as history and stays visible in
        # thread display, but it must not feed a continuation context or be
        # offered as a native-resume candidate.
        members = store.live_thread_members(tid)
        retained = [m["id"] for m in store.thread_members(tid)
                    if m["id"] not in {x["id"] for x in members}]

        # automatic safe attach: the caller's own unattached session
        auto_attach = None
        if native_session_id:
            own = f"{provider}:{native_session_id}" if provider else None
            if own and store.q("SELECT 1 FROM sessions WHERE id=?", (own,)) \
                    and not store.attached_to_any_thread(own):
                store.thread_attach(tid, own)
                store.pending_mark_open_resolved(
                    tid, provider, native_session_id=native_session_id)
                store._continuity_log("auto-attach", thread=tid,
                                      session=own, provider=provider)
                auto_attach = own
                members = store.live_thread_members(tid)

        facts = extract_candidate_facts(store, members)
        ranked = rank_candidates(facts, goal=goal)

        tokens = parse_budget(budget)
        if tokens is None and budget and budget.strip().lower() == "auto":
            # Use provider-aware auto budget resolution
            from .budget import resolve_auto_budget
            tokens = resolve_auto_budget(target)
        from .continuity import (build_continuation_bundle,
                                 build_tiered_bundle, CONTEXT_FORMAT_TIERED,
                                 is_live)
        if context_format == CONTEXT_FORMAT_TIERED:
            # G3-B self-echo suppression: at SessionStart the calling session
            # is a member whose only content is provider bootstrap echo
            # (AGENTS.md instructions, permission notices) -- not recent
            # work.  Exclude it from the L1 input by exact identity
            # (provider:native_session_id); membership, pending attach and
            # the hint's full-history scale are untouched.
            exclude_sid = (f"{provider}:{native_session_id}"
                           if provider and native_session_id else None)
            # O2: the L1 window draws from LIVE members only -- retained
            # history stays searchable but is not continued from.
            live = [m for m in members if is_live(m)]
            tiered_kwargs: Dict[str, Any] = {"exclude_session_id": exclude_sid}
            if l1_hard_max is not None:
                # Providers that cap the injected string need a smaller window:
                # the L1 must be built inside their budget so nothing has to be
                # cut afterwards, which would starve whole sessions.
                tiered_kwargs["l1_hard_max"] = l1_hard_max
            raw_bundle = build_tiered_bundle(store, thread, members, live,
                                             **tiered_kwargs)
        else:
            # Same canonical order as the tiered branch above: the thread's
            # handoff order.  Without this the two formats disagreed about
            # which session the work stopped in (issue #15).
            raw_bundle = build_continuation_bundle(store, members, goal=goal,
                                                   thread=thread)
        packed, info = apply_budget(raw_bundle, tokens, target=target)
        store._continuity_log("context-compiled", thread=tid,
                              provider=provider, budget=info["budget"])

        return {
            "continuity_available": True,
            "discovery": disc,
            "thread": {"id": tid, "title": thread["title"],
                       "goal": thread["goal"], "status": thread["status"]},
            "members": [m["id"] for m in members],
            "retained_members": retained,
            "context": packed,
            "estimated_tokens": info["estimated_tokens"],
            "budget": info["budget"],
            "budget_dropped": list(info.get("dropped") or []),
            "budget_trimmed": list(info.get("trimmed") or []),
            "auto_attach": auto_attach,
        }
    finally:
        if own_store:
            store.close()


# ---------------------------------------------------------------------------
# Phase D — holder-aware continuity cycle (watch)
# ---------------------------------------------------------------------------

def continuity_cycle(store: Store, quiet: bool = True) -> Dict[str, Any]:
    """One watch cycle of automatic continuity: resolve pending attaches,
    renew live-holder heartbeats. Returns a summary for observability."""
    pend = resolve_pending_attaches(store, quiet=quiet)
    renewed = store.thread_lease_renew_alive()
    out = {"pending": pend, "heartbeat_renewed": renewed}
    if not quiet:
        for a in pend["attached"]:
            print("  ↳ auto-attached {0} → {1}".format(
                a["session"], a["thread"]))
        for a in pend["ambiguous"]:
            print("  ↳ pending {0}: AMBIGUOUS ({1} candidates) — "
                  "not attached; resolve with `voyager thread attach`".format(
                      a["thread"], len(a["candidates"])))
        for s in pend["stale"]:
            print("  ↳ pending stale: {0} ({1})".format(
                s["thread"], s["provider"]))
        if renewed:
            print("  ↳ lease heartbeat renewed ({0})".format(renewed))
    return out
