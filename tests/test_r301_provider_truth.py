"""R30.1 — Provider truth: the Codex surface, the resume contract, and the
DSH native-resume contract.

Synthetic fixtures only: no real session ids, paths or message text.

Two stored claims are not trusted any more:

* ``raw_metadata.surface`` used to be derived from ``session_meta.source``,
  which is the *launch context*, not the client. ``source="vscode"`` is written
  by the VS Code extension, by Codex Desktop and by ``codex`` running in VS
  Code's terminal alike, so every terminal session was labelled VS Code and
  denied ``codex resume``.
* ``sessions.can_resume`` is what a past scan concluded. Retention leaves it
  untouched when the source file disappears, and rows indexed before surfaces
  were labelled claim resume for every rollout. The answer is re-derived when
  asked; the stored row is never rewritten.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from voyager import api
from voyager.adapters import codex as cx
from voyager.cli import main
from voyager.model import new_event, new_session
from voyager.store import Store

REPO = "E:/proj/demo"
_ABSENT = object()


def _rollout(path: Path, native: str, *, source=_ABSENT, originator=_ABSENT) -> Path:
    payload = {"session_id": native, "id": native, "cwd": REPO}
    if source is not _ABSENT:
        payload["source"] = source
    if originator is not _ABSENT:
        payload["originator"] = originator
    rows = [
        {"timestamp": "2026-01-01T00:00:00.000Z", "ordinal": 0,
         "type": "session_meta", "payload": payload},
        {"timestamp": "2026-01-01T00:00:01.000Z", "ordinal": 1,
         "type": "response_item",
         "payload": {"type": "message", "role": "user",
                     "content": [{"type": "input_text",
                                  "text": "synthetic r30.1 turn"}]}},
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def _parse(tmp_path, *, source=_ABSENT, originator=_ABSENT, name="s"):
    native = "00000000-0000-0000-0000-0000000000%s" % name
    path = _rollout(tmp_path / ("rollout-%s.jsonl" % native), native,
                    source=source, originator=originator)
    return cx.CodexAdapter().parse(path)


# ===========================================================================
# #4  Codex surface follows the real producer
# ===========================================================================

GUARDIAN = {"subagent": {"other": "guardian"}}

#: (originator, source, surface, resumable). Every pair in the first five
#: rows is taken from real rollout headers on one machine.
PRODUCERS = [
    ("codex-tui", "vscode", "cli", True),        # the TUI in VS Code's terminal
    ("codex-tui", "cli", "cli", True),
    ("codex_vscode", "vscode", "vscode", False),
    ("Codex Desktop", "vscode", "app", False),
    ("codex_exec", "exec", "cli_or_exec", False),
    ("codex-tui", GUARDIAN, "subagent", False),
    ("codex_vscode", GUARDIAN, "subagent", False),
    ("Codex Desktop", GUARDIAN, "subagent", False),
    # CLI-family labels whose TUI / exec split is not established here.
    ("codex_cli_rs", None, "cli_or_exec", False),
    ("some_future_client", "vscode", "unknown", False),
    # No producer recorded: the launch context is all there is.
    (None, "vscode", "vscode", False),
    (None, "cli", "cli", True),
    (None, "exec", "cli_or_exec", False),
    (None, "new_future_surface", "unknown", False),
    (None, None, "rollout", False),
    # Voyager's own transcript transplant, written for `codex resume <new id>`.
    ("voyager_transplant", "voyager", "cli", True),
]


@pytest.mark.parametrize("originator,source,surface,resumable", PRODUCERS,
                         ids=["%s+%s" % (o, "subagent" if isinstance(s, dict) else s)
                              for o, s, _x, _y in PRODUCERS])
def test_s1_surface_follows_the_client_not_the_launch_context(
        tmp_path, originator, source, surface, resumable):
    session = _parse(tmp_path, originator=originator, source=source)["session"]

    assert session["raw_metadata"]["surface"] == surface
    assert session["can_resume"] is resumable
    assert (session["resume_cmd"] is not None) is resumable


def test_s2_the_required_classes_are_distinguishable(tmp_path):
    """codex-tui / codex_vscode / Codex Desktop / exec / guardian / unknown."""
    classes = {
        "codex-tui": ("codex-tui", "vscode"),
        "codex_vscode": ("codex_vscode", "vscode"),
        "Codex Desktop": ("Codex Desktop", "vscode"),
        "exec": ("codex_exec", "exec"),
        "guardian": ("codex_vscode", GUARDIAN),
        "unknown": ("some_future_client", "vscode"),
    }
    seen = {}
    for index, (name, (originator, source)) in enumerate(classes.items()):
        meta = _parse(tmp_path / name, originator=originator, source=source,
                      name=str(index))["session"]["raw_metadata"]
        seen[name] = (meta["surface"], meta["surface_evidence"])

    assert len(set(seen.values())) == len(classes), seen
    assert seen["codex-tui"][0] == "cli"
    assert seen["Codex Desktop"][0] == "app"
    assert seen["guardian"][0] == "subagent"


def test_s3_tui_in_vscode_is_not_a_producer_conflict():
    """The catalog's ``source_kind`` is the same launch-context vocabulary as
    the rollout's own ``source``. A TUI session in VS Code agrees with the
    catalog on the context; only a real disagreement is a conflict."""
    session = {
        "native_session_id": "tui-1", "can_resume": True,
        "resume_cmd": "codex resume tui-1",
        "raw_metadata": {"surface": "cli", "source": "vscode",
                         "originator": "codex-tui"},
    }
    adapter = cx.CodexAdapter()
    adapter._annotate_rollout_conflict(
        session, "tui-1", {"tui-1": {"source_kind": "vscode"}})
    assert "surface_conflict" not in session["raw_metadata"]
    assert session["can_resume"] is True

    adapter._annotate_rollout_conflict(
        session, "tui-1", {"tui-1": {"source_kind": "exec"}})
    assert session["raw_metadata"]["surface_conflict"] == {
        "rollout_surface": "cli", "catalog_surface": "cli_or_exec",
        "catalog_evidence": None}
    assert session["can_resume"] is False and session["resume_cmd"] is None


def test_s4_session_capability_outranks_the_provider_declaration():
    """R24, restated: the adapter declares `codex resume` for the provider;
    whether one concrete session can be resumed is decided per session."""
    assert cx.CodexAdapter.can_resume is True
    for originator, source, _surface, resumable in PRODUCERS:
        contract = cx.resume_contract_for_row({
            "provider": "codex", "native_id": "n1", "native_session_id": "n1",
            "can_resume": 1, "resume_cmd": "codex resume n1",
            "source_state": "ACTIVE_SOURCE",
            "raw_metadata_json": json.dumps(
                {"source": source, "originator": originator})})
        assert contract[0] is resumable, (originator, source, contract)


# ===========================================================================
# #5  Resume is re-checked, never trusted from the stored row
# ===========================================================================

def _seed(store, tmp_path, *, sid, provider="codex", can_resume=1,
          resume_cmd=None, raw_metadata, source_state=None):
    src = tmp_path / (sid.replace(":", "-") + ".jsonl")
    src.write_text("{}", encoding="utf-8")
    store.replace_session(
        new_session(id=sid, provider=provider, native_session_id=sid.split(":")[1],
                    title="r30.1 %s" % sid, started_at=1000.0, updated_at=2000.0,
                    cwd=REPO, repo_root=REPO, message_count=1, tool_count=0,
                    can_resume=bool(can_resume), resume_cmd=resume_cmd,
                    metadata={}, raw_metadata=raw_metadata),
        [new_event(sid=sid, ts=1000.0, seq=0, kind="user", content="r30.1 turn")],
        provider, src)
    if source_state:
        store.con.execute("UPDATE sessions SET source_state=? WHERE id=?",
                          (source_state, sid))
        store.con.commit()
    return sid


#: A row as an earlier release indexed it: no surface label, provider-wide
#: resume claim, real producer visible only in the raw metadata.
OLD_VSCODE_ROW = dict(can_resume=1, resume_cmd="codex resume c-vs-old",
                      raw_metadata={"source": "vscode", "originator": "codex_vscode"})
OLD_TUI_ROW = dict(can_resume=1, resume_cmd="codex resume c-tui-old",
                   raw_metadata={"source": "vscode", "originator": "codex-tui"})


def _printed_resume(db, ref):
    rc = main(["--db", db, "resume", ref, "--print"])
    return rc


def test_r1_a_missing_source_is_not_resumable(tmp_path, capsys):
    """Retention marks the row SOURCE_MISSING and keeps the historical
    `can_resume=1`; `voyager resume` used to print the command anyway."""
    db = str(tmp_path / "index.db")
    store = Store(db)
    _seed(store, tmp_path, sid="codex:c-gone", source_state="SOURCE_MISSING",
          **OLD_TUI_ROW)
    stored = store.session("c-gone")[0]
    assert stored["can_resume"] == 1 and stored["resume_cmd"]  # the stale claim
    store.close()

    rc = _printed_resume(db, "c-gone")
    out = capsys.readouterr().out
    assert rc == 1
    assert "codex resume" not in out
    assert "source" in out.lower()


def test_r2_an_old_row_is_judged_by_its_real_producer(tmp_path, capsys):
    db = str(tmp_path / "index.db")
    store = Store(db)
    _seed(store, tmp_path, sid="codex:c-vs-old", **OLD_VSCODE_ROW)
    _seed(store, tmp_path, sid="codex:c-tui-old", **OLD_TUI_ROW)
    store.close()

    assert _printed_resume(db, "c-vs-old") == 1
    assert "codex resume" not in capsys.readouterr().out
    assert _printed_resume(db, "c-tui-old") == 0
    assert capsys.readouterr().out.strip() == "codex resume c-tui-old"


def test_r3_every_read_surface_gives_the_same_answer(tmp_path, capsys):
    db = str(tmp_path / "index.db")
    store = Store(db)
    _seed(store, tmp_path, sid="codex:c-vs-old", **OLD_VSCODE_ROW)
    _seed(store, tmp_path, sid="codex:c-tui-old", **OLD_TUI_ROW)
    tid = store.thread_create(repo_root=REPO, title="r30.1 resume truth")
    store.thread_attach(tid, "codex:c-vs-old")
    store.close()

    from voyager.planner import PlanRequest, plan_continuation
    store = Store(db)
    old = store.session("c-vs-old")[0]
    assert old["can_resume"] == 1                      # what is stored
    assert api._row(old)["can_resume"] is False        # what is true now
    assert api._row(old)["resume_cmd"] is None
    assert api._row(old)["resume_blocked"] == "surface"
    tui = api._row(store.session("c-tui-old")[0])
    assert tui["can_resume"] is True and tui["resume_cmd"] == "codex resume c-tui-old"
    assert tui["resume_blocked"] is None

    plan = plan_continuation(store, PlanRequest(
        target_provider="codex", thread_id=tid, requested_action="auto",
        preview=True, launch=False))
    assert plan.effective_action == "bundle", plan.as_dict()
    assert plan.reason_code == "bundle_fallback"
    store.close()

    rc = main(["--db", db, "show", "c-vs-old", "--json"])
    shown = json.loads(capsys.readouterr().out)["session"]
    assert rc == 0
    assert shown["can_resume"] is False and shown["resume_cmd"] is None
    assert shown["resume_blocked"] == "surface"


def test_r4_asking_never_rewrites_the_row(tmp_path, capsys):
    db = str(tmp_path / "index.db")
    store = Store(db)
    _seed(store, tmp_path, sid="codex:c-gone", source_state="SOURCE_MISSING",
          **OLD_VSCODE_ROW)
    _seed(store, tmp_path, sid="codex:c-vs-old", **OLD_VSCODE_ROW)
    before = [tuple(r) for r in store.q(
        "SELECT id, can_resume, resume_cmd, raw_metadata_json, source_state "
        "FROM sessions ORDER BY id")]
    store.close()

    _printed_resume(db, "c-gone")
    _printed_resume(db, "c-vs-old")
    main(["--db", db, "show", "c-vs-old", "--json"])
    capsys.readouterr()

    store = Store(db)
    after = [tuple(r) for r in store.q(
        "SELECT id, can_resume, resume_cmd, raw_metadata_json, source_state "
        "FROM sessions ORDER BY id")]
    store.close()
    assert after == before
