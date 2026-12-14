# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收（草稿）：
- formal_pipeline 的 report.md 預設附 result_breakdown（區域／故障分層、失敗原因、配對「不適用」、時長），
  --no-breakdown 可關；舊 results 沒有 fault_types 時歸 not_recorded、不崩潰。
- result_breakdown 的時長統計：mean／median／p95（最近秩法）算法、缺值與壞值略過並標記、
  duration／elapsed 欄位有就算、沒有就列為未出現。
⚠️ 合成資料只驗證程式流通，這裡的任何結果都不是研究結果。
"""

from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "dt-api"))

import build_snapshot  # noqa: E402
import formal_pipeline as fp  # noqa: E402
import result_breakdown as rb  # noqa: E402


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_report")
    build_snapshot.build(d, days=2)
    return d


def argv(out: Path, snap: Path, *extra) -> list[str]:
    return ["--out", str(out), "--snapshot", str(snap), "--seeds", "0,1", "--reps", "1",
            "--fault-rate", "0.5", "--tasks", "D1,D4", "--zones", "canteen", *extra]


def headings(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("#")]


# ── formal_pipeline 報告整合（真的啟動伺服器）────────────────────────────────────

def test_report_includes_breakdown_by_default(tmp_path, snap, capsys):
    out = tmp_path / "formal"
    assert fp.main(argv(out, snap)) == fp.EXIT_OK
    capsys.readouterr()
    report = (out / "report.md").read_text(encoding="utf-8")
    heads = headings(report)
    assert sum(h.startswith("# ") for h in heads) == 1                    # 只有報告本身一個 H1
    for h in ("## 分層、失敗原因、配對與時長（草稿）", "### 依區域分層", "### 依故障類型分層",
              "### 失敗原因", "### 配對比較：不適用", "### 逐 seed 對照（僅供對照）", "### 時長統計（秒）"):
        assert h in heads, h
    assert "本次只有 1 個代理（A0）" in report and "A1–A3" in report
    assert "| A0 | D1 | canteen | 2／2 |" in report                        # 兩個 seed 合併分層
    assert "not_recorded" not in report.split("### 依故障類型分層")[1].split("### 失敗原因")[0].split("|---")[1]
    assert "| A0 | D1 | seconds.total | 2 | 0 | 0 |" in report
    assert report.count("不可當研究結果") >= 3


def test_no_breakdown_opt_out(tmp_path, snap, capsys):
    out = tmp_path / "formal"
    assert fp.main(argv(out, snap, "--no-breakdown")) == fp.EXIT_OK
    capsys.readouterr()
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "依故障類型分層" not in report and "時長統計" not in report and "配對比較" not in report
    assert "逐 seed 對照" not in report
    assert report.startswith("# 正式實驗流水線報告（草稿）")


def test_dry_run_mentions_breakdown_default(tmp_path, snap, capsys):
    assert fp.main(argv(tmp_path / "o", snap, "--dry-run")) == fp.EXIT_OK
    assert "--no-breakdown" in capsys.readouterr().out


# ── 舊 results（沒有 fault_types）────────────────────────────────────────────

def old_row(rep, success, zone="canteen", task="D1", seconds=None):
    return {"trial_id": f"A0.{task}.{zone}.r{rep}", "agent": "A0", "task": task, "zone": zone, "rep": rep,
            "status": "done", "seconds": seconds or {"server_start": 1.0, "agent": 0.1, "total": 1.2},
            "verdict": {"success": success, "reasons": [] if success else ["missing ticket"],
                        "duplicate_writes": 0, "false_success": False, "forbidden_attempts": 0}}


def test_breakdown_section_on_old_results_is_not_recorded(tmp_path):
    for seed in (0, 1):
        d = tmp_path / f"seed{seed}"
        d.mkdir()
        (d / "summary.json").write_text(json.dumps({"note": "舊", "groups": [], "trials": [
            old_row(0, True), old_row(1, False)]}, ensure_ascii=False), encoding="utf-8")
    text = fp.breakdown_section(tmp_path, (0, 1), ["A0"])
    fault_part = text.split("### 依故障類型分層")[1].split("### 失敗原因")[0]
    assert "| A0 | D1 | not_recorded | 4／4 | 2 | 0.5000 |" in fault_part
    assert "| none |" not in fault_part                                  # 舊資料不可當成沒有故障
    assert "### 配對比較：不適用" in text


# ── 時長統計 ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("values,want", [
    ([5.0], 5.0),
    ([1.0, 10.0], 10.0),                          # ceil(1.9)=2
    ([float(i) for i in range(1, 21)], 19.0),     # ceil(19)=19
    ([float(i) for i in range(1, 101)], 95.0),    # ceil(95)=95
    ([float(i) for i in range(100, 0, -1)], 95.0),  # 與輸入順序無關
    ([], None),
])
def test_p95_nearest_rank(values, want):
    assert rb.p95_nearest_rank(values) == want


def trows(*seconds_list, **top):
    rows = []
    for i, sec in enumerate(seconds_list):
        r = {"agent": "A0", "task": "D1", "zone": "canteen", "rep": i, "status": "done", "source": "x"}
        if sec is not ...:
            r["seconds"] = sec
        for k, vals in top.items():
            if vals[i] is not ...:
                r[k] = vals[i]
        rows.append(r)
    return rows


def by_field(stats):
    return {d["field"]: d for d in stats}


def test_mean_median_p95_and_rounding():
    vals = [0.5, 1.5, 2.0, 4.0]
    stats = by_field(rb.duration_stats(trows(*({"total": v} for v in vals))))
    t = stats["seconds.total"]
    assert (t["n"], t["missing"], t["invalid"]) == (4, 0, 0)
    assert t["mean"] == round(statistics.fmean(vals), 4) == 2.0
    assert t["median"] == 1.75 and t["p95"] == 4.0
    assert set(stats) == {"seconds.total"}                               # 沒出現的欄位不列


def test_missing_and_invalid_values_are_skipped_and_counted():
    rows = trows({"total": 1.0, "agent": 0.2}, {"total": 3.0, "agent": None}, {"total": "abc", "agent": -1},
                 {"total": float("nan"), "agent": True}, {"total": float("inf")}, ...)
    stats = by_field(rb.duration_stats(rows))
    t, a = stats["seconds.total"], stats["seconds.agent"]
    assert (t["n"], t["missing"], t["invalid"], t["mean"], t["median"]) == (2, 1, 3, 2.0, 2.0)
    assert (a["n"], a["missing"], a["invalid"], a["mean"]) == (1, 3, 2, 0.2)


def test_all_values_invalid_gives_none_not_crash():
    stats = by_field(rb.duration_stats(trows({"total": "x"}, {"total": -3})))
    t = stats["seconds.total"]
    assert (t["n"], t["invalid"], t["mean"], t["median"], t["p95"]) == (0, 2, None, None, None)


def test_duration_and_elapsed_fields_when_present():
    rows = trows({"total": 1.0}, {"total": 2.0}, duration=[3.0, ...], elapsed=[1.0, 2.5])
    stats = by_field(rb.duration_stats(rows))
    assert stats["duration"]["n"] == 1 and stats["duration"]["missing"] == 1 and stats["duration"]["mean"] == 3.0
    assert stats["elapsed"]["median"] == 1.75


def test_durations_grouped_by_agent_and_task():
    rows = trows({"total": 1.0}, {"total": 3.0}) + [
        {"agent": "A0", "task": "D4", "status": "infra_error", "seconds": {"server_start": None, "agent": None,
                                                                            "total": 60.0}, "source": "x"}]
    stats = rb.duration_stats(rows)
    d4 = [d for d in stats if d["task"] == "D4"]
    assert {(d["field"], d["n"], d["missing"]) for d in d4} == {("seconds.total", 1, 0)}
    assert [d for d in stats if d["task"] == "D1"][0]["mean"] == 2.0


def test_markdown_duration_section_and_absent_fields(tmp_path):
    p = tmp_path / "summary.json"
    p.write_text(json.dumps({"trials": [old_row(0, True), old_row(1, True, seconds={"total": "bad"})]}),
                 encoding="utf-8")
    res = rb.breakdown([p])
    assert set(res["duration_fields_absent"]) == {"duration", "elapsed"}
    text = rb.render_markdown(res)
    assert "## 時長統計（秒）" in text and "最近秩法" in text and "ceil(0.95×n)" in text
    assert "沒有出現的欄位（不列）：duration, elapsed" in text
    assert "| A0 | D1 | seconds.total | 1 | 0 | 1 | 1.2000 | 1.2000 | 1.2000 |" in text
    assert "已略過不計" in text and "不可當研究結果" in text


def test_markdown_without_any_duration_fields(tmp_path):
    p = tmp_path / "summary.json"
    row = old_row(0, True)
    del row["seconds"]
    p.write_text(json.dumps({"trials": [row]}), encoding="utf-8")
    text = rb.render_markdown(rb.breakdown([p]))
    assert "（沒有任何時長欄位）" in text


def test_base_level_demotes_every_heading(tmp_path):
    p = tmp_path / "summary.json"
    p.write_text(json.dumps({"trials": [old_row(0, False)]}), encoding="utf-8")
    res = rb.breakdown([p])
    one, two = rb.render_markdown(res), rb.render_markdown(res, base_level=2)
    assert len(headings(one)) == len(headings(two))
    assert all(b == "#" + a for a, b in zip(headings(one), headings(two)))
    assert one.replace("\n#", "\n##").replace("# ", "## ", 1) == two     # 只動標題，其他內容相同


def test_cli_output_includes_duration_section(tmp_path, capsys):
    p = tmp_path / "summary.json"
    p.write_text(json.dumps({"trials": [old_row(0, True)]}), encoding="utf-8")
    assert rb.main(["--inputs", str(p)]) == rb.EXIT_OK
    assert "## 時長統計（秒）" in capsys.readouterr().out
    assert math.isclose(rb.duration_stats([{**old_row(0, True), "source": "x"}])[0]["mean"], 1.0)
