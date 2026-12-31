"""R47.1 isolated synthetic acceptance fixture.

Creates a *small* synthetic SQLite index under tmp/acceptance only. Never
reads or touches a real history database, real HOME, or any external agent.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(REPO))

from voyager import project_identity as pid  # noqa: E402
from voyager.model import new_event, new_session  # noqa: E402
from voyager.store import Store  # noqa: E402
from voyager.verification_harness import ensure_schema  # noqa: E402

DB = HERE / "synthetic.db"
if DB.exists():
    DB.unlink()
for p in HERE.glob("*-wal"):
    p.unlink()
for p in HERE.glob("*-shm"):
    p.unlink()

st = Store(DB)
pid.init_project_schema(st)
ensure_schema(st.con)

ALPHA = HERE / "proj-alpha"
BETA = HERE / "proj-beta"
ALPHA.mkdir(exist_ok=True)
BETA.mkdir(exist_ok=True)


def seed(sid, provider, native, repo, events, *, t0=1767000000.0, title=""):
    src = HERE / (sid.replace(":", "_") + ".jsonl")
    src.write_text("{}", encoding="utf-8")
    evs = []
    for i, (seq, kind, content, origin, extra) in enumerate(events):
        ev = new_event(sid=sid, seq=seq, kind=kind, role=kind,
                       ts=t0 + i * 1.0, content=content, origin=origin)
        if extra:
            for k, v in extra.items():
                setattr(ev, k, v)
        evs.append(ev)
    s = new_session(id=sid, provider=provider, native_session_id=native,
                    title=title or ("%s %s" % (provider, native)),
                    started_at=t0, updated_at=t0 + len(evs),
                    repo_root=str(repo), cwd=str(repo),
                    message_count=len(evs), can_resume=True)
    st.replace_session(s, evs, provider, src)
    return s


# Project Alpha: 3 providers, 12-event raw chat for pagination, duplicate seq chat,
# system injection, switch boundary.
seed("codex:a1", "codex", "a1", ALPHA,
     [(i, "user" if i % 2 else "assistant", "Alpha 主开发消息 %02d" % i, "human", None)
      for i in range(1, 61)],
     title="Alpha 主开发（分页）")

seed("claude:a2", "claude", "a2", ALPHA,
     [(1, "user", "Alpha 接续需求：补齐中文侧栏", "human", None),
      (2, "assistant", "已确认只读查询契约", "human", None)],
     title="Alpha 接续设计")

seed("grok:dup", "grok", "dup", ALPHA,
     [(1, "user", "重复序号用例 A", "human", None),
      (2, "user", "同 seq 不同内容 B", "human", None),
      (2, "assistant", "同 seq 不同内容 C", "human", None),
      (3, "user", "相同内容 D", "human", None),
      (3, "user", "相同内容 D", "human", None),
      (3, "assistant", "同 seq 第三条 E", "human", None),
      (4, "meta", "系统注入正文（不应被当作原始聊天）", "hook_injection", None)],
     title="Alpha 重复序号与系统注入")

# Project Beta: independent chat only, must not leak Alpha's sessions.
seed("workbuddy:b1", "workbuddy", "b1", BETA,
     [(1, "user", "Beta 独立需求", "human", None),
      (2, "assistant", "Beta 独立答复", "human", None),
      (3, "user", "Beta 不涉及共享会话", "human", None)],
     title="Beta 独立聊天")

tid = st.thread_create(repo_root=str(ALPHA), title="Alpha 跨 Agent 共享会话")
assert st.thread_attach(tid, "codex:a1")
assert st.thread_attach(tid, "claude:a2")
assert st.thread_attach(tid, "grok:dup")

print(json.dumps({"db": str(DB), "thread_id": tid,
                  "alpha": str(ALPHA), "beta": str(BETA)}, ensure_ascii=False))
