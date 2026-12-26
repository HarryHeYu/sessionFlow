"""Tests for the Claude Code SessionStart hook entrypoint.

Written against the standard library's ``unittest`` so they run anywhere with
no install step:

    python tests/test_claude_session_start_hook.py
    python -m unittest tests.test_claude_session_start_hook -v

pytest collects these too (``python -m pytest tests/test_claude_session_start_hook.py``)
because it understands ``unittest.TestCase``.

The entrypoint is loaded by *file path* on purpose: importing the
``voyager.integrations`` package drags in every provider adapter and their
optional dependencies, none of which are relevant here.
"""

from __future__ import annotations

import contextlib
import importlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINT = REPO_ROOT / "voyager" / "integrations" / "claude_session_start.py"

# Claude Code's documented cap for hook JSON string fields.
CLAUDE_HOOK_STRING_CAP = 10_000


def _load_entrypoint():
    spec = importlib.util.spec_from_file_location(
        "voyager_claude_session_start_under_test", ENTRYPOINT
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


hook = _load_entrypoint()


class HookTestCase(unittest.TestCase):
    """Hermetic base: isolated spill dir, no debug-log writes, captured stdio."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.spill_dir = Path(self._tmp.name) / "context"

        self._env_backup = os.environ.get("VOYAGER_CONTEXT_DIR")
        os.environ["VOYAGER_CONTEXT_DIR"] = str(self.spill_dir)
        self.addCleanup(self._restore_env)

        self._real_log_debug = hook._log_debug
        hook._log_debug = lambda *args, **kwargs: None
        self.addCleanup(self._restore_log_debug)

    def _restore_env(self):
        if self._env_backup is None:
            os.environ.pop("VOYAGER_CONTEXT_DIR", None)
        else:
            os.environ["VOYAGER_CONTEXT_DIR"] = self._env_backup

    def _restore_log_debug(self):
        hook._log_debug = self._real_log_debug

    def _capture(self, func):
        """Run func with stdout/stderr captured; return (returncode, out, err)."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = func()
        return code, out.getvalue(), err.getvalue()


# ---------------------------------------------------------------------------
# payload cap / spill
# ---------------------------------------------------------------------------

class TestSpillContext(HookTestCase):

    def test_cap_stays_under_claude_limit(self):
        self.assertLess(hook.MAX_ADDITIONAL_CONTEXT_CHARS, CLAUDE_HOOK_STRING_CAP)

    def test_small_context_passes_through_untouched(self):
        payload, spilled = hook._spill_context("hello")
        self.assertEqual(payload, "hello")
        self.assertIsNone(spilled)
        self.assertFalse(self.spill_dir.exists())

    def test_context_exactly_at_cap_is_not_truncated(self):
        context = "x" * hook.MAX_ADDITIONAL_CONTEXT_CHARS
        payload, spilled = hook._spill_context(context)
        self.assertEqual(payload, context)
        self.assertIsNone(spilled)

    def test_oversized_context_is_truncated_and_fully_spilled(self):
        context = "y" * (hook.MAX_ADDITIONAL_CONTEXT_CHARS + 5000)

        payload, spilled = hook._spill_context(context)

        self.assertIsNotNone(spilled)
        self.assertTrue(spilled.exists())
        # Nothing is lost: the file holds the complete bundle.
        self.assertEqual(spilled.read_text(encoding="utf-8"), context)
        # The payload keeps the head, advertises the file, stays near the cap.
        self.assertTrue(payload.startswith("y" * 100))
        self.assertIn(str(spilled), payload)
        self.assertIn("truncated", payload)
        self.assertLess(len(payload), hook.MAX_ADDITIONAL_CONTEXT_CHARS + 400)

    def test_prune_keeps_only_the_newest_bundles(self):
        self.spill_dir.mkdir(parents=True, exist_ok=True)
        total = hook.SPILL_KEEP + 5
        for index in range(total):
            path = self.spill_dir / f"claude-sessionstart-{index}-{os.getpid()}.md"
            path.write_text("x", encoding="utf-8")
            stamp = 1_700_000_000 + index
            os.utime(path, (stamp, stamp))

        hook._prune_spills(self.spill_dir)

        survivors = sorted(self.spill_dir.glob("claude-sessionstart-*.md"))
        self.assertEqual(len(survivors), hook.SPILL_KEEP)
        # Compare by the index encoded in the name — sorting the paths
        # lexicographically would put "10" before "9".
        kept = {int(p.name.split("-")[2]) for p in survivors}
        expected = set(range(total - hook.SPILL_KEEP, total))
        self.assertEqual(kept, expected)


# ---------------------------------------------------------------------------
# output protocol
# ---------------------------------------------------------------------------

class TestPayloadLengthSemantics(HookTestCase):
    """Claude Code is JavaScript, so its cap counts UTF-16 code units.

    Measuring with Python's `len()` (code points) made the cap silently fail to
    cap: 9000 emoji is 9000 code points but 18,000 UTF-16 units.
    """

    def test_bmp_text_costs_one_unit_per_character(self):
        text = "abc \u4e2d\u6587 \u00e9"
        self.assertEqual(hook._payload_len(text), len(text))

    def test_astral_characters_cost_two_units(self):
        self.assertEqual(hook._payload_len("\U0001F600"), 2)
        self.assertEqual(hook._payload_len("a\U0001F600b"), 4)
        self.assertEqual(hook._payload_len("\U0001F600" * 100), 200)

    def test_payload_len_never_raises_on_lone_surrogates(self):
        self.assertEqual(hook._payload_len("\ud800"), 1)

    def test_truncate_respects_the_unit_budget_for_all_astral_text(self):
        context = "\U0001F600" * (hook.MAX_ADDITIONAL_CONTEXT_CHARS * 2)
        head = hook._truncate_to_budget(context, hook.MAX_ADDITIONAL_CONTEXT_CHARS)
        self.assertLessEqual(hook._payload_len(head),
                             hook.MAX_ADDITIONAL_CONTEXT_CHARS)
        # 9000 units / 2 units per emoji = 4500 emoji
        self.assertEqual(len(head), hook.MAX_ADDITIONAL_CONTEXT_CHARS // 2)

    def test_truncate_respects_the_unit_budget_for_mixed_text(self):
        context = ("a\U0001F600" * hook.MAX_ADDITIONAL_CONTEXT_CHARS)
        head = hook._truncate_to_budget(context, 1000)
        self.assertLessEqual(hook._payload_len(head), 1000)

    def test_truncate_edge_cases(self):
        self.assertEqual(hook._truncate_to_budget("abc", 0), "")
        self.assertEqual(hook._truncate_to_budget("abc", -5), "")
        self.assertEqual(hook._truncate_to_budget("", 10), "")
        self.assertEqual(hook._truncate_to_budget("abc", 10), "abc")

    def test_emoji_payload_is_capped_in_utf16_units(self):
        """The regression: 9000 emoji used to be emitted un-spilled."""
        context = "\U0001F600" * hook.MAX_ADDITIONAL_CONTEXT_CHARS
        payload, spilled = hook._spill_context(context)
        self.assertLessEqual(hook._payload_len(payload),
                             hook.MAX_ADDITIONAL_CONTEXT_CHARS)
        self.assertIsNotNone(spilled, "an over-budget bundle must be spilled")

    def test_emoji_payload_round_trips_through_the_hook_json(self):
        """The payload is capped; the *full* context survives in the spill file.

        This used to call `_spill_context` itself and compare the emitted payload
        against that first result byte for byte.  The spill filename embeds
        `int(time.time())`, so the two calls produced the same name only when
        both landed inside the same second -- and the test failed whenever the
        clock ticked between them, on CI roughly once in a while and never
        locally.  Asserting the property instead of the byte string checks what
        the behaviour is actually for.
        """
        context = "\U0001F600" * (hook.MAX_ADDITIONAL_CONTEXT_CHARS * 2)
        _, out, _ = self._capture(
            lambda: hook.emit_claude_hook_output(
                {"status": "context_ready", "context": context}))
        decoded = json.loads(out)
        emitted = decoded["hookSpecificOutput"]["additionalContext"]

        # 1. the payload respects the cap the harness measures in
        self.assertLessEqual(hook._payload_len(emitted),
                             hook.MAX_ADDITIONAL_CONTEXT_CHARS)

        # 2. it names the spill file, and that file holds the whole context --
        #    emoji intact, so the round trip through disk is verified rather than
        #    the round trip through a filename that happens to match.
        match = re.search(r"claude-sessionstart-\d+-\d+\.md", emitted)
        self.assertIsNotNone(match, "a capped payload must name its spill file")
        spilled = hook._spill_dir() / match.group(0)
        self.assertTrue(spilled.exists(), "the spill file it names must exist")
        self.assertEqual(spilled.read_text(encoding="utf-8"), context)


class TestAppendJsonlRotation(HookTestCase):
    """Rotation must never leave the file in an unparseable state."""

    def _write_records(self, path, count, pad):
        hook._append_jsonl(path, {"i": 0, "pad": "x" * pad})
        for i in range(1, count):
            hook._append_jsonl(path, {"i": i, "pad": "x" * pad})

    def test_rotation_keeps_the_file_valid_jsonl(self):
        path = Path(self._tmp.name) / "rot.jsonl"
        with mock.patch.object(hook, "LOG_MAX_BYTES", 4096), \
             mock.patch.object(hook, "LOG_KEEP_BYTES", 1024):
            self._write_records(path, 200, 100)
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln]
        self.assertTrue(lines, "rotation must not empty a file that keeps growing")
        for ln in lines:
            json.loads(ln)  # every retained line must parse

    def test_rotation_without_a_newline_in_the_window_resets_cleanly(self):
        path = Path(self._tmp.name) / "nonl.jsonl"
        # A single >1MB line with no newline: the retained tail is one
        # unterminated fragment and must be dropped, not kept.
        path.write_bytes(b"z" * 2_000_000)
        hook._append_jsonl(path, {"i": "after"})
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(lines[-1]), {"i": "after"})


class TestEmitHookOutput(HookTestCase):

    def test_context_ready_emits_claude_protocol(self):
        result = {"status": "context_ready", "context": "GOAL: finish the roadmap"}

        code, out, err = self._capture(
            lambda: hook.emit_claude_hook_output(result))

        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        payload = json.loads(out)  # must be parseable
        # No bespoke top-level keys — Claude Code ignores those.
        self.assertEqual(list(payload), ["hookSpecificOutput"])
        hook_output = payload["hookSpecificOutput"]
        self.assertEqual(hook_output["hookEventName"], "SessionStart")
        self.assertEqual(hook_output["additionalContext"], "GOAL: finish the roadmap")

    def test_no_thread_is_silent_and_non_blocking(self):
        code, out, err = self._capture(
            lambda: hook.emit_claude_hook_output({"status": "no_thread"}))

        self.assertEqual(code, 0)
        self.assertEqual(out, "")
        self.assertEqual(err, "")

    def test_error_goes_to_stderr_with_exit_2(self):
        code, out, err = self._capture(
            lambda: hook.emit_claude_hook_output(
                {"status": "error", "message": "boom"}))

        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("boom", err)

    def test_ready_without_context_is_reported_not_silently_dropped(self):
        code, out, err = self._capture(
            lambda: hook.emit_claude_hook_output(
                {"status": "context_ready", "context": ""}))

        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("no context", err)


# ---------------------------------------------------------------------------
# stdout isolation
# ---------------------------------------------------------------------------

class TestPipelineIsolation(HookTestCase):

    def test_pipeline_stdout_is_suppressed(self):
        """A stray print() would splice into the hook JSON and break it."""
        original = hook.handle_claude_session_start

        def noisy_pipeline():
            print("this would corrupt the hook payload")
            return {"status": "no_thread"}

        hook.handle_claude_session_start = noisy_pipeline
        self.addCleanup(
            lambda: setattr(hook, "handle_claude_session_start", original))

        result, out, err = self._capture(hook._run_pipeline_quietly)

        self.assertEqual(result, {"status": "no_thread"})
        self.assertEqual(out, "")  # nothing leaked to the real stdout


# ---------------------------------------------------------------------------
# hardening regressions
# ---------------------------------------------------------------------------

class TestHardening(HookTestCase):

    def test_utc_iso_is_valid_and_has_milliseconds(self):
        """time.strftime('%f') raises ValueError — that must not come back."""
        stamp = hook._utc_iso()
        self.assertRegex(stamp, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}")

    def test_hook_logging_actually_writes(self):
        """Regression: %f in strftime made every hook log write fail silently."""
        log_dir = Path(self._tmp.name) / "logs"
        os.environ["VOYAGER_LOG_DIR"] = str(log_dir)
        self.addCleanup(os.environ.pop, "VOYAGER_LOG_DIR", None)

        self._real_log_debug("claude", "unit_test_event", detail="x")

        log_file = log_dir / "provider-hooks.jsonl"
        self.assertTrue(log_file.exists(),
                        "hook logging must not be silently dead")
        record = json.loads(log_file.read_text(encoding="utf-8").strip())
        self.assertEqual(record["event"], "unit_test_event")
        self.assertEqual(record["provider"], "claude")

    def test_env_logging_actually_writes(self):
        log_dir = Path(self._tmp.name) / "logs-env"
        os.environ["VOYAGER_LOG_DIR"] = str(log_dir)
        self.addCleanup(os.environ.pop, "VOYAGER_LOG_DIR", None)

        hook._log_env_debug()

        log_file = log_dir / "claude-hook-env.jsonl"
        self.assertTrue(log_file.exists())
        record = json.loads(log_file.read_text(encoding="utf-8").strip())
        self.assertEqual(record["event"], "hook_execution_env")

    def test_payload_stays_under_cap_with_an_unwritable_spill_dir(self):
        """If spilling fails the payload must still respect the cap."""
        # Beyond Windows' MAX_PATH, so the spill write itself fails.
        long_dir = Path(self._tmp.name) / ("d" * 900)
        os.environ["VOYAGER_CONTEXT_DIR"] = str(long_dir)

        context = "z" * (hook.MAX_ADDITIONAL_CONTEXT_CHARS + 5000)
        payload, _spilled = hook._spill_context(context)

        self.assertLessEqual(len(payload), hook.MAX_ADDITIONAL_CONTEXT_CHARS)

    def test_payload_is_capped_when_the_spill_path_is_absurdly_long(self):
        """On POSIX the spill path can be long enough to overshoot the cap.

        head + note must still fit; truncating first and appending the note
        afterwards would push the payload past Claude Code's limit.
        """
        from unittest import mock

        long_dir = Path(self._tmp.name) / ("e" * 1200)

        with mock.patch.object(hook, "_spill_dir", return_value=long_dir), \
                mock.patch.object(hook, "_prune_spills", return_value=None), \
                mock.patch.object(Path, "mkdir", return_value=None), \
                mock.patch.object(Path, "write_text", return_value=None):
            context = "q" * (hook.MAX_ADDITIONAL_CONTEXT_CHARS + 100)
            payload, spilled = hook._spill_context(context)

        self.assertLessEqual(len(payload), hook.MAX_ADDITIONAL_CONTEXT_CHARS)
        self.assertIsNotNone(spilled)

    def test_note_is_dropped_when_the_path_alone_exceeds_the_cap(self):
        from unittest import mock

        long_dir = Path(self._tmp.name) / ("e" * 9500)

        with mock.patch.object(hook, "_spill_dir", return_value=long_dir), \
                mock.patch.object(hook, "_prune_spills", return_value=None), \
                mock.patch.object(Path, "mkdir", return_value=None), \
                mock.patch.object(Path, "write_text", return_value=None):
            context = "q" * (hook.MAX_ADDITIONAL_CONTEXT_CHARS + 100)
            payload, _spilled = hook._spill_context(context)

        self.assertLessEqual(len(payload), hook.MAX_ADDITIONAL_CONTEXT_CHARS)
        self.assertNotIn("Full bundle:", payload)  # note sacrificed, not the cap

    def test_prune_never_deletes_recent_bundles(self):
        """Concurrent sessions must not lose bundles they still advertise."""
        self.spill_dir.mkdir(parents=True, exist_ok=True)
        for index in range(hook.SPILL_KEEP + 5):
            path = self.spill_dir / f"claude-sessionstart-{index}-{os.getpid()}.md"
            path.write_text("x", encoding="utf-8")  # mtime = now

        hook._prune_spills(self.spill_dir)

        remaining = list(self.spill_dir.glob("claude-sessionstart-*.md"))
        self.assertEqual(len(remaining), hook.SPILL_KEEP + 5)

    def test_stdout_payload_is_pure_ascii_and_lossless(self):
        """A GBK console must not be able to mangle Chinese into '?'."""
        original = sys.stdout
        buffer = io.StringIO()
        sys.stdout = buffer
        try:
            hook._write_stdout_json({"text": "中文 context — emoji 🚀"})
        finally:
            sys.stdout = original

        raw = buffer.getvalue()
        raw.encode("ascii")  # must not raise
        self.assertEqual(json.loads(raw)["text"], "中文 context — emoji 🚀")

    def test_force_utf8_tolerates_missing_stdin(self):
        original = sys.stdin
        sys.stdin = None
        try:
            hook._force_utf8()  # must not raise
        finally:
            sys.stdin = original


class TestEnvDirOverrides(unittest.TestCase):
    """`VOYAGER_LOG_DIR` / `VOYAGER_CONTEXT_DIR` name directories and come from
    the environment, so `~` has to be expanded.  Left literal, `Path("~")` is
    *relative*, and the directory is created inside whatever the process cwd
    happens to be instead of under HOME.

    Deliberately NOT a ``HookTestCase``: its ``setUp`` rewrites
    ``VOYAGER_CONTEXT_DIR``, which is one of the variables under test here.
    """

    _VARS = ("HOME", "USERPROFILE", "VOYAGER_LOG_DIR", "VOYAGER_CONTEXT_DIR")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        self._saved = {k: os.environ.get(k) for k in self._VARS}
        self.addCleanup(self._restore)

    def _restore(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _point_home_at_tmp(self):
        # expanduser() reads USERPROFILE on Windows and HOME elsewhere.
        os.environ["HOME"] = str(self.home)
        os.environ["USERPROFILE"] = str(self.home)

    def test_log_dir_expands_tilde(self):
        self._point_home_at_tmp()
        os.environ["VOYAGER_LOG_DIR"] = "~/voy-logs"

        d = hook._log_dir()
        self.assertTrue(d.is_absolute(), f"not absolute: {d}")
        self.assertEqual(d, self.home / "voy-logs")

    def test_spill_dir_expands_tilde(self):
        self._point_home_at_tmp()
        os.environ["VOYAGER_CONTEXT_DIR"] = "~/voy-ctx"

        d = hook._spill_dir()
        self.assertTrue(d.is_absolute(), f"not absolute: {d}")
        self.assertEqual(d, self.home / "voy-ctx")


# ---------------------------------------------------------------------------
# the native-start chain, end to end (everything except Claude Code itself)
# ---------------------------------------------------------------------------
#
# A Claude session's identity reaches this code through three *independent*
# channels:
#
#   stdin session_id            what Claude Code puts in the SessionStart payload
#   transcript filename stem    what the adapter derives `native_id` from
#                               (voyager/adapters/claude.py: `native_id = source.stem`)
#   transcript internal field   the `sessionId` written inside the .jsonl rows
#
# Production relies on a *relation* between the first two: `stdin == stem`
# (checked against real transcripts under ~/.claude/projects, where the file
# name and the internal field agree). A test that writes one literal into all
# three cannot tell whether the code honours that relation or merely got lucky,
# so each case below declares the three separately — and, where it is
# meaningful, gives them different values.

# Claude Code names the transcript after the session id it sends on stdin, so in
# production `stdin session_id == filename stem`. These two are kept as separate
# constants — they are different channels and either side can drift — while the
# transcript's *internal* sessionId is a different literal on purpose: that
# difference is what gives the assertion "the adapter keys on the stem" teeth.
_POS_SID = "sid-pos-0001"
_POS_STDIN_SID = _POS_SID                 # channel 1: the SessionStart payload
_POS_STEM = _POS_SID                      # channel 2: the filename stem
_POS_INTERNAL_SID = "sid-pos-0001-inner"  # channel 3: the id inside the file

# negative: no channel agrees, so nothing but identity could match
_NEG_STDIN_SID = "sid-neg-stdin"          # channel 1
_NEG_STEM = "sid-neg-stem"                # channel 2
_NEG_INTERNAL_SID = "sid-neg-inner"       # channel 3

# guard the fixture itself: if these ever collapse to one value, the positive
# case stops being able to tell which channel the adapter actually reads, and the
# negative case stops being able to distinguish identity from the other heuristics
assert _POS_INTERNAL_SID != _POS_STEM
assert _NEG_STDIN_SID != _NEG_STEM


def _bootstrap_native_start(tmp_path, monkeypatch):
    """Build the world a native `SessionStart` fires into.

    Everything here is real code: a real git repo, a real Store, a real
    WorkThread that already has one member (so this models "continue the work
    that is already here" rather than an empty thread). The one step no test can
    perform is Claude Code itself firing the hook — it cannot even start here,
    because its managed-policy read shells out to `reg.exe`, which the host
    blocks.
    """
    from voyager import store as store_mod
    from voyager.model import new_event, new_session
    from voyager.store import Store

    # a real repo: the hook and the adapter must independently resolve the same
    # repo_root, and that only happens the way production does it
    repo = tmp_path / "workrepo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)],
                   capture_output=True, timeout=60)

    db_path = tmp_path / "index.db"
    monkeypatch.setattr(store_mod, "default_db_path", lambda: db_path)

    store = Store(db_path)
    tid = store.thread_create(repo_root=str(repo), title="native start",
                              goal="prove the chain")
    seed_src = tmp_path / "seed.jsonl"
    seed_src.write_text("{}\n", encoding="utf-8")
    store.replace_session(
        new_session(id="codex:prev", provider="codex", native_session_id="prev",
                    title="earlier work", started_at=1000.0, updated_at=1000.0,
                    cwd=str(repo), repo_root=str(repo), message_count=1),
        [new_event(sid="codex:prev", ts=1000.0, seq=0, kind="user",
                   content="earlier work")],
        "codex", seed_src)
    assert store.thread_attach(tid, "codex:prev") is True
    store.close()

    projects = tmp_path / "claude-projects"
    (projects / "E--workrepo").mkdir(parents=True)

    from voyager.adapters import load_all
    load_all()
    claude_mod = importlib.import_module("voyager.adapters.claude")
    monkeypatch.setattr(claude_mod, "PROJECTS_DIR", projects)
    monkeypatch.setenv("VOYAGER_CONTEXT_DIR", str(tmp_path / "spill"))
    monkeypatch.setenv("VOYAGER_CLAUDE_HOOK_BUDGET", "compact")

    return {"repo": repo, "db_path": db_path, "tid": tid, "projects": projects,
            "Store": Store}


def _write_transcript(projects, stem, internal_sid, cwd):
    """Write a transcript whose *filename stem* and *internal* id may differ.

    Timestamps must be current: the resolver refuses sessions born before the
    pending attach it is meant to satisfy.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    transcript = projects / "E--workrepo" / f"{stem}.jsonl"
    transcript.write_text("\n".join(json.dumps(row) for row in (
        {"type": "user", "sessionId": internal_sid, "cwd": str(cwd),
         "gitBranch": "main", "timestamp": now_iso,
         "message": {"role": "user", "content": "continue the work"}},
        {"type": "assistant", "sessionId": internal_sid, "cwd": str(cwd),
         "gitBranch": "main", "timestamp": now_iso,
         "message": {"role": "assistant", "content": "on it",
                     "model": "claude-sonnet-4"}},
    )) + "\n", encoding="utf-8")
    return transcript


def _fire_hook(monkeypatch, stdin_sid, cwd):
    """Fire the hook the way Claude Code does: the payload arrives on stdin."""
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
        {"session_id": stdin_sid, "cwd": str(cwd), "source": "startup"})))
    return hook.handle_claude_session_start()


def test_native_start_hook_chains_into_a_thread_membership(tmp_path, monkeypatch):
    """Drive the whole chain the way it runs on a real machine.

    Every step below the trigger is real code:

        hook stdin {session_id}      (the payload Claude Code sends)
          -> startup_continuity       records a pending attach
          -> the Claude adapter       indexes the transcript as claude:<stem>
          -> resolve_pending_attaches matches it **by identity**
          -> the session is a WorkThread member

    The identity the resolver matches on is `stdin session_id == adapter
    native_id`, and this case pins both ends: the adapter must derive
    `native_id` from the transcript's *filename stem* (the internal `sessionId`
    here is a different literal on purpose, so an adapter that switched to the
    internal field would index `claude:internal-sid-pos` and resolve nothing),
    and the hook must record the stdin value as the pending's expectation.

    Its negative half is
    `test_native_start_pending_does_not_resolve_to_a_different_session`.
    """
    from voyager.cli import run_scan

    world = _bootstrap_native_start(tmp_path, monkeypatch)
    repo, tid, Store = world["repo"], world["tid"], world["Store"]
    _write_transcript(world["projects"], _POS_STEM, _POS_INTERNAL_SID, repo)

    result = _fire_hook(monkeypatch, _POS_STDIN_SID, repo)

    # What the caller (and the live verification) actually observes: the
    # continuation context is still emitted this session, and the pending state
    # is surfaced as an explicit next step rather than being reported as
    # "no_thread" — which would read as a failure and hide the pending.
    assert result["status"] == "context_ready", result
    assert result["next_step"] == "session_discovery_pending", result
    assert result["context"], "the bundle must still reach the model"

    # The hook cannot attach a session it cannot resolve to a Voyager id, so it
    # records the intent — and that record must actually exist, keyed by the id
    # it read from stdin.
    assert result["attach_status"] == "pending_resolve", result
    store = Store(world["db_path"])
    pends = store.pending_open(thread_id=tid)
    assert len(pends) == 1, "pending_resolve must be backed by a record"
    assert pends[0]["native_session_id"] == _POS_STDIN_SID
    assert store.thread_member_ids(tid) == ["codex:prev"]
    store.close()

    # the next scan indexes the transcript; the resolver matches by identity
    store = Store(world["db_path"])
    run_scan(store, providers=["claude"], quiet=True)

    assert store.thread_member_ids(tid) == ["codex:prev", f"claude:{_POS_STEM}"]
    # the session is keyed by the filename stem, not by the id inside the file
    indexed = store.q("SELECT native_id FROM sessions WHERE id=?",
                      (f"claude:{_POS_STEM}",))
    assert indexed, "the transcript should be indexed under its stem"
    assert indexed[0]["native_id"] == _POS_STEM
    assert not store.q("SELECT 1 FROM sessions WHERE id=?",
                       (f"claude:{_POS_INTERNAL_SID}",)), \
        "the adapter must not key sessions by the internal sessionId field"
    row = store.q("SELECT status, resolved_sid FROM thread_pending "
                  "WHERE thread_id=?", (tid,))[0]
    assert row["status"] == "resolved"
    assert row["resolved_sid"] == f"claude:{_POS_STEM}"
    store.close()


def test_native_start_pending_does_not_resolve_to_a_different_session(
        tmp_path, monkeypatch):
    """The negative half of the identity invariant.

    A native session starts, so the hook records a pending for
    `_NEG_STDIN_SID`. The only Claude transcript that then appears is a
    *different* session in the same repo, born after the pending — it satisfies
    every heuristic the resolver has (right provider, same repo, newer than the
    pending, unique candidate) **except identity**.

    It must therefore stay un-attached. Removing or bypassing the identity
    filter in `resolve_pending_attaches` turns this test red: the uniqueness
    rule would attach the wrong session, and attaching the wrong session is
    worse than not attaching at all.
    """
    from voyager.cli import run_scan

    world = _bootstrap_native_start(tmp_path, monkeypatch)
    repo, tid, Store = world["repo"], world["tid"], world["Store"]
    _write_transcript(world["projects"], _NEG_STEM, _NEG_INTERNAL_SID, repo)

    result = _fire_hook(monkeypatch, _NEG_STDIN_SID, repo)
    assert result["attach_status"] == "pending_resolve", result

    store = Store(world["db_path"])
    run_scan(store, providers=["claude"], quiet=True)

    # the other session was discovered and indexed ...
    assert store.q("SELECT 1 FROM sessions WHERE id=?",
                   (f"claude:{_NEG_STEM}",)), "the transcript should be indexed"
    # ... but identity did not match, so it must not have been attached
    assert store.thread_member_ids(tid) == ["codex:prev"]
    row = store.q("SELECT status FROM thread_pending WHERE thread_id=?",
                  (tid,))[0]
    assert row["status"] == "open", "an identity mismatch must not resolve"
    assert len(store.pending_open(thread_id=tid)) == 1
    store.close()


# ---------------------------------------------------------------------------
# tiered-v1 transport (Step G2)
# ---------------------------------------------------------------------------

class TestTieredTransport(HookTestCase):
    """The hook serves the tiered-v1 document, and the transport contract
    (the 9000-UTF-16-unit head plus the spill file) must keep the
    authoritative sections on the model-visible side of the cut."""

    def _world(self, big: bool):
        """Isolated store + real git repo + seeded WorkThread; the hook's
        startup_continuity is wrapped so it compiles against this store while
        everything else (compile chain, envelope, cap, spill) stays real."""
        os.environ["VOYAGER_NO_SYNC"] = "1"
        self.addCleanup(os.environ.pop, "VOYAGER_NO_SYNC", None)
        log_dir = Path(self._tmp.name) / "logs"
        os.environ["VOYAGER_LOG_DIR"] = str(log_dir)
        self.addCleanup(os.environ.pop, "VOYAGER_LOG_DIR", None)

        from voyager.model import new_event, new_session
        from voyager.store import Store

        repo = Path(self._tmp.name) / "workrepo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)],
                       capture_output=True, timeout=30)

        store = Store(Path(self._tmp.name) / "hook.db")
        self.addCleanup(store.close)
        self.store = store
        tid = store.thread_create(repo_root=str(repo), title="tiered transport",
                                  goal="continue across agents")
        self.tid = tid
        src = Path(self._tmp.name) / "s.jsonl"
        src.write_text("{}", encoding="utf-8")
        sess = new_session(id="codex:seed", provider="codex",
                           native_session_id="seed", title="seeded",
                           started_at=1.0, updated_at=2.0,
                           repo_root=str(repo), cwd=str(repo))
        store.replace_session(
            sess,
            [new_event(sid="codex:seed", seq=1, kind="user", ts=1.0,
                       content="what we are doing"),
             new_event(sid="codex:seed", seq=2, kind="assistant", ts=2.0,
                       content="T" * 20000 if big else "short working state")],
            "codex", src)
        store.thread_attach(tid, "codex:seed")

        real = hook.startup_continuity

        def with_store(**kwargs):
            kwargs["store"] = store
            return real(**kwargs)

        hook.startup_continuity = with_store
        self.addCleanup(setattr, hook, "startup_continuity", real)
        return str(repo)

    def _run_hook(self, repo):
        payload = json.dumps({"session_id": "sess-transport", "cwd": repo})
        with mock.patch.object(sys, "stdin", io.StringIO(payload)):
            return hook.handle_claude_session_start()

    def _emit(self, result):
        code, out, _ = self._capture(
            lambda: hook.emit_claude_hook_output(result))
        self.assertEqual(code, 0)
        return json.loads(out)["hookSpecificOutput"]["additionalContext"]

    def test_short_tiered_context_is_injected_whole(self):
        repo = self._world(big=False)
        result = self._run_hook(repo)
        self.assertEqual(result["status"], "context_ready", result.get("message"))
        ctx = result["context"]
        self.assertIn("format: tiered-v1", ctx)
        for section in ("[WorkThread]", "[Runtime State]",
                        "[Historical Evidence]", "[L1 Active Working Context]"):
            self.assertIn(section, ctx)
        self.assertNotIn("# Continuation Bundle", ctx)
        # under the cap: the model receives the document whole, no spill
        emitted = self._emit(result)
        self.assertEqual(emitted, ctx)
        self.assertNotIn("Continuation bundle truncated", emitted)
        self.assertFalse(list(self.spill_dir.glob("claude-sessionstart-*"))
                         if self.spill_dir.exists() else False)

    def test_oversized_history_still_delivers_the_tiered_document(self):
        """The provider budget is what keeps the document intact.

        With a 20 KB historical turn the naive path built a 16 KB window and then
        head-cut it, which drops the newest L1 turns -- the exact failure Codex
        had.  The handler now asks for a window that fits Claude's 10,000
        character cap, so the model receives the document as built: every section
        present, the newest evidence present, and no transport-side truncation.
        """
        repo = self._world(big=True)
        result = self._run_hook(repo)
        self.assertEqual(result["status"], "context_ready", result.get("message"))
        emitted = self._emit(result)

        # 1. it fits Claude's cap, so nothing was cut on the way out
        self.assertLessEqual(hook._payload_len(emitted),
                             hook.MAX_ADDITIONAL_CONTEXT_CHARS)
        self.assertNotIn("Continuation bundle truncated", emitted,
                         "the provider budget must make the transport cut unnecessary")

        # 2. the authoritative preamble survives in full
        for marker in ("format: tiered-v1", "[L0 Thread State]", "[Runtime State]",
                       "[Historical Evidence]", "retrieve with:",
                       "[L1 Active Working Context]"):
            self.assertIn(marker, emitted)

        # 3. the newest evidence survives.  A 20 KB turn cannot fit a 7.6 KB
        #    window whole, so the builder keeps its tail behind its own marker --
        #    what must never happen is the *transport* deciding what to drop.
        self.assertIn("T" * 100, emitted)

        # 4. nothing needed spilling: the document was built to fit, not repaired
        self.assertFalse(list(self.spill_dir.glob("claude-sessionstart-*"))
                         if self.spill_dir.exists() else False)

    def test_the_handler_asks_for_the_provider_window(self):
        """The 7600 budget is the fix, so it is pinned directly: without it the
        window is built at the 16 KB default and the transport cut returns."""
        from voyager.integrations import claude_session_start as mod

        self.assertEqual(mod.PROVIDER_L1_BUDGET, 7600)
        repo = self._world(big=True)
        seen = {}
        real = hook.startup_continuity

        def spy(**kwargs):
            seen.update(kwargs)
            return real(**kwargs)

        hook.startup_continuity = spy
        try:
            self._run_hook(repo)
        finally:
            hook.startup_continuity = real
        self.assertEqual(seen.get("l1_hard_max"), mod.PROVIDER_L1_BUDGET)
        self.assertEqual(seen.get("context_format"), "tiered-v1")

    def test_transport_migration_leaves_the_attach_chain_untouched(self):
        repo = self._world(big=False)
        result = self._run_hook(repo)
        # the hook session is unknown to the index, so it went the pending
        # route -- exactly as before G2; the format change touches nothing here
        self.assertEqual(result["attach_status"], "pending_resolve")
        rows = self.store.pending_open(thread_id=self.tid)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["provider"], "claude")
        self.assertEqual(rows[0]["native_session_id"], "sess-transport")
        self.assertEqual(result["continuity_info"]["context_source"],
                         "fresh_compile")


if __name__ == "__main__":
    unittest.main(verbosity=2)
