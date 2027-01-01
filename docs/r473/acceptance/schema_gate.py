"""R47.3 — offline contract gate for OpenCode ``SessionTransfer.Data`` files.

Checks a transfer JSON against the schema rules read from the PINNED upstream
source (anomalyco/opencode @ 042d0832, tag v2.0.29):

* ``packages/schema/src/session-transfer.ts`` — ``{info, messages}``
* ``packages/schema/src/session-id.ts`` / ``session-message.ts`` — ids start
  with ``ses`` / ``msg_``; ``User`` and ``Assistant`` message shapes
* ``packages/schema/src/session.ts`` — ``Session.Info`` required fields
* ``packages/schema/src/llm.ts`` — ``FinishReason`` literals
* ``packages/core/src/session/transfer.ts`` — ``isSettled``: an assistant
  message without ``time.completed`` is DROPPED on import

This is a hand transcription of those rules, not the schema itself.  It is a
deterministic pre-flight for fixtures and for Voyager's own
``build_import_payload`` output; it never launches the host and proves nothing
about real host behaviour.  When the pinned version changes, re-read the
upstream files above and update this gate in the same change.

Usage::

    python docs/r473/acceptance/schema_gate.py --fixtures <dir>/fixtures [--json]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List

#: Mirrors ``voyager.integrations.opencode_import.HOST_CONTRACT``;
#: ``tests/test_r473_fixtures.py`` fails when the two drift apart.  Kept as a
#: literal so this gate runs standalone (``python docs/r473/acceptance/...``)
#: without the package on ``sys.path``.
PINNED = {
    "opencode_version": "2.0.29",
    "source_commit": "042d0832f5f3a73eaa039a58a7d565776f6d4290",
}

FINISH_REASONS = {"stop", "length", "tool-calls", "content-filter", "error", "unknown"}
ASSISTANT_PART_TYPES = {"text", "reasoning", "tool"}
INFO_REQUIRED = ("id", "projectID", "cost", "tokens", "time", "location")
INFO_OPTIONAL = {"parentID", "fork", "agent", "model", "outcome", "title", "subpath",
                 "metadata", "permissions", "revert"}


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) \
        and math.isfinite(value)


def _check_tokens(tokens: Any, where: str, errors: List[str]) -> None:
    if not isinstance(tokens, dict):
        errors.append("%s.tokens: must be an object" % where)
        return
    for key in ("input", "output", "reasoning"):
        if not _finite(tokens.get(key)):
            errors.append("%s.tokens.%s: must be a finite number" % (where, key))
    cache = tokens.get("cache")
    if not isinstance(cache, dict) or not all(_finite(cache.get(k)) for k in ("read", "write")):
        errors.append("%s.tokens.cache: must be {read, write} finite numbers" % where)


def validate_transfer(data: Any, *, source: str = "transfer") -> List[str]:
    """Return a list of violations; empty means the file matches the pinned rules."""
    errors: List[str] = []
    if not isinstance(data, dict):
        return ["%s: must be a JSON object" % source]
    extra = set(data) - {"info", "messages"}
    if extra:
        errors.append("%s: unknown top-level keys %s (SessionTransfer.Data is {info, messages})"
                      % (source, sorted(extra)))
    info = data.get("info")
    if not isinstance(info, dict):
        errors.append("%s.info: missing or not an object" % source)
        info = {}
    for key in INFO_REQUIRED:
        if key not in info:
            errors.append("%s.info.%s: required by Session.Info" % (source, key))
    for key in set(info) - set(INFO_REQUIRED) - INFO_OPTIONAL:
        errors.append("%s.info.%s: not a Session.Info field" % (source, key))
    sid = info.get("id")
    if not isinstance(sid, str) or not sid.startswith("ses"):
        errors.append("%s.info.id: Session.ID must start with 'ses'" % source)
    if not isinstance(info.get("projectID"), str) or not info.get("projectID"):
        errors.append("%s.info.projectID: must be a non-empty string" % source)
    if not _finite(info.get("cost")):
        errors.append("%s.info.cost: Money.USD must be a finite number" % source)
    _check_tokens(info.get("tokens"), "%s.info" % source, errors)
    time = info.get("time")
    if not isinstance(time, dict) or not all(_finite(time.get(k)) for k in ("created", "updated")):
        errors.append("%s.info.time: {created, updated} must be finite epoch millis" % source)
    location = info.get("location")
    if not isinstance(location, dict) or not isinstance(location.get("directory"), str) \
            or not location.get("directory"):
        errors.append("%s.info.location.directory: AbsolutePath string required" % source)
    if "parentID" in info and (not isinstance(info["parentID"], str)
                               or not info["parentID"].startswith("ses")):
        errors.append("%s.info.parentID: must be a Session.ID" % source)
    if "title" in info and not isinstance(info["title"], str):
        errors.append("%s.info.title: must be a string" % source)

    messages = data.get("messages")
    if not isinstance(messages, list):
        errors.append("%s.messages: must be an array" % source)
        return errors
    ids = set()
    for index, message in enumerate(messages):
        where = "%s.messages[%d]" % (source, index)
        if not isinstance(message, dict):
            errors.append("%s: must be an object" % where)
            continue
        mid = message.get("id")
        if not isinstance(mid, str) or not mid.startswith("msg_"):
            errors.append("%s.id: SessionMessage.ID must start with 'msg_'" % where)
        elif mid in ids:
            errors.append("%s.id: duplicate message id %r" % (where, mid))
        else:
            ids.add(mid)
        mtime = message.get("time")
        if not isinstance(mtime, dict) or not _finite(mtime.get("created")):
            errors.append("%s.time.created: finite epoch millis required" % where)
        mtype = message.get("type")
        if mtype == "user":
            if not isinstance(message.get("text"), str):
                errors.append("%s.text: user message needs a string" % where)
            for key in ("files", "agents", "skills"):
                if key in message and not isinstance(message[key], list):
                    errors.append("%s.%s: must be an array" % (where, key))
        elif mtype == "assistant":
            if not isinstance(message.get("agent"), str) or not message.get("agent"):
                errors.append("%s.agent: Agent.ID required" % where)
            model = message.get("model")
            if not isinstance(model, dict) or not isinstance(model.get("id"), str) \
                    or not isinstance(model.get("providerID"), str):
                errors.append("%s.model: Model.Ref {id, providerID} required" % where)
            content = message.get("content")
            if not isinstance(content, list) or not content:
                errors.append("%s.content: non-empty AssistantContent array required" % where)
            else:
                for pindex, part in enumerate(content):
                    if not isinstance(part, dict) or part.get("type") not in ASSISTANT_PART_TYPES:
                        errors.append("%s.content[%d]: type must be one of %s"
                                      % (where, pindex, sorted(ASSISTANT_PART_TYPES)))
                    elif part["type"] == "text" and not isinstance(part.get("text"), str):
                        errors.append("%s.content[%d].text: string required" % (where, pindex))
            if "completed" in (mtime if isinstance(mtime, dict) else {}) \
                    and not _finite(mtime.get("completed")):
                errors.append("%s.time.completed: finite epoch millis required" % where)
            if "finish" in message and message["finish"] not in FINISH_REASONS:
                errors.append("%s.finish: must be a FinishReason literal" % where)
            if "cost" in message and not _finite(message["cost"]):
                errors.append("%s.cost: finite number required" % where)
            if "tokens" in message:
                _check_tokens(message["tokens"], where, errors)
        else:
            errors.append("%s.type: this gate covers 'user' and 'assistant' only, got %r"
                          % (where, mtype))
    return errors


def settled_count(data: Dict[str, Any]) -> int:
    """Messages the pinned ``isSettled`` filter keeps on import."""
    kept = 0
    for message in data.get("messages") or []:
        if message.get("type") == "assistant":
            if (message.get("time") or {}).get("completed") is not None:
                kept += 1
        else:
            kept += 1
    return kept


def gate_directory(fixtures: Path) -> Dict[str, Any]:
    """Validate every ``*.json`` under ``fixtures``; return a JSON-able report."""
    report: Dict[str, Any] = {
        "pinned": dict(PINNED),
        "gate": "hand-transcribed v2.0.29 SessionTransfer.Data rules (offline, no host)",
        "files": [], "ok": True,
    }
    for path in sorted(Path(fixtures).glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        errors = validate_transfer(data, source=path.name)
        report["files"].append({
            "file": path.name,
            "session_id": (data.get("info") or {}).get("id"),
            "messages": len(data.get("messages") or []),
            "settled_on_import": settled_count(data) if not errors else None,
            "errors": errors,
        })
        if errors:
            report["ok"] = False
    return report


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--fixtures", required=True)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    report = gate_directory(Path(args.fixtures))
    if args.json:
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    else:
        for item in report["files"]:
            status = "PASS" if not item["errors"] else "FAIL"
            sys.stdout.write("%s %s (id=%s messages=%s settled_on_import=%s)\n" % (
                status, item["file"], item["session_id"], item["messages"],
                item["settled_on_import"]))
            for error in item["errors"]:
                sys.stdout.write("    - %s\n" % error)
        sys.stdout.write("pinned: OpenCode %s @ %s\n" % (
            report["pinned"]["opencode_version"], report["pinned"]["source_commit"][:12]))
        sys.stdout.write("overall: %s\n" % ("PASS" if report["ok"] else "FAIL"))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
