# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 result_breakdown 的逐 seed 對照（草稿）：多 seed 分列、unknown、空資料、Wilson 重用、
Markdown 章節與 formal_pipeline 嵌入、--no-breakdown 不出現、預設合併口徑未改。
⚠️ 合成數字不可當研究結果。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import formal_pipeline as fp  # noqa: E402
import result_breakdown as rb  # noqa: E402
import result_stats  # noqa: E402


def row(success=None, status="done", task="D1", rep=0):
    r = {"trial_id": f"A0.{task}.canteen.r{rep}", "agent": "A0", "task": task, "zone": "canteen", "rep": rep,
         "status": status, "seconds": {"server_start": 1.0, "agent": 0.1, "total": 1.2}}
    if status == "done":
        r["verdict"] = {"success": success, "reasons": [], "false_success": False,
                        "duplicate_writes": 0, "forbidden_attempts": 0}
    return r


def write(path: Path, rows) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"note": "合成", "groups": [], "trials": rows}, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def two_seeds(tmp_path) -> Path:
    write(tmp_path / "out" / "seed0" / "summary.json", [row(True, rep=0), row(True, rep=1), row(False, rep=2)])
    write(tmp_path / "out" / "seed10" / "summary.json", [row(False, rep=0), row(status="infra_error", rep=1)])
    return tmp_path / "out"


def by_seed(rows, task="D1"):
    return {r["seed"]: r for r in rows if r["task"] == task}


# ── seed 推得 ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("source,want", [
    ("/x/out/seed0/summary.json", 0), ("out/seed12/summary.json", 12), ("seed3/summary.json", 3),
    ("/x/out/summary.json", "unknown"), ("/x/seedA/summary.json", "unknown"), ("/x/myseed1/summary.json", "unknown"),
    ("/x/seed1/sub/summary.json", "unknown"), (None, "unknown"), ("", "unknown"),
])
def test_seed_of(source, want):
    assert rb.seed_of(source) == want


# ── 分列 ──────────────────────────────────────────────────────────────────────

def test_multiple_seeds_listed_separately(two_seeds):
    res = rb.breakdown([two_seeds])
    seeds = by_seed(res["seed_breakdown"])
    assert [r["seed"] for r in res["seed_breakdown"]] == [0, 10, rb.MERGED]       # 數字排序，合併最後
    assert (seeds[0]["judged"], seeds[0]["success"], seeds[0]["success_rate"]) == (3, 2, 0.6667)
    assert (seeds[10]["trials"], seeds[10]["judged"], seeds[10]["success"], seeds[10]["infra_error"]) == (2, 1, 0, 1)
    m = seeds[rb.MERGED]
    assert (m["trials"], m["judged"], m["success"]) == (5, 4, 2)


def test_wilson_is_reused(two_seeds, monkeypatch):
    calls = []
    real = result_stats.wilson
    monkeypatch.setattr(result_stats, "wilson", lambda k, n, level=0.95: calls.append((k, n)) or real(k, n, level))
    rows = rb.load_trials([two_seeds])
    seeds = by_seed(rb.seed_breakdown(rows))
    assert (2, 3) in calls and (0, 1) in calls and (2, 4) in calls
    lo, hi = real(2, 3)
    assert (seeds[0]["success_ci_low"], seeds[0]["success_ci_high"]) == (round(lo, 4), round(hi, 4))


def test_root_summary_and_sourceless_rows_go_to_unknown(tmp_path):
    write(tmp_path / "out" / "summary.json", [row(True)])
    write(tmp_path / "out" / "seed2" / "summary.json", [row(False)])
    rows = rb.load_trials([tmp_path / "out"]) + [row(True, rep=9)]              # 最後一列沒有 source
    seeds = by_seed(rb.seed_breakdown(rows))
    assert list(seeds) == [2, "unknown", rb.MERGED]
    assert (seeds["unknown"]["judged"], seeds["unknown"]["success"]) == (2, 2)


def test_grouped_by_task(two_seeds):
    write(two_seeds / "seed0" / "summary.json", [row(True), row(False, task="D4")])
    rows = rb.seed_breakdown(rb.load_trials([two_seeds]))
    assert [(r["task"], r["seed"]) for r in rows] == [
        ("D1", 0), ("D1", 10), ("D1", rb.MERGED), ("D4", 0), ("D4", rb.MERGED)]


def test_empty_and_old_rows_do_not_raise():
    assert rb.seed_breakdown([]) == []
    (only, merged) = rb.seed_breakdown([{"agent": "A0", "task": "D1", "source": "/x/seed1/summary.json"}])
    assert only["seed"] == 1 and only["judged"] == 0 and only["success_rate"] is None and only["success_ci_low"] is None
    assert merged["seed"] == rb.MERGED


# ── 預設合併口徑未改 ──────────────────────────────────────────────────────────

def test_merged_row_equals_default_stats(two_seeds):
    rows = rb.load_trials([two_seeds])
    g = result_stats.build_stats(rows)["groups"][0]
    m = by_seed(rb.seed_breakdown(rows))[rb.MERGED]
    for k in ("judged", "success", "success_rate", "success_ci_low", "success_ci_high", "infra_error"):
        assert m[k] == g[k], k


def test_pipeline_report_body_still_merges_seeds(two_seeds):
    """report.md 開頭的成功率表（build_report）仍是合併口徑：與 result_stats 一致，沒有分 seed。"""
    summaries = {s: json.loads((two_seeds / f"seed{s}" / "summary.json").read_text(encoding="utf-8")) for s in (0, 10)}
    body = fp.build_report(two_seeds, two_seeds / "preflight_manifest.json", {"config_fingerprint": "x", "git": {}},
                           {"complete": True, "counts": {"expected": 5, "done": 5, "retried": 0}}, summaries)
    assert "| A0 | D1 | 4／5 | 2 | 0.5000 |" in body and "逐 seed" not in body


# ── Markdown 與報告嵌入 ───────────────────────────────────────────────────────

def test_markdown_section(two_seeds):
    text = rb.render_markdown(rb.breakdown([two_seeds]))
    assert "## 逐 seed 對照（僅供對照）" in text and "合併口徑未改" in text and "unknown" in text
    section = text.split("## 逐 seed 對照（僅供對照）")[1].split("\n## ")[0]
    assert "| A0 | D1 | 0 | 3／3 | 2 | 0.6667 |" in section
    assert "| A0 | D1 | 10 | 1／2 | 0 | 0.0000 |" in section
    assert "| A0 | D1 | 合併（預設） | 4／5 | 2 | 0.5000 |" in section
    assert "不可當研究結果" in section


def test_markdown_empty_data(tmp_path):
    p = write(tmp_path / "seed0" / "summary.json", [])
    text = rb.render_markdown(rb.breakdown([p]))
    assert "## 逐 seed 對照（僅供對照）" in text and "（沒有資料）" in text


def test_embedded_in_pipeline_and_opt_out(two_seeds):
    text = fp.breakdown_section(two_seeds, (0, 10), ["A0"])
    assert "### 逐 seed 對照（僅供對照）" in text
    # --no-breakdown：pipeline 不呼叫 breakdown_section，報告本體不含此章節（見 test_report_breakdown 的實跑驗證）
    summaries = {s: json.loads((two_seeds / f"seed{s}" / "summary.json").read_text(encoding="utf-8")) for s in (0, 10)}
    body = fp.build_report(two_seeds, two_seeds / "m.json", {}, {"complete": True,
                           "counts": {"expected": 5, "done": 5, "retried": 0}}, summaries)
    assert "逐 seed 對照" not in body
