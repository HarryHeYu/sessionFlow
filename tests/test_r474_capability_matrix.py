"""R47.4 — the capability matrix must neither hide real evidence nor inflate it.

The R47.3-A authorised run produced real evidence for OpenCode (real CLI, real
native list query, deterministic reflow over a real export).  These tests pin
three things about ``HOST_MATRIX``:

* every cell graded with a layered real class cites the evidence file AND the
  passing steps of that run it rests on -- a claim without a citation fails;
* nothing anywhere is ``REAL_HOST_VERIFIED``: the layered classes are partial
  and never add up to the complete capability, and the gaps are named;
* the generated document counts its header from the matrix, so it cannot
  drift back to "no real host was ever exercised" or forward into "done".
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from voyager.host_adapters import base as native_base

ROOT = Path(__file__).resolve().parent.parent
RC = native_base.REAL_CLI_VERIFIED
RL = native_base.REAL_LIST_QUERY_VERIFIED
DE = native_base.DET_ON_REAL_EXPORT
GAPS = ["GUI/TUI 实际显示", "点击打开与接续", "模型上下文消费", "自动双向同步"]


def _run():
    return json.loads((ROOT / native_base.REAL_EVIDENCE_RUN).read_text(encoding="utf-8"))


def test_layered_real_evidence_cites_passing_steps_of_the_authorised_run():
    run = _run()
    assert run["kind"] == "REAL_HOST_ACCEPTANCE" and run["round"] == "R47.3-A"
    assert run["status"] == "PASS" and not run["aborted"]
    assert run["failed_steps"] == []
    assert run["model_invoked"] is False
    assert run["real_user_data_touched"] is False
    assert run["gui_tui_end_to_end_verified"] is False
    assert run["host_version_pinned"] == "2.0.29"
    status = {s["id"]: s["status"] for s in run["steps"]}

    cited = {}
    for host, row in native_base.HOST_MATRIX.items():
        for cap, cell in row.items():
            if cell["evidence"] not in native_base.REAL_EVIDENCE_LAYERS:
                continue
            # Only OpenCode had an authorised real run; any other host graded
            # with a real class would be a claim without a run behind it.
            assert host == "opencode", (host, cap)
            ref = native_base.REAL_EVIDENCE_RUN + "#"
            assert ref in cell["source"], (cap, cell["source"])
            steps = cell["source"].split(ref, 1)[1].split(";")[0].split(",")
            assert steps, cap
            for sid in steps:
                assert status.get(sid) == "PASS", (cap, sid)
            cited[cap] = cell["evidence"]

    assert cited == {
        "project_list_extension": RL,
        "chat_list_extension": RL,
        "external_history_import": RC,
        "native_chat_identity": RC,
        "new_history_reflow": DE,
        "reusable_sessionflow_adapter": RC,
        "chinese_localization": RC,
    }
    # The click and the model step stay at their pre-run level: no real run
    # ever exercised them.
    oc = native_base.HOST_MATRIX["opencode"]
    assert oc["click_open_continue"]["evidence"] == native_base.OPEN_SOURCE_SOURCE
    assert oc["shared_context_consumption"]["evidence"] == native_base.PUBLIC_CONTRACT


def test_nothing_is_real_host_verified_and_the_gaps_are_named():
    for row in native_base.HOST_MATRIX.values():
        for cell in row.values():
            assert cell["evidence"] != native_base.REAL_HOST_VERIFIED
    matrix = native_base.host_matrix_json()
    assert matrix["real_host_verified"] is False
    assert matrix["real_evidence_layers"] == [RC, RL, DE]
    assert matrix["unverified_aspects"] == {"opencode": GAPS}

    plan = native_base.OPENCODE_ADAPTER.plan()
    assert plan["real_host_verified"] is False
    assert plan["unverified_aspects"] == GAPS
    assert "REAL_LIST_QUERY_VERIFIED" in plan["native_list_injection"]
    assert "NOT verified" in plan["native_list_injection"]

    # The manual steps that would close the gaps exist and were not executed.
    run = _run()
    assert [m["id"] for m in run["manual_steps_not_executed"]] == ["M1", "M2", "M3", "M4"]
    assert not any(m["verified"] for m in run["manual_steps_not_executed"])


def test_generated_header_counts_evidence_from_the_matrix():
    sys.path.insert(0, str(ROOT / "docs" / "r472" / "acceptance-harness"))
    import render_matrix  # noqa: E402

    header = "\n".join(render_matrix.header_lines())
    counts = render_matrix.evidence_counts()
    assert counts[native_base.REAL_HOST_VERIFIED] == 0
    assert "`REAL_HOST_VERIFIED` 均为 **0 项**" in header
    for cls, n in ((RC, 4), (RL, 2), (DE, 1)):
        assert counts[cls] == n
        assert "`%s` %d 项" % (cls, n) in header
    for aspect in GAPS:
        assert aspect in header
    # The R47.2 sentence that hid the later real evidence must be gone.
    assert "本轮未执行真实宿主验收" not in header
