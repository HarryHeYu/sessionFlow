"""Continuity Engine: compile and synthesize multiple agent sessions into a
coherent Continuation Bundle.

Principles (ROADMAP.md):
1. Work continuation, not session migration.
2. Goal-directed extraction, not history dump.
3. Pointer over prose.
4. Synthesis, not concat (older assistant conclusions are marked superseded).
5. Provenance on every claim (session ids, timestamps).
6. Deterministic compiler in core (no LLM, zero dependencies).
7. One core, many fronts (CLI, MCP, Skill).
"""

from __future__ import annotations

import itertools
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .model import text_of
from .provenance import order_rows_for_l1, session_band
from .ranker import extract_candidate_facts, rank_candidates
from .store import Store
from .util import event_digest, event_ref, fmt_ts
from .winsubprocess import background_subprocess_kwargs

PROMPT_TARGETS = {
    "claude": "claude",
    "codex": "codex",
    "grok": "grok",
}

CONTINUATION_INSTRUCTION = (
    "The file below is a continuation context bundle compiled from previous "
    "AI agent sessions. Read it fully, then pick up the task: honor the "
    "goal, current verified state, decisions and constraints, keep working in "
    "the same repository, and do not redo work that is already done."
)

_USER_MAX = 1200
# R20/I-constraint: when a primary goal is supplied, the verbose user-message
# block used to disappear from `## Goal` and survive only in the ranked-evidence
# section, which budget packing drops/trims first. Keep a short, capped copy in
# the highest-priority section so explicit constraints survive tight budgets.
_GOAL_USER_MAX = 240
_ASST_MAX = 1500
_CMD_MAX = 300
_MAX_COMMANDS = 30
_MAX_ERRORS = 15
_MAX_FILES = 80

#: Assistant messages that carry a proposal or an open item are kept in
#: addition to the session's final message.  Without this a session whose last
#: message is only a progress note loses the alternative it proposed earlier
#: and the work it left unfinished -- issue #14.  Deterministic string
#: matching, no model and no embeddings.
#: Inflected forms are spelled out rather than matched as fragments: the
#: matcher is word-based (see `_keyword_hit`), so a form that is missing here is
#: a signal that never fires — and a missed signal is exactly the regression
#: #14 fixed.  The lists stay short on purpose; every entry is a word that
#: actually marks a proposal or an open item.
_SIGNAL_PROPOSAL = ("propose", "proposes", "proposed", "proposing",
                    "recommend", "recommends", "recommended", "recommending",
                    "suggest", "suggests", "suggested", "suggesting",
                    "instead", "alternative", "alternatives",
                    "option", "options")
_SIGNAL_OPEN = ("not implemented", "still missing", "still open", "still to",
                "still need", "still needs", "not done", "unfinished",
                "todo", "todos", "remaining", "yet to", "not yet",
                "have not", "has not", "haven't", "hasn't")

#: Extra assistant messages kept per session, beyond its final one.
_EXTRA_ASST_PER_SESSION = 3

#: ASCII word characters, used to draw signal-word boundaries.  Deliberately
#: *not* Python's ``\b``: ``\b`` counts CJK as word characters, so ``\boption\b``
#: would miss ``选项option`` — and these messages are routinely mixed
#: CJK/English.  Drawing the boundary on ASCII only means a signal still fires
#: next to Chinese text, a path separator or a command dash, while staying out
#: of longer identifiers.
_ASCII_WORD = r"A-Za-z0-9_"


def _keyword_hit(text_low: str, keyword: str) -> bool:
    """True when ``keyword`` appears in ``text_low`` as a word, not a fragment.

    ``option`` must not fire on ``optional`` and ``have not`` must not fire on
    ``have nothing``: a false positive here promotes an unrelated sentence into
    the continuation bundle and crowds out the real open item.

    A non-ASCII keyword falls back to a plain substring test — Chinese has no
    word separators to anchor to, so a boundary rule would simply never match.
    """
    if not keyword.isascii():
        return keyword in text_low
    pattern = r"(?<![%s])%s(?![%s])" % (
        _ASCII_WORD, re.escape(keyword), _ASCII_WORD)
    return re.search(pattern, text_low) is not None


def _signal_tag(text: str) -> str:
    """Classify an assistant message for the bundle, without asserting truth."""
    low = text.lower()
    if any(_keyword_hit(low, s) for s in _SIGNAL_OPEN):
        return "open"
    if any(_keyword_hit(low, s) for s in _SIGNAL_PROPOSAL):
        return "proposal"
    return "earlier"


def _select_assistant(events, extra: int = _EXTRA_ASST_PER_SESSION):
    """Pick the assistant messages a reader needs, newest first.

    Always the final message (that is where a session stopped), plus up to
    `extra` earlier ones that carry a proposal or an open item.  Returns
    [(event, tag)] with tag in {"latest", "proposal", "open", "earlier"}.

    The tag describes what the message *is* -- a proposal, an open item -- not
    whether it is true or settled.
    """
    asst = [ev for ev in events if ev["kind"] == "assistant" and ev["content"]]
    if not asst:
        return []
    out = [(asst[-1], "latest")]
    seen = {id(asst[-1])}
    for ev in reversed(asst[:-1]):
        if len(out) > extra:
            break
        low = ev["content"].lower()
        if not any(_keyword_hit(low, s)
                   for s in _SIGNAL_PROPOSAL + _SIGNAL_OPEN):
            continue
        if id(ev) in seen:
            continue
        seen.add(id(ev))
        out.append((ev, _signal_tag(ev["content"])))
    return out


def get_bundles_dir() -> Path:
    """Return the default bundle directory, ``~/.voyager/bundles/`` (created).

    ``VOYAGER_HOME`` moves the default application home; ``VOYAGER_BUNDLES_DIR``
    overrides just this sub-directory (the same convention
    ``VOYAGER_CONTEXT_DIR`` uses for hook spills). The default is unchanged when
    neither variable is set.

    The override is used verbatim: a relative path resolves against the cwd and
    ``~`` is expanded.  It is never silently replaced with ``Path.home()``.
    """
    override = os.environ.get("VOYAGER_BUNDLES_DIR")
    if override:
        p = Path(override).expanduser()
    else:
        from .paths import app_home
        p = app_home() / "bundles"
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return p


def _bundle_default_output(name: str, bundles_dir: Optional[Any]) -> Path:
    """Where a bundle lands when the caller did not name an exact file.

    An explicit ``bundles_dir`` (``--bundles-dir`` / ``bundles_dir=``) wins over
    the default location.  A caller-supplied path is used as given — expanded,
    never redirected to HOME — because the whole point of the parameter is that
    the caller chose it.  Creation is left to the single write path, which
    reports a real error instead of falling back.
    """
    if bundles_dir:
        return Path(bundles_dir).expanduser() / name
    return get_bundles_dir() / name


_WRITE_SEQ = itertools.count()

#: How many times an atomic replace is retried on Windows before giving up.
#: Five attempts 50 ms apart is well under a human's patience and covers the
#: transient "another process has this file open" case.
_REPLACE_ATTEMPTS = 5


def _write_atomic(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` so a reader never sees it half-written.

    A bundle is read back immediately after it is written (``--json`` returns
    the compiled context) and can be read by something else entirely: a
    ``voyager watch`` process, an editor, a test suite.  ``Path.write_text``
    truncates first, so between the truncate and the last write the file is
    short or empty.  Writing to a sibling temp file and ``os.replace``-ing it is
    atomic on POSIX and Windows alike, so a reader sees either the previous
    complete file or the new complete file, and a failure part-way through
    leaves the destination untouched rather than truncated.

    The temp name carries the pid **and** a per-process sequence number, so two
    threads of one process writing the same target cannot collide on the staging
    file.  It is removed on every path, including failure.
    """
    tmp = path.with_name("{0}.tmp-{1}-{2}".format(
        path.name, os.getpid(), next(_WRITE_SEQ)))
    try:
        tmp.write_text(text, encoding="utf-8")
        for attempt in range(_REPLACE_ATTEMPTS):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                # Windows: replacing a file that another process (or a virus
                # scanner, or the search indexer) currently has open fails with
                # PermissionError even though nothing is wrong.  Observed on a
                # CI runner with two writers on one destination.  Retry briefly,
                # then let it through -- a genuine permission problem must still
                # be reported rather than swallowed.
                if attempt == _REPLACE_ATTEMPTS - 1:
                    raise
                time.sleep(0.05)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def get_git_snapshot(repo_root: Optional[str] = None) -> Dict[str, Any]:
    """Capture live git snapshot (branch, HEAD commit, short status) if in a git repo."""
    cwd = repo_root or os.getcwd()
    snapshot: Dict[str, Any] = {
        "is_git": False,
        "branch": "",
        "commit": "",
        "dirty_count": 0,
        "dirty_files": [],
    }
    try:
        # O1: one `status --porcelain=v2 --branch` resolves inside-work-tree,
        # branch, HEAD oid and dirty state (was 4 subprocess calls).  It
        # exits non-zero outside a repository and when git is missing.
        res = subprocess.run(
            ["git", "status", "--porcelain=v2", "--branch"],
            cwd=cwd, capture_output=True, text=True, timeout=10,
            **background_subprocess_kwargs())
        if res.returncode != 0:
            return snapshot
        snapshot["is_git"] = True
        dirty = []
        for ln in res.stdout.splitlines():
            if ln.startswith("# branch.oid "):
                oid = ln[len("# branch.oid "):].strip()
                # an unborn HEAD reports a placeholder, not a sha
                if oid and all(c in "0123456789abcdef" for c in oid.lower()):
                    snapshot["commit"] = oid[:7]
            elif ln.startswith("# branch.head "):
                snapshot["branch"] = ln[len("# branch.head "):].strip()
            elif ln.strip() and not ln.startswith("#"):
                dirty.append(ln)
        snapshot["dirty_count"] = len(dirty)
        snapshot["dirty_files"] = dirty[:15]
    except (subprocess.SubprocessError, OSError):
        pass

    return snapshot


# ---------------------------------------------------------------------------
# L0 -- authoritative WorkThread state
# ---------------------------------------------------------------------------
#
# The tiered context model splits what a continuation carries:
#
#   L0  canonical thread state   small, stable, authoritative
#   L1  recent working set       canonical event order + hard budget
#   L2  historical evidence      searchable, not injected by default
#
# L0-core and the L1 primitive now exist; neither is wired into an automatic
# writer yet.  L0-core is a *projection* of fields the WorkThread already
# owns: nothing here reads session prose and nothing infers meaning.  That is
# the point -- a thread's goal must not be overwritten by whatever the newest
# session happens to be doing.

#: Bumped whenever the L0 block's shape changes.  It is meant to be part of the
#: context cache key, so a cached block is never served under a different format.
CONTEXT_FORMAT_VERSION = 1

#: Format identifiers for the context cache identity.  ``flat`` is the existing
#: continuation bundle; ``tiered-v1`` is L0 + a bounded live Runtime State
#: section + a retrieval hint + a bounded L1 (``build_working_context``).
#: They are different documents for the same thread/provider/budget, so they
#: must never share a cache entry.
CONTEXT_FORMAT_FLAT = "flat"
CONTEXT_FORMAT_TIERED = "tiered-v1"

#: Per-field cap for L0.  A pathologically long explicit value is truncated with
#: an explicit marker; it is never summarised into something that reads better,
#: because an explicit field's authority outranks any heuristic rewrite.
L0_FIELD_MAX_CHARS = 500
L0_TRUNCATION_MARKER = "...[truncated]"
L0_UNKNOWN = "unknown"


def _l0_get(row: Any, key: str) -> Any:
    """Read a field from a mapping or a ``sqlite3.Row``; missing -> ``None``."""
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return None


def _l0_field(value: Any, max_chars: int) -> str:
    """One deterministic line: whitespace-normalised, bounded, never summarised."""
    if value is None:
        return L0_UNKNOWN
    text = " ".join(str(value).split())
    if not text:
        return L0_UNKNOWN
    if max_chars > 0 and len(text) > max_chars:
        keep = max(0, max_chars - len(L0_TRUNCATION_MARKER))
        text = text[:keep] + L0_TRUNCATION_MARKER
    return text


def _l0_latest_member(members: List[Any],
                      order: Optional[List[str]] = None) -> Optional[Any]:
    """The thread's latest session.

    With ``order`` — the canonical handoff order, ids earliest-first — that is
    the last member present in it, which is the same session the continuation
    bundle puts in its headline.  Without it the newest by timestamp, which is
    a total order over the rows alone: ``build_thread_state`` is pure and has
    no store, so a caller that knows the handoff order passes it in rather than
    letting this function guess from the clock.
    """
    if order:
        rank = {sid: i for i, sid in enumerate(order)}
        present = [m for m in members if str(_l0_get(m, "id") or "") in rank]
        if present:
            return max(present, key=lambda m: rank[str(_l0_get(m, "id"))])

    latest = None
    latest_key: Optional[Tuple[Any, Any, str]] = None
    for member in members:
        key = (
            _l0_get(member, "updated_at") or 0,
            _l0_get(member, "started_at") or 0,
            str(_l0_get(member, "id") or ""),
        )
        if latest_key is None or key > latest_key:
            latest, latest_key = member, key
    return latest


def build_thread_state(
    thread: Any,
    members: Any = (),
    *,
    max_field_chars: int = L0_FIELD_MAX_CHARS,
    order: Optional[List[str]] = None,
) -> str:
    """Project a WorkThread's canonical state into a bounded L0 block.

    Pure and offline: no store, no scan, no git, no cache, no mutation of the
    arguments.  The same inputs always produce byte-identical output.

    ``id`` / ``title`` / ``goal`` / ``status`` are the WorkThread's own fields,
    copied verbatim (whitespace-normalised, and truncated with an explicit
    marker if pathologically long).  They are deliberately *not* derived from
    session text: a thread whose goal is "complete the roadmap" must keep that
    goal while the newest session works on "fix a test count".

    ``members`` / ``latest_session_*`` are mechanical counts and lookups over
    the attached sessions.  A missing value reads ``unknown`` rather than being
    inferred from whatever prose happens to be nearby.

    ``order`` is the canonical handoff order (ids, earliest first).  Given it,
    ``latest_session_*`` names the session the thread handed the work to last —
    the same one the continuation bundle headlines.  Without it the newest by
    timestamp is used, which is a total order over the rows alone; a caller
    that has a store should pass ``order`` so the two renderers agree.
    """
    member_list = list(members)
    latest = _l0_latest_member(member_list, order=order)

    lines = [
        "[WorkThread]",
        "context_format_version: %d" % CONTEXT_FORMAT_VERSION,
        "id: %s" % _l0_field(_l0_get(thread, "id"), max_field_chars),
        "title: %s" % _l0_field(_l0_get(thread, "title"), max_field_chars),
        "goal: %s" % _l0_field(_l0_get(thread, "goal"), max_field_chars),
        "status: %s" % _l0_field(_l0_get(thread, "status"), max_field_chars),
        "members: %d" % len(member_list),
        "latest_session_provider: %s" % _l0_field(
            _l0_get(latest, "provider") if latest is not None else None,
            max_field_chars),
        "latest_session_id: %s" % _l0_field(
            _l0_get(latest, "id") if latest is not None else None,
            max_field_chars),
    ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# L1 -- bounded active working context
# ---------------------------------------------------------------------------
#
# L1 is the newest contiguous window of *complete turns* over the canonical
# event order, under a hard byte budget.  Canonical order is structural, never
# chronological: sessions appear in the order the caller passes them (the
# thread's own attach order), and events within a session appear in store
# order (``ORDER BY seq, id``).  Timestamps are never consulted for selection
# -- a provider with broken clocks must not be able to move what "newest"
# means.
#
# A turn starts at every ``user`` event and runs to the next one; the leading
# non-user events of a session form that session's first turn, and turns never
# span sessions.  Packing walks backward (newest turn first) and stops at the
# first turn that does not fit whole -- older turns are L2 material,
# retrievable via show/search/bundle, never silently rewritten.  One
# exception: when the newest turn alone exceeds the budget, its older events
# are dropped behind an explicit marker (its tail -- the newest evidence --
# is what survives) and the document still stays under the budget.

#: Shown in place of the dropped head when the newest turn alone exceeds the
#: budget.  An explicit marker, never a silent cut.
L1_TRUNCATION_MARKER = (
    "[L1: older events of the newest turn dropped to fit the byte budget]")

#: Default hard byte budget of the L1 section inside a tiered-v1 document.
L1_DEFAULT_HARD_MAX_BYTES = 16384


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


def _utf8_tail(text: str, limit: int) -> str:
    """The largest suffix of ``text`` fitting ``limit`` UTF-8 bytes.

    Never starts the kept chunk inside a multibyte character, so the same
    input always clips at the same character.
    """
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    chunk = raw[len(raw) - limit:]
    i = 0
    while i < len(chunk) and (chunk[i] & 0xC0) == 0x80:
        i += 1
    return chunk[i:].decode("utf-8", "replace")


def _l1_event_line(ev: Any, provider: str, native_id: str) -> str:
    """Provenance-bound lines; empty when the event carries no evidence.

    Structured metadata renders as indented field lines under the event:
    ``file_path`` (which file the event touched) and ``exit_code`` (whether
    the command succeeded).  Both are plain facts, not heuristics.  stdout,
    stderr and diff are deliberately not rendered -- they are unbounded free
    text, and the byte budget is the only cap a transcript needs.
    """
    body = text_of(ev["content"]) or (ev["command"] or "")
    body = body.strip()
    file_path = ev["file_path"]
    exit_code = ev["exit_code"]
    if not body and file_path is None and exit_code is None:
        return ""
    seq = ev["seq"] if ev["seq"] is not None else "-"
    lines = ["[{0}:{1} #{2}] {3}:".format(provider, native_id, seq, ev["kind"])]
    if body:
        lines[0] += " " + body
    if file_path is not None:
        lines.append("  file_path: {0}".format(file_path))
    if exit_code is not None:
        lines.append("  exit_code: {0}".format(exit_code))
    return "\n".join(lines)


def _imported_copy_ids(store: Store, rows: Any, thread_id: str = "") -> frozenset:
    """(sid, seq) of text events that are imported copies of a turn in ANOTHER
    member session.

    After A→B→A a native session imported from this thread (the OpenCode
    official import) sits in the thread beside the chat it was copied from,
    holding a copy of the same turns.  Fed to the next agent as L1 "active
    working context" that copy is one history shown twice, and it spends the
    bounded window on a duplicate.  R50-A: only a session recorded by the
    official import pending record is a copy candidate; two ordinary sessions
    with coincidentally equal text/role/timestamp are both kept.  The rule is
    the one the import payload uses (``opencode_import._drop_imported_copies``).
    Timestamps never decide the order of anything.  The store is only read.
    """
    from .integrations import opencode_import as oci

    ordered: List[Tuple[float, int, int, Any]] = []
    for member_ord, row in enumerate(rows):
        for r in store.q(
                "SELECT kind, role, content, ts, seq, sid, tool_name, origin, id "
                "FROM events WHERE sid=? ORDER BY ts, seq, id", (row["id"],)):
            ordered.append((float(r["ts"] or 0), int(r["seq"] or 0), member_ord, r))
    ordered.sort(key=lambda item: item[:3])
    events = [item[3] for item in ordered]
    kept = {(r["sid"], r["seq"]) for r in oci._drop_imported_copies(
        events, oci.import_records(store, thread_id))}
    return frozenset((r["sid"], r["seq"]) for r in events
                     if (r["sid"], r["seq"]) not in kept)


def _l1_turn_texts(store: Store, session_rows: List[Any],
                   skip: Any = frozenset()) -> List[str]:
    """Serialize every turn, oldest first, over the canonical event order.

    ``skip`` holds (sid, seq) keys of imported copies that must not be shown
    as history a second time (see :func:`_imported_copy_ids`).
    """
    turns: List[str] = []
    for row in session_rows:
        provider, native = row["provider"], row["native_id"]
        current: List[str] = []
        for ev in store.events(row["id"]):    # canonical: ORDER BY seq, id
            if (ev["sid"], ev["seq"]) in skip:
                continue
            if ev["kind"] == "user" and current:
                turns.append("\n".join(current))
                current = []
            line = _l1_event_line(ev, provider, native)
            if line:
                current.append(line)
        if current:
            turns.append("\n".join(current))
    return turns


def _l1_header(hard_max: int) -> str:
    """Fixed banner whose every byte is known before any packing happens, so
    the budget splits exactly between header and payload."""
    return "\n".join([
        "[L1 Active Working Context]",
        "selection: newest-first over canonical event order (sessions follow "
        "the canonical order supplied by the caller, events by seq then id), "
        "complete turns only",
        "budget: %d bytes hard; when the newest turn alone exceeds it, older "
        "events of that turn are dropped with a marker" % hard_max,
        "",
    ])


def _runtime_state(repo_hint: Optional[str], max_field_chars: int) -> str:
    """Bounded live machine state at compile time.

    Deliberately outside L0/L1/L2: nothing here comes from session history.
    A missing or failed git probe degrades to ``unknown`` -- a runtime probe
    must never be able to fail the continuation -- and the same snapshot
    always renders byte-identically.  The dirty *count* is included, the
    dirty file list is not: the count already says "not a clean tree".
    """
    if repo_hint:
        snap = get_git_snapshot(repo_hint)
    else:
        snap = {"is_git": False, "branch": "", "commit": "", "dirty_count": 0}
    return "\n".join([
        "[Runtime State]",
        "repository: %s" % _l0_field(repo_hint, max_field_chars),
        "branch: %s" % _l0_field(snap["branch"], max_field_chars),
        "HEAD: %s" % _l0_field(snap["commit"], max_field_chars),
        "dirty: %s" % ("%d file(s)" % snap["dirty_count"]
                       if snap["is_git"] else "unknown"),
        "",
    ])


def build_working_context(
    store: Store,
    session_rows: Any,
    *,
    hard_max: int,
    skip: Any = frozenset(),
) -> str:
    """Bounded L1: the newest complete turns under a hard byte budget.

    Read-only and offline: the store is only queried, never written; no git,
    no cache, no LLM.  The same store state and the same ``session_rows``
    order always produce byte-identical output.

    Deterministic contracts (pinned by tests, no importance scoring):

    - selection order is the canonical event order -- sessions follow the
      canonical order supplied by the caller, events by ``seq, id``;
      timestamps never decide what is newest;
    - the packing unit is a complete turn; a turn that does not fit whole is
      dropped entirely (older turns are L2 material, not partially inlined);
    - ``hard_max`` is a hard UTF-8 byte bound on the whole document;
    - priority is recency only -- newest turns first;
    - when the newest turn alone exceeds the budget, its older events are
      dropped with ``L1_TRUNCATION_MARKER`` and its tail -- the newest
      evidence -- survives.

    ``skip`` (see :func:`_imported_copy_ids`) removes imported copies from the
    input; it never reorders what remains.

    ``hard_max`` below the fixed header size raises ``ValueError``: there is
    no honest way to honor the bound and keep the banner.
    """
    header = _l1_header(hard_max)
    header_len = _utf8_len(header)
    if hard_max < header_len:
        raise ValueError(
            "hard_max %d is smaller than the fixed L1 header (%d bytes)"
            % (hard_max, header_len))

    turns = _l1_turn_texts(store, list(session_rows or ()), skip)
    room = hard_max - header_len          # bytes left for the payload

    packed: List[str] = []
    used = 0
    for turn in reversed(turns):          # newest first: recency is the only priority
        cost = _utf8_len(turn) + (2 if packed else 0)   # "\n\n" between turns
        if used + cost > room:
            break             # first whole turn that does not fit ends the window
        packed.append(turn)
        used += cost

    if packed:
        payload = "\n\n".join(reversed(packed))   # chronological presentation
    elif turns:
        # The newest turn alone busts the budget: keep its tail (the newest
        # evidence), drop its head behind the explicit marker.
        avail = room - _utf8_len(L1_TRUNCATION_MARKER) - 1
        payload = (L1_TRUNCATION_MARKER + "\n" + _utf8_tail(turns[-1], avail)
                   if avail > 0 else "")
    else:
        payload = ""

    return header + payload


def _l1_turns_indexed(store: Store, rows: Any,
                      skip: Any = frozenset()) -> List[Tuple[int, int, str]]:
    """[(row_index, turn_index, turn_text)] oldest-first.

    Mirrors ``_l1_turn_texts`` exactly, but keeps the coordinates so the caller
    can decide *which* turns to keep and then render them in canonical order.
    """
    out: List[Tuple[int, int, str]] = []
    for ri, row in enumerate(rows):
        provider, native = row["provider"], row["native_id"]
        current: List[str] = []
        ti = 0
        for ev in store.events(row["id"]):        # canonical: ORDER BY seq, id
            if (ev["sid"], ev["seq"]) in skip:
                continue
            if ev["kind"] == "user" and current:
                out.append((ri, ti, "\n".join(current)))
                current = []
                ti += 1
            line = _l1_event_line(ev, provider, native)
            if line:
                current.append(line)
        if current:
            out.append((ri, ti, "\n".join(current)))
    return out


def build_l1_banded(store: Store, rows: Any, *, hard_max: int,
                   skip: Any = frozenset()) -> str:
    """Band-prioritized L1 with a NON-EVICTING reserve.

    Invariant: if STRONG content fits in L1, adding a WEAK/UNKNOWN reserve must
    never make that STRONG content disappear.  The reserve is *best effort*, not
    an entitlement; when it does not fit alongside STRONG it is skipped.

    Priority is therefore STRONG > UNKNOWN coverage > WEAK coverage, and it only
    decides *which turns are selected*.  Rendering is always canonical order --
    band priority never rewrites the historical sequence.

    Phase A  STRONG core (whole turns, newest first, under the full budget)
    Phase B  one complete turn each for the newest UNKNOWN / newest WEAK, added
             only if it does not evict an already-selected STRONG turn
    Phase C  leftover fill: remaining STRONG -> UNKNOWN -> WEAK

    BOOTSTRAP_ONLY never contributes.  Deterministic, offline, and the hard
    UTF-8 bound is always respected.
    """
    row_list = list(rows)
    bands = {r["id"]: session_band(store.con, r["id"])[0] for r in row_list}
    indexed = _l1_turns_indexed(store, row_list, skip)

    header = _l1_header(hard_max)
    room = hard_max - _utf8_len(header)
    texts = {(ri, ti): text for ri, ti, text in indexed}

    chosen: List[Tuple[int, int]] = []
    used = 0

    def _take(key: Tuple[int, int]) -> bool:
        nonlocal used
        cost = _utf8_len(texts[key]) + (2 if chosen else 0)
        if used + cost > room:
            return False
        chosen.append(key)
        used += cost
        return True

    by_band: Dict[str, List[Tuple[int, int]]] = {"STRONG": [], "UNKNOWN": [], "WEAK": []}
    for ri, ti, _text in indexed:
        band = bands[row_list[ri]["id"]]
        if band in by_band:
            by_band[band].append((ri, ti))

    # Phase A0 -- STRONG fairness.  Every STRONG session *attempts* to contribute
    # its newest complete turn before any session contributes a second one, taken
    # in canonical session order so the oldest sessions are served first.  This is
    # best-effort, not an entitlement: a session whose newest turn does not fit in
    # the remaining room is still skipped, and a tight enough budget can still
    # starve the newest sessions.  It exists because the alternative was measured
    # to be worse -- a 16 KB window gave zcode 17 turns while an 8.9 KB window
    # gave it zero -- not because it guarantees anything.
    newest_per_session: Dict[int, Tuple[int, int]] = {}
    for key in reversed(by_band["STRONG"]):        # newest turn first per session
        newest_per_session.setdefault(key[0], key)
    for ri in sorted(newest_per_session):          # oldest session first
        _take(newest_per_session[ri])

    # Phase A -- STRONG core, newest turn first, whole turns only.
    for key in reversed(by_band["STRONG"]):
        if key not in chosen:
            _take(key)

    # Phase B -- non-evicting diversity: one turn each for the newest UNKNOWN and
    # the newest WEAK session, only when the room is there afterwards.
    for band in ("UNKNOWN", "WEAK"):
        candidates = by_band[band]
        if not candidates:
            continue
        newest_row = max(ri for ri, _ti in candidates)
        newest_turn = max((k for k in candidates if k[0] == newest_row),
                          key=lambda k: k[1])
        _take(newest_turn)                      # skipped cleanly if it does not fit

    # Phase C -- leftover fill in the approved order.
    for band in ("STRONG", "UNKNOWN", "WEAK"):
        for key in reversed(by_band[band]):
            if key in chosen:
                continue
            _take(key)

    if not chosen:
        # Nothing fit: fall back to the builder's own newest-turn handling, which
        # keeps the newest evidence behind an explicit truncation marker.
        return build_working_context(store, row_list, hard_max=hard_max, skip=skip)

    parts = [texts[key] for key in sorted(chosen)]           # canonical order
    return header + "\n\n".join(parts)


#: How the canonical session order was established.  Reported next to the
#: headline so a reader can tell *why* that session leads, rather than being
#: handed a conclusion with no account of how it was chosen.
ORDER_THREAD = "workthread-handoff-order"
ORDER_ACTIVITY = "activity-order"


def canonical_session_order(store: Store, rows: Any,
                            thread: Any = None) -> Tuple[List[Any], str]:
    """The one session order every renderer uses.  Returns (rows, basis).

    Three things that used to be conflated are kept apart:

    * **thread order** — ``thread_sessions.ord``, the persisted handoff
      sequence.  It is what this function returns when the rows are a
      WorkThread's members, and it is the only ordering that survives a
      re-scan: an old session whose provider file is touched again must not
      jump to the front of the work.
    * **latest activity** — ``updated_at``.  Reported as provenance, never
      used to *select* here.
    * **relevant conclusion** — a goal-conditioned judgement made further down
      (``Goal-ranked evidence``), on evidence, not on recency.

    Rows that belong to no thread — a bare ``merge`` of sessions, say — fall
    back to a *total* order over ``(started_at, updated_at, id)``.  Total
    matters: two sessions sharing a timestamp must still order the same way on
    every run.
    """
    row_list = list(rows)
    if not row_list:
        return [], ORDER_ACTIVITY

    tid = None
    if thread is not None:
        # Accept either a thread row or its id: callers usually have the id
        # already, and re-reading the row just to learn it would be noise.
        tid = thread if isinstance(thread, str) else _l0_get(thread, "id")
    if tid:
        rank = {sid: i for i, sid in enumerate(store.thread_member_ids(tid))}
        members = [r for r in row_list if r["id"] in rank]
        others = [r for r in row_list if r["id"] not in rank]
        if members:
            # Members in handoff order; anything that is not a member keeps the
            # caller's order after them (the tiered renderer's existing
            # contract, now shared).
            return (sorted(members, key=lambda r: rank[r["id"]]) + others,
                    ORDER_THREAD)

    return (
        sorted(row_list,
               key=lambda r: (r["started_at"] or 0, r["updated_at"] or 0,
                              str(r["id"]))),
        ORDER_ACTIVITY,
    )


def _most_recently_active(rows: List[Any]) -> Optional[Any]:
    """The row whose provider file changed last.  Provenance, not a verdict."""
    best = None
    best_key: Optional[Tuple[Any, Any, str]] = None
    for r in rows:
        key = (r["updated_at"] or 0, r["started_at"] or 0, str(r["id"]))
        if best_key is None or key > best_key:
            best, best_key = r, key
    return best


def _event_ref(ev: Any) -> str:
    """`· seq N · #digest` -- a locator that can also say it went stale.

    `seq` alone is not enough.  Measured on the codex and grok adapters,
    inserting or deleting a line in the middle of a transcript leaves only 3/5
    and 2/5 of recorded references pointing at the same content: the seq still
    resolves, it just resolves to a different event.  The digest turns that
    silent misdirection into something a reader can notice.

    What it does *not* do: say anything about whether the content is true.  A
    matching digest means "this is the event the reference was made from", never
    "this event is correct".
    """
    return event_ref(ev)


def build_continuation_bundle(
    store: Store,
    session_rows: List[Any],
    goal: Optional[str] = None,
    live_git: bool = True,
    thread: Any = None,
    checkpoint_state: Optional[Dict[str, Any]] = None,
) -> str:
    """Synthesize N session rows into a structured Continuation Bundle (Markdown).

    ``thread`` is optional but decides the session order: given it, the bundle
    follows the WorkThread's persisted handoff order, which is the same order
    the tiered renderer uses.  Without it the rows are ordered by activity.
    Either way the order is stated in the output, so the two renderers cannot
    quietly tell a different story about the same thread.
    """
    from .checkpoint_state import (
        latest_checkpoint_state, render_bundle_section,
    )

    tid = None
    if thread is not None:
        tid = thread["id"] if hasattr(thread, "keys") else str(thread)
    # One git probe for the whole bundle (CE2 + live snapshot section). The
    # observed HEAD is passed to render_bundle_section so the checkpoint's
    # historical HEAD can be compared without a second subprocess call.
    repo_hint = None
    if thread is not None and hasattr(thread, "keys"):
        repo_hint = _l0_get(thread, "repo_root")
    if not repo_hint:
        for r in reversed(session_rows or ()):
            repo_hint = _l0_get(r, "repo_root") or _l0_get(r, "cwd")
            if repo_hint:
                break
    git_info = get_git_snapshot(repo_hint) if live_git else None
    live_head = (git_info["commit"] or None) if git_info else None
    cp_section = ""
    if checkpoint_state is not None:
        cp_section = render_bundle_section(checkpoint_state, "explicit",
                                           live_head=live_head).strip()
    elif tid is not None:
        cp_id, cp_state, cp_meta = latest_checkpoint_state(store, tid)
        if cp_state is not None:
            cp_section = render_bundle_section(cp_state, cp_id, cp_meta,
                                               live_head=live_head).strip()

    def header_lines() -> List[str]:
        return ["# Continuation Bundle", ""]

    def state_lines() -> List[str]:
        if not cp_section:
            return []
        return cp_section.split("\n") + [""]

    if not session_rows:
        lines = header_lines()
        lines.extend([
            "## Goal", "",
            "**Primary user goal:** {0}".format(goal or "None."), "",
        ])
        lines.extend(state_lines())
        lines.extend([
            "(no sessions provided)", "",
            "## Evidence & Provenance", "",
            "Compiled from 0 session(s): (none)", "",
        ])
        return "\n".join(lines)

    sorted_rows, order_basis = canonical_session_order(store, session_rows, thread)
    # The headline follows the canonical order, not the clock.  A session that
    # merely got re-scanned more recently must not be able to take the headline
    # away from the session the work was actually handed to.
    latest_row = sorted_rows[-1]
    most_recent = _most_recently_active(sorted_rows)

    # Gather events per session
    sess_events: Dict[str, List[Any]] = {}
    for r in sorted_rows:
        sess_events[r["id"]] = store.events(r["id"])

    L: List[str] = header_lines()

    # ---- 1. Goal --------------------------------------------------------
    L.append("## Goal")
    L.append("")
    if goal:
        L.append(f"**Primary user goal:** {goal}")
        L.append("")
        goal_user_msgs = []
        for r in sorted_rows:
            for ev in sess_events[r["id"]]:
                if ev["kind"] == "user" and ev["content"]:
                    goal_user_msgs.append((r, ev))
        goal_user_msgs.sort(key=lambda pair: (pair[1]["ts"] or 0,
                                              str(pair[0]["id"])))
        if goal_user_msgs:
            L.append("**Explicit user instructions from prior sessions:**")
            L.append("")
            for r, ev in goal_user_msgs[:8]:
                text = str(ev["content"]).replace("\n", " ")[:_GOAL_USER_MAX]
                L.append(
                    f"- `{r['provider']}:{r['native_id'][:16]}`: {text}")
            L.append("")
    else:
        # Collect user messages across sessions, then order them by *event*
        # time rather than by session order: with the session order now coming
        # from the thread, relying on it here would have made "Initial request"
        # mean "first session in the thread" instead of "first thing asked".
        all_user_msgs: List[Tuple[Any, Any]] = []
        for r in sorted_rows:
            for ev in sess_events[r["id"]]:
                if ev["kind"] == "user" and ev["content"]:
                    all_user_msgs.append((r, ev))
        all_user_msgs.sort(key=lambda pair: (pair[1]["ts"] or 0, str(pair[0]["id"])))

        if all_user_msgs:
            first_row, first_ev = all_user_msgs[0]
            L.append(
                f"**Initial request** ([{first_row['provider']}:{first_row['native_id'][:16]}] "
                f"at {fmt_ts(first_ev['ts'])}):"
            )
            L.append("")
            L.append(first_ev["content"][: _USER_MAX * 2])
            L.append("")
            if len(all_user_msgs) > 1:
                L.append("**Follow-up user instructions across sessions:**")
                L.append("")
                for r, ev in all_user_msgs[1:]:
                    L.append(
                        f"- [{fmt_ts(ev['ts'])}] `[{r['provider']}:{r['native_id'][:16]}]`: "
                        f"{ev['content'][:_USER_MAX]}"
                    )
                L.append("")
        else:
            L.append("(no user instructions captured)")
            L.append("")

    # ---- 1a. Current Task State (R26) -----------------------------------
    # Goal stays the first section; the explicit checkpoint follows it before
    # any ranked evidence or historical conclusion.
    L.extend(state_lines())

    # ---- 1b. Goal-ranked evidence (Phase 3 / #4) ------------------------
    # Only when a goal is given: same extract+rank pipeline as handoff.
    # Without a goal this section does not exist (pre-Phase-3 semantics).
    top_facts: List[Tuple[Any, float]] = []
    if goal and goal.strip():
        facts = extract_candidate_facts(store, sorted_rows)
        ranked = rank_candidates(facts, goal=goal)
        top_facts = ranked[:12]
        L.append("## Goal-ranked evidence")
        L.append("")
        L.append('goal: "{0}" — top {1} of {2} ranked facts '
                 "(deterministic; each line is provenance-bound):".format(
                     goal, len(top_facts), len(facts)))
        L.append("")
        for f, score in top_facts:
            head = " ".join((f.text or f.command or "").split())[:220]
            L.append("- [{0}] ({1}, score {2}) {3}".format(
                f.provenance, f.kind, score, head))
        L.append("")

    # ---- 2. Conclusion of the session the canonical order ends on ---------
    # NOT "verified state", and deliberately NOT "latest".  What follows is
    # sorted_rows[-1]'s last assistant message: the handoff endpoint when the
    # rows are a WorkThread's members, and merely the newest by activity when
    # they belong to no thread.  Calling both "latest" invited a reader to take
    # a re-scanned old session as the fresher conclusion -- recency is not
    # evidence, and inside a thread the order is not even recency.  The
    # heading therefore names the rule that selected the session, and the two
    # rules get different headings because they are different claims.
    # Nothing here has been checked against tool output or the repository; the
    # sections that do carry evidence (repository snapshot, files, commands,
    # errors) are further down and are labelled as such.
    if order_basis == ORDER_THREAD:
        L.append("## Conclusion of the last session in handoff order")
        why = "last in this WorkThread's handoff order"
    else:
        L.append("## Conclusion of the most recently active session")
        why = "newest by activity (these sessions belong to no WorkThread)"
    L.append("")
    picked = _select_assistant(sess_events[latest_row["id"]])
    if picked:
        # The heading names the rule; the pointer repeats it next to the
        # session id so the two cannot drift apart.  "active session" alone was
        # ambiguous: it could mean the most recently touched file or the end of
        # the handoff chain, and those are different sessions.
        L.append(
            f"**Where work stopped (active session: `{latest_row['provider']}` "
            f"`{latest_row['native_id'][:24]}`, {why}) -- that session's latest "
            f"conclusion, read as what it said rather than as verified fact:**"
        )
        L.append("")
        if len(picked) == 1:
            # The pointer says *which message said this*.  It does not say the
            # message is right -- a reference to an assistant event proves the
            # agent said it, nothing more.
            L.append(picked[0][0]["content"][:_ASST_MAX]
                     + _event_ref(picked[0][0]))
        else:
            # More than one message matters, so label each by what it is.
            # "open" is an unfinished item, not a completed claim.
            for ev, tag in picked:
                snippet = ev["content"].strip().replace("\n", " ")[:_ASST_MAX]
                L.append(f"- **{tag}:** {snippet}{_event_ref(ev)}")
        L.append("")
        # When the clock and the handoff order disagree, say so instead of
        # silently picking one.  Being touched more recently is not evidence
        # that a conclusion is more correct, but the reader is entitled to know
        # which session it was.
        if (most_recent is not None
                and most_recent["id"] != latest_row["id"]):
            L.append(
                f"> Note: the most recently *active* session is "
                f"`[{most_recent['provider']}:{most_recent['native_id'][:16]}]` "
                f"({fmt_ts(most_recent['updated_at'])}) -- later in time, earlier "
                f"in the handoff order. Its conclusion is listed below with the "
                f"others; activity time is not evidence that it is more correct."
            )
            L.append("")
    else:
        L.append("(no assistant conclusion captured in the active session)")
        L.append("")

    # ---- 3. Other sessions' conclusions (same standing, not superseded) ---
    # These used to be filed under "may be superseded", which silently
    # demoted an older session's outstanding work the moment a newer session
    # said anything at all.  A newer session is not evidence that an older one
    # was wrong: both are assistant statements, and both are listed with their
    # source so a conflict stays visible instead of being flattened.
    older_conclusions: List[str] = []
    for r in sorted_rows[:-1]:
        for ev, tag in _select_assistant(sess_events[r["id"]]):
            ts_str = fmt_ts(ev["ts"] or r["updated_at"])
            snippet = ev["content"].strip().replace("\n", " ")[:250]
            marker = "" if tag == "latest" else f" [{tag}]"
            older_conclusions.append(
                f"- `[{r['provider']}:{r['native_id'][:16]}]` ({ts_str})"
                f"{marker}: {snippet}"
            )

    if older_conclusions:
        L.append("## Other sessions' conclusions")
        L.append("")
        L.append(
            "> Note: These are the other sessions' latest conclusions. A newer "
            "session is not automatically more correct -- where they disagree "
            "with the section above, keep both readings and check the repository "
            "snapshot, files and commands below before deciding."
        )
        L.append("")
        for item in older_conclusions:
            L.append(item)
        L.append("")

    # ---- 4. Live git snapshot -------------------------------------------
    if git_info is not None and git_info["is_git"]:
        L.append("## Current repository state (live snapshot)")
        L.append("")
        L.append(f"- Git Branch: `{git_info['branch']}`")
        if git_info["commit"]:
            L.append(f"- HEAD Commit: `{git_info['commit']}`")
        if git_info["dirty_count"] == 0:
            L.append("- Working Tree: clean")
        else:
            L.append(f"- Working Tree: {git_info['dirty_count']} uncommitted change(s)")
            for df in git_info["dirty_files"]:
                L.append(f"  `{df}`")
        L.append("")

    # ---- 5. Files touched across sessions -------------------------------
    all_files: List[str] = []
    for r in sorted_rows:
        for ev in sess_events[r["id"]]:
            if ev["file_path"]:
                all_files.append(ev["file_path"])
            if ev["files_json"]:
                try:
                    all_files.extend(json.loads(ev["files_json"]))
                except json.JSONDecodeError:
                    pass

    seen_files = set()
    dedup_files = [f for f in all_files if not (f in seen_files or seen_files.add(f))][:_MAX_FILES]
    # Phase 3: with a goal, shrink the file list to what the ranked facts
    # touched (never to empty — the unfiltered list is the fallback).
    if goal and top_facts:
        goal_files = {p for f, _ in top_facts for p in f.paths}
        if goal_files:
            narrowed = [f for f in dedup_files if f in goal_files]
            if narrowed:
                dedup_files = narrowed
    if dedup_files:
        L.append("## Files touched across sessions")
        L.append("")
        for f in dedup_files:
            L.append(f"- `{f}`")
        L.append("")

    # ---- 6. Commands executed -------------------------------------------
    # A command's outcome lives on its *result* event, not on the call, so the
    # two have to be joined by call id.  Codex records `function_call_output`
    # as `tool_result` carrying `exit_code`; the call itself never has one.
    # Reading `exit_code` off the call therefore yielded None for every codex
    # command, so the bundle printed "pytest -q" with no status and
    # "Errors encountered" never fired -- a failed command was in the index and
    # invisible in the bundle, which is exactly where a claim like "all tests
    # pass" needs contradicting.
    outcome: Dict[str, Tuple[Any, str, Any]] = {}
    for r in sorted_rows:
        for ev in sess_events[r["id"]]:
            if ev["kind"] == "tool_result" and ev["tool_call_id"]:
                # The result's `seq` travels with its exit code: a row id is not
                # a stable identity (it is a rowid, reallocated when a session is
                # re-indexed), but (session, seq) is.  A reader who wants to
                # re-check the evidence needs something that still points at the
                # same event after the next scan.
                outcome[str(ev["tool_call_id"])] = (
                    ev["exit_code"], ev["tool_output"] or "", ev)

    def _outcome_of(ev: Any) -> Tuple[Any, str, Any]:
        """(exit_code, output, result_event) for a tool_call, from its result.

        The whole result event travels, not just its seq: the reference needs
        the digest too, and that needs the content.
        """
        rc = ev["exit_code"]
        if rc is None and ev["tool_call_id"]:
            return outcome.get(str(ev["tool_call_id"]), (None, "", None))
        return rc, "", ev

    all_cmds: List[Tuple[Any, str, Any, Any]] = []
    for r in sorted_rows:
        for ev in sess_events[r["id"]]:
            if ev["kind"] == "tool_call" and ev["command"]:
                rc, _out, res_ev = _outcome_of(ev)
                all_cmds.append((ev["ts"], ev["command"], rc, res_ev))

    if all_cmds:
        L.append("## Commands executed")
        L.append("")
        seen_cmds = set()
        dedup_cmds = []
        for ts, cmd, rc, res_ev in reversed(all_cmds):
            norm = " ".join(str(cmd).split())
            if norm not in seen_cmds:
                seen_cmds.add(norm)
                dedup_cmds.append((ts, norm, rc, res_ev))
        dedup_cmds.reverse()

        # Phase 3: with a goal, shrink to the commands the ranked facts ran
        # (never to empty — the unfiltered list is the fallback).
        if goal and top_facts:
            goal_cmds = {" ".join((f.command or "").split())
                         for f, _ in top_facts if f.command}
            if goal_cmds:
                narrowed = [c for c in dedup_cmds if c[1] in goal_cmds]
                if narrowed:
                    dedup_cmds = narrowed

        for ts, cmd_str, rc, res_ev in dedup_cmds[-_MAX_COMMANDS:]:
            rc_s = f"  # exit {rc}" if rc is not None else ""
            L.append(f"- `{cmd_str[:_CMD_MAX]}`{rc_s}{_event_ref(res_ev) if res_ev else ''}")
        L.append("")

    # ---- 7. Errors encountered ------------------------------------------
    all_errs: List[str] = []
    for r in sorted_rows:
        for ev in sess_events[r["id"]]:
            if ev["kind"] == "error" and ev["content"]:
                all_errs.append(
                    f"[{fmt_ts(ev['ts'])}] {ev['content'][:250]}{_event_ref(ev)}")
            elif ev["kind"] == "tool_call" and ev["command"]:
                rc, out, res_ev = _outcome_of(ev)
                if rc in (0, None):
                    continue
                cmd_short = " ".join(str(ev["command"]).split())[:200]
                # One line of what the command actually printed, so the failure
                # is legible without opening the session.  Bounded: the point is
                # to contradict or confirm a claim, not to paste a log.
                tail = ""
                if out:
                    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
                    if lines:
                        tail = " -- " + lines[-1][:120]
                all_errs.append(
                    f"[{fmt_ts(ev['ts'])}] exit {rc}: `{cmd_short}`{tail}"
                    f"{_event_ref(res_ev) if res_ev else ''}")

    if all_errs:
        L.append("## Errors encountered")
        L.append("")
        seen_errs = set()
        dedup_errs = [e for e in all_errs if not (e in seen_errs or seen_errs.add(e))][:_MAX_ERRORS]
        for item in dedup_errs:
            L.append(f"- {item}")
        L.append("")

    # ---- 8. Evidence & Provenance ---------------------------------------
    L.append("## Evidence & Provenance")
    L.append("")
    L.append(f"Compiled from {len(sorted_rows)} session(s):")
    L.append("")
    for r in sorted_rows:
        prov = r["provider"]
        nid = r["native_id"]
        t_span = f"{fmt_ts(r['started_at'])} → {fmt_ts(r['updated_at'])}"
        title = r["title"] or "(no title)"
        counts = f"{r['message_count']} msgs / {r['tool_count']} tools"
        repo = f" repo=`{r['repo_root'] or r['cwd'] or '?'}`"
        # Whether the evidence can still be re-checked is part of provenance,
        # not a detail: "this came from session X" and "session X is still
        # readable" are different statements, and a reader who cannot tell them
        # apart will treat an unreachable claim as a re-checkable one.
        state = None
        try:
            state = r["source_state"]
        except (IndexError, KeyError):
            state = None
        note = ""
        if state and state != "ACTIVE_SOURCE":
            note = (f" — **source not available** (`{state}`): the original "
                    f"transcript can no longer be re-checked, so these claims "
                    f"stay as reported, not verified")
        L.append(f"- **{prov}** `{nid}`: {title} ({counts}, {t_span}{repo}){note}")
    L.append("")

    # R41: same bounded note as the tiered bundle -- earlier sessions of a
    # default project thread's project are retrievable, never adopted.
    if thread is not None:
        try:
            from .project_identity import project_history_note
            note_text = project_history_note(store, thread)
        except Exception:
            note_text = ""
        if note_text:
            L.extend([note_text, ""])

    return "\n".join(L)


def build_tiered_bundle(
    store: Store,
    thread: Any,
    members: Any = (),
    session_rows: Optional[List[Any]] = None,
    *,
    max_field_chars: int = L0_FIELD_MAX_CHARS,
    l1_hard_max: int = L1_DEFAULT_HARD_MAX_BYTES,
    exclude_session_id: Optional[str] = None,
    checkpoint_state: Optional[Dict[str, Any]] = None,
) -> str:
    """Compose tiered-v1: L0 + Runtime State + retrieval hint + bounded L1.

    tiered-v1 = authoritative L0, a bounded live Runtime State section, ONE
    authoritative retrieval hint, and the bounded L1 working window.

    The *session order* is established here, at the composition boundary, so
    production correctness never depends on the caller remembering to sort:
    the composition layer establishes canonical session order from
    ``thread_sessions.ord`` (via ``store.thread_member_ids``), and events
    within a session stay in store order (``seq, id``).  Rows that are not
    thread members keep their given order after the members.  Timestamps are
    never consulted for ordering.

    Section order is a graceful-degradation contract, not cosmetics: the
    document leads with everything a head-truncating surface (the Claude
    SessionStart hook keeps the first 9000 UTF-16 code units and spills the
    rest) must not lose -- L0, Runtime State and the retrieval hint -- and
    only then spends bytes on the L1 transcript window.  The hint appears
    exactly once; it is never duplicated at the tail.

    ``exclude_session_id`` (identity-based, G3-B self-echo suppression):
    at SessionStart the *calling* session is a thread member whose only
    content is provider bootstrap echo (AGENTS.md instructions, permission
    notices) -- it is not recent work.  When its exact voyager session id is
    given, that session is dropped from the L1 input only.  Membership,
    pending attach and the hint's full-history scale are untouched, and no
    store row is modified or deleted.  The exclusion is by exact id -- a
    different session with similar-looking content is never filtered.

    Boundedness: L0 is field-capped, Runtime State is a fixed five-line
    section, the hint is a few fixed lines, and the L1 section is under
    ``l1_hard_max`` bytes.  A failed or missing git probe reads ``unknown``
    and the document still compiles.
    """
    rows, _order_basis = canonical_session_order(store, session_rows or (), thread)

    # O2: the L0 "latest session" and the L1 window draw from LIVE members
    # only -- a retained (SOURCE_MISSING/ARCHIVED_CANONICAL) session is
    # history, not the thing to continue from.  The full member list still
    # feeds the L0: the thread owns every one of its sessions.
    live_members = [m for m in members if is_live(m)]
    # The canonical handoff order, established once and used for both the L0
    # "latest session" and the L1 window -- and, via the same helper, by the
    # flat bundle.  `latest_session_*` therefore names the session the work was
    # handed to last, not the session whose provider file was touched last.
    handoff = store.thread_member_ids(thread["id"])
    l0 = build_thread_state(thread, members, max_field_chars=max_field_chars,
                            order=handoff)
    latest = _l0_latest_member(live_members, order=handoff)
    repo_hint = (_l0_get(thread, "repo_root")
                 or (_l0_get(latest, "repo_root") or _l0_get(latest, "cwd")
                     if latest is not None else None))
    runtime = _runtime_state(repo_hint, max_field_chars)
    event_count = sum(len(store.events(r["id"])) for r in rows)
    hint = "\n".join([
        "[Historical Evidence]",
        "full history is not inlined: the store holds %d session(s) / %d "
        "event(s) for this thread." % (len(rows), event_count),
        "Do not retrieve older history before acting when the L0/L1 context "
        "above is sufficient.",
        "Only use Voyager retrieval when:",
        "- the current context is insufficient to continue safely, or",
        "- the user explicitly asks for older history or provenance.",
        "retrieve with: voyager thread show %s / voyager search \"<query>\" / "
        "voyager merge (compiles the flat bundle with the full evidence)"
        % thread["id"],
    ])
    # R41: for a default project thread, earlier sessions of the project are
    # named, not joined -- a shared directory does not make them this task.
    try:
        from .project_identity import project_history_note
        project_note = project_history_note(store, thread)
    except Exception:
        project_note = ""

    # O2: retained sessions keep their history but do not seed the live
    # working window; exclude_session_id (self-echo) stacks on top.
    l1_rows = [r for r in rows
               if is_live(r)
               and r["id"] != exclude_session_id]
    # Phase P2: the band decides which sessions get the limited L1 budget.
    # `build_l1_banded` reserves one turn each for the newest WEAK and newest
    # UNKNOWN session and then hands the rest to the same builder, so turn
    # boundaries, whole-turn preference and the byte bound are unchanged.
    # R47.4: a turn copied into an imported native session is not history a
    # second time; it is dropped from the L1 input by the import payload's
    # own rule.  The store keeps every row and the Shared Timeline is untouched.
    tid = thread["id"] if hasattr(thread, "keys") else str(thread)
    l1 = build_l1_banded(store, l1_rows, hard_max=l1_hard_max,
                         skip=_imported_copy_ids(store, l1_rows, tid))

    from .checkpoint_state import (
        latest_checkpoint_state, render_bundle_section,
    )

    live_head = get_git_snapshot(repo_hint)["commit"] or None
    cp_section = ""
    if checkpoint_state is not None:
        cp_section = render_bundle_section(checkpoint_state, "explicit",
                                           live_head=live_head).strip()
    else:
        cp_id, cp_state, cp_meta = latest_checkpoint_state(store, tid)
        if cp_state is not None:
            cp_section = render_bundle_section(cp_state, cp_id, cp_meta,
                                               live_head=live_head).strip()

    parts = [
        "format: %s" % CONTEXT_FORMAT_TIERED,
        "",
    ]
    if cp_section:
        parts.extend(cp_section.split("\n"))
        parts.append("")
    parts.extend([
        "[L0 Thread State]",
        l0.rstrip("\n"),
        "",
        runtime.rstrip("\n"),
        "",
        hint,
        "",
    ] + ([project_note, ""] if project_note else []) + [
        l1,
    ])
    return "\n".join(parts)


def build_delta_bundle(
    store: Store,
    members: Any,
    thread: Any,
    *,
    checkpoint_id: str,
    state: Dict[str, Any],
    delta_events: List[Dict[str, Any]],
    goal: Optional[str] = None,
    frontier: Optional[Dict[str, Any]] = None,
) -> str:
    """Compile a checkpoint-based Delta Continuation Bundle.

    The checkpoint stays authoritative and comes before new evidence. Runtime
    state is re-read at compile time so a snapshot never presents stale lease,
    pending attach or git state as current.
    """
    from .checkpoint_state import derive_runtime_state, render_bundle_section
    from .delta import render_delta_section

    tid = thread["id"] if hasattr(thread, "keys") else str(thread)
    effective_goal = goal or (state.get("goal") if isinstance(state, dict) else None)
    lines = [
        "# Continuation Bundle",
        "",
        "Context mode: delta",
        "Base checkpoint: {0}".format(checkpoint_id),
        "",
        "## Goal",
        "",
        "**Primary user goal:** {0}".format(effective_goal or "None."),
        "",
    ]
    repo_hint = None
    if hasattr(thread, "keys"):
        repo_hint = _l0_get(thread, "repo_root")
    if not repo_hint:
        for m in members or ():
            repo_hint = _l0_get(m, "repo_root") or _l0_get(m, "cwd")
            if repo_hint:
                break
    # R39 CE2: pass the observed current HEAD so the checkpoint's historical
    # HEAD can be compared without duplicating live branch/dirty state.
    live_head = get_git_snapshot(repo_hint)["commit"] or None
    cp_section = render_bundle_section(state, checkpoint_id,
                                       live_head=live_head).strip()
    if cp_section:
        lines.extend(cp_section.split("\n"))
        lines.append("")
    lines.extend(render_delta_section(delta_events, checkpoint_id,
                                      frontier=frontier).split("\n"))
    lines.append("")

    lines.extend(_runtime_state(repo_hint, L0_FIELD_MAX_CHARS).split("\n"))

    runtime = derive_runtime_state(store, tid)
    lease = runtime.get("lease") or {}
    pending = runtime.get("pending_attach") or []
    latest = runtime.get("latest_session") or {}
    lines.extend([
        "lease: {0}".format(
            "held by {0}".format(lease.get("holder"))
            if lease.get("held") else "free"),
        "pending attach: {0}".format(
            ", ".join(p.get("provider", "?") for p in pending) if pending
            else "none"),
        "latest session: {0}".format(latest.get("session_id") or "none"),
        "",
    ])
    return "\n".join(lines)


def default_bundle_name(session_rows: List[Any]) -> str:
    """Generate a clean, filesystem-safe filename for a bundle.

    A single session keeps a deterministic name: re-exporting the same session
    is meant to land on the same file.

    A multi-session bundle gets a name that is unique **per invocation**.  It
    used to be members + ``int(time.time())``, which is one-second granularity —
    so two merges of the same sessions in the same second targeted the same
    path, and the second silently replaced the first.  That is not only a test
    problem: `merge`, `switch` and any two processes doing the same thing at
    once all share that window, and a reader arriving during the write could see
    a truncated file (see ``_write_atomic``).  Uniqueness is what makes the
    overwrite impossible; atomicity is a separate property and neither one
    substitutes for the other.

    The readable prefix is unchanged, so `bundle-merged-*.md` still globs.
    """
    if not session_rows:
        return "continuation-bundle.md"
    if len(session_rows) == 1:
        srow = session_rows[0]
        native = (srow["native_id"] or "session")[:24]
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in native)
        return f"bundle-{srow['provider']}-{safe}.md"

    # Multi-session bundle
    import time
    ts = int(time.time())
    provs = "-".join(sorted(set(r["provider"] for r in session_rows)))
    uniq = os.urandom(3).hex()
    return f"bundle-merged-{len(session_rows)}sessions-{provs}-{ts}-{uniq}.md"


def bundle_command(target: str, bundle_path: Path) -> Optional[List[str]]:
    """Build a newline-free argv that seeds a target agent with this bundle.

    R40.1: arguments must never contain ``\\n`` — npm ``.cmd`` batch shims on
    Windows pass control to ``cmd.exe`` which truncates ``%*`` at the first
    newline, silently dropping ``Continuation bundle: <path>`` (leaving the
    target with an instruction to read a file whose path never arrived).
    """
    exe = PROMPT_TARGETS.get(target)
    if not exe:
        return None
    native_path = str(bundle_path.resolve())
    return [
        exe,
        f"{CONTINUATION_INSTRUCTION} Continuation bundle: {native_path}",
    ]


# ---------------------------------------------------------------------------
# Unified handoff orchestration (P9) — the ONE engine every entry point
# (CLI switch/continue/handoff/merge, MCP switch/handoff, future UI) calls to
# move work between agents.
#
# Source resolution, the single-writer lease (D13), same-provider native
# resume (D7), the canonical context (D11 Continuation Bundle or the
# single-session handoff package), attach behaviour (the pending record) and
# fallback/recovery all live here.  Callers only render the result.
#
# Contract:
#   * **never prints** — MCP speaks JSON-RPC on stdout, so the engine is mute;
#   * **never launches** — it returns `argv`; the caller decides (and owns the
#     lease-release-on-failure policy that needs the exit code);
#   * **never raises** for expected paths — every outcome is a value;
#   * **never writes a provider file** and **never creates a WorkThread**.
# ---------------------------------------------------------------------------


def is_live(row) -> bool:
    """O2: can this session still feed continuity?

    A session qualifies as a live context source only when its canonical
    state is ACTIVE_SOURCE.  SOURCE_MISSING is retained history (searchable,
    visible) but must not be compiled into a continuation context or offered
    as a native-resume candidate; ARCHIVED_CANONICAL is an explicit archive
    and is likewise excluded.  NULL (pre-migration rows) reads as
    ACTIVE_SOURCE -- it never meant "retained".
    """
    try:
        return (row["source_state"] or "ACTIVE_SOURCE") == "ACTIVE_SOURCE"
    except (IndexError, KeyError):
        return True


def concrete_resume(row) -> Tuple[bool, Optional[str], Optional[str]]:
    """``(can_resume, resume_cmd, reason)`` for one indexed session, as of now.

    The stored columns are a cache of what a past scan concluded, and two
    things make that cache wrong afterwards. Retention keeps ``can_resume``
    when the source file disappears -- the provider then has nothing to
    resume. And the rule that produced a value can have been corrected since
    the row was written. So every reader asks here instead of reading the
    columns; nothing is rewritten, and a retained row is never edited to make
    a claim go away.

    ``reason`` is None when the session is resumable, otherwise
    ``source_missing``, ``unsupported`` or ``surface``. Anything unreadable
    about a row reads as not resumable.
    """
    def _get(key):
        try:
            return row[key] if key in row.keys() else row.get(key)
        except (AttributeError, TypeError, IndexError, KeyError):
            return None

    try:
        if not is_live(row):
            return False, None, "source_missing"
        if _get("provider") == "codex":
            # The one adapter whose answer depends on evidence the row still
            # carries: it re-derives the contract, in both directions.
            from .adapters.codex import resume_contract_for_row
            return resume_contract_for_row(row)
        if _get("can_resume") and _get("resume_cmd"):
            return True, _get("resume_cmd"), None
        return False, None, "unsupported"
    except Exception:
        return False, None, "unsupported"


def resolve_handoff_source(
    store: Store,
    thread: Any = None,
    sessions: Optional[List[Any]] = None,
    source: Any = None,
) -> Dict[str, Any]:
    """Normalise any handoff entry point into one shape.

    Exactly one of:

    * ``thread``   — a WorkThread row or id → **thread scope** (lease +
      pending attach);
    * ``sessions`` — explicit session rows → session scope;
    * ``source``   — one session ref (id / native id / prefix) or row.

    A session-scope call still *adopts* the WorkThread that already owns those
    members, so handing off threaded work by session keeps the lease and the
    pending attach.  A WorkThread is **never created here**: minting a thread
    as a side effect of an export would be a silent schema write, and "one
    thread per accidental handoff" is exactly the kind of state nobody can
    clean up later.  ``voyager merge`` / ``voyager thread create`` are the
    explicit ways to get one.

    Returns ``{thread, thread_id, members, repo_root, source_provider,
    source_session, scope, error}``.  ``error`` is set (with ``members``
    empty) when the reference does not resolve.
    """
    members: List[Any] = []
    t: Any = None

    def _fail(msg: str) -> Dict[str, Any]:
        return {"error": msg, "members": [], "thread": None, "thread_id": None,
                "repo_root": None, "source_provider": None,
                "source_session": None, "scope": None}

    if source is not None:
        if isinstance(source, str):
            row, ambiguous = store.session(source)
            if row is None:
                if ambiguous:
                    return _fail("'{0}' matches {1} sessions — use a longer "
                                 "prefix".format(source, len(ambiguous)))
                return _fail("session not found: {0}".format(source))
            members = [row]
        else:
            members = [source]

    if sessions:
        # Accept session refs as well as rows, the same way `source` does.  The
        # CLI and MCP pass rows, but this is a public entry point and a caller
        # holding ids is an ordinary thing to be; before this, a string entry
        # crashed with `TypeError: string indices must be integers` from deep
        # inside the WorkThread lookup, which breaks the one promise this
        # function makes -- return `error`, never raise.
        resolved: List[Any] = []
        for entry in sessions:
            if isinstance(entry, str):
                row, ambiguous = store.session(entry)
                if row is None:
                    if ambiguous:
                        return _fail("'{0}' matches {1} sessions — use a longer "
                                     "prefix".format(entry, len(ambiguous)))
                    return _fail("session not found: {0}".format(entry))
                resolved.append(row)
            else:
                resolved.append(entry)
        members = resolved

    if thread is not None:
        t = store.thread_get(thread) if isinstance(thread, str) else thread
        if t is None:
            return _fail("thread not found: {0}".format(thread))
        if not members:
            # O2: thread scope compiles from LIVE members only.  Retained
            # history (every source gone) stays in the thread for display and
            # search, but it is not something to continue from.
            members = store.live_thread_members(t["id"])

    if t is None and members:
        # Adopt the WorkThread that already OWNS these sessions —
        # containment, not equality, so handing off one member of a
        # three-member thread still leases that thread.
        owner = store.thread_find_containing([m["id"] for m in members])
        if owner:
            t = store.thread_get(owner)

    tid = t["id"] if t is not None else None
    repo_root = (t["repo_root"] if t is not None else None) or next(
        (m["repo_root"] or m["cwd"] for m in members
         if m["repo_root"] or m["cwd"]), None)
    newest = max(members, key=lambda m: m["updated_at"] or 0) if members else None

    return {
        "thread": t,
        "thread_id": tid,
        "members": members,
        "repo_root": repo_root,
        "source_provider": newest["provider"] if newest else None,
        "source_session": newest["id"] if newest else None,
        "scope": "thread" if tid else "session",
        "error": None,
    }


def handoff_thread(
    store: Store,
    thread: Any = None,
    target: Optional[str] = None,
    goal: Optional[str] = None,
    budget: Optional[str] = None,
    mode: str = "bundle",
    steal: bool = False,
    output: Optional[Path] = None,
    sessions: Optional[List[Any]] = None,
    source: Any = None,
    style: str = "continuation",
    force_bundle: bool = False,
    bundles_dir: Optional[str] = None,
    context_mode: str = "full",
    requested_action: str = "auto",
    export_only: bool = False,
    will_launch: bool = False,
) -> Dict[str, Any]:
    """ONE unified orchestration for handing work to another agent.

    Executes, in order:

      resolve source → git dirty warning → lease (D13) → same-provider native
      resume (D7) XOR transcript (#10) XOR canonical context (D11) → pending
      attach → return ``argv`` for the caller to launch.

    ``style`` picks the canonical context the target agent reads:
    ``"continuation"`` (the multi-session Continuation Bundle, the default) or
    ``"package"`` (the single-session handoff package used by
    ``voyager handoff``).  Both are compiled from the same indexed evidence —
    a presentation choice, not a second continuity model.

    The lease and the pending attach only exist when work actually changes
    hands (a ``target`` is set) *and* there is a WorkThread to protect.
    Otherwise the engine still compiles the context and reports
    ``scope == "session"`` — which is correct, not degraded: a lease protects
    one WorkThread from two concurrent writers, and two independent session
    handoffs are not a thread conflict.

    ``force_bundle`` skips the D7 native-resume shortcut (`voyager switch
    --bundle`).  ``action`` ∈ {``refused``, ``invalid``, ``error``,
    ``native-resume``, ``transcript``, ``bundle``}; ``argv`` is ``None`` when
    the target has no direct launch path (the context file is still written).

    ``will_launch`` is True only when the caller actually launches ``argv``
    (the CLI's ``switch`` / ``--launch``).  The engine itself never launches,
    so the default is False: no native session UUID is preallocated into the
    pending row unless a real process will carry that ``--session-id``.

    ``bundles_dir`` redirects the *default* output directory when ``output`` is
    not given, so a whole run can be kept out of the real home.  ``output`` (an
    exact file path, from ``-o``) always wins over ``bundles_dir`` (a
    directory): naming the file is the more specific request.
    """
    from .budget import apply_budget, parse_budget, resolve_auto_budget

    src = resolve_handoff_source(store, thread=thread, sessions=sessions,
                                 source=source)
    res: Dict[str, Any] = {
        "action": None, "argv": None, "thread_id": src.get("thread_id"),
        "target": target, "lease_token": None, "lease_holder": None,
        "bundle_path": None, "context_path": None, "context_chars": None,
        "pending_recorded": False, "warnings": [], "error": None,
        "error_code": None, "exit_code": None,
        # R30.1: what execution *did*, next to the plan's prediction
        # (`provider_write` on a preview plan is "would"). True only after a
        # transcript was written; a bundle is a Voyager file, not a provider's.
        "provider_write": False, "transcript_path": None,
        "scope": src.get("scope"), "style": style,
        "source_provider": src.get("source_provider"),
        "source_session": src.get("source_session"),
        "member_count": len(src.get("members") or []),
        "launch_supported": None, "budget_info": None,
        # R27 additive context-mode contract. A caller that never asks for
        # delta sees full/full and no fallback reason.
        "requested_context_mode": context_mode,
        "effective_context_mode": context_mode,
        "checkpoint_id": None,
        "delta_event_count": 0,
        "delta_available": None,
        "fallback_reason": None,
        # R28 additive planner fields. The engine remains the only executor;
        # these report the deterministic decision it consumed.
        "plan_version": None,
        "requested_action": requested_action,
        "effective_action": None,
        "plan_fingerprint": None,
        "planner_warnings": [],
        "plan_reason_code": None,
    }
    if context_mode not in ("full", "delta"):
        res.update({
            "action": "invalid",
            "effective_action": "invalid",
            "error_code": "BAD_ARGUMENT",
            "error": "context_mode must be full or delta",
            "exit_code": 2,
        })
        return res
    if src.get("error"):
        res["action"] = "error"
        res["effective_action"] = "error"
        res["error"] = src["error"]
        res["error_code"] = "INVALID_REFERENCE"
        res["exit_code"] = 2
        return res

    tid = res["thread_id"]
    members = src["members"]
    if not members:
        res["action"] = "refused"
        res["effective_action"] = "refused"
        if tid:
            # Say *why* there is nothing to continue: a thread whose members
            # are all retained is a different situation from an empty one.
            retained = store.retained_sessions()
            held = [r["id"] for r in retained
                    if r["id"] in set(store.thread_member_ids(tid))]
            res["retained_members"] = held
            res["error"] = ("thread has no live member sessions"
                            + (" (all {0} member(s) retained: every source "
                               "vanished)".format(len(held)) if held else ""))
            res["error_code"] = "NO_LIVE_MEMBERS"
        else:
            res["error"] = "no source session to hand off"
            res["error_code"] = "NO_SOURCE_SESSION"
        return res

    # -- git dirty warning (never stash/reset; computed once, always) ------
    repo_hint = src["repo_root"]
    snap = get_git_snapshot(repo_hint)
    if snap["is_git"] and snap["dirty_count"]:
        res["warnings"].append(
            "working tree has {0} uncommitted change(s) in {1}".format(
                snap["dirty_count"], repo_hint))

    # -- R28 planner: pure decision before any side effect -----------------
    # The Planner says what should happen; this function remains the ONE engine
    # that leases, writes bundles/transcripts, records pending and returns argv.
    from .planner import PlanRequest, plan_continuation
    planner_request = PlanRequest(
        target_provider=target,
        thread_id=tid,
        requested_action=requested_action,
        requested_context_mode=context_mode,
        preview=False,
        launch=bool(target),
        steal=steal,
        source=None,
        sessions=tuple(members) if not tid else (),
        mode=mode,
        force_bundle=force_bundle,
        output=str(output) if output else None,
        budget=budget,
    )
    plan = plan_continuation(store, planner_request)
    res.update({
        "plan_version": plan.plan_version,
        "requested_action": plan.requested_action,
        "effective_action": plan.effective_action,
        "plan_fingerprint": plan.fingerprint,
        "planner_warnings": [w.code for w in plan.warnings],
        "plan_reason_code": plan.reason_code,
    })
    for warning in plan.warnings:
        if warning.message not in res["warnings"]:
            res["warnings"].append(warning.message)

    # `transcript_unavailable` is deliberately not short-circuited here: the
    # existing transcript branch below produces the detailed unsupported reason
    # and still refuses without falling back to a bundle.
    if plan.refusal_reason and plan.refusal_reason not in (
            "lease_conflict", "transcript_unavailable"):
        reason = plan.refusal_reason
        if reason in ("bad_argument", "bad_context_mode", "invalid_budget"):
            res.update({
                "action": "invalid", "effective_action": "invalid",
                "error_code": "BAD_ARGUMENT", "error": reason.replace("_", " "),
                "exit_code": 2,
            })
        elif reason in ("thread_not_found", "thread_ambiguous"):
            res.update({
                "action": "error", "effective_action": "error",
                "error_code": reason.upper(), "error": reason.replace("_", " "),
                "exit_code": 2,
            })
        else:
            res.update({
                "action": "refused", "effective_action": "refused",
                "error_code": reason.upper(),
                "error": reason.replace("_", " "),
                "exit_code": 1,
            })
        return res

    try:
        tokens = parse_budget(budget)
    except ValueError as e:
        res.update({
            "action": "invalid", "effective_action": "invalid",
            "error_code": "BAD_ARGUMENT", "error": str(e), "exit_code": 2,
        })
        return res
    if tokens is None and budget and budget.strip().lower() == "auto":
        tokens = resolve_auto_budget(target)

    # -- single-writer lease (D13): only when work changes hands in a thread
    lease_token: Optional[str] = None
    if tid and target:
        ok, lease = store.thread_lease_acquire(tid, target, steal=steal)
        if not ok:
            db_locked = isinstance(lease, dict) and bool(lease.get("db_locked"))
            if not lease or db_locked:
                # BEGIN IMMEDIATE could not be taken.  This is a transient
                # database condition, not a lease conflict; it used to be
                # a raw TypeError from `lease["holder"]` (R21/D5).
                res["action"] = "error"
                res["effective_action"] = "error"
                res["error_code"] = "DB_LOCKED"
                res["error"] = "index database is busy; retry shortly"
                res["exit_code"] = 1
                return res
            res["action"] = "refused"
            res["effective_action"] = "refused"
            res["error_code"] = "LEASE_HELD"
            res["error"] = ("thread {0} is leased to {1} pid={2}, "
                            "heartbeat {3:.0f}s ago".format(
                                tid, lease["holder"], lease["pid"],
                                time.time() - (lease["heartbeat_at"] or 0)))
            res["lease_holder"] = lease["holder"]
            res["warnings"].append(
                "pass --steal or run `voyager thread unlock {0} --steal`".format(tid))
            return res
        res["lease_token"] = lease_token = lease["lease_token"]
        res["lease_holder"] = target

    def release_lease(reason: str) -> None:
        """Give back the single-writer lease when a handoff write fails."""
        if tid and lease_token:
            store.thread_lease_release(tid, lease_token, reason=reason)
            res["lease_token"] = None
            res["lease_holder"] = None

    # -- same-provider native resume (D7) -----------------------------------
    # R30.1: transport selection lives in the planner (D23). The engine
    # executes the action the plan reports; it does not derive a second one
    # from `mode` / `force_bundle`, which is how `--plan` and execution came
    # to disagree.
    #
    # A member is a candidate only if `concrete_resume` says so now: the
    # stored `can_resume` may predate the surface rule or outlive the source
    # file (O2: never native-resume a session whose source is gone).
    resumable = []
    for m in members:
        if not (target and m["provider"] == target):
            continue
        can, cmd, _why = concrete_resume(m)
        if can and cmd:
            resumable.append((m, cmd))
    if plan.effective_action == "native-resume":
        if not resumable:
            # Unreachable while planner and engine read the same members; a
            # value, never a silent change of transport (D23).
            release_lease("native-resume-unavailable")
            res["action"] = "refused"
            res["effective_action"] = "refused"
            res["error_code"] = "NATIVE_RESUME_UNAVAILABLE"
            res["error"] = ("no live resumable {0} session to resume".format(target))
            res["exit_code"] = 1
            return res
        cand, resume_cmd = max(
            resumable, key=lambda pair: pair[0]["updated_at"] or 0)
        if tid:
            _, lease = store.thread_lease_acquire(
                tid, target, native_session_id=cand["native_id"],
                pid=os.getpid(), steal=True)   # transfer rotates the token
            res["lease_token"] = lease["lease_token"]
        res["action"] = "native-resume"
        res["effective_action"] = "native-resume"
        res["argv"] = resume_cmd.split()
        res["launch_supported"] = True
        return res

    # -- opt-in transcript transplant (#10, gated) -------------------------
    # Entered exactly when the plan selected an explicitly requested
    # transcript, or refused that explicit request. The refusal detail is
    # produced here because the writer owns the per-provider reason.
    if (plan.effective_action == "transcript"
            or plan.refusal_reason == "transcript_unavailable"):
        from .writers import write_transcript, writer_supported
        if not target:
            res["action"] = "refused"
            res["effective_action"] = "refused"
            res["error_code"] = "TRANSCRIPT_UNAVAILABLE"
            res["error"] = ("transcript transplant needs a target agent (--to)")
            return res
        if target == "opencode":
            return _handoff_opencode_native_import(
                store, tid=tid, members=members, src=src, goal=goal,
                release_lease=release_lease, res=res)
        if not writer_supported(target):
            reason = UNSUPPORTED_REASON_SHORT.get(target, "unverified")
            release_lease("transcript-unsupported")
            res["action"] = "refused"
            res["effective_action"] = "refused"
            res["error_code"] = "TRANSCRIPT_UNAVAILABLE"
            res["error"] = ("transcript transplant unsupported for "
                            "{0}: {1}".format(target, reason))
            return res
        if not tid:
            res["action"] = "refused"
            res["effective_action"] = "refused"
            res["error_code"] = "TRANSCRIPT_UNAVAILABLE"
            res["error"] = ("transcript transplant needs a WorkThread — pass "
                            "--thread, or `voyager merge` the sessions first")
            return res
        try:
            w = write_transcript(store, tid, target)
        except Exception as e:
            # The writer's gates (lease, round-trip, unsupported format) fail
            # loudly. A dangling live lease would refuse the *next* handoff of
            # this thread for a whole heartbeat window, so give it back and
            # report the failure as a value. `write_transcript` has already
            # removed the file it created when its round-trip gate rejected it.
            release_lease("transcript-write-failed")
            res["action"] = "error"
            res["effective_action"] = "error"
            res["error_code"] = "TRANSCRIPT_WRITE_FAILED"
            res["error"] = "cannot write {0} transcript: {1}".format(target, e)
            res["exit_code"] = 2
            return res
        res["action"] = "transcript"
        res["effective_action"] = "transcript"
        res["argv"] = w["resume_cmd"].split()
        res["native_session_id"] = w["native_session_id"]
        res["transcript_path"] = str(w["path"])
        # Actual provider write, as opposed to the plan's prediction.
        res["provider_write"] = True
        res["launch_supported"] = True
        return res

    # -- canonical context (D11 Continuation Bundle / handoff package) -----
    # Budget validation moved above the lease in R28, so an invalid request
    # never acquires a lease that it then has to release.

    # R27: one engine, one context_mode switch. Delta never creates a second
    # handoff path; when unavailable it compiles the legacy full context and
    # reports why the requested mode could not be honoured.
    delta_info = None
    use_delta = False
    if context_mode == "delta":
        from .delta import latest_delta_context
        delta_info = latest_delta_context(store, tid)
        res["delta_available"] = delta_info["available"]
        use_delta = delta_info["available"]
        if use_delta:
            res.update({
                "effective_context_mode": "delta",
                "checkpoint_id": delta_info["checkpoint_id"],
                "delta_event_count": len(delta_info["events"]),
                "fallback_reason": None,
                "style": "continuation",
            })
            text = build_delta_bundle(
                store, members, tid,
                checkpoint_id=delta_info["checkpoint_id"],
                state=delta_info["state"],
                delta_events=delta_info["events"],
                goal=goal,
                frontier=delta_info.get("frontier"))
            default_out = _bundle_default_output(default_bundle_name(members),
                                                 bundles_dir)
        else:
            res.update({
                "effective_context_mode": "full",
                "checkpoint_id": delta_info.get("checkpoint_id"),
                "delta_event_count": 0,
                "fallback_reason": delta_info.get("fallback_reason"),
            })
    else:
        res.update({
            "effective_context_mode": "full",
            "delta_available": None,
        })

    if not use_delta:
        if style == "package" and len(members) == 1:
            # A single session has a Context Package; a WorkThread or a merge
            # has a Continuation Bundle. Asking for "package" with several
            # members degrades to the bundle, and the effective style is
            # reported so the caller's wording follows the file it got.
            from .handoff import build_context_package, default_package_name
            text = build_context_package(store, members[0], goal=goal)
            default_out = (_bundle_default_output(default_package_name(members[0]),
                                                  bundles_dir)
                           if bundles_dir else Path(default_package_name(members[0])))
            res["style"] = "package"
        else:
            text = build_continuation_bundle(store, members, goal=goal, thread=tid)
            default_out = _bundle_default_output(default_bundle_name(members),
                                                 bundles_dir)
            res["style"] = "continuation"
        if context_mode == "delta":
            reason = str(res.get("fallback_reason") or "unavailable").replace("_", " ")
            text = ("Context mode: full\n"
                    "Delta unavailable: {0}\n\n".format(reason) + text)

    packed, info = apply_budget(text, tokens, target=target)
    res["budget_info"] = info

    out = Path(output) if output else default_out
    # Create the directory first and report a failure: falling back to the real
    # home here would put a bundle where the caller explicitly did not ask for
    # it, which is the bug this parameter exists to prevent.
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        release_lease("bundle-dir-failed")
        res["action"] = "error"
        res["effective_action"] = "error"
        res["error_code"] = "BUNDLE_WRITE_FAILED"
        res["error"] = "cannot create bundle directory {0}: {1}".format(
            out.parent, e.strerror or e)
        res["exit_code"] = 2
        return res
    try:
        _write_atomic(out, packed)
    except OSError as e:
        release_lease("bundle-write-failed")
        res["action"] = "error"
        res["effective_action"] = "error"
        res["error_code"] = "BUNDLE_WRITE_FAILED"
        res["error"] = "cannot write bundle {0}: {1}".format(
            out, e.strerror or e)
        res["exit_code"] = 2
        return res
    res["bundle_path"] = res["context_path"] = str(out.resolve())
    res["context_chars"] = len(packed)

    # -- attach + target delivery strategy (R40.1) --------------------------
    # A named target with a hook/plugin/launcher receiver gets a concrete
    # delivery plan (and a pending row carrying any preallocated native id).
    # Handoff export (`handoff`) or target-less compilation keeps the legacy
    # behaviour: compile context, no switch strategy needed.
    res["context_prepared"] = False
    res["delivery_channel"] = "manual"
    res["delivery_strategy"] = "manual_bundle"
    res["receiver_ready"] = False
    res["host_open_required"] = False

    if target and not export_only:
        from .target_delivery import apply_target_delivery
        res["argv"] = None
        res["launch_supported"] = False
        apply_target_delivery(
            store, target, res, out, packed,
            members=members, repo_root=src["repo_root"], goal=goal,
            preallocate_session=will_launch)
    else:
        if tid and target:
            store.pending_record(
                tid, target,
                note="handoff continuation: " + out.name,
                repo_root=src["repo_root"],
                cwd=members[0]["cwd"] if members else None,
                source_provider=src["source_provider"],
                source_session=src["source_session"],
                goal=goal,
                lease_token=lease_token)
            res["pending_recorded"] = True
        if target:
            if res["style"] == "package":
                from .handoff import handoff_command
                res["argv"] = handoff_command(target, out)
            else:
                res["argv"] = bundle_command(target, out)
        res["launch_supported"] = bool(res["argv"])
        if res["argv"]:
            res["delivery_channel"] = "argv"
            res["delivery_strategy"] = "launcher_prompt_argv"
            res["receiver_ready"] = True
            res["context_prepared"] = True
        if tid and lease_token and not res["argv"]:
            store.thread_lease_release(tid, lease_token, reason="no-launch-path")
            res["lease_token"] = res["lease_holder"] = None
            res["warnings"].append(
                "no direct launch path for '{0}' — lease released".format(target))

    # Newly supported switch targets (outside the legacy PROMPT_TARGETS set)
    # must not leave a dead placeholder lease behind on an explicit
    # `--no-launch` preview — otherwise a second consecutive switch immediately
    # hits LEASE_HELD. Legacy claude/codex/grok lease behaviour is unchanged.
    if (tid and res.get("lease_token") and not will_launch
            and target not in PROMPT_TARGETS):
        store.thread_lease_release(
            tid, res["lease_token"], reason="no-launch-requested")
        res["lease_token"] = res["lease_holder"] = None

    res["action"] = "bundle"
    if (target and res["delivery_strategy"] in
            ("manual_bundle", "hook_requires_install", "plugin_requires_install")
            and res.get("argv") is None):
        # Delivery is prepared on disk, but no automatic receiver is in place;
        # exit_code 1 surfaces "not automatically delivered" honestly to callers.
        res["exit_code"] = 1
    res["effective_action"] = "bundle"
    return res


def _handoff_opencode_native_import(
    store: Store,
    *,
    tid: Optional[str],
    members: List[Any],
    src: Dict[str, Any],
    goal: Optional[str],
    release_lease: Any,
    res: Dict[str, Any],
) -> Dict[str, Any]:
    """Official OpenCode `session import` native-history continuation path.

    Creates a fresh native OpenCode session (`ses_...`) in the target project
    directory, verifies by exporting it back, and binds it to the WorkThread's
    pending record with its exact native session id (so later scans attach by
    identity, never by fuzzy single-candidate guessing).  Model calls are never
    made during import.
    """
    from .integrations import opencode_import as oci

    if not tid:
        release_lease("opencode-import-needs-thread")
        res.update({
            "action": "refused", "effective_action": "refused",
            "error_code": "TRANSCRIPT_UNAVAILABLE", "exit_code": 1,
            "error": ("OpenCode native session import needs a WorkThread — pass "
                      "--thread, or `voyager merge` the sessions first"),
        })
        return res

    events, member_sids = oci.collect_thread_text_events(store, tid)
    # Deterministic per (thread, content) so a retry reuses OpenCode's native
    # same-info.id idempotency instead of creating duplicate sessions.
    new_sid = oci.deterministic_session_id(tid, events)
    trow = store.thread_get(tid)
    title = ((trow["title"] if trow and "title" in trow.keys() else None)
             or goal or "Voyager cross-agent continuation")[:80]
    directory = (src.get("repo_root") or
                 (members[0]["cwd"] if members and members[0].get("cwd") else None) or
                 os.getcwd())
    payload = oci.build_import_payload(
        events, session_id=new_sid, title=title, directory=directory)

    r = oci.import_into_opencode(
        payload, directory=directory,
        work_dir=Path(store.db_path).parent)
    if not r.get("ok"):
        release_lease("opencode-import-failed")
        res.update({
            "action": "error", "effective_action": "error",
            "error_code": "IMPORT_FAILED", "exit_code": 1,
            "error": f"OpenCode native session import failed: {r.get('error')}",
            "migration_loss": r.get("loss_report"),
            "delivery_strategy": "native_session_import_failed",
        })
        return res

    sid = r["native_session_id"]
    # Bind lease + pending to the exact native session id we just created.
    try:
        _, lease = store.thread_lease_acquire(
            tid, "opencode", native_session_id=sid,
            pid=os.getpid(), steal=True)
        if lease:
            res["lease_token"] = lease["lease_token"]
    except Exception:
        pass
    store.pending_record(
        tid, "opencode", native_session_id=sid,
        note=f"opencode official session import ({new_sid})",
        repo_root=src.get("repo_root"), cwd=directory,
        source_provider=src.get("source_provider"),
        source_session=src.get("source_session"),
        goal=goal, lease_token=res.get("lease_token"))
    res.update({
        "action": "transcript", "effective_action": "transcript",
        "native_session_id": sid, "argv": r["resume_argv"],
        "launch_supported": True, "provider_write": True,
        "context_prepared": True, "receiver_ready": True,
        "delivery_strategy": "native_session_import",
        "delivery_channel": "import", "host_open_required": False,
        "pending_recorded": True, "verified_export": True,
        "migration_loss": r.get("loss_report") or payload.get("loss_report"),
        "exit_code": 0,
    })
    return res


UNSUPPORTED_REASON_SHORT = {
    "claude": "headless resume probe TIMEOUT",
    "dsh": "synthetic-session resume unverified",
    "zcode": "private SQLite format",
    "cursor": "undocumented KV format",
    "antigravity": "protobuf format",
    "kiro": "no native session CLI",
}