"""R47.2 — render the canonical 10x10 capability matrix from HOST_MATRIX.

Usage: python docs/r472/acceptance-harness/render_matrix.py <repo-root>
Writes docs/r472/capability-matrix-detail.md.  Never reads a real DB or host.

R47.4: evidence layering.  The header counts come from HOST_MATRIX itself, so
the document can neither hide real evidence already obtained nor inflate it
into a REAL_HOST_VERIFIED claim.
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

#: The repository root: given explicitly, or derived from this file's location
#: (so importing the module from a test, with no CLI argument, still works).
REPO = (Path(sys.argv[1]).resolve() if len(sys.argv) > 1
        else Path(__file__).resolve().parents[3])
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
EVIDENCE_ZH = {
    "PUBLIC_CONTRACT": "公开契约",
    "OPEN_SOURCE_SOURCE": "实际源码（源码级）",
    "DET_ON_REAL_EXPORT": "基于真实导出数据的确定性回流（sessionFlow 侧逻辑，非宿主行为）",
    "REAL_CLI_VERIFIED": "真实 CLI 命令的退出码与输出",
    "REAL_LIST_QUERY_VERIFIED": "真实原生列表查询（数据层，非 GUI/TUI 渲染）",
    "DETERMINISTIC_VERIFIED": "隔离非模型确定性验证",
    "REAL_HOST_VERIFIED": "真实宿主完整验收（GUI/TUI 显示 + 点击 + 模型上下文）",
    "UNVERIFIED": "未验证",
    "NO_SUPPORT_PATH_FOUND": "未找到支持路径",
}


def _esc(s: str) -> str:
    return (s or "").replace("|", "\\|").replace("\n", " ")


def evidence_counts() -> Counter:
    return Counter(cell["evidence"]
                   for row in native_base.HOST_MATRIX.values()
                   for cell in row.values())


def header_lines() -> list:
    counts = evidence_counts()
    layers = native_base.REAL_EVIDENCE_LAYERS
    layered_hosts = sorted({
        host for host, row in native_base.HOST_MATRIX.items()
        for cell in row.values() if cell["evidence"] in layers})
    layer_counts = "、".join("`%s` %d 项" % (cls, counts[cls]) for cls in layers)
    unverified = "、".join(aspect for host in layered_hosts
                           for aspect in native_base.UNVERIFIED_ASPECTS.get(host, ()))
    return [
        "# R47.2 → R47.4 — 10 宿主 × 10 能力明细（由 HOST_MATRIX 生成）",
        "",
        "单一事实源：`voyager/host_adapters/base.py::HOST_MATRIX`。",
        "生成命令：`python docs/r472/acceptance-harness/render_matrix.py <repo-root>`。",
        "本文件由脚本生成，请勿手工修改。",
        "",
        "证据等级：" + " / ".join(
            "`%s` %s" % (cls, EVIDENCE_ZH[cls]) for cls in native_base.EVIDENCE_CLASSES) + "。",
        "",
        "真实宿主证据分层（R47.4）：全部宿主的 `REAL_HOST_VERIFIED` 均为 **%d 项**——"
        "没有任何宿主完成原生聊天共享的完整真实验收，OpenCode 也不例外。"
        "已取得的分层真实证据（%s）仅来自 %s 的 R47.3-A 授权隔离非模型验收"
        "（`%s`），且每一格都在来源中引用了该运行的通过步骤；"
        "这些分层证据相加也不等于 `REAL_HOST_VERIFIED`。尚未验证：%s。"
        % (counts[native_base.REAL_HOST_VERIFIED], layer_counts,
           "、".join(HOST_ZH[h] for h in layered_hosts) or "无",
           native_base.REAL_EVIDENCE_RUN, unverified or "—"),
        "",
    ]


def render() -> str:
    lines = header_lines()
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
