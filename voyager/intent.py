"""Deterministic intent resolution for natural-language continuation entry.

R40 Phase F: a user may phrase a continuation request in their own words —
"继续上一个 Agent 的工作", "切换到 Codex", "接续 Grok 中未完成的任务",
"找回当前项目之前的工作".  This module maps such a phrase to one of four
intents without touching any state:

  switch   — switch the active work to a named target agent
  continue — pick up previous work (optionally naming the source agent)
  find     — recover earlier work on the current project
  none     — not a continuation request (e.g. a normal new task)

It is a pure parser: no I/O, no scan, no Store, no lease, no launch.  Callers
(`voyager switch --intent`, `voyager continue --intent`) still go through the
same thread resolution and the one handoff engine, so nothing here can create
a WorkThread, pick an ambiguous thread, or start a process.

Being conservative matters more than being clever: a normal task such as
"帮我写一个排序算法" or "继续写这个函数" must come back as `none`, never as a
continuation request.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

#: provider name -> canonical provider id.  Longest aliases are matched first.
PROVIDER_ALIASES = {
    "claude code": "claude",
    "grok build": "grok",
    "grok cli": "grok",
    "antigravity": "antigravity",
    "opencode": "opencode",
    "workbuddy": "workbuddy",
    "codex": "codex",
    "claude": "claude",
    "cursor": "cursor",
    "kiro": "kiro",
    "zcode": "zcode",
    "z code": "zcode",
    "grok": "grok",
    "agy": "antigravity",
    "dsh": "dsh",
}

#: Explicit "move this work to another agent" verbs.
SWITCH_VERBS = (
    "切换到", "切到", "换到", "改用", "换成", "转给", "交给",
    "switch to", "switch over to", "hand off to", "hand this to",
    "hand over to", "move to", "transfer to", "continue in",
    "continue with",
)

#: Verbs that ask to pick up earlier work.
CONTINUE_VERBS = (
    "继续", "接着", "接续", "恢复", "找回",
    "continue", "resume", "pick up", "carry on", "take over",
    "left off",
)

#: Markers that point at earlier / other work rather than a brand new task.
PREVIOUS_MARKERS = (
    "上一个", "上一", "之前", "上次", "刚才", "前一个", "前面",
    "其他", "别的", "另外", "未完成", "没做完", "没完成", "做到一半",
    "previous", "last ", "earlier", "where we left", "other agent",
    "unfinished", "in progress", "left off",
)

#: Concrete task verbs: presence of one *without* a previous-work marker means
#: the user is giving a new instruction, not asking to continue other work.
TASK_VERBS = (
    "写", "实现", "修复", "创建", "新建", "添加", "重构", "优化",
    "分析", "解释", "翻译", "生成", "帮我", "设计", "检查", "测试",
    "add ", "write ", "fix ", "create ", "build ", "implement ",
    "refactor ", "explain ", "analyze ", "design ", "test ",
)


def _has_any(text: str, needles) -> Optional[str]:
    for needle in needles:
        if needle in text:
            return needle
    return None


def _provider_in(text: str) -> Tuple[Optional[str], Optional[str]]:
    """Return (provider, alias) for the first provider alias found."""
    for alias in sorted(PROVIDER_ALIASES, key=len, reverse=True):
        if re.fullmatch(r"[a-z0-9 ]+", alias):
            if re.search(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])",
                         text):
                return PROVIDER_ALIASES[alias], alias
        elif alias in text:
            return PROVIDER_ALIASES[alias], alias
    return None, None


def parse_intent(text: Optional[str]) -> Dict[str, Any]:
    """Map a user phrase to a continuation intent.

    Returns a dict with keys: ``intent`` (switch|continue|find|none),
    ``target`` (switch only), ``source_provider`` (continue/find hint),
    ``reason`` (short machine-friendly label), ``alias`` (matched provider
    alias, if any).
    """
    raw = (text or "").strip()
    if not raw:
        return {"intent": "none", "target": None, "source_provider": None,
                "reason": "empty", "alias": None}
    low = re.sub(r"\s+", " ", raw.lower())
    provider, alias = _provider_in(low)

    # 1. Explicit switch: a switch verb plus a named target provider.
    switch_verb = _has_any(low, SWITCH_VERBS)
    if switch_verb and provider:
        return {"intent": "switch", "target": provider,
                "source_provider": None, "reason": "switch_verb+provider",
                "alias": alias}

    # 2. Find earlier work on the current project.
    if "找回" in low or "recover" in low or (
            "当前项目" in low and ("工作" in low or "进度" in low)
            and "继续" not in low and "接续" not in low):
        return {"intent": "find", "target": None, "source_provider": provider,
                "reason": "find_marker", "alias": alias}

    # 3. Unfinished work named with a provider: "接续 Grok 中未完成的任务".
    if provider and _has_any(low, ("未完成", "没做完", "没完成", "做到一半",
                                   "unfinished", "in progress", "left off")):
        return {"intent": "continue", "target": None, "source_provider": provider,
                "reason": "unfinished+provider", "alias": alias}

    # 4. Continue verb with a previous-work marker (or a named provider).
    prev = _has_any(low, PREVIOUS_MARKERS)
    cont = _has_any(low, CONTINUE_VERBS)
    if cont and (prev or provider):
        return {"intent": "continue", "target": None, "source_provider": provider,
                "reason": "continue+previous" if prev else "continue+provider",
                "alias": alias}

    # 5. Bare continue verb with no concrete new task content.
    if cont:
        task = _has_any(low, TASK_VERBS)
        if task and not prev:
            return {"intent": "none", "target": None, "source_provider": None,
                    "reason": "task_content_without_previous_marker",
                    "alias": alias}
        return {"intent": "continue", "target": None, "source_provider": provider,
                "reason": "bare_continue", "alias": alias}

    # 6. A switch verb with no target cannot be honoured; do not guess.
    if switch_verb:
        return {"intent": "none", "target": None, "source_provider": None,
                "reason": "switch_without_target", "alias": alias}

    return {"intent": "none", "target": None, "source_provider": None,
            "reason": "no_continuation_signal", "alias": alias}
