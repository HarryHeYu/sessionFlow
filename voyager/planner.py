"""Capability-aware Switch Planner.

This module is a deterministic decision layer. It never scans, writes, leases,
launches or mutates provider state. Its only job is to turn explicit CLI intent
plus current indexed facts into a normalized ``SwitchPlan`` that the one
existing handoff engine can execute.

See docs/SWITCH_PLANNER.md for the product contract.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

PLAN_VERSION = 1
FINGERPRINT_PREFIX = "sha256-8hex-json-v1"

ACTIONS = ("native-resume", "transcript", "bundle", "refused")
CONTEXT_MODES = ("full", "delta")
REQUESTED_ACTIONS = ("auto",) + ACTIONS[:-1]

LIVE_EVIDENCE_STATES = ("LIVE_VERIFIED", "ZERO_TOUCH_LIVE_VERIFIED")


@dataclass(frozen=True)
class PlanSideEffects:
    """What *this call* does. In preview mode every member is False.

    The top-level ``pending_attach_would_be_written`` and ``provider_write``
    answer a different question: they predict what executing the decision
    would do, so they must not depend on preview.
    """

    scan: bool = False
    lease_write: bool = False
    pending_attach_write: bool = False
    bundle_write: bool = False
    transcript_write: bool = False
    provider_write: bool = False
    launch: bool = False

    def as_dict(self) -> Dict[str, bool]:
        return {
            "scan": self.scan,
            "lease_write": self.lease_write,
            "pending_attach_write": self.pending_attach_write,
            "bundle_write": self.bundle_write,
            "transcript_write": self.transcript_write,
            "provider_write": self.provider_write,
            "launch": self.launch,
        }


@dataclass(frozen=True)
class PlanWarning:
    code: str
    message: str
    evidence_level: Optional[str] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "evidence_level": self.evidence_level,
        }


@dataclass(frozen=True)
class PlanRequest:
    """CLI/API intent. No facts live here; facts are collected separately."""

    target_provider: Optional[str] = None
    thread_id: Optional[str] = None
    requested_action: str = "auto"
    requested_context_mode: str = "full"
    preview: bool = False
    launch: bool = False
    steal: bool = False
    scan_scope: Optional[str] = None
    source: Any = None
    sessions: Tuple[Any, ...] = ()
    mode: str = "bundle"
    force_bundle: bool = False
    output: Optional[str] = None
    budget: Optional[str] = None
    thread_ambiguous: bool = False
    thread_not_found: bool = False


@dataclass(frozen=True)
class PlanFacts:
    """Read-only facts used by the decision function."""

    thread_id: Optional[str]
    target_provider: Optional[str]
    session_id: Optional[str]
    members: Tuple[Dict[str, Any], ...]
    resume_candidate: Optional[Dict[str, Any]]
    transcript_writer_available: bool
    delta_available: bool
    delta_fallback_reason: Optional[str]
    lease_state: Dict[str, Any]
    lease_required: bool
    steal_requested: bool
    launch_supported: bool
    launch_argv_preview: Tuple[str, ...]
    scan_required: bool
    scan_scope: Optional[str]
    budget_valid: bool
    evidence_level: Optional[str]
    delta_event_count: int = 0
    thread_ambiguous: bool = False
    thread_not_found: bool = False
    retained_members: int = 0
    surface_evidence_limited: bool = False
    checkpoint_available: Optional[bool] = None


@dataclass(frozen=True)
class SwitchPlan:
    plan_version: int
    thread_id: Optional[str]
    target_provider: Optional[str]
    requested_action: str
    effective_action: str
    requested_context_mode: str
    effective_context_mode: str
    reason_code: str
    session_id: Optional[str]
    scan_required: bool
    scan_scope: Optional[str]
    lease_required: bool
    lease_available: bool
    lease_conflict: bool
    steal_requested: bool
    launch_supported: bool
    launch_argv_preview: Tuple[str, ...]
    pending_attach_would_be_written: bool
    provider_write: bool
    fallback_reason: Optional[str]
    refusal_reason: Optional[str]
    delta_available: Optional[bool]
    delta_event_count: int
    checkpoint_available: Optional[bool] = None
    warnings: Tuple[PlanWarning, ...] = field(default_factory=tuple)
    side_effects: PlanSideEffects = field(default_factory=PlanSideEffects)
    fingerprint: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "plan_version": self.plan_version,
            "thread_id": self.thread_id,
            "target_provider": self.target_provider,
            "requested_action": self.requested_action,
            "effective_action": self.effective_action,
            "requested_context_mode": self.requested_context_mode,
            "effective_context_mode": self.effective_context_mode,
            "reason_code": self.reason_code,
            "session_id": self.session_id,
            "scan_required": self.scan_required,
            "scan_scope": self.scan_scope,
            "lease_required": self.lease_required,
            "lease_available": self.lease_available,
            "lease_conflict": self.lease_conflict,
            "steal_requested": self.steal_requested,
            "launch_supported": self.launch_supported,
            "launch_argv_preview": list(self.launch_argv_preview),
            "pending_attach_would_be_written": self.pending_attach_would_be_written,
            "provider_write": self.provider_write,
            "fallback_reason": self.fallback_reason,
            "refusal_reason": self.refusal_reason,
            "delta_available": self.delta_available,
            "delta_event_count": self.delta_event_count,
            "checkpoint_available": self.checkpoint_available,
            "warnings": [w.as_dict() for w in self.warnings],
            "side_effects": self.side_effects.as_dict(),
            "fingerprint": self.fingerprint,
        }


def _warning(code: str, message: str, evidence_level: Optional[str] = None) -> PlanWarning:
    return PlanWarning(code=code, message=message, evidence_level=evidence_level)


def _fingerprint(**inputs: Any) -> str:
    canonical = json.dumps(
        inputs, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8]
    return "{0}:{1}".format(FINGERPRINT_PREFIX, digest)


def _resolve_requested_action(request: PlanRequest) -> str:
    action = request.requested_action or "auto"
    if action != "auto":
        return action
    if request.force_bundle:
        return "bundle"
    if request.mode == "transcript":
        return "transcript"
    return "auto"


def _selection_requested(requested: str, requested_mode: str) -> str:
    """Delta is a bundle context mode. In automatic mode it suppresses the
    native-resume shortcut, preserving v1.7.0 behavior. An explicit
    native-resume action still wins; delta is irrelevant to native resume."""
    return "bundle" if (requested == "auto" and requested_mode == "delta") \
        else requested


def _select_action(requested: str, *, has_resume_candidate: bool,
                   thread_id: Optional[str], writer_available: bool):
    """Return (effective_action, reason_code, refusal_reason).

    THE transport selection. The plan, its launch preview and — through the
    plan — the engine all read this one answer. Nothing else may pick a
    transport from ``mode``, ``force_bundle`` or CLI flags again; the last
    time two places did, ``--plan`` reported a transcript while execution
    wrote a bundle.

    Automatic mode is ``native-resume`` when a live resumable member exists
    and ``bundle`` otherwise. It never selects ``transcript``: D11 keeps the
    transcript transplant opt-in, so only an explicit request reaches it.
    """
    if requested == "bundle":
        return "bundle", "explicit_bundle_selected", None
    if requested == "native-resume":
        if has_resume_candidate:
            return "native-resume", "native_resume_available", None
        return "refused", "", "native_resume_unavailable"
    if requested == "transcript":
        if thread_id and writer_available:
            return "transcript", "transcript_writer_available", None
        return "refused", "", "transcript_unavailable"

    if has_resume_candidate:
        return "native-resume", "native_resume_available", None
    return "bundle", "bundle_fallback", None


def _decide_transport(request: PlanRequest, *, thread_id: Optional[str],
                      resume_candidate: Optional[Dict[str, Any]],
                      writer_available: bool):
    """(requested, selection) for one request: the single call both the fact
    collector (launch preview) and the decision function make."""
    requested = _resolve_requested_action(request)
    selection = _select_action(
        _selection_requested(requested, request.requested_context_mode or "full"),
        has_resume_candidate=bool(resume_candidate),
        thread_id=thread_id,
        writer_available=writer_available)
    return requested, selection


def plan_from_facts(request: PlanRequest, facts: PlanFacts) -> SwitchPlan:
    """Pure decision function. No Store, no filesystem, no clock."""
    requested_mode = request.requested_context_mode or "full"
    requested, selection = _decide_transport(
        request, thread_id=facts.thread_id,
        resume_candidate=facts.resume_candidate,
        writer_available=facts.transcript_writer_available)
    session_id = (facts.resume_candidate or {}).get("id") or facts.session_id

    warnings: list[PlanWarning] = []
    refusal_reason: Optional[str] = None
    reason_code = ""
    effective_action = "refused"
    effective_mode = "full"
    fallback_reason: Optional[str] = None
    delta_available: Optional[bool] = None
    checkpoint_available: Optional[bool] = None

    steal_requested = bool(request.steal or facts.steal_requested)
    lease_conflict = bool(
        facts.lease_required
        and facts.lease_state.get("held")
        and not facts.lease_state.get("expired")
        and (facts.lease_state.get("holder") != facts.target_provider)
        and not steal_requested
    )
    lease_available = bool(
        not facts.lease_required
        or not facts.lease_state.get("held")
        or facts.lease_state.get("expired")
        or steal_requested
    )

    if requested not in REQUESTED_ACTIONS:
        refusal_reason = "bad_argument"
    elif requested_mode not in CONTEXT_MODES:
        refusal_reason = "bad_context_mode"
    elif not facts.budget_valid:
        refusal_reason = "invalid_budget"
    elif facts.thread_not_found:
        refusal_reason = "thread_not_found"
    elif facts.thread_ambiguous:
        refusal_reason = "thread_ambiguous"
    elif not facts.members:
        refusal_reason = "no_live_members"
    elif lease_conflict:
        refusal_reason = "lease_conflict"
    else:
        # Delta is a bundle context mode. In automatic mode it suppresses the
        # native-resume shortcut, preserving v1.7.0 behavior. An explicit
        # native-resume action still wins; delta is irrelevant to native resume.
        effective_action, reason_code, refusal_reason = selection
        if (_selection_requested(requested, requested_mode) != requested
                and effective_action == "bundle"):
            reason_code = "delta_requires_bundle"
        if not refusal_reason and effective_action == "bundle":
            checkpoint_available = facts.checkpoint_available
            if requested_mode == "delta":
                delta_available = facts.delta_available
                if facts.delta_available:
                    effective_mode = "delta"
                    reason_code = "delta_frontier_available"
                else:
                    effective_mode = "full"
                    fallback_reason = facts.delta_fallback_reason or "no_checkpoint"
            else:
                effective_mode = "full"

    if refusal_reason:
        effective_action = "refused"
        effective_mode = "full"
        reason_code = ""
    elif effective_action != "bundle":
        effective_mode = "full"

    if request.preview:
        warnings.append(_warning(
            "INDEX_MAY_BE_STALE",
            "preview reads the current local index; it does not scan providers"))
    if effective_action == "native-resume":
        if facts.evidence_level and facts.evidence_level not in LIVE_EVIDENCE_STATES:
            warnings.append(_warning(
                "NOT_LIVE_VERIFIED",
                "native resume is code-supported but not live-verified on this surface",
                facts.evidence_level))
        if facts.surface_evidence_limited:
            warnings.append(_warning(
                "SURFACE_EVIDENCE_LIMITED",
                "surface observation limits confidence in native resume evidence"))
    if effective_action == "transcript":
        warnings.append(_warning(
            "PROVIDER_WRITE_REQUIRED",
            "transcript strategy writes a new provider-native session"))
    if not facts.launch_supported:
        warnings.append(_warning(
            "NO_LAUNCH_PATH", "no direct launch path; execution writes context only"))
    if refusal_reason == "no_live_members" and facts.retained_members:
        warnings.append(_warning(
            "SOURCE_MISSING",
            "all WorkThread members are retained; no live source remains"))

    refused = effective_action == "refused"
    preview = request.preview
    # What executing this decision does. `side_effects` reports what *this
    # call* does, which in preview is nothing (R28: `--plan` is read-only).
    # The top-level `pending_attach_would_be_written` and `provider_write`
    # are the predictions for execution and must not depend on preview: they
    # used to be copied from the all-False preview side effects, so `--plan`
    # promised no pending attach — and no provider write — for a handoff that
    # then performed one.
    would = PlanSideEffects(
        scan=bool(facts.scan_required and not refused),
        lease_write=bool(facts.lease_required and not refused),
        pending_attach_write=bool(
            facts.lease_required and effective_action == "bundle" and not refused),
        bundle_write=bool(effective_action == "bundle" and not refused),
        transcript_write=bool(effective_action == "transcript" and not refused),
        provider_write=bool(effective_action == "transcript" and not refused),
        launch=bool(request.launch and facts.launch_supported and not refused),
    )
    side_effects = PlanSideEffects() if preview else would

    fp = _fingerprint(
        plan_version=PLAN_VERSION,
        thread_id=facts.thread_id,
        target_provider=facts.target_provider,
        requested_action=requested,
        requested_context_mode=requested_mode,
        effective_action=effective_action,
        effective_context_mode=effective_mode,
        reason_code=reason_code,
        refusal_reason=refusal_reason,
        session_id=session_id,
        resume_candidate_id=(facts.resume_candidate or {}).get("id"),
        resume_capable=bool(facts.resume_candidate),
        resume_cmd_present=bool((facts.resume_candidate or {}).get("resume_cmd")),
        transcript_writer_available=facts.transcript_writer_available,
        delta_available=delta_available,
        delta_event_count=facts.delta_event_count if delta_available else 0,
        delta_fallback_reason=fallback_reason,
        checkpoint_available=checkpoint_available,
        lease_required=facts.lease_required,
        lease_held=bool(facts.lease_state.get("held")),
        lease_expired=bool(facts.lease_state.get("expired")),
        lease_holder=facts.lease_state.get("holder"),
        steal_requested=steal_requested,
        budget_valid=facts.budget_valid,
        scan_required=facts.scan_required,
        scan_scope=facts.scan_scope,
        launch=request.launch,
        preview=request.preview,
        thread_ambiguous=facts.thread_ambiguous,
        thread_not_found=facts.thread_not_found,
        member_count=len(facts.members),
    )

    return SwitchPlan(
        plan_version=PLAN_VERSION,
        thread_id=facts.thread_id,
        target_provider=facts.target_provider,
        requested_action=requested,
        effective_action=effective_action,
        requested_context_mode=requested_mode,
        effective_context_mode=effective_mode,
        reason_code=reason_code,
        session_id=session_id,
        scan_required=facts.scan_required,
        scan_scope=facts.scan_scope,
        lease_required=facts.lease_required,
        lease_available=lease_available,
        lease_conflict=lease_conflict,
        steal_requested=steal_requested,
        launch_supported=facts.launch_supported,
        launch_argv_preview=facts.launch_argv_preview,
        pending_attach_would_be_written=would.pending_attach_write,
        provider_write=would.provider_write,
        fallback_reason=fallback_reason,
        refusal_reason=refusal_reason,
        delta_available=delta_available,
        delta_event_count=facts.delta_event_count if delta_available else 0,
        checkpoint_available=checkpoint_available,
        warnings=tuple(warnings),
        side_effects=side_effects,
        fingerprint=fp,
    )


def _as_dict(row: Any) -> Dict[str, Any]:
    if row is None:
        return {}
    if isinstance(row, dict):
        return dict(row)
    try:
        return dict(row)
    except (TypeError, ValueError):
        return {}


def _surface_limited(member: Dict[str, Any]) -> bool:
    raw = member.get("raw_metadata") or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return False
    if not isinstance(raw, dict):
        return False
    if raw.get("surface_conflict"):
        return True
    surface = raw.get("surface")
    return bool(surface and surface not in ("cli", ""))


def _launch_argv_preview(request: PlanRequest, action: str,
                         candidate: Optional[Dict[str, Any]]) -> Tuple[str, ...]:
    """argv the engine returns for the action the planner selected.

    This follows the decision; it does not make one. The old version
    re-derived a transport from the flags and showed a transcript-writer
    placeholder for targets that have no writer.
    """
    target = request.target_provider
    if action == "native-resume":
        if candidate and candidate.get("resume_cmd"):
            return tuple(str(candidate["resume_cmd"]).split())
        return ()
    if action == "refused":
        return ()            # nothing executes, so nothing launches
    if action == "transcript":
        if target == "opencode":
            return ("opencode", "--session", "<imported-session-id>")
        return ("<transcript-writer>", target) if target else ()
    if not target:
        return ()
    from .continuity import bundle_command
    argv = bundle_command(target, Path(request.output or "<continuation-bundle>"))
    return tuple(argv or ())


def collect_plan_facts(store: Any, request: PlanRequest) -> PlanFacts:
    """Read current indexed state only. This function never writes or scans."""
    from .budget import parse_budget
    from .continuity import concrete_resume, is_live, resolve_handoff_source
    from .store import lease_state
    from .writers import writer_supported

    src = resolve_handoff_source(
        store,
        thread=request.thread_id or None,
        sessions=tuple(request.sessions) or None,
        source=request.source,
    )
    members = tuple(_as_dict(m) for m in (src.get("members") or []))
    live = tuple(m for m in members if is_live(m) and not src.get("error"))
    retained = len(members) - len(live)

    target = request.target_provider
    # Asked of each member as it is now, not read from the stored columns:
    # a retained row keeps its old `can_resume`, and a label written by an
    # earlier surface rule is not the current answer. The command comes from
    # the same contract, so it exists whenever the answer is yes.
    options = []
    for m in live:
        if target and m.get("provider") == target:
            can, cmd, _why = concrete_resume(m)
            if can and cmd:
                options.append(dict(m, can_resume=True, resume_cmd=cmd))
    candidate = max(
        options,
        key=lambda m: (m.get("updated_at") or 0, m.get("id") or ""),
    ) if options else None

    # R40.1: OpenCode has an official `session import` native importer (not the
    # JSONL file writers in writers.py), so transcript/native-history strategy
    # is available for OpenCode through the official CLI surface.
    writer_available = bool(
        target and (writer_supported(target) or target == "opencode"))
    thread_id = request.thread_id or src.get("thread_id")
    session_id = ((candidate or {}).get("id")
                  or (live[0].get("id") if live else None)
                  or src.get("source_session"))

    delta_available = False
    delta_fallback_reason: Optional[str] = None
    delta_event_count = 0
    if request.requested_context_mode == "delta":
        if request.thread_id:
            from .delta import latest_delta_context
            info = latest_delta_context(store, request.thread_id)
            delta_available = bool(info.get("available"))
            delta_fallback_reason = info.get("fallback_reason")
            delta_event_count = len(info.get("events") or [])
        else:
            delta_fallback_reason = "no_checkpoint"

    checkpoint_available: Optional[bool] = None
    if request.thread_ambiguous or request.thread_not_found or src.get("error"):
        checkpoint_available = None
    elif thread_id:
        from .checkpoint_state import latest_checkpoint_state
        cid, state, _meta = latest_checkpoint_state(store, thread_id)
        checkpoint_available = bool(cid and isinstance(state, dict))
    else:
        checkpoint_available = False

    # The lease protects the WorkThread that will actually be handed off —
    # for a session-scope request that is the thread that owns the sessions
    # (adoption), the same thread the engine leases. Predicting from the
    # explicitly requested id alone understated the side effects.
    lease = {"held": False, "expired": False, "why": "free", "holder": None}
    if thread_id:
        row = store.thread_lease_get(thread_id)
        if row:
            lease = lease_state(row)

    evidence_level: Optional[str] = None
    if target:
        from .capability_matrix import resolve_cell
        try:
            evidence_level = resolve_cell(target, "native_resume")[0]
        except Exception:
            evidence_level = None

    try:
        parse_budget(request.budget)
        budget_valid = True
    except ValueError:
        budget_valid = False

    # The launch preview is derived from the same selection the plan reports.
    _, selection = _decide_transport(
        request, thread_id=thread_id, resume_candidate=candidate,
        writer_available=writer_available)
    argv = _launch_argv_preview(request, selection[0], candidate)

    return PlanFacts(
        thread_id=thread_id,
        target_provider=target,
        session_id=session_id,
        members=members,
        resume_candidate=candidate,
        transcript_writer_available=writer_available,
        delta_available=delta_available,
        delta_fallback_reason=delta_fallback_reason,
        lease_state=dict(lease),
        lease_required=bool(thread_id and target),
        steal_requested=request.steal,
        launch_supported=bool(argv),
        launch_argv_preview=argv,
        scan_required=not bool(os.environ.get("VOYAGER_NO_SYNC")),
        scan_scope=request.scan_scope,
        budget_valid=budget_valid,
        evidence_level=evidence_level,
        delta_event_count=delta_event_count,
        thread_ambiguous=request.thread_ambiguous,
        thread_not_found=bool(request.thread_not_found or src.get("error")),
        retained_members=retained,
        surface_evidence_limited=any(_surface_limited(m) for m in live),
        checkpoint_available=checkpoint_available,
    )


def plan_continuation(store: Any, request: PlanRequest) -> SwitchPlan:
    """Read-only convenience API: collect facts, then decide."""
    return plan_from_facts(request, collect_plan_facts(store, request))
