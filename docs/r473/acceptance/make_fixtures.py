"""R47.3 — synthetic, model-free acceptance fixtures for the OpenCode v2.0.29
official ``session import`` contract.

Every file is written in the upstream ``SessionTransfer.Data`` shape read from
anomalyco/opencode @ 042d0832 (``packages/schema/src/session-transfer.ts``,
``session.ts``, ``session-message.ts``).  Nothing here is real chat data: all
text is synthetic Simplified Chinese, agent brand names are kept only in
titles, and no file is ever written inside the repository.

Usage::

    python docs/r473/acceptance/make_fixtures.py --out <scratch-dir>

Writes ``<out>/fixtures/*.json``, ``<out>/manifest.json`` and
``<out>/proj-synth/README.md`` (the synthetic project the sessions belong to).
``directory`` inside every ``info.location`` is a PLACEHOLDER (the string
``__PROJECT_DIR__``): the official CLI rewrites it from ``--directory``, and the
real-host runner substitutes the absolute path of the synthetic project before
calling the host so that ``build_import_payload``-style payloads and these
fixtures are verified the same way.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

PINNED = {
    "opencode_version": "2.0.29",
    "source_commit": "042d0832f5f3a73eaa039a58a7d565776f6d4290",
    "schema": "SessionTransfer.Data {info: Session.Info, messages: [SessionMessage.Info]}",
}
PLACEHOLDER_DIR = "__PROJECT_DIR__"
BASE_MS = 1_767_000_000_000  # 2025-12-29T... ; fixed, deterministic


def _tokens():
    return {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}}


def _user(n: int, text: str, ms: int) -> Dict[str, Any]:
    return {"id": "msg_synth%05d" % n, "type": "user", "text": text,
            "time": {"created": ms}}


def _assistant(n: int, text: str, ms: int, *, settled: bool = True) -> Dict[str, Any]:
    time: Dict[str, int] = {"created": ms}
    if settled:
        time["completed"] = ms + 400
    return {
        "id": "msg_synth%05d" % n, "type": "assistant",
        "agent": "build",
        "model": {"id": "synthetic-no-model", "providerID": "opencode"},
        "content": [{"type": "text", "text": text}],
        "finish": "stop",
        "cost": 0, "tokens": _tokens(),
        "time": time,
    }


def _info(sid: str, title: str, n_msgs: int, *, parent_id: str = "") -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "id": sid,
        "projectID": "0" * 40,
        "cost": 0,
        "tokens": _tokens(),
        "time": {"created": BASE_MS, "updated": BASE_MS + n_msgs * 1000},
        "title": title,
        "location": {"directory": PLACEHOLDER_DIR},
    }
    if parent_id:
        info["parentID"] = parent_id
    return info


def fixture_shared_thread() -> Dict[str, Any]:
    """A shared chat whose turns were produced by OTHER agents (text only)."""
    turns = [
        ("u", "【Claude Code】合成需求：请给示例项目加一个 README。"),
        ("a", "【Claude Code】合成答复：已添加 README，说明了构建步骤。"),
        ("u", "【Codex】合成需求：请补充测试说明。"),
        ("a", "【Codex】合成答复：已在 README 中补充测试一节。"),
    ]
    messages = []
    for i, (role, text) in enumerate(turns):
        ms = BASE_MS + i * 1000
        messages.append(_user(i + 1, text, ms) if role == "u"
                        else _assistant(i + 1, text, ms))
    return {"info": _info("ses_synthshared0000000001",
                          "跨 Agent 共享聊天（合成数据，非真实记录）", 4),
            "messages": messages}


def fixture_independent_chat() -> Dict[str, Any]:
    """An independent chat from another agent (no WorkThread)."""
    return {"info": _info("ses_synthindep00000000002",
                          "【Codex】独立聊天（合成数据）", 2),
            "messages": [
                _user(101, "【Codex】合成需求：解释一下这个模块的作用。", BASE_MS),
                _assistant(102, "【Codex】合成答复：该模块负责索引会话历史。", BASE_MS + 900),
            ]}


def fixture_continued_same_id() -> Dict[str, Any]:
    """Same id as the shared chat plus two later turns: the user continued
    inside the host.  Re-importing it must answer 409 and change nothing."""
    base = fixture_shared_thread()
    messages = list(base["messages"]) + [
        _user(201, "【OpenCode】合成续聊需求：再补一个安装小节。", BASE_MS + 10_000),
        _assistant(202, "【OpenCode】合成续聊答复：已补充安装小节。", BASE_MS + 10_900),
    ]
    return {"info": dict(base["info"], time={"created": BASE_MS, "updated": BASE_MS + 20_000}),
            "messages": messages}


def fixture_foreign_same_id() -> Dict[str, Any]:
    """Same id as the shared chat but completely different content: an id
    collision with foreign content.  Must never be trusted, never deleted."""
    return {"info": _info("ses_synthshared0000000001",
                          "同 ID 冲突（合成数据）", 2),
            "messages": [
                _user(301, "与共享聊天无关的合成内容 A。", BASE_MS + 50_000),
                _assistant(302, "与共享聊天无关的合成内容 B。", BASE_MS + 50_900),
            ]}


def fixture_unsettled_assistant() -> Dict[str, Any]:
    """One assistant turn without ``time.completed``: the official import
    silently drops unsettled messages, so the stored transcript is SHORTER
    than the payload.  This is the "import succeeded but read-back failed"
    case; the wrapper must roll back a session it created in that case."""
    return {"info": _info("ses_synthunsettled000003",
                          "回验失败反例（合成数据）", 3),
            "messages": [
                _user(401, "合成需求：这一条会保留。", BASE_MS),
                _assistant(402, "合成答复：这一条没有 completed，会被宿主丢弃。",
                           BASE_MS + 800, settled=False),
                _user(403, "合成需求：这一条也会保留。", BASE_MS + 1600),
            ]}


def fixture_child_session() -> Dict[str, Any]:
    """A child session whose ``parentID`` is the shared chat.  It must be
    imported after its parent and must stay out of the root session list."""
    return {"info": _info("ses_synthchild00000000004",
                          "子会话（合成数据）", 1, parent_id="ses_synthshared0000000001"),
            "messages": [
                _user(501, "【子会话】合成子任务。", BASE_MS + 60_000),
            ]}


FIXTURES = [
    ("01-shared-thread.json", "shared_thread_from_other_agents",
     fixture_shared_thread, True),
    ("02-independent-chat.json", "independent_chat_other_agent",
     fixture_independent_chat, True),
    ("03-continued-same-id.json", "same_id_after_continuation",
     fixture_continued_same_id, False),
    ("04-foreign-same-id.json", "same_id_foreign_content",
     fixture_foreign_same_id, False),
    ("05-unsettled-assistant.json", "import_ok_readback_fails",
     fixture_unsettled_assistant, False),
    ("06-child-session.json", "child_session_hidden_from_root_list",
     fixture_child_session, False),
]


def build(out: Path) -> Dict[str, Any]:
    fdir = out / "fixtures"
    fdir.mkdir(parents=True, exist_ok=True)
    proj = out / "proj-synth"
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "README.md").write_text(
        "# proj-synth\n\nR47.3 合成验收项目（非真实代码）。用于验证 OpenCode 官方会话导入的"
        "项目归属。\n", encoding="utf-8")
    files = []
    for name, case, fn, _in_root_list in FIXTURES:
        data = fn()
        text = json.dumps(data, ensure_ascii=False, indent=2)
        path = fdir / name
        # newline="\n": identical bytes on every platform, so the manifest's
        # sha256 is reproducible in CI on Windows and Linux alike.
        path.write_text(text + "\n", encoding="utf-8", newline="\n")
        files.append({
            "file": "fixtures/" + name, "case": case,
            "session_id": data["info"]["id"],
            "message_count": len(data["messages"]),
            "sha256": hashlib.sha256((text + "\n").encode("utf-8")).hexdigest(),
            "expected_in_root_list": _in_root_list,
        })
    manifest = {
        "round": "R47.3", "pinned": PINNED,
        "placeholder_directory": PLACEHOLDER_DIR,
        "synthetic_only": True,
        "project_dir": "proj-synth",
        "files": files,
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        newline="\n")
    return manifest


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True,
                    help="scratch directory OUTSIDE the repository (never committed)")
    args = ap.parse_args(argv)
    out = Path(args.out).resolve()
    manifest = build(out)
    sys.stdout.write(json.dumps({"out": str(out), "files": len(manifest["files"]),
                                 "pinned": PINNED}, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
