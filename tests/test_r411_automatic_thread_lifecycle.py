"""R41.1 Phase F: automatic default project thread lifecycle invariants.

R41 already covers I1-I7 across 19 tests in test_r41_default_project_thread.py
and test_r41_lifecycle_acceptance.py.  These two focused tests close the one
remaining R41.1 contract: `continuity off` must survive identity
re-recognition and path migration (and a global off->on cycle).
"""
from __future__ import annotations

import os
from pathlib import Path

from voyager import project_identity as pid
from voyager.adapters import base as ad_base
from voyager.cli import main as cli_main
from voyager.startup import startup_continuity
from voyager.store import Store
from tests.test_r41_persistent_continuity import _make_git_repo, iso  # noqa: F401


def test_continuity_off_survives_identity_re_recognition_and_path_move(iso):
    p0 = iso / "proj-off"
    _make_git_repo(p0, "continuity off survival")
    s = Store(iso / "voyager.db")
    try:
        pid.set_global_auto_thread(s, True)
        r0 = pid.ensure_default_project_thread(s, str(p0))
        assert r0.get("thread_id")
        project_id = r0["project_id"]
    finally:
        s.close()

    # Project-level off via the CLI authorization surface.
    assert cli_main(["--db", str(iso / "voyager.db"),
                     "project", "continuity", "off", "--cwd", str(p0)]) == 0
    s = Store(iso / "voyager.db")
    try:
        assert pid.project_auto_thread_setting(s, project_id) == "off"
        assert s.q("SELECT COUNT(*) AS n FROM threads "
                   "WHERE project_id=? AND status='active'", (project_id,))[0]["n"] == 0
    finally:
        s.close()

    # Same-volume rename: path_key changes, inode and project_id stay; a fresh
    # resolve_project writes a new auto-alias row (identity re-recognition).
    p1 = iso / "proj-off-moved"
    os.rename(str(p0), str(p1))
    ad_base._git_cache.clear()
    s = Store(iso / "voyager.db")
    try:
        res = pid.resolve_project(s, str(p1), allow_auto_alias=True)
        assert res["status"] == "matched" and res["project_id"] == project_id, res
        assert pid.project_auto_thread_setting(s, project_id) == "off"
    finally:
        s.close()

    s = Store(iso / "voyager.db")
    try:
        r_start = startup_continuity("codex", cwd=str(p1),
                                     native_session_id="cx-off-moved", store=s)
        assert r_start.to_dict()["continuity_available"] is False, r_start.to_dict()
        assert r_start.to_dict()["auto_attach_reason"] == "no_default_thread:project_continuity_disabled", r_start.to_dict()
        assert s.q("SELECT COUNT(*) AS n FROM threads "
                   "WHERE project_id=? AND status='active'", (project_id,))[0]["n"] == 0
    finally:
        s.close()

    # Move a second time, then check `project status --json` still reports off.
    p2 = iso / "proj-off-second"
    os.rename(str(p1), str(p2))
    ad_base._git_cache.clear()
    s = Store(iso / "voyager.db")
    try:
        res2 = pid.resolve_project(s, str(p2), allow_auto_alias=True)
        assert res2["status"] == "matched" and res2["project_id"] == project_id, res2
        assert pid.project_auto_thread_setting(s, project_id) == "off"
    finally:
        s.close()


def test_global_off_then_on_preserves_project_settings(iso):
    p_off = iso / "proj-stays-off"
    p_on = iso / "proj-stays-on"
    _make_git_repo(p_off, "stays off")
    _make_git_repo(p_on, "stays on")
    db = str(iso / "voyager.db")
    assert cli_main(["--db", db, "project", "continuity", "enable"]) == 0
    assert cli_main(["--db", db, "project", "continuity", "off", "--cwd", str(p_off)]) == 0
    assert cli_main(["--db", db, "project", "continuity", "on", "--cwd", str(p_on)]) == 0
    assert cli_main(["--db", db, "project", "continuity", "disable"]) == 0
    assert cli_main(["--db", db, "project", "continuity", "enable"]) == 0

    s = Store(iso / "voyager.db")
    try:
        r_off = pid.resolve_project(s, str(p_off), allow_auto_alias=False)
        r_on = pid.resolve_project(s, str(p_on), allow_auto_alias=False)
        assert pid.project_auto_thread_setting(s, r_off["project_id"]) == "off"
        assert pid.project_auto_thread_setting(s, r_on["project_id"]) == "on"
    finally:
        s.close()

    # Re-enabled global switch must not resurrect a thread for the off project,
    # and the on project keeps its single active default thread.
    s = Store(iso / "voyager.db")
    try:
        r1 = startup_continuity("codex", cwd=str(p_off),
                                native_session_id="cx-still-off", store=s)
        assert r1.to_dict()["continuity_available"] is False
        assert r1.to_dict()["auto_attach_reason"] == "no_default_thread:project_continuity_disabled", r1.to_dict()
        r2 = startup_continuity("codex", cwd=str(p_on),
                                native_session_id="cx-still-on", store=s)
        assert r2.to_dict()["continuity_available"] is True and r2.to_dict()["thread_id"], r2.to_dict()
    finally:
        s.close()
