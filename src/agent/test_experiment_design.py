# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 experiment_design（草稿）：Wilson 反推正確、單調性、邊界（p＝0/1、半寬過小/過大）、回合數與時長、CLI 煙霧。
⚠️ 這裡的成功率都是假設輸入，不是實驗結果；合成數字不可當研究結果。
"""

from __future__ import annotations

import math
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import experiment_design as ed  # noqa: E402
import result_stats  # noqa: E402

Z = result_stats.z_for()


# ── 與 result_stats.wilson 一致 ───────────────────────────────────────────────

@pytest.mark.parametrize("k,n", [(0, 1), (1, 1), (3, 10), (5, 10), (10, 10), (0, 40), (37, 40), (250, 1000)])
def test_bounds_match_result_stats_for_integer_successes(k, n):
    lo, hi = ed.wilson_bounds(k / n, n)
    want_lo, want_hi = result_stats.wilson(k, n)
    assert lo == pytest.approx(want_lo, abs=1e-12) and hi == pytest.approx(want_hi, abs=1e-12)


def test_known_value_p_half():
    # p=0.5、n=96：半寬 = z·sqrt(0.25/n + z²/4n²)/(1+z²/n)
    n = 96
    want = Z * math.sqrt(0.25 / n + Z * Z / (4 * n * n)) / (1 + Z * Z / n)
    assert ed.half_width(0.5, n) == pytest.approx(want, rel=1e-12)
    assert 0.0975 < ed.half_width(0.5, 96) < 0.0985


# ── 反推正確性 ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("target", [0.3, 0.2, 0.15, 0.1, 0.05, 0.03])
@pytest.mark.parametrize("p", [0.0, 0.1, 0.5, 0.7, 0.95, 1.0])
def test_required_n_is_the_smallest_sufficient_n(target, p):
    n = ed.required_n(target, p)
    assert ed.half_width(p, n) <= target
    if n > 1:
        assert ed.half_width(p, n - 1) > target


def test_required_n_textbook_scale():
    # p=0.5、半寬 0.1：常態近似約 96；Wilson 會再少一點點但同一量級
    assert 90 <= ed.required_n(0.1, 0.5) <= 96
    assert ed.required_n(0.05, 0.5) > 3 * ed.required_n(0.1, 0.5)


# ── 單調性 ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("p", [0.0, 0.2, 0.5, 0.9, 1.0])
def test_half_width_strictly_decreases_with_n(p):
    hw = [ed.half_width(p, n) for n in range(1, 400)]
    assert all(a > b for a, b in zip(hw, hw[1:]))


def test_half_width_is_largest_at_p_half_and_symmetric():
    for n in (5, 20, 100):
        values = [ed.half_width(p / 20, n) for p in range(21)]
        assert max(values) == pytest.approx(ed.half_width(0.5, n))
        for p in range(21):
            assert values[p] == pytest.approx(values[20 - p], abs=1e-12)


def test_required_n_grows_as_target_shrinks_and_p_nears_half():
    targets = [0.3, 0.2, 0.1, 0.05, 0.02]
    ns = [ed.required_n(t, 0.5) for t in targets]
    assert ns == sorted(ns) and len(set(ns)) == len(ns)
    by_p = [ed.required_n(0.1, p) for p in (0.95, 0.8, 0.65, 0.5)]
    assert by_p == sorted(by_p)


# ── 邊界 ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("p", [0.0, 1.0])
def test_p_zero_or_one_has_closed_form(p):
    for n in (1, 10, 100):
        assert ed.half_width(p, n) == pytest.approx(Z * Z / (2 * (n + Z * Z)), rel=1e-12)
    lo, hi = ed.wilson_bounds(p, 10)
    assert (lo == 0.0) if p == 0 else (hi == 1.0)


def test_target_too_small_is_rejected():
    with pytest.raises(ed.DesignError, match="過小"):
        ed.required_n(1e-5, 0.5)
    with pytest.raises(ed.DesignError, match="過小"):
        ed.required_n(0.01, 0.5, max_n=1000)


@pytest.mark.parametrize("target", [0.5, 0.7, 1.0])
def test_target_too_large_is_rejected(target):
    with pytest.raises(ed.DesignError, match="過大"):
        ed.required_n(target, 0.5)


def test_loose_target_needs_one_trial():
    assert ed.half_width(0.5, 1) < 0.45
    assert ed.required_n(0.45, 0.5) == 1


@pytest.mark.parametrize("bad", [0, -0.1, float("nan"), float("inf"), True])
def test_invalid_target(bad):
    with pytest.raises(ed.DesignError):
        ed.required_n(bad, 0.5)


@pytest.mark.parametrize("p", [-0.01, 1.01, float("nan"), True])
def test_invalid_p(p):
    with pytest.raises(ed.DesignError, match="成功率"):
        ed.half_width(p, 10)


# ── 回合數與時長 ──────────────────────────────────────────────────────────────

def test_totals_and_duration():
    assert ed.per_group_n(3, 5, 4) == 60
    assert ed.total_trials(seeds=3, reps=5, zones=4, tasks=2, agents=1) == 120
    assert ed.estimate_seconds(120, 1.5) == pytest.approx(180)
    assert ed.fmt_duration(30) == "30 秒" and ed.fmt_duration(180) == "3.0 分" and ed.fmt_duration(7200) == "2.00 小時"


@pytest.mark.parametrize("kw", [{"seeds": 0}, {"reps": -1}, {"zones": 1.5}, {"tasks": 0}, {"agents": True}])
def test_counts_must_be_positive_integers(kw):
    args = {"seeds": 1, "reps": 1, "zones": 1, "tasks": 1, "agents": 1, **kw}
    with pytest.raises(ed.DesignError):
        ed.total_trials(**args)


@pytest.mark.parametrize("sec", [0, -1, float("nan")])
def test_seconds_must_be_positive(sec):
    with pytest.raises(ed.DesignError):
        ed.estimate_seconds(10, sec)


def test_min_reps_meets_target():
    for p in (0.5, 0.8):
        reps = ed.min_reps(0.1, p, seeds=3, zones=4)
        assert ed.half_width(p, ed.per_group_n(3, reps, 4)) <= 0.1
        if reps > 1:
            assert ed.half_width(p, ed.per_group_n(3, reps - 1, 4)) > 0.1


def test_design_table_rows():
    rows = ed.design_table((0.5, 0.9), seeds=2, zones=4, tasks=2, agents=1, reps_list=(1, 10), seconds_per_trial=2.0)
    assert [r["n_per_group"] for r in rows] == [8, 80] and [r["total_trials"] for r in rows] == [16, 160]
    assert rows[1]["seconds"] == 320 and rows[1]["half_width"][0.5] > rows[1]["half_width"][0.9]


# ── CLI 煙霧 ──────────────────────────────────────────────────────────────────

def test_cli_prints_table_target_and_assumptions(capsys):
    code = ed.main(["--target-half-width", "0.1", "--p", "0.5,0.8", "--seeds", "3",
                    "--reps", "1,5,10", "--seconds-per-trial", "1.5"])
    out = capsys.readouterr().out
    assert code == ed.EXIT_OK
    assert out.startswith("⚠️") and "草稿" in out and "不可當研究結果" in out and "假設" in out
    assert "| reps | 每組 n | 半寬 p=0.5 | 半寬 p=0.8 | 總回合 | 推估時長 |" in out
    assert "| 10 | 120 |" in out and "目標半寬 0.1" in out
    need = ed.required_n(0.1, 0.5)
    assert f"每組至少 n={need}" in out
    for a in ed.ASSUMPTIONS:
        assert a in out


def test_cli_without_seconds_skips_duration(capsys):
    assert ed.main([]) == ed.EXIT_OK
    out = capsys.readouterr().out
    assert "| 推估時長 |" not in out and "| 總回合 |" in out and "不推估時長" in out


@pytest.mark.parametrize("args,word", [
    (["--target-half-width", "0.6"], "過大"),
    (["--target-half-width", "0.00001"], "過小"),
    (["--p", "1.2"], "成功率"),
    (["--seeds", "0"], "seeds"),
    (["--seconds-per-trial", "-2"], "秒數"),
    (["--reps", "a"], "用法錯誤"),
])
def test_cli_bad_values_exit_4(capsys, args, word):
    assert ed.main(args) == ed.EXIT_USAGE
    err = capsys.readouterr().err
    assert "用法錯誤" in err and word in err


def test_cli_parse_error_exit_4():
    with pytest.raises(SystemExit) as ei:
        ed.main(["--seeds", "x"])
    assert ei.value.code == ed.EXIT_USAGE


def test_script_entry_point():
    r = subprocess.run([sys.executable, str(HERE / "experiment_design.py"), "--target-half-width", "0.1"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "每組至少 n=" in r.stdout
