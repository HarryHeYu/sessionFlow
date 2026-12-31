"""R47.2 — render the canonical 10x10 capability matrix from HOST_MATRIX.

Usage: python docs/r472/acceptance-harness/render_matrix.py <repo-root>
Writes docs/r472/capability-matrix-detail.md.  Never reads a real DB or host.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(REPO))

from voyager.host_adapters import base as native_base  # noqa: E402

CAP_ZH = {
    "project_list_extension": "C1 原生项目列表扩展/导入",
    "chat_list_extension": "C2 原生聊天列表/侧栏扩展",
    "external_history_import": "C3 外部聊天记录导入",
    "native_chat_identity": "C4 原生聊天身份获取",
    "click_open_continue": "C5 点击聊天后打开/恢复/接续",
    "shared_context_consumption": "C6 当前 Agent 对共享上下文的消费",
    "new_history_reflow": "C7 新聊天记录自动回流",
    "official_plugin_or_sdk": "C8 官方插件/SDK/扩展协议",
    "reusable_sessionflow_adapter": "C9 现有 sessionFlow 适配器复用",
    "chinese_localization": "C10 用户可见功能的中文本地化",
}
HOST_ZH = {
    "workbuddy": "WorkBuddy",
    "codex": "Codex",
    "antigravity": "Antigravity",
    "claude": "Claude Code",
    "dsh": "DSH",
    "zcode": "ZCode",
    "grok": "Grok",
    "cursor": "Cursor",
    "kiro": "Kiro",
    "opencode": "OpenCode",
}


def _esc(s: str) -> str:
    return (s or "").replace("|", "\\|").replace("\n", " ")


def render() -> str:
    lines = [
        "# R47.2 — 10 宿主 × 10 能力明细（由 HOST_MATRIX 生成）",
        "",
        "单一事实源：`voyager/host_adapters/base.py::HOST_MATRIX`。",
        "生成命令：`python docs/r472/acceptance-harness/render_matrix.py <repo-root>`。",
        "本文件由脚本生成，请勿手工修改。",
        "",
        "证据等级：`PUBLIC_CONTRACT` 公开契约 / `OPEN_SOURCE_SOURCE` 实际源码 / "
        "`DETERMINISTIC_VERIFIED` 确定性验证 / `REAL_HOST_VERIFIED` 真实宿主验证 / "
        "`UNVERIFIED` 未验证 / `NO_SUPPORT_PATH_FOUND` 未找到支持路径。",
        "",
        "全部宿主的 `REAL_HOST_VERIFIED` 均为 0 项；本轮未执行真实宿主验收。",
        "",
    ]
    for cap in native_base.CAPABILITIES:
        lines += [
            "## %s (`%s`)" % (CAP_ZH[cap], cap),
            "",
            "| 宿主 | 证据等级 | 说明 | 来源 |",
            "| --- | --- | --- | --- |",
        ]
        for host in native_base.HOSTS:
            c = native_base.HOST_MATRIX[host][cap]
            lines.append("| %s | `%s` | %s | `%s` |" % (
                HOST_ZH[host], c["evidence"], _esc(c["note"]), _esc(c["source"])))
        lines.append("")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    out = REPO / "docs" / "r472" / "capability-matrix-detail.md"
    out.write_text(render(), encoding="utf-8")
    print(out)
