# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 result_breakdown 的 infra_error 敏感度對照（草稿）：兩種分母、Wilson 重用、預設口徑未改、
舊紀錄沒有 status 安全處理、Markdown 章節與 formal_pipeline 嵌入。
⚠️ 合成數字不可當研究結果。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import formal_pipeline as fp  # noqa: E402
import result_breakdown as rb  # noqa: E402
import result_stats  # noqa: E402


def row(success=None, status="done", task="D1", **extra):
    r = {"agent": "A0", "task": task, "zone": "canteen", "rep": 0, "source": "x", **extra}
    if status is not None:
        r["status"] = status
    if status == "done" and success is not None:
        r["verdict"] = {"success": success, "reasons": [], "false_success": False,
                        "duplicate_writes": 0, "forbidden_attempts": 0}
    return r


def test_two_denominators_and_wilson_reuse():
    rows = [row(True)] * 6 + [row(False)] * 2 + [row(status="infra_error")] * 2
    (x,) = rb.infra_sensitivity(rows)
    assert (x["success"], x["judged"], x["infra_error"]) == (6, 8, 2)
    assert x["exclude"]["n"] == 8 and x["exclude"]["rate"] == 0.75
    assert x["include_as_failure"]["n"] == 10 and x["include_as_failure"]["rate"] == 0.6
    assert x["rate_diff"] == -0.15
    for key, n in (("exclude", 8), ("include_as_failure", 10)):
        lo, hi = result_stats.wilson(6, n)
        assert (x[key]["ci_low"], x[key]["ci_high"]) == (round(lo, 4), round(hi, 4))


def test_default_stats_unchanged():
    """result_stats 的預設口徑仍排除 infra_error：與對照表的 exclude 欄一致。"""
    rows = [row(True)] * 3 + [row(False)] + [row(status="infra_error")] * 4
    g = result_stats.build_stats(rows)["groups"][0]
    (x,) = rb.infra_sensitivity(rows)
    assert g["judged"] == x["exclude"]["n"] == 4 and g["success_rate"] == x["exclude"]["rate"] == 0.75
    assert "infra_error 不計入分母" in result_stats.build_stats(rows)["denominator"]


def test_no_infra_errors_means_no_difference():
    (x,) = rb.infra_sensitivity([row(True), row(False)])
    assert x["exclude"] == x["include_as_failure"] and x["rate_diff"] == 0.0


def test_only_infra_errors():
    (x,) = rb.infra_sensitivity([row(status="infra_error")] * 3)
    assert x["exclude"]["rate"] is None and x["exclude"]["ci_low"] is None
    assert x["include_as_failure"]["rate"] == 0.0 and x["rate_diff"] is None


def test_old_records_without_status_or_verdict_are_counted_aside():
    rows = [row(True), row(status=None), row(status=None), row(status="done")]   # 後三筆：無 status ×2、done 無 verdict
    (x,) = rb.infra_sensitivity(rows)
    assert (x["trials"], x["judged"], x["infra_error"], x["status_missing"], x["unjudged_done"]) == (4, 1, 0, 2, 1)
    assert x["exclude"]["n"] == x["include_as_failure"]["n"] == 1


def test_grouped_by_agent_and_task():
    rows = [row(True, task="D1"), row(status="infra_error", task="D4"), row(False, task="D4")]
    by = {x["task"]: x for x in rb.infra_sensitivity(rows)}
    assert by["D1"]["rate_diff"] == 0.0 and by["D4"]["include_as_failure"]["n"] == 2


def test_markdown_section(tmp_path):
    p = tmp_path / "summary.json"
    p.write_text(json.dumps({"trials": [row(True), row(True), row(status="infra_error")]}, ensure_ascii=False),
                 encoding="utf-8")
    text = rb.render_markdown(rb.breakdown([p]))
    assert "## infra_error 敏感度對照（僅供對照，預設口徑未改）" in text
    assert "預設口徑未改" in text and "待組員與老師確認" in text
    assert "| A0 | D1 | 2 | 2 | 1 | 1.0000 |" in text and "| 0.6667 |" in text and "| -0.3333 |" in text
    assert "不可當研究結果" in text


def test_embedded_in_pipeline_report(tmp_path):
    d = tmp_path / "seed0"
    d.mkdir()
    (d / "summary.json").write_text(json.dumps({"trials": [row(True), row(status="infra_error")]}),
                                    encoding="utf-8")
    text = fp.breakdown_section(tmp_path, (0,), ["A0"])
    assert "### infra_error 敏感度對照（僅供對照，預設口徑未改）" in text
