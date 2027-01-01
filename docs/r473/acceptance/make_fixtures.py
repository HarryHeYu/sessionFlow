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


def fixture_large_history() -> Dict[str, Any]:
    """R47.3-A: a larger synthetic history (1,000 turns) imported IN FULL, to
    measure storage growth and to show that long transcripts are not
    truncated.  No bounded-tail import is performed."""
    messages = []
    for i in range(500):
        ms = BASE_MS + i * 2000
        n = 70000 + i * 2
        messages.append(_user(
            n, "【Codex】合成需求第 %03d 条：请说明模块 %d 的输入、输出、边界条件、"
               "错误处理方式与回归测试范围，并指出与相邻模块的依赖关系。" % (i, i), ms))
        messages.append(_assistant(
            n + 1, "【Codex】合成答复第 %03d 条：模块 %d 接收标准化事件流，输出去重后的时间线条目；"
                   "边界条件包括空输入、重复序号与时间戳漂移；错误以结构化码返回；"
                   "回归测试覆盖排序稳定性、分页游标与项目隔离。" % (i, i), ms + 900))
    return {"info": _info("ses_synthlarge0000000005", "大历史完整导入（合成数据）", len(messages)),
            "messages": messages}


def fixture_independent_project_b() -> Dict[str, Any]:
    """R47.3-A: an independent chat that belongs to project B only."""
    return {"info": _info("ses_synthindep00000000009", "【Codex】项目 B 独立聊天（合成数据）", 2),
            "messages": [
                {"id": "msg_synthb00001", "type": "user",
                 "text": "【Codex】项目 B 合成需求：只属于项目 B。", "time": {"created": BASE_MS}},
                dict(_assistant(102, "【Codex】项目 B 合成答复。", BASE_MS + 900), id="msg_synthb00002"),
            ]}


def fixture_owner_preexisting() -> Dict[str, Any]:
    """R47.3-A: created by a DIRECT CLI import outside the wrapper's
    bookkeeping, so a later wrapper call cannot prove it created it."""
    return {"info": _info("ses_synthowner0000000006", "归属不明反例（合成数据）", 2),
            "messages": [
                _user(801, "归属校验合成消息一。", BASE_MS + 70_000),
                _assistant(802, "归属校验合成答复一。", BASE_MS + 70_900),
            ]}


def fixture_owner_preexisting_longer() -> Dict[str, Any]:
    """Same id as the previous fixture but with one MORE settled turn: a
    wrapper import of this payload answers 409 and its read-back (two
    messages) is SHORTER than the payload, so the prefix check fails.  The
    session was not created by that call and must not be deleted."""
    base = fixture_owner_preexisting()
    return {"info": dict(base["info"]),
            "messages": base["messages"] + [_user(803, "归属校验合成消息二（多出的一条）。", BASE_MS + 71_000)]}


def fixture_concurrent() -> Dict[str, Any]:
    """R47.3-A: imported by two processes at once."""
    return {"info": _info("ses_synthconcurrent00007", "并发导入反例（合成数据）", 2),
            "messages": [
                _user(901, "并发导入合成消息。", BASE_MS + 80_000),
                _assistant(902, "并发导入合成答复。", BASE_MS + 80_900),
            ]}


def source_jsonl(data: Dict[str, Any]) -> str:
    """A synthetic SOURCE-AGENT transcript (one JSON object per message) with
    the same turns as a transfer fixture, so the acceptance can go source
    history -> ``build_import_payload`` -> official import."""
    lines = []
    for m in data["messages"]:
        if m["type"] == "user":
            text = m["text"]
        else:
            text = "\n".join(p["text"] for p in m["content"] if p["type"] == "text")
        lines.append(json.dumps({"kind": m["type"], "role": m["type"], "text": text,
                                 "ts": m["time"]["created"] / 1000.0}, ensure_ascii=False))
    return "\n".join(lines) + "\n"


#: (file, case, builder, expected_in_root_list, has_source_jsonl)
FIXTURES = [
    ("01-shared-thread.json", "shared_thread_from_other_agents",
     fixture_shared_thread, True, True),
    ("02-independent-chat.json", "independent_chat_other_agent",
     fixture_independent_chat, True, False),
    ("03-continued-same-id.json", "same_id_after_continuation",
     fixture_continued_same_id, False, False),
    ("04-foreign-same-id.json", "same_id_foreign_content",
     fixture_foreign_same_id, False, False),
    ("05-unsettled-assistant.json", "import_ok_readback_fails",
     fixture_unsettled_assistant, False, False),
    ("06-child-session.json", "child_session_hidden_from_root_list",
     fixture_child_session, False, False),
    ("07-large-history.json", "large_history_full_import",
     fixture_large_history, True, True),
    ("08-independent-project-b.json", "independent_chat_project_b",
     fixture_independent_project_b, True, False),
    ("09-owner-preexisting.json", "unattributable_ownership_preexisting",
     fixture_owner_preexisting, True, False),
    ("09b-owner-preexisting-longer.json", "unattributable_ownership_readback_shorter",
     fixture_owner_preexisting_longer, False, False),
    ("10-concurrent.json", "concurrent_import_same_fixture",
     fixture_concurrent, True, False),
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
    for name, case, fn, _in_root_list, has_source in FIXTURES:
        data = fn()
        text = json.dumps(data, ensure_ascii=False, indent=2)
        path = fdir / name
        # newline="\n": identical bytes on every platform, so the manifest's
        # sha256 is reproducible in CI on Windows and Linux alike.
        path.write_text(text + "\n", encoding="utf-8", newline="\n")
        entry = {
            "file": "fixtures/" + name, "case": case,
            "session_id": data["info"]["id"],
            "message_count": len(data["messages"]),
            "sha256": hashlib.sha256((text + "\n").encode("utf-8")).hexdigest(),
            "expected_in_root_list": _in_root_list,
        }
        if has_source:
            source = source_jsonl(data)
            source_name = name[:-len(".json")] + ".source.jsonl"
            (fdir / source_name).write_text(source, encoding="utf-8", newline="\n")
            entry["source_history_file"] = "fixtures/" + source_name
            entry["source_history_bytes"] = len(source.encode("utf-8"))
        files.append(entry)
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
