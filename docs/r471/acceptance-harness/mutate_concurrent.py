"""R47.1 concurrent-history-change trigger for isolated acceptance.

Inserts one extra event into the synthetic `codex:a1` session *after* the UI
has obtained a cursor, so the next paginated request must answer
`stale_cursor` / "历史已更新，请刷新" instead of silently skipping rows.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(REPO))

from voyager.model import new_event  # noqa: E402
from voyager.store import Store  # noqa: E402

db = HERE / "synthetic.db"
st = Store(db)
sid = "codex:a1"
s = st.q("SELECT * FROM sessions WHERE id=?", (sid,))[0]
evs = [
    new_event(sid=sid, seq=i, kind="user" if i % 2 else "assistant",
              role="user" if i % 2 else "assistant",
              ts=1767000000.0 + i * 1.0,
              content="Alpha 主开发消息 %02d" % i, origin="human")
    for i in range(1, 61)
]
evs.insert(2, new_event(sid=sid, seq=2, kind="user", role="user",
                        ts=1767000000.0 + 2.5,
                        content="并发追加的重复序号事件", origin="human"))
session_row = dict(s)
session_row["native_session_id"] = s["native_id"]
st.replace_session(session_row, evs, "codex", HERE / "codex_a1.jsonl")
print("concurrent mutation inserted: seq=2 duplicate, total=%d" % len(evs))
