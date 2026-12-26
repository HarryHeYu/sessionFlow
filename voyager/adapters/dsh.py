"""DeepSeek Harness (DSH) adapter.

Source: ~/.dsh/sessions/<munged-cwd>/session-<uuid>/session*.jsonl.zstd
zstd-compressed JSONL; rows {type, seq, time(ms), data}.
Key types: session, session/title, user/message, assistant/message,
reasoning-chunks/... (明文流, skipped), tool/call, tool/result,
request/context (provider/model/contextWindow), turn/*, step/*.

The artifact was renamed over time: older DSH builds write
``session.jsonl.zstd``; 0.2.1-rc.3 and later write
``session.v4.jsonl.zstd``.  Both can be present on one machine at the same
time, and the parser is format-agnostic, so discovery has to accept both.
"""

from __future__ import annotations

import io
import json
import zlib  # noqa: F401  (fallback guard, see below)
from pathlib import Path
from typing import Any, Dict, List, Optional

from .base import Adapter, finish_session, git_info, register
from ..model import new_event, new_session, text_of

try:
    import zstandard
except ImportError:      # pragma: no cover
    zstandard = None

HOME = Path.home()
SESSIONS_DIR = HOME / ".dsh" / "sessions"

_ZSTD_MAGIC = 0xFD2FB528
_ZSTD_SKIPPABLE = range(0x184D2A50, 0x184D2A60)   # frames a decoder may skip
_ZSTD_HEADER_MAX = 18        # magic, descriptor, window, dictionary id, size


def _assert_frames_close(data: bytes) -> None:
    """Fail unless every zstd frame in ``data`` ends with its last block.

    Only the framing is read; nothing is decoded: the magic, the frame header,
    then each 3-byte block header up to the one flagged as last.  That is
    enough to tell a complete file from one cut anywhere inside a frame.
    """
    total = len(data)
    pos = 0
    while pos < total:
        if total - pos < 4:
            raise ValueError("truncated zstd stream: cut inside a frame header")
        magic = int.from_bytes(data[pos:pos + 4], "little")
        if magic in _ZSTD_SKIPPABLE:
            if total - pos < 8:
                raise ValueError(
                    "truncated zstd stream: cut inside a skippable frame")
            pos += 8 + int.from_bytes(data[pos + 4:pos + 8], "little")
            continue
        if magic != _ZSTD_MAGIC:
            raise ValueError(
                f"corrupt zstd stream: no frame starts at byte {pos}")
        head = data[pos:pos + _ZSTD_HEADER_MAX]
        try:
            header = zstandard.frame_header_size(head)
        except Exception as e:
            raise ValueError(
                f"corrupt zstd stream: bad frame header at byte {pos} ({e})") from e
        if header > total - pos:
            raise ValueError("truncated zstd stream: cut inside a frame header")
        checksum = bool(head[4] & 0x04)
        pos += header
        while True:
            if total - pos < 3:
                raise ValueError(
                    "truncated zstd stream: cut inside a block header")
            block = int.from_bytes(data[pos:pos + 3], "little")
            kind = (block >> 1) & 3
            if kind == 3:
                raise ValueError(
                    f"corrupt zstd stream: reserved block type at byte {pos}")
            # Block_Size is the number of bytes a block regenerates.  A raw
            # or compressed block stores that many; a run-length block stores
            # one byte and repeats it.
            pos += 3 + (1 if kind == 1 else block >> 3)
            if pos > total:
                raise ValueError("truncated zstd stream: cut inside a block")
            if block & 1:
                pos += 4 if checksum else 0
                break
        if pos > total:
            raise ValueError(
                "truncated zstd stream: frame content without its checksum")


def _read_zstd(path: Path) -> str:
    """Decode a DSH session artifact, refusing one that is cut inside a frame.

    DSH appends one complete frame per flush, so a healthy artifact is a run
    of closed frames.  A stream reader stops quietly at the end of the input:
    for an artifact cut inside its last frame it hands back the rows decoded
    so far and no error.  The ``session`` row is the first one DSH writes, so
    such a file parses to a session with no events, and the next scan replaces
    the indexed history with that and stamps a fresh fingerprint.  An unclosed
    frame is therefore reported as the damage it is.  That keeps
    SCAN_CONSISTENCY case 7 true: the session is skipped, the old fingerprint
    stays and the next scan retries.

    The framing is checked on the same bytes that are then decoded, so a
    writer appending meanwhile can only make the next scan re-read the file.
    The file is read once; decoding stays with the streaming reader, which
    emits fixed-size chunks.  Decoding frame by frame with a decompression
    object was measured and dropped: it re-read most of every chunk once per
    frame, and its output buffer grows in small steps, so a frame restoring
    256 MiB took 126 s instead of 0.24 s.
    """
    if zstandard is None:
        raise RuntimeError(
            "DSH adapter needs the 'zstandard' package: pip install zstandard"
        )
    with open(path, "rb") as fh:
        data = fh.read()
    _assert_frames_close(data)
    dctx = zstandard.ZstdDecompressor()
    with dctx.stream_reader(io.BytesIO(data)) as reader:
        return reader.read().decode("utf-8", errors="replace")


def _commands_from_args(name: str, arguments: Any) -> Optional[str]:
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            return arguments
    if isinstance(arguments, dict):
        for k in ("command", "cmd", "script"):
            v = arguments.get(k)
            if isinstance(v, str):
                return v
            if isinstance(v, list):
                return " ".join(str(x) for x in v)
    return None


class DshAdapter(Adapter):
    provider = "dsh"
    # DSH can resume, but not with a command Voyager can build.  `dsh` requires
    # `--profile <name>` before any app argument — `dsh --resume <session>` exits
    # 1 with "error: --profile <name> is required" (0.1.5-rc.3) — and a session
    # carries no profile: the path is
    # `~/.dsh/sessions/<munged-cwd>/session-<uuid>/` and the record holds `cwd`
    # and `agentPreset`, never a profile name.  Advertising a resume we cannot
    # construct would make `verify --matrix` say SUPPORTED while `voyager resume`
    # refuses the same session, so the adapter reports what it can actually do.
    can_resume = False
    can_fork = False

    # Known artifact names.  A new DSH build that renames the file again must
    # not silently lose weeks of history: discover() takes the union and
    # unrecognised_sources() reports anything that looks like a session file
    # but matched none of these, so `voyager scan` says so instead of
    # quietly reporting "N sessions indexed" with a hole in the middle.
    SESSION_GLOBS = (
        "*/session-*/session.jsonl.zstd",
        "*/session-*/session.v*.jsonl.zstd",
    )

    def discover(self) -> List[Path]:
        if not SESSIONS_DIR.is_dir():
            return []
        found: set = set()
        for pattern in self.SESSION_GLOBS:
            found.update(SESSIONS_DIR.glob(pattern))
        return sorted(found)

    def unrecognised_sources(self) -> List[Path]:
        """Session-shaped zstd files that no known glob claims.

        This is a probe, not a source of sessions: the scanner only uses it
        to warn.  Never parse an unknown name as if it were a session.
        """
        if not SESSIONS_DIR.is_dir():
            return []
        known = set(self.discover())
        return sorted(
            p for p in SESSIONS_DIR.glob("*/session-*/*.jsonl.zstd")
            if p not in known
        )

    def parse(self, source: Path) -> Optional[dict]:
        try:
            text = _read_zstd(source)
        except Exception as e:   # corrupted zstd or missing dep
            return {"__error__": str(e)}

        session: Optional[dict] = None
        events: List[dict] = []
        title: Optional[str] = None
        first_user: Optional[str] = None
        model: Optional[str] = None
        context_window: Optional[int] = None
        native: Optional[str] = None
        cwd: Optional[str] = None

        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            typ = row.get("type") or ""
            data = row.get("data") or {}
            ts = (row.get("time") or 0) / 1000.0 or None
            seq = row.get("seq")
            if seq is None:
                seq = len(events) + 1   # keep ORDER BY seq stable

            if typ == "session":
                # fields live at the row top level (older builds nested them
                # in `data` — support both)
                native = row.get("id") or data.get("id")
                cwd = row.get("cwd") or data.get("cwd")
                created = row.get("createdAt") or data.get("createdAt")
                session = new_session(provider=self.provider,
                                      native_session_id=native,
                                      cwd=cwd,
                                      started_at=(created or 0) / 1000.0 or None)
                session["raw_metadata"] = {
                    k: row.get(k) or data.get(k)
                    for k in ("agentPreset", "delegationDepth", "createdAt",
                              "version") if (row.get(k) or data.get(k)) is not None
                }
                continue
            if session is None:
                continue

            def ev(**kw):
                e = new_event(sid=session["id"], ts=ts, seq=seq, raw_event=row, **kw)
                events.append(e)
                return e

            if typ == "session/title":
                t = data.get("title") or text_of(data)
                if t:
                    title = t
            elif typ == "user/message":
                text = text_of(data.get("content"))
                if first_user is None and text.strip():
                    first_user = text
                ev(kind="user", role="user", content=text or None)
            elif typ == "assistant/message":
                msg = data.get("message") or {}
                for block in msg.get("content") or []:
                    btype = block.get("type")
                    if btype == "text":
                        ev(kind="assistant", role="assistant", content=block.get("text"))
                    elif btype == "reasoning":
                        ev(kind="reasoning", role="assistant", content=block.get("reasoning"))
                    elif btype == "tool-call":
                        ev(kind="tool_call", role="assistant",
                           tool_name=block.get("name") or block.get("toolName"),
                           tool_call_id=block.get("callId") or block.get("id"),
                           tool_input=block.get("arguments")
                           if isinstance(block.get("arguments"), str) else
                           json.dumps(block.get("arguments"), ensure_ascii=False)
                           if block.get("arguments") is not None else None)
            elif typ == "tool/call":
                args = data.get("arguments")
                if isinstance(args, str):
                    try:
                        parsed = json.loads(args)
                    except json.JSONDecodeError:
                        parsed = None
                else:
                    parsed = args
                ev(kind="tool_call", role="assistant",
                   tool_name=data.get("name"),
                   tool_call_id=data.get("callId"),
                   tool_input=json.dumps(parsed, ensure_ascii=False)
                   if parsed is not None else (args if isinstance(args, str) else None),
                   command=_commands_from_args(data.get("name") or "", parsed or args))
            elif typ == "tool/result":
                src = (data.get("message") or {}).get("source") or {}
                body_parts = []
                for block in data.get("content") or []:
                    if isinstance(block, dict):
                        inner = block.get("content")
                        body_parts.append(text_of(inner))
                ev(kind="tool_result", role="tool",
                   tool_call_id=src.get("callId"),
                   tool_output="\n".join(p for p in body_parts if p) or None)
            elif typ == "request/context":
                model = data.get("model") or model
                context_window = data.get("contextWindow") or context_window
            elif typ == "error" or "error" in typ:
                ev(kind="error", role="system", content=text_of(data) or str(data)[:500])

        if session is None or native is None:
            return None

        session["id"] = f"dsh:{native}"
        for e in events:
            e["sid"] = session["id"]
        session["title"] = title or (first_user and " ".join(first_user.split())[:120]) or native
        session["updated_at"] = max((e["ts"] for e in events if e.get("ts")),
                                    default=session.get("started_at"))
        session["model"] = model
        session["message_count"] = sum(1 for e in events if e["kind"] in ("user", "assistant"))
        session["tool_count"] = sum(1 for e in events if e["kind"] == "tool_call")
        # No resume_cmd: see DshAdapter.can_resume for why one cannot be built.
        session["metadata"] = {"context_window": context_window}
        git = git_info(cwd)
        return {
            "session": finish_session(session, git),
            "events": events,
            "extra_sources": [],
        }


register(DshAdapter())
