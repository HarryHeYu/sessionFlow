"""R47.2 isolated synthetic fixture for OpenCode native sidebar acceptance.

Creates a small synthetic SQLite index under an isolated temp directory.
Never reads a real history DB, real HOME, or any external agent.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path(sys.argv[1]).resolve()
# Fixture data lives outside the repository by default so synthetic DBs never
# pollute the working tree.  Both seed_synthetic.py and opencode_gui_harness.mjs
# honour R472_FIXTURE_DIR.
FIXTURE = Path(os.environ.get(
    "R472_FIXTURE_DIR",
    os.path.join(tempfile.gettempdir(), "sessionflow-r472-fixture"))).resolve()
FIXTURE.mkdir(parents=True, exist_ok=True)
DB = FIXTURE / "synthetic.db"
sys.path.insert(0, str(REPO))

from voyager import project_identity as pid  # noqa: E402
from voyager.model import new_event, new_session  # noqa: E402
from voyager.store import Store  # noqa: E402
from voyager.verification_harness import ensure_schema  # noqa: E402

for p in (DB, Path(str(DB) + "-wal"), Path(str(DB) + "-shm")):
    if p.exists():
        p.unlink()

st = Store(DB)
pid.init_project_schema(st)
ensure_schema(st.con)
ALPHA = FIXTURE / "proj-alpha"
BETA = FIXTURE / "proj-beta"
ALPHA.mkdir(exist_ok=True)
BETA.mkdir(exist_ok=True)


def seed(sid, provider, native, repo, events, title=""):
    src = FIXTURE / (sid.replace(":", "_") + ".jsonl")
    src.write_text("{}", encoding="utf-8")
    evs = [
        new_event(sid=sid, seq=seq, kind=kind, role=kind,
                  ts=1767000000.0 + i, content=content, origin=origin)
        for i, (seq, kind, content, origin) in enumerate(events)
    ]
    s = new_session(
        id=sid, provider=provider, native_session_id=native,
        title=title or ("%s %s" % (provider, native)),
        started_at=1767000000.0, updated_at=1767000000.0 + len(evs),
        repo_root=str(repo), cwd=str(repo),
        message_count=len(evs), can_resume=True,
    )
    st.replace_session(s, evs, provider, src)


seed("codex:a1", "codex", "a1", ALPHA,
     [(1, "user", "Alpha 需求一", "human"),
      (2, "assistant", "Alpha 答复一", "human"),
      (3, "user", "Alpha 需求二", "human"),
      (4, "assistant", "Alpha 答复二", "human")],
     title="Alpha 主开发")
seed("claude:a2", "claude", "a2", ALPHA,
     [(1, "user", "Alpha 接续需求", "human"),
      (2, "assistant", "Alpha 接续答复", "human")],
     title="Alpha 接续设计")
seed("workbuddy:b1", "workbuddy", "b1", BETA,
     [(1, "user", "Beta 独立需求", "human"),
      (2, "assistant", "Beta 独立答复", "human")],
     title="Beta 独立聊天")
tid = st.thread_create(repo_root=str(ALPHA), title="Alpha 跨 Agent 共享会话")
assert st.thread_attach(tid, "codex:a1")
assert st.thread_attach(tid, "claude:a2")
st.close()
print(json.dumps({"db": str(DB), "thread_id": tid,
                  "alpha": str(ALPHA), "beta": str(BETA)}, ensure_ascii=False))
