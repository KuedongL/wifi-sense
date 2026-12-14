# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 result_breakdown 的 Holm-Bonferroni 校正（opt-in，草稿）：手算對照、單一比較、相同 p 值、p=1、
缺失不納入 m、預設報告與 CSV 不變、CLI 旗標。⚠️ 合成數字不可當研究結果。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import result_breakdown as rb  # noqa: E402


def approx(xs):
    return [None if x is None else pytest.approx(x) for x in xs]


# ── 純函式：手算對照 ──────────────────────────────────────────────────────────

def test_hand_computed():
    # 排序 0.005, 0.01, 0.03, 0.04；m=4 → ×4=0.02、×3=0.03、×2=0.06、×1=0.04→累積最大 0.06
    adj, m = rb.holm([0.01, 0.04, 0.03, 0.005])
    assert m == 4 and adj == approx([0.03, 0.06, 0.06, 0.02])


def test_hand_computed_capped_at_one():
    # 0.2×3=0.6、0.3×2=0.6、0.8×1=0.8
    adj, m = rb.holm([0.8, 0.2, 0.3])
    assert m == 3 and adj == approx([0.8, 0.6, 0.6])
    adj, _ = rb.holm([0.5, 0.6])
    assert adj == approx([1.0, 1.0])


def test_single_comparison_unchanged():
    assert rb.holm([0.0371]) == ([0.0371], 1)


def test_ties():
    adj, m = rb.holm([0.01, 0.01, 0.04])
    assert m == 3 and adj == approx([0.03, 0.03, 0.04])


def test_p_equal_one():
    adj, m = rb.holm([1.0, 1.0, 0.01])
    assert m == 3 and adj == approx([1.0, 1.0, 0.03])


@pytest.mark.parametrize("bad", [None, float("nan"), -0.1, 1.5, True, "0.1"])
def test_missing_excluded_from_m(bad):
    adj, m = rb.holm([0.01, bad, 0.04])
    assert m == 2 and adj == approx([0.02, None, 0.04])


def test_empty_and_all_missing():
    assert rb.holm([]) == ([], 0)
    assert rb.holm([None, None]) == ([None, None], 0)


def test_monotone_and_never_below_raw():
    raw = [0.001, 0.2, 0.013, 0.04, 0.5, 0.013]
    adj, _ = rb.holm(raw)
    order = sorted(range(len(raw)), key=lambda i: raw[i])
    assert all(adj[i] >= raw[i] for i in range(len(raw)))
    assert all(adj[a] <= adj[b] for a, b in zip(order, order[1:]))


# ── 接到配對結果 ──────────────────────────────────────────────────────────────

def row(agent, success, task="D1", rep=0):
    return {"agent": agent, "task": task, "zone": "canteen", "rep": rep, "status": "done",
            "verdict": {"success": success, "reasons": [], "false_success": False,
                        "duplicate_writes": 0, "forbidden_attempts": 0}}


@pytest.fixture
def summary(tmp_path) -> Path:
    rows = []
    for i in range(6):   # D1：A 才成功 6 次 → p=2×0.5^6=0.03125
        rows += [row("A0", True, rep=i), row("A1", False, rep=i)]
    rows += [row("A0", True, "D4", 0), row("A1", True, "D4", 0)]   # D4：沒有不一致 → p=1
    p = tmp_path / "summary.json"
    p.write_text(json.dumps({"trials": rows}), encoding="utf-8")
    return p


def test_holm_for_pair(summary):
    pair = rb.breakdown([summary], ("A0", "A1"), holm_correction=True)["pair"]
    h = pair["holm"]
    raw = [pair["p_value"], pair["by_task"]["D1"]["p_value"], pair["by_task"]["D4"]["p_value"]]
    assert raw == approx([0.03125, 0.03125, 1.0])
    # 排序 0.03125, 0.03125, 1 → ×3=0.09375、×2=0.0625→累積最大 0.09375、×1=1
    assert h["m"] == 3 and h["excluded"] == 0
    assert [h["adjusted"][k] for k in ("ALL", "D1", "D4")] == approx([0.09375, 0.09375, 1.0])


def test_pair_without_any_pairs_excludes_missing(tmp_path):
    p = tmp_path / "summary.json"
    p.write_text(json.dumps({"trials": [row("A0", True), row("A1", True, "D4")]}), encoding="utf-8")
    h = rb.breakdown([p], ("A0", "A1"), holm_correction=True)["pair"]["holm"]
    assert h["m"] == 0 and h["adjusted"]["ALL"] is None
    assert h["excluded"] == 1                                   # 整體 p 為 None；沒有任務可配對
    rb.render_markdown(rb.breakdown([p], ("A0", "A1"), holm_correction=True))   # 不丟例外


def test_markdown_opt_in(summary):
    text = rb.render_markdown(rb.breakdown([summary], ("A0", "A1"), holm_correction=True))
    assert "| 任務 | 配對 | A 才成功 | B 才成功 | p | Holm 校正 p |" in text
    assert "| D1 | 6 | 6 | 0 | 0.03125 | 0.09375 |" in text and "Holm 校正 p＝0.09375（m＝3）" in text
    assert "合成數字不可當研究結果" in text and "待組員與老師確認" in text


def test_default_report_and_csv_unchanged(summary):
    plain = rb.breakdown([summary], ("A0", "A1"))
    assert "holm" not in plain["pair"]
    text = rb.render_markdown(plain)
    assert "Holm" not in text and "| 任務 | 配對 | A 才成功 | B 才成功 | p |\n" in text
    with_holm = rb.breakdown([summary], ("A0", "A1"), holm_correction=True)
    assert rb.to_csv(with_holm) == rb.to_csv(plain)
    assert rb.to_csv(plain).splitlines()[0] == ",".join(rb.CSV_COLUMNS)


def test_cli_flag(summary, capsys):
    assert rb.main(["--inputs", str(summary), "--pair", "A0", "A1", "--holm"]) == rb.EXIT_OK
    assert "Holm 校正 p" in capsys.readouterr().out
    assert rb.main(["--inputs", str(summary), "--pair", "A0", "A1"]) == rb.EXIT_OK
    assert "Holm" not in capsys.readouterr().out
    with pytest.raises(SystemExit) as e:
        rb.main(["--inputs", str(summary), "--holm"])
    assert e.value.code == rb.EXIT_USAGE
