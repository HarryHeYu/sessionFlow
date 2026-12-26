"""DSH adapter regression test.

Fixture: tests/fixtures/dsh/sessions/.../session.jsonl, zstd-compressed at
test time (the adapter reads the compressed artifact DSH writes). Also covers
the corrupt-archive path: a broken .zstd must surface as an error result, not
as a crash that aborts the scan.
"""

from __future__ import annotations

import struct
import time
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


def test_dsh_parse(adapter_of, patch_paths, dsh_fixture):
    ad = adapter_of("dsh")
    patch_paths(ad, SESSIONS_DIR=dsh_fixture)
    files = ad.discover()
    assert len(files) == 1
    r = ad.parse(files[0])
    s, evs = r["session"], r["events"]
    assert s["native_session_id"] == "session-dsh-1"
    assert s["title"] == "你好，跑个测试"
    assert s["model"] == "deepseek-v4-pro"
    # `dsh --resume <session>` does not run: dsh requires `--profile <name>`
    # ("error: --profile <name> is required", dsh 0.1.5-rc.3), and a DSH session
    # records no profile — the path is ~/.dsh/sessions/<munged-cwd>/session-<id>/
    # and the session record carries cwd and agentPreset, not a profile name.
    # So no resume command can be built that would actually work.
    assert s["can_resume"] is False
    assert s["resume_cmd"] is None
    kinds = [e["kind"] for e in evs]
    assert kinds.count("user") == 1 and kinds.count("assistant") == 1
    assert kinds.count("tool_call") == 1 and kinds.count("tool_result") == 1
    assert kinds.count("reasoning") == 1


def test_dsh_does_not_claim_a_resume_it_cannot_build(adapter_of):
    """The adapter is the authority the capability matrix reads.

    DSH is resumable in principle — `dsh --profile <p> --resume <session>` — but
    the profile is not recoverable from a session, so Voyager cannot construct a
    command that runs.  The adapter must therefore say so, or `verify --matrix`
    advertises SUPPORTED while `voyager resume` refuses the same session.
    """
    ad = adapter_of("dsh")
    assert ad.can_resume is False


def test_dsh_corrupt_zstd_is_reported(adapter_of, patch_paths, dsh_fixture):
    ad = adapter_of("dsh")
    patch_paths(ad, SESSIONS_DIR=dsh_fixture)
    f = list(ad.discover())[0]
    f.write_bytes(b"NOT-ZSTD")
    r = ad.parse(f)
    assert r and "__error__" in r     # surfaced, not a crash


def test_dsh_discovers_both_artifact_names(adapter_of, patch_paths, dsh_fixture,
                                           tmp_path):
    """DSH 0.2.1-rc.3 renamed session.jsonl.zstd -> session.v4.jsonl.zstd.

    Both shapes can be present on one machine.  A glob that only names the old
    one silently drops every newer session while `scan` still reports a clean
    total, which is worse than an error.
    """
    zstd = pytest.importorskip("zstandard", reason="dsh extra not installed")
    src = (FIXTURES / "dsh" / "sessions" / "--E--proj--demo--" /
           "session-dsh-1" / "session.jsonl")
    blob = zstd.ZstdCompressor().compress(src.read_bytes())

    new_dir = dsh_fixture / "--E--proj--demo--" / "session-dsh-v4"
    new_dir.mkdir(parents=True)
    (new_dir / "session.v4.jsonl.zstd").write_bytes(blob)

    # a future rename must not be parsed as a session, but must be reported
    future = dsh_fixture / "--E--proj--demo--" / "session-dsh-v9"
    future.mkdir(parents=True)
    (future / "rollout.jsonl.zstd").write_bytes(blob)

    ad = adapter_of("dsh")
    patch_paths(ad, SESSIONS_DIR=dsh_fixture)
    files = ad.discover()
    names = [p.name for p in files]
    assert "session.jsonl.zstd" in names
    assert "session.v4.jsonl.zstd" in names
    assert len(files) == 2

    # both parse: the parser is format-agnostic, only discovery was wrong
    for f in files:
        r = ad.parse(f)
        assert r and "session" in r and "events" in r

    unknown = ad.unrecognised_sources()
    assert [p.name for p in unknown] == ["rollout.jsonl.zstd"]


def test_dsh_unrecognised_sources_is_empty_for_known_names(
        adapter_of, patch_paths, dsh_fixture):
    ad = adapter_of("dsh")
    patch_paths(ad, SESSIONS_DIR=dsh_fixture)
    assert ad.unrecognised_sources() == []


def test_dsh_same_session_under_both_names_indexes_once(
        adapter_of, patch_paths, dsh_fixture, tmp_path):
    """Both names in one session directory must not become two sessions.

    The parser derives the session id from the record, not the filename, so the
    second file replaces the first.  What must not happen is a duplicate row or
    a silent "2 sessions indexed" for one conversation.
    """
    zstd = pytest.importorskip("zstandard", reason="dsh extra not installed")
    src = (FIXTURES / "dsh" / "sessions" / "--E--proj--demo--" /
           "session-dsh-1" / "session.jsonl")
    blob = zstd.ZstdCompressor().compress(src.read_bytes())
    same_dir = dsh_fixture / "--E--proj--demo--" / "session-dsh-1"
    (same_dir / "session.v4.jsonl.zstd").write_bytes(blob)

    ad = adapter_of("dsh")
    patch_paths(ad, SESSIONS_DIR=dsh_fixture)
    files = ad.discover()
    assert len(files) == 2

    from voyager.store import Store
    store = Store(tmp_path / "index.db")
    try:
        for f in files:
            r = ad.parse(f)
            store.replace_session(r["session"], r["events"], "dsh", f)
        assert store.stats()["sessions"] == 1
    finally:
        store.close()


def _frames(zstd, lines):
    """One complete zstd frame per line, the way DSH appends per flush."""
    cctx = zstd.ZstdCompressor()
    return [cctx.compress(line) for line in lines]


def test_dsh_truncated_zstd_is_reported_not_indexed_as_empty(
        adapter_of, patch_paths, dsh_fixture):
    """A session file cut inside its last frame must surface as an error.

    DSH writes one complete zstd frame per flush (measured on a 0.2.0-rc.2
    runtime: six frames for a 19-row session), and the `session` row is the
    first row it writes.  A reader that stops at the end of the input without
    noticing the last frame never closed returns the rows decoded so far, so a
    file cut anywhere after row one parses to a session with no events.  A
    re-scan then replaces the previously indexed events with nothing and stamps
    a fresh fingerprint, which is the opposite of what SCAN_CONSISTENCY case 7
    promises for a damaged source.
    """
    zstd = pytest.importorskip("zstandard", reason="dsh extra not installed")
    ad = adapter_of("dsh")
    patch_paths(ad, SESSIONS_DIR=dsh_fixture)
    f = list(ad.discover())[0]
    plain = zstd.ZstdDecompressor().decompress(f.read_bytes())
    header, *events = plain.splitlines(keepends=True)
    second = _frames(zstd, events)[-1]
    cut = _frames(zstd, [header]) + [second[: len(second) // 2]]
    f.write_bytes(b"".join(cut))

    r = ad.parse(f)
    assert r and "__error__" in r, (
        "a truncated session parsed as a session with "
        f"{len((r or {}).get('events', []))} events")
    assert "truncated" in r["__error__"]


def test_dsh_reads_every_frame_of_a_multi_frame_session(
        adapter_of, patch_paths, dsh_fixture):
    """Complete multi-frame sessions parse in full, with the rows in order.

    The runtime appends one frame per flush, so a long session is many small
    frames; a reader that stops after the first one would index its header and
    nothing else.
    """
    zstd = pytest.importorskip("zstandard", reason="dsh extra not installed")
    ad = adapter_of("dsh")
    patch_paths(ad, SESSIONS_DIR=dsh_fixture)
    f = list(ad.discover())[0]
    plain = zstd.ZstdDecompressor().decompress(f.read_bytes())
    f.write_bytes(b"".join(_frames(zstd, plain.splitlines(keepends=True))))

    r = ad.parse(f)
    assert r and "__error__" not in r
    assert r["session"]["native_session_id"] == "session-dsh-1"
    # seq 4 is the assistant row, which carries a reasoning and a text block
    assert [e["seq"] for e in r["events"]] == [1, 2, 3, 4, 4]
    kinds = [e["kind"] for e in r["events"]]
    assert kinds.count("user") == 1 and kinds.count("assistant") == 1
    assert kinds.count("tool_call") == 1 and kinds.count("tool_result") == 1
    assert kinds.count("reasoning") == 1


def _stream_frame(zstd, data: bytes, checksum: bool = True) -> bytes:
    """The frame the DSH runtime actually writes: no declared content size and
    a content checksum, closed by a flush (0.2.0-rc.2 writes descriptor 0x04).

    `_frames` above uses one-shot frames, which declare their content size and
    are a different header shape from what sits on disk.
    """
    cobj = zstd.ZstdCompressor(write_checksum=checksum).compressobj()
    return cobj.compress(data) + cobj.flush()


def test_dsh_reads_the_file_once(adapter_of, patch_paths, dsh_fixture,
                                 monkeypatch):
    """The reader makes one pass over the source, whatever its frame count.

    A frame-aware reader is easily written as "read a chunk, decode one
    frame, back up over what the frame did not use".  For a file of many
    small frames that re-reads most of every chunk once per frame: measured
    734x the file size for 20,000 small frames, and 4x for a real session.
    """
    zstd = pytest.importorskip("zstandard", reason="dsh extra not installed")
    ad = adapter_of("dsh")
    patch_paths(ad, SESSIONS_DIR=dsh_fixture)
    f = list(ad.discover())[0]
    plain = zstd.ZstdDecompressor().decompress(f.read_bytes())
    rows = plain.splitlines(keepends=True)
    f.write_bytes(b"".join(_stream_frame(zstd, r) for r in rows * 80))

    import builtins
    real_open = builtins.open
    served = {"bytes": 0, "seeks": 0}

    class Counting:
        def __init__(self, fh):
            self._fh = fh

        def read(self, n=-1):
            data = self._fh.read(n)
            served["bytes"] += len(data)
            return data

        def seek(self, *a):
            served["seeks"] += 1
            return self._fh.seek(*a)

        def __getattr__(self, name):
            return getattr(self._fh, name)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self._fh.close()

    def counting_open(p, mode="r", *a, **k):
        fh = real_open(p, mode, *a, **k)
        return Counting(fh) if "b" in mode else fh

    monkeypatch.setattr(builtins, "open", counting_open)
    r = ad.parse(f)
    assert r and "__error__" not in r
    assert served == {"bytes": f.stat().st_size, "seeks": 0}


def test_dsh_reader_stays_linear_on_a_highly_compressible_frame(tmp_path):
    """A frame that expands a great deal must not cost its size squared.

    Decoding one frame with an object whose output buffer grows in small
    steps copies the output again at every step.  Measured before this test:
    242 ms on main for 256 MiB restored from 8 KiB, and 126.6 s with that
    reader.  The bound below is a wall-clock one with a margin of two orders
    of magnitude; it is here because the regression has no other observable.
    """
    zstd = pytest.importorskip("zstandard", reason="dsh extra not installed")
    from voyager.adapters.dsh import _read_zstd
    cobj = zstd.ZstdCompressor().compressobj()
    piece = b"\0" * (1 << 20)
    blob = bytearray()
    for _ in range(128):
        blob += cobj.compress(piece)
    blob += cobj.flush()
    f = tmp_path / "session.v4.jsonl.zstd"
    f.write_bytes(blob)

    started = time.perf_counter()
    out = _read_zstd(f)
    assert len(out) == 128 << 20
    assert time.perf_counter() - started < 10


def _cut_frames(zstd, where: str) -> bytes:
    """One checksummed stream frame of three blocks, cut at `where`."""
    frame = _stream_frame(zstd, b"row " * 100_000)
    if where == "header":
        return frame[:3]
    if where == "block_header":
        return frame[:7]
    if where == "block":
        return frame[: len(frame) // 2]
    assert where == "checksum"
    return frame[:-4]


@pytest.mark.parametrize("where", ["header", "block_header", "block",
                                   "checksum"])
def test_dsh_reports_a_cut_anywhere_inside_a_frame(adapter_of, patch_paths,
                                                   dsh_fixture, where):
    zstd = pytest.importorskip("zstandard", reason="dsh extra not installed")
    ad = adapter_of("dsh")
    patch_paths(ad, SESSIONS_DIR=dsh_fixture)
    f = list(ad.discover())[0]
    plain = zstd.ZstdDecompressor().decompress(f.read_bytes())
    header, *rest = plain.splitlines(keepends=True)
    f.write_bytes(_stream_frame(zstd, header) + _cut_frames(zstd, where))

    r = ad.parse(f)
    assert r and "__error__" in r, (
        f"a file cut in the {where} indexed {len((r or {}).get('events', []))} events")


@pytest.mark.parametrize("checksum", [True, False])
def test_dsh_reports_a_frame_whose_last_block_never_arrives(
        adapter_of, patch_paths, dsh_fixture, checksum):
    """Block boundaries are not frame boundaries.

    A writer that flushed a block and was then killed leaves a file whose
    last block is complete but whose frame is open.  A stream reader hands
    back that block as if the frame had ended.  Without a checksum the
    last-block flag is the only thing that tells the two apart.
    """
    zstd = pytest.importorskip("zstandard", reason="dsh extra not installed")
    ad = adapter_of("dsh")
    patch_paths(ad, SESSIONS_DIR=dsh_fixture)
    f = list(ad.discover())[0]
    plain = zstd.ZstdDecompressor().decompress(f.read_bytes())
    header, *rest = plain.splitlines(keepends=True)
    frame = _stream_frame(zstd, b"row " * 100_000, checksum)   # several blocks
    header_size = zstd.frame_header_size(frame)
    first = int.from_bytes(frame[header_size:header_size + 3], "little")
    assert not first & 1, "the fixture needs a frame of more than one block"
    # every block on disk is complete; the frame still has no last block
    open_frame = frame[:header_size + 3 + (first >> 3)]
    f.write_bytes(_stream_frame(zstd, header) + open_frame)

    r = ad.parse(f)
    assert r and "__error__" in r, (
        f"an open frame indexed {len((r or {}).get('events', []))} events")


def test_dsh_reads_every_legal_frame_shape(adapter_of, patch_paths,
                                           dsh_fixture):
    """Declared and undeclared content sizes, checksum or none, skippable."""
    zstd = pytest.importorskip("zstandard", reason="dsh extra not installed")
    ad = adapter_of("dsh")
    patch_paths(ad, SESSIONS_DIR=dsh_fixture)
    f = list(ad.discover())[0]
    plain = zstd.ZstdDecompressor().decompress(f.read_bytes())
    header, *rest = plain.splitlines(keepends=True)
    skippable = struct.pack("<II", 0x184D2A50, 5) + b"meta\x00"
    no_checksum = zstd.ZstdCompressor(write_checksum=False).compressobj()
    empty = zstd.ZstdCompressor().compressobj()
    f.write_bytes(
        zstd.ZstdCompressor().compress(header)            # declares its size
        + no_checksum.compress(b"".join(rest[:-1])) + no_checksum.flush()
        + skippable
        + empty.compress(b"") + empty.flush()             # a frame with no rows
        + _stream_frame(zstd, rest[-1]))

    r = ad.parse(f)
    assert r and "__error__" not in r
    assert r["session"]["native_session_id"] == "session-dsh-1"
    assert [e["seq"] for e in r["events"]] == [1, 2, 3, 4, 4]


def test_dsh_reports_bytes_that_are_not_a_frame(adapter_of, patch_paths,
                                               dsh_fixture):
    """A partial next frame is a file still being written, not a shorter file.

    The same holds for trailing bytes with no frame magic: neither may be
    read as a complete session.
    """
    zstd = pytest.importorskip("zstandard", reason="dsh extra not installed")
    ad = adapter_of("dsh")
    patch_paths(ad, SESSIONS_DIR=dsh_fixture)
    f = list(ad.discover())[0]
    plain = zstd.ZstdDecompressor().decompress(f.read_bytes())
    whole = b"".join(_stream_frame(zstd, r) for r in plain.splitlines(keepends=True))
    magic = whole[:2]                     # two bytes of the next frame so far
    for tail in (magic, b"\x00\x00\x00\x00"):
        f.write_bytes(whole + tail)
        r = ad.parse(f)
        assert r and "__error__" in r, (
            f"trailing {tail!r} indexed {len((r or {}).get('events', []))} events")


def test_dsh_empty_file_is_no_session(adapter_of, patch_paths, dsh_fixture):
    ad = adapter_of("dsh")
    patch_paths(ad, SESSIONS_DIR=dsh_fixture)
    f = list(ad.discover())[0]
    f.write_bytes(b"")
    assert ad.parse(f) is None
