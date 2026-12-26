"""R41.1 Phase D: Codex ChatGPT Project binding contract (isolated fixtures).

Fixture layout mirrors a real Codex home:
  <home>/.codex/.chatgpt-projects/<g-p-id>/   (cwd handed to the hook)
  <home>/.codex/.codex-global-state.json      (local-projects metadata)
  <home>/.codex/state_5.sqlite                (synthetic sentinel file: never written)

Everything is synthetic; no real Codex state is read or modified.  Codex's
native files are asserted byte-identical after bind/unbind/start sessions.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path

import pytest

from voyager import project_identity as pid
from voyager.cli import main as cli_main
from voyager.store import Store
from tests.test_r41_lifecycle_acceptance import (  # noqa: F401
    default_thread, scan, start, text_of, tid_of, work, world)
from tests.test_r41_persistent_continuity import _make_git_repo, _put, iso  # noqa: F401


def _chatgpt_dir(w, gpid: str, name: str | None = None) -> Path:
    d = w["home"] / ".codex" / ".chatgpt-projects" / gpid
    d.mkdir(parents=True, exist_ok=True)
    state_json = w["home"] / ".codex" / ".codex-global-state.json"
    if state_json.exists():
        doc = json.loads(state_json.read_text(encoding="utf-8"))
    else:
        doc = {"local-projects": {}}
    doc["local-projects"][gpid] = {
        "id": gpid, "name": name or gpid,
        "rootPaths": [str(d)], "createdAt": 1793278418042,
        "updatedAt": 1793278418042,
    }
    state_json.parent.mkdir(parents=True, exist_ok=True)
    state_json.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    # synthetic Codex native DB sentinel (never opened or modified by us)
    codex_db = w["home"] / ".codex" / "state_5.sqlite"
    if not codex_db.exists():
        codex_db.write_bytes(b"SQLITE-SENTINEL-NOT-TOUCHED")
    return d


def _codex_files_digest(w) -> dict:
    out = {}
    for name in (".codex-global-state.json", "state_5.sqlite"):
        p = w["home"] / ".codex" / name
        out[name] = hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
    return out


def _make_explicit_thread(w, repo: Path, provider: str, native: str, tag: str) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    s = Store(w["db"])
    try:
        tid = s.thread_create(repo_root=str(repo), title=tag, goal=f"goal-{tag}")
        _put(s, w["iso"], provider, native, tag, 0, 4, repo=str(repo),
             cwd_override=str(repo))
        s.thread_attach(tid, f"{provider}:{native}")
    finally:
        s.close()
    work(w, provider, native, tag, repo)  # ensure latest marker events present
    return tid


def test_bind_once_via_cli_auto_discovers_repeat_bind_and_no_codex_writes(world):
    w = world
    s = Store(w["db"])
    try:
        tid = _make_explicit_thread(w, w["proj"], "antigravity", "agy-src-1", "alpha")
        project_id = s.thread_get(tid)["project_id"]
        assert project_id
    finally:
        s.close()
    d = _chatgpt_dir(w, "g-p-" + "a" * 32, "video_unlearning")
    before_files = _codex_files_digest(w)
    n_projects0 = Store(w["db"]).q("SELECT COUNT(*) AS n FROM projects")[0]["n"]

    # 1st explicit CLI bind
    rc = cli_main(["--db", str(w["db"]), "project", "bind",
                   "--path", str(d), "--project", project_id])
    assert rc == 0
    # new sessions auto-discover without re-binding (no default thread on .codex)
    r1 = start("codex", "cx-new-1", d, w=w)
    assert r1["status"] == "context_ready" and tid_of(r1) == tid, r1
    assert "alpha" in text_of(r1)
    # repeat bind is idempotent (no duplicate active alias, no new project/thread)
    rc2 = cli_main(["--db", str(w["db"]), "project", "bind",
                    "--path", str(d), "--project", project_id])
    assert rc2 == 0
    r2 = start("codex", "cx-new-2", d, w=w)
    assert r2["status"] == "context_ready" and tid_of(r2) == tid
    s = Store(w["db"])
    try:
        n_active = s.q("SELECT COUNT(*) AS n FROM project_aliases "
                       "WHERE active=1 AND path_key=?", (pid.norm_key(str(d)),))[0]["n"]
        assert n_active == 1, n_active
        assert s.q("SELECT COUNT(*) AS n FROM projects")[0]["n"] == n_projects0
        assert s.q("SELECT COUNT(*) AS n FROM threads WHERE status='active'")[0]["n"] == 1
    finally:
        s.close()
    assert _codex_files_digest(w) == before_files


def test_same_name_chatgpt_projects_do_not_auto_merge(world):
    w = world
    repo_a = w["iso"] / "repo-black-box-a"
    repo_b = w["iso"] / "repo-black-box-b"
    t_a = _make_explicit_thread(w, repo_a, "antigravity", "ag-a", "taskAlphaOnly")
    t_b = _make_explicit_thread(w, repo_b, "antigravity", "ag-b", "taskBetaOnly")
    # Real Codex state on this machine has two DIFFERENT projects both named
    # 'black_box'; here two distinct ChatGPT Project ids share one display name.
    d_a = _chatgpt_dir(w, "g-p-" + "1" * 32, "black_box")
    d_b = _chatgpt_dir(w, "g-p-" + "2" * 32, "black_box")

    # bind ONLY dir A to its own thread/project
    assert cli_main(["--db", str(w["db"]), "project", "bind",
                     "--path", str(d_a), "--project", pid_norm_project(w, t_a)]) == 0
    ra = start("codex", "cx-bb-a", d_a, w=w)
    assert tid_of(ra) == t_a and "taskAlphaOnly" in text_of(ra)
    rb = start("codex", "cx-bb-b", d_b, w=w)
    assert tid_of(rb) != t_a
    assert "taskAlphaOnly" not in text_of(rb)


def pid_norm_project(w, tid):
    s = Store(w["db"])
    try:
        return s.thread_get(tid)["project_id"]
    finally:
        s.close()


def test_two_chatgpt_projects_same_repo_different_tasks_not_merged(world):
    w = world
    repo = w["iso"] / "shared-repo"
    t1 = _make_explicit_thread(w, repo, "antigravity", "ag-task-1", "taskOneExclusive")
    t2 = _make_explicit_thread(w, repo, "antigravity", "ag-task-2", "taskTwoExclusive")
    # Both explicit threads belong to the same repository AND project_id.
    assert pid_norm_project(w, t1) == pid_norm_project(w, t2)
    assert pid_norm_project(w, t1) is not None

    d1 = _chatgpt_dir(w, "g-p-" + "3" * 32, "repo-task-1")
    d2 = _chatgpt_dir(w, "g-p-" + "4" * 32, "repo-task-2")
    assert cli_main(["--db", str(w["db"]), "project", "bind",
                     "--path", str(d1), "--thread", t1]) == 0
    assert cli_main(["--db", str(w["db"]), "project", "bind",
                     "--path", str(d2), "--thread", t2]) == 0

    r1 = start("codex", "cx-d1", d1, w=w)
    r2 = start("codex", "cx-d2", d2, w=w)
    assert tid_of(r1) == t1 and "taskOneExclusive" in text_of(r1), r1
    assert "taskTwoExclusive" not in text_of(r1)
    assert tid_of(r2) == t2 and "taskTwoExclusive" in text_of(r2), r2
    assert "taskOneExclusive" not in text_of(r2)

    # starting directly in the repo still refuses to guess between two explicit tasks
    rr = start("codex", "cx-direct", repo, w=w)
    assert rr["status"] != "context_ready", rr


def test_view_unbind_rebind_correction_and_wrong_pin_never_delivers(world, capsys):
    w = world
    t_wrong = _make_explicit_thread(w, w["iso"] / "wrong-proj", "antigravity",
                                    "ag-wrong", "wrongTaskMarker")
    repo_right = w["iso"] / "right-proj"
    t_right = _make_explicit_thread(w, repo_right, "antigravity", "ag-right",
                                    "rightTaskMarker")
    d = _chatgpt_dir(w, "g-p-" + "5" * 32, "video_unlearning")

    # initially wrongly bound to t_wrong's project
    assert cli_main(["--db", str(w["db"]), "project", "bind",
                     "--path", str(d), "--project", pid_norm_project(w, t_wrong)]) == 0
    rw = start("codex", "cx-wrong", d, w=w)
    assert "wrongTaskMarker" in text_of(rw)

    # user views the binding via CLI
    capsys.readouterr()
    assert cli_main(["--db", str(w["db"]), "project", "status",
                     "--cwd", str(d), "--json"]) == 0
    view = json.loads(capsys.readouterr().out)
    assert view["project"]["project_id"] == pid_norm_project(w, t_wrong)

    # re-bind to the RIGHT task thread corrects the old conflicting alias
    assert cli_main(["--db", str(w["db"]), "project", "bind",
                     "--path", str(d), "--thread", t_right]) == 0
    rcorr = start("codex", "cx-corrected", d, w=w)
    assert tid_of(rcorr) == t_right and "rightTaskMarker" in text_of(rcorr), rcorr
    assert "wrongTaskMarker" not in text_of(rcorr)
    s = Store(w["db"])
    try:
        pk = pid.norm_key(str(d))
        active_pids = {r["project_id"] for r in s.q(
            "SELECT project_id FROM project_aliases WHERE active=1 AND path_key=?", (pk,))}
        assert len(active_pids) == 1, active_pids
        # old row was soft-deactivated, not deleted
        assert s.q("SELECT COUNT(*) AS n FROM project_aliases WHERE path_key=?", (pk,))[0]["n"] >= 2
    finally:
        s.close()

    # if the pinned thread later becomes archived, NEVER deliver a sibling task
    s = Store(w["db"])
    t_sibling = s.thread_create(repo_root=str(repo_right),
                                title="sibling-task", goal="sibling")
    try:
        # attach sibling properly with marker event
        _put(s, w["iso"], "zcode", "zsib2", "siblingSecretMarker", 0, 3,
             repo=str(repo_right), cwd_override=str(repo_right))
        s.thread_attach(t_sibling, "zcode:zsib2")
        s.thread_set_status(t_right, "archived")
    finally:
        s.close()
    rafter = start("codex", "cx-after-archive", d, w=w)
    assert "rightTaskMarker" not in text_of(rafter)
    assert "siblingSecretMarker" not in text_of(rafter)
    assert rafter.get("status") != "context_ready", rafter

    # unbind removes resolution entirely (idempotent, keeps audit rows)
    assert cli_main(["--db", str(w["db"]), "project", "unbind",
                     "--path", str(d)]) == 0
    assert cli_main(["--db", str(w["db"]), "project", "unbind",
                     "--path", str(d)]) == 0
    runbound = start("codex", "cx-after-unbind", d, w=w)
    assert runbound.get("status") != "context_ready", runbound
    s = Store(w["db"])
    try:
        res = pid.resolve_project(s, str(d), allow_auto_alias=False)
        assert res["project_id"] is None, res
        assert s.q("SELECT COUNT(*) AS n FROM project_aliases WHERE path_key=?",
                   (pid.norm_key(str(d)),))[0]["n"] >= 2
    finally:
        s.close()


def test_l1_unbind_then_new_thread_is_a_new_project_contract(world):
    """L1 (R41.1 Phase E): after `project unbind`, the directory resolves to
    nothing and every row is kept.  A new explicit thread created at that same
    path is therefore a new project -- unbind is not silently undone by
    creation -- while the old project's thread, members and history stay
    intact and a later `project bind` restores the old project.
    """
    w = world
    repo = w["iso"] / "l1-repo"
    t_old = _make_explicit_thread(w, repo, "antigravity", "ag-l1", "l1OldMarker")
    s = Store(w["db"])
    try:
        old_pid = s.thread_get(t_old)["project_id"]
        assert old_pid
        assert s.thread_member_ids(t_old) == ["antigravity:ag-l1"]
    finally:
        s.close()

    assert cli_main(["--db", str(w["db"]), "project", "unbind",
                     "--path", str(repo)]) == 0
    s = Store(w["db"])
    try:
        assert pid.resolve_project(s, str(repo), allow_auto_alias=False)[
            "project_id"] is None
        # soft-deactivated, never deleted; old thread untouched
        assert s.q("SELECT COUNT(*) AS n FROM project_aliases WHERE active=0 "
                   "AND path_key=?", (pid.norm_key(str(repo)),))[0]["n"] >= 1
        assert s.thread_get(t_old)["project_id"] == old_pid
        assert s.thread_get(t_old)["status"] == "active"
        assert s.thread_member_ids(t_old) == ["antigravity:ag-l1"]
        # the new explicit thread at the same directory is a new project
        t_new = s.thread_create(repo_root=str(repo), title="after unbind",
                                goal="new task")
        s.con.commit()
        new_pid = s.thread_get(t_new)["project_id"]
        assert new_pid and new_pid != old_pid
        res = pid.resolve_project(s, str(repo), allow_auto_alias=False)
        assert res["status"] == "matched" and res["project_id"] == new_pid, res
        owners = {r["project_id"] for r in s.q(
            "SELECT project_id FROM project_aliases WHERE active=1 AND path_key=?",
            (pid.norm_key(str(repo)),))}
        assert owners == {new_pid}, owners
        assert s.thread_member_ids(t_old) == ["antigravity:ag-l1"]
    finally:
        s.close()

    # re-binding the old project corrects the directory back to it; the new
    # thread/project is kept, not deleted
    assert cli_main(["--db", str(w["db"]), "project", "bind",
                     "--path", str(repo), "--project", old_pid]) == 0
    s = Store(w["db"])
    try:
        res2 = pid.resolve_project(s, str(repo), allow_auto_alias=False)
        assert res2["status"] == "matched" and res2["project_id"] == old_pid, res2
        assert res2["bound_thread_id"] is None
        assert s.thread_get(t_old)["project_id"] == old_pid
        assert s.thread_get(t_new) is not None
        assert s.thread_member_ids(t_old) == ["antigravity:ag-l1"]
    finally:
        s.close()


def test_bind_to_nonexistent_project_id_fails_without_phantom_project(world):
    w = world
    d = _chatgpt_dir(w, "g-p-" + "6" * 32, "typo-test")
    s = Store(w["db"])
    n0 = s.q("SELECT COUNT(*) AS n FROM projects")[0]["n"]
    s.close()
    rc = cli_main(["--db", str(w["db"]), "project", "bind",
                   "--path", str(d), "--project", "proj_does_not_exist_123"])
    assert rc != 0
    s = Store(w["db"])
    try:
        assert s.q("SELECT COUNT(*) AS n FROM projects")[0]["n"] == n0
        assert pid.resolve_project(s, str(d))["project_id"] is None
    finally:
        s.close()


def test_confirmed_binding_and_thread_pin_survive_directory_move(world):
    w = world
    repo = w["iso"] / "shared-repo-mv"
    t1 = _make_explicit_thread(w, repo, "antigravity", "ag-mv-1", "movePinTaskOne")
    t2 = _make_explicit_thread(w, repo, "antigravity", "ag-mv-2", "movePinTaskTwo")
    d1 = _chatgpt_dir(w, "g-p-" + "7" * 32, "proj-move-a")
    d2 = _chatgpt_dir(w, "g-p-" + "8" * 32, "proj-move-b")
    assert cli_main(["--db", str(w["db"]), "project", "bind",
                     "--path", str(d1), "--thread", t1]) == 0
    assert cli_main(["--db", str(w["db"]), "project", "bind",
                     "--path", str(d2), "--thread", t2]) == 0

    base = w["home"] / ".codex" / ".chatgpt-projects"
    m1 = base / ("g-p-" + "c" * 32)
    m2 = base / ("g-p-" + "d" * 32)
    shutil.move(str(d1), str(m1))
    r_first = start("codex", "cx-mv-1a", m1, w=w)
    assert tid_of(r_first) == t1 and "movePinTaskOne" in text_of(r_first), r_first
    # move a second time: new path was auto-aliased in the previous step, and
    # the thread pin must have followed onto that auto-aliased path_key too
    shutil.move(str(m1), str(m2))
    r_second = start("codex", "cx-mv-1b", m2, w=w)
    assert tid_of(r_second) == t1 and "movePinTaskOne" in text_of(r_second), r_second

    # d2 unaffected and still resolves to its own distinct task
    r2 = start("codex", "cx-mv-2", d2, w=w)
    assert tid_of(r2) == t2


def _make_writable_for_xmove(path: Path) -> None:
    for r_dir, _dirs, files in os.walk(str(path)):
        for f in files:
            try:
                os.chmod(os.path.join(r_dir, f), 0o666)
            except OSError:
                pass


def _cross_vol_root(tag: str) -> Path:
    if os.name != "nt" or not Path("D:/").is_dir():
        pytest.skip("cross-volume move test requires a second local volume (D:)")
    root = Path("D:/sessionflow-scratch-r41-1-matrix") / (
        f"pytest-{tag}-{os.getpid()}-{time.time_ns()}")
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        pytest.skip(f"D: not writable for isolated cross-volume fixture: {exc}")
    return root


def test_thread_pin_survives_git_cross_volume_move(world):
    w = world
    repo = w["iso"] / "git-cross-pin"
    _make_git_repo(repo, "git cross pin base")
    t1 = _make_explicit_thread(w, repo, "antigravity", "ag-xmv-1", "crossPinTaskOne")
    _make_explicit_thread(w, repo, "antigravity", "ag-xmv-2", "crossPinTaskTwo")
    assert cli_main(["--db", str(w["db"]), "project", "bind",
                     "--path", str(repo), "--thread", t1]) == 0
    droot = _cross_vol_root("git-pin")
    moved = droot / "moved_repo"
    _make_writable_for_xmove(repo)
    shutil.move(str(repo), str(moved))
    assert not repo.exists()

    s = Store(w["db"])
    try:
        res = pid.resolve_project(s, str(moved), allow_auto_alias=True)
        assert res["status"] == "matched" and res["match_kind"] == "git_root_cross_volume", res
        assert res["bound_thread_id"] == t1, res
        rows = s.q("SELECT bound_thread_id FROM project_aliases "
                   "WHERE active=1 AND path_key=?", (pid.norm_key(str(moved)),))
        assert rows and all(r["bound_thread_id"] == t1 for r in rows), rows
    finally:
        s.close()
    r = start("codex", "cx-xmv-git", moved, w=w)
    assert tid_of(r) == t1 and "crossPinTaskOne" in text_of(r), r


def test_thread_pin_survives_nongit_cross_volume_confirm(world):
    w = world
    p0 = w["iso"] / "nongit-cross-pin"
    p0.mkdir(parents=True, exist_ok=True)
    (p0 / "notes.txt").write_text("nongit cross pin unique body\n" * 7, encoding="utf-8")
    t1 = _make_explicit_thread(w, p0, "antigravity", "ag-xmv-ng1", "nonGitPinOne")
    _make_explicit_thread(w, p0, "antigravity", "ag-xmv-ng2", "nonGitPinTwo")
    s = Store(w["db"])
    try:
        proj_id = s.thread_get(t1)["project_id"]
        assert proj_id
    finally:
        s.close()
    assert cli_main(["--db", str(w["db"]), "project", "bind",
                     "--path", str(p0), "--thread", t1]) == 0

    droot = _cross_vol_root("nongit-pin")
    moved = droot / "moved_nongit"
    shutil.move(str(p0), str(moved))

    # Unconfirmed cross-volume move must NOT auto-deliver old context.
    r_pre = start("codex", "cx-xmv-ng-pre", moved, w=w)
    assert r_pre.get("status") != "context_ready", r_pre

    # Explicit confirm by project (no --thread): must inherit the project's pin.
    assert cli_main(["--db", str(w["db"]), "project", "confirm",
                     "--path", str(moved), "--project", proj_id]) == 0
    s = Store(w["db"])
    try:
        res = pid.resolve_project(s, str(moved), allow_auto_alias=False)
        assert res["status"] == "matched" and res["bound_thread_id"] == t1, res
    finally:
        s.close()
    r_post = start("codex", "cx-xmv-ng-post", moved, w=w)
    assert tid_of(r_post) == t1 and "nonGitPinOne" in text_of(r_post), r_post
