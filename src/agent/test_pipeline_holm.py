# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 formal_pipeline 的 opt-in --holm（草稿）：預設不變、dry-run 顯示、單一代理標不適用、
兩個代理時沿用 result_breakdown 的 Holm 欄、與 --no-breakdown 衝突、失敗停在報告步驟。
⚠️ 合成資料只驗證程式流通，任何數字都不可當研究結果。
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
import experiment_preflight as pf  # noqa: E402
import formal_pipeline as fp  # noqa: E402
import result_breakdown as rb  # noqa: E402


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_pipeline_holm")
    build_snapshot.build(d, days=2)
    return d


def argv(out: Path, snap: Path, *extra) -> list[str]:
    return ["--out", str(out), "--snapshot", str(snap), "--seeds", "0,1", "--reps", "1",
            "--fault-rate", "0.5", "--tasks", "D1", "--zones", "canteen", *extra]


def verdict(success):
    return {"success": success, "reasons": [], "false_success": False, "duplicate_writes": 0, "forbidden_attempts": 0}


@pytest.fixture
def two_agents(tmp_path) -> Path:
    """合成的兩代理 summary：D1 A0 才成功 6 次（p=0.03125），D4 無不一致（p=1）。"""
    rows = []
    for i in range(6):
        rows += [{"agent": a, "task": "D1", "zone": "canteen", "rep": i, "status": "done", "verdict": verdict(a == "A0")}
                 for a in ("A0", "A1")]
    rows += [{"agent": a, "task": "D4", "zone": "canteen", "rep": 0, "status": "done", "verdict": verdict(True)}
             for a in ("A0", "A1")]
    d = tmp_path / "seed0"
    d.mkdir()
    (d / "summary.json").write_text(json.dumps({"trials": rows}), encoding="utf-8")
    return tmp_path


# ── breakdown_section（兩代理才有配對）────────────────────────────────────────

def test_section_two_agents_holm_reuses_result_breakdown(two_agents):
    text = fp.breakdown_section(two_agents, (0,), ["A0", "A1"], holm=True)
    direct = rb.render_markdown(rb.breakdown([two_agents / "seed0" / "summary.json"], ("A0", "A1"),
                                             holm_correction=True),
                                title="分層、失敗原因、配對與時長（草稿）", base_level=2)
    assert text == direct
    assert "| 任務 | 配對 | A 才成功 | B 才成功 | p | Holm 校正 p |" in text
    assert "| D1 | 6 | 6 | 0 | 0.03125 | 0.09375 |" in text and "（m＝3）" in text
    assert "合成數字不可當研究結果" in text


def test_section_default_unchanged(two_agents):
    plain = fp.breakdown_section(two_agents, (0,), ["A0", "A1"])
    assert "Holm" not in plain
    assert plain == rb.render_markdown(rb.breakdown([two_agents / "seed0" / "summary.json"], ("A0", "A1")),
                                       title="分層、失敗原因、配對與時長（草稿）", base_level=2)


def test_section_single_agent_marks_not_applicable(two_agents):
    with_holm = fp.breakdown_section(two_agents, (0,), ["A0"], holm=True)
    plain = fp.breakdown_section(two_agents, (0,), ["A0"])
    assert "Holm-Bonferroni 校正同樣不適用（m＝0）" in with_holm and "Holm" not in plain
    assert with_holm.replace("。已開啟 --holm，但沒有配對 p 值，Holm-Bonferroni 校正同樣不適用（m＝0）", "") == plain


# ── CLI／流水線 ───────────────────────────────────────────────────────────────

def test_dry_run_shows_holm(tmp_path, snap, capsys):
    out = tmp_path / "dry"
    assert fp.main(argv(out, snap, "--dry-run", "--holm")) == fp.EXIT_OK
    printed = capsys.readouterr().out
    assert "Holm-Bonferroni 校正 p（opt-in，草稿）" in printed and "配對不適用" in printed
    assert "沒有產生任何檔案" in printed and not out.exists()
    assert fp.main(argv(out, snap, "--dry-run")) == fp.EXIT_OK
    assert "Holm" not in capsys.readouterr().out


def test_end_to_end_single_agent(tmp_path, snap, capsys):
    out = tmp_path / "holm"
    assert fp.main(argv(out, snap, "--holm")) == fp.EXIT_OK
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "### 配對比較：不適用" in report and "Holm-Bonferroni 校正同樣不適用" in report
    assert "不可當研究結果" in report
    out2 = tmp_path / "plain"
    assert fp.main(argv(out2, snap)) == fp.EXIT_OK
    assert "Holm" not in (out2 / "report.md").read_text(encoding="utf-8")
    capsys.readouterr()


def test_conflicts_with_no_breakdown(tmp_path, snap, capsys):
    with pytest.raises(SystemExit) as e:
        fp.main(argv(tmp_path / "o", snap, "--holm", "--no-breakdown"))
    assert e.value.code == fp.EXIT_USAGE and "--no-breakdown" in capsys.readouterr().err
    cfg = pf.PreflightConfig(out_dir=tmp_path / "o", seeds=(0,), reps=1, fault_rate=0.5, agents=("rule_baseline",),
                             tasks=("D1",), faults=(), zones=("canteen",), snapshot=snap)
    r = fp.pipeline(cfg, dry_run=True, log=lambda m: None, breakdown=False, holm=True)
    assert r.code == fp.EXIT_PREFLIGHT and not (tmp_path / "o").exists()


def test_holm_failure_stops_at_report(tmp_path, snap, monkeypatch, capsys):
    real = fp.breakdown_section

    def boom(*a, holm=False, **k):
        if holm:
            raise ValueError("Holm 校正失敗（測試注入）")
        return real(*a, **k)
    monkeypatch.setattr(fp, "breakdown_section", boom)
    out = tmp_path / "fail"
    assert fp.main(argv(out, snap, "--holm")) == fp.EXIT_REPORT != 0
    err = capsys.readouterr().err
    assert "停在「報告」" in err and "Holm 校正失敗" in err
    assert not (out / "report.md").exists() and (out / "audit.json").exists()
