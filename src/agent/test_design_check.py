# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 formal_pipeline 的 opt-in 設計檢查（草稿）：達標、未達標只警告不阻擋、未啟用時輸出不變、
dry-run 顯示、參數不合理在預檢擋下、報告註明假設與草稿警語。
⚠️ 合成資料只驗證程式流通；假設成功率是輸入，任何數字都不可當研究結果。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "dt-api"))

import build_snapshot  # noqa: E402
import experiment_design as ed  # noqa: E402
import experiment_preflight as pf  # noqa: E402
import formal_pipeline as fp  # noqa: E402


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_design")
    build_snapshot.build(d, days=2)
    return d


def argv(out: Path, snap: Path, *extra) -> list[str]:
    return ["--out", str(out), "--snapshot", str(snap), "--seeds", "0,1", "--reps", "1",
            "--fault-rate", "0.5", "--tasks", "D1", "--zones", "canteen", *extra]


def cfg(reps=3, seeds=(0, 1), zones=("canteen", "admin_1f")) -> pf.PreflightConfig:
    return pf.PreflightConfig(out_dir=Path("x"), seeds=seeds, reps=reps, fault_rate=0.3, agents=("rule_baseline",),
                              tasks=("D1",), faults=(), zones=zones, snapshot=None)


# ── 純函式 ────────────────────────────────────────────────────────────────────

def test_meets_target_uses_experiment_design():
    need = ed.required_n(0.3, 0.5)
    reps = ed.min_reps(0.3, 0.5, 2, 2)
    dc = fp.design_check(cfg(reps=reps), 0.3)
    assert dc["meets_target"] and "shortfall" not in dc
    assert (dc["required_n"], dc["required_reps"], dc["actual_reps"], dc["per_group_n"]) == (need, reps, reps, 4 * reps)
    assert dc["assumed_rate"] == fp.DEFAULT_ASSUMED_RATE == 0.5
    assert dc["achieved_half_width"] == round(ed.half_width(0.5, 4 * reps), 4) <= 0.3


def test_below_target_only_warns():
    dc = fp.design_check(cfg(reps=1), 0.1, assumed_rate=0.8)
    assert not dc["meets_target"] and dc["required_reps"] == ed.min_reps(0.1, 0.8, 2, 2) > 1
    assert "只警告，不阻擋" in dc["shortfall"] and dc["assumed_rate"] == 0.8
    text = fp.describe_design_check(dc)
    assert "⚠️ 警告" in text and "是假設，不是結果" in text


def test_boundary_exactly_required_n():
    need = ed.required_n(0.25, 0.5)
    dc = fp.design_check(cfg(reps=need, seeds=(0,), zones=("canteen",)), 0.25)
    assert dc["per_group_n"] == need and dc["meets_target"]
    dc = fp.design_check(cfg(reps=need - 1, seeds=(0,), zones=("canteen",)), 0.25)
    assert not dc["meets_target"]


@pytest.mark.parametrize("target,rate", [(0, 0.5), (0.6, 0.5), (0.1, 1.5), (float("nan"), 0.5)])
def test_bad_inputs_raise(target, rate):
    with pytest.raises(ed.DesignError):
        fp.design_check(cfg(), target, rate)


def test_report_section_has_assumptions_and_warning():
    text = fp.design_section(fp.design_check(cfg(reps=1), 0.1))
    assert text.startswith("## 設計檢查（opt-in，草稿）")
    assert "不可當研究結果" in text and "待組員與老師確認" in text
    assert "| 是否達標 | 否（只警告） |" in text and "假設：" in text
    assert all(a in text for a in ed.ASSUMPTIONS)


# ── CLI／流水線 ───────────────────────────────────────────────────────────────

def test_dry_run_shows_check_and_writes_nothing(tmp_path, snap, capsys):
    out = tmp_path / "out"
    assert fp.main(argv(out, snap, "--dry-run", "--target-half-width", "0.1")) == fp.EXIT_OK
    printed = capsys.readouterr().out
    assert "設計檢查（opt-in，草稿）" in printed and "⚠️ 警告" in printed and "所需 reps" in printed
    assert "沒有產生任何檔案" in printed and not out.exists()


def test_dry_run_meeting_target(tmp_path, snap, capsys):
    assert fp.main(argv(tmp_path / "o", snap, "--dry-run", "--target-half-width", "0.45")) == fp.EXIT_OK
    printed = capsys.readouterr().out
    assert "結果：達標" in printed and "⚠️ 警告" not in printed


def test_not_enabled_output_unchanged(tmp_path, snap, capsys):
    assert fp.main(argv(tmp_path / "o", snap, "--dry-run")) == fp.EXIT_OK
    assert "設計檢查" not in capsys.readouterr().out


def test_bad_target_is_a_preflight_error(tmp_path, snap, capsys):
    assert fp.main(argv(tmp_path / "o", snap, "--dry-run", "--target-half-width", "0.7")) == fp.EXIT_PREFLIGHT
    assert "設計檢查參數不合理" in capsys.readouterr().err


def test_end_to_end_insufficient_still_runs(tmp_path, snap, capsys):
    """不足只警告：流程照跑、結束代碼仍為 0，報告附設計檢查，manifest 不含設計檢查（指紋不變）。"""
    out = tmp_path / "formal"
    assert fp.main(argv(out, snap, "--target-half-width", "0.1", "--no-breakdown")) == fp.EXIT_OK
    assert "⚠️ 警告" in capsys.readouterr().out
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "## 設計檢查（opt-in，草稿）" in report and "| 實際 reps | 1 |" in report
    dc = json.loads((out / fp.DESIGN_JSON).read_text(encoding="utf-8"))
    assert dc["meets_target"] is False and dc["actual_reps"] == 1 and dc["draft"] is True
    manifest = (out / pf.MANIFEST_NAME).read_text(encoding="utf-8")
    assert "target_half_width" not in manifest

    # 未啟用：沒有 design_check.json，報告不含此章節，且 manifest 指紋與啟用時相同
    out2 = tmp_path / "plain"
    assert fp.main(argv(out2, snap, "--no-breakdown")) == fp.EXIT_OK
    assert not (out2 / fp.DESIGN_JSON).exists()
    assert "設計檢查" not in (out2 / "report.md").read_text(encoding="utf-8")
    fps = [json.loads((d / pf.MANIFEST_NAME).read_text(encoding="utf-8"))["config_fingerprint"] for d in (out, out2)]
    assert fps[0] == fps[1]
