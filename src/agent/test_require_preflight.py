# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 run_experiment 的 opt-in --require-preflight（草稿）：找不到 manifest、指紋不符、seed 不在規劃、
目錄不符、快照改變都拒絕；相符才執行；未加旗標時行為與原本完全相同。
最後一項跑整條鏈：預檢 → 執行（真的啟動伺服器）→ 結果稽核完整。
⚠️ 合成資料只驗證程式流通，這裡的任何結果都不是研究結果。
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import shutil
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "dt-api"))

import build_snapshot  # noqa: E402
import experiment_preflight as pf  # noqa: E402
import result_audit as ra  # noqa: E402
import run_experiment as rx  # noqa: E402

NOW = dt.datetime(2026, 12, 14, tzinfo=dt.timezone.utc)


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_require")
    build_snapshot.build(d, days=2)
    return d


def preflight(out: Path, snap: Path, **kw) -> pf.PreflightConfig:
    c = pf.PreflightConfig(**{**dict(out_dir=out, seeds=(0, 1), reps=1, fault_rate=0.0, tasks=("D1",),
                                     zones=("canteen",), snapshot=snap), **kw})
    pf.write_manifest(pf.build_manifest(c, now=NOW), out / pf.MANIFEST_NAME)
    return c


def verify(out_dir: Path, snap: Path, **kw):
    args = dict(snapshot=snap, agents=["A0"], tasks=["D1"], zones=["canteen"], reps=1, seed=0,
                fault_rate=0.0, faults=rx.FAULTS)
    return pf.verify_run(out_dir, **{**args, **kw})


def run_argv(out: Path, snap: Path, *extra) -> list[str]:
    return ["run", "--snapshot", str(snap), "--out", str(out), "--tasks", "D1", "--zones", "canteen",
            "--reps", "1", "--seed", "0", "--fault-rate", "0.0", "--no-summary", *extra]


# ── verify_run：拒絕的情況（不啟動伺服器）─────────────────────────────────────

def test_no_manifest_is_refused(tmp_path, snap):
    with pytest.raises(pf.PreflightError) as ei:
        verify(tmp_path / "out" / "seed0", snap)
    assert "找不到預檢 manifest" in ei.value.errors[0]


@pytest.mark.parametrize("change,field", [
    ({"fault_rate": 0.3}, "fault_rate"), ({"reps": 2}, "reps"), ({"tasks": ["D1", "D4"]}, "tasks"),
    ({"zones": ["canteen", "eng_3f"]}, "zones"), ({"faults": ("5xx",)}, "faults"),
])
def test_fingerprint_mismatch_is_refused_with_field_diff(tmp_path, snap, change, field):
    out = tmp_path / "out"
    preflight(out, snap)
    with pytest.raises(pf.PreflightError) as ei:
        verify(out / "seed0", snap, **change)
    msg = "；".join(ei.value.errors)
    assert "config_fingerprint 不符" in msg and f"{field}：" in msg


def test_seed_outside_plan_and_wrong_directory_are_refused(tmp_path, snap):
    out = tmp_path / "out"
    preflight(out, snap)
    with pytest.raises(pf.PreflightError) as ei:
        verify(out / "seed7", snap, seed=7)
    assert any("seed 7 不在" in e for e in ei.value.errors)
    with pytest.raises(pf.PreflightError) as ei:
        verify(out / "elsewhere", snap, seed=0)
    assert any("輸出目錄應為" in e and "seed0" in e for e in ei.value.errors)


def test_changed_snapshot_is_refused(tmp_path, snap):
    copy = tmp_path / "snap"
    shutil.copytree(snap, copy)
    out = tmp_path / "out"
    preflight(out, copy)
    verify(out / "seed0", copy)                                       # 先確認相符
    with open(copy / "samples.csv", "a", encoding="utf-8") as f:
        f.write("\n")
    with pytest.raises(pf.PreflightError) as ei:
        verify(out / "seed0", copy)
    assert "snapshot_sha256" in ei.value.errors[0]


def test_rule_baseline_alias_and_manifest_in_out_itself(tmp_path, snap):
    """預檢寫 rule_baseline、執行寫 A0 也相符；manifest 直接放在 --out（單一 seed）也可以。"""
    out = tmp_path / "single"
    preflight(out, snap, seeds=(0,), agents=("rule_baseline",))
    assert verify(out, snap) == out / pf.MANIFEST_NAME


def test_latest_manifest_is_used(tmp_path, snap):
    out = tmp_path / "out"
    c = preflight(out, snap)
    pf.write_manifest(pf.build_manifest(dataclasses.replace(c, resume=True), now=NOW), out / pf.MANIFEST_NAME)
    assert verify(out / "seed0", snap).name == "preflight_manifest.1.json"


# ── run_experiment CLI ────────────────────────────────────────────────────────

def test_cli_refuses_before_starting_any_server(tmp_path, snap, monkeypatch):
    out = tmp_path / "out"
    preflight(out, snap)
    monkeypatch.setattr(rx, "run", lambda *a, **k: pytest.fail("不符時不可開始執行"))
    with pytest.raises(SystemExit) as ei:
        rx.main(run_argv(out / "seed0", snap, "--fault-rate", "0.5", "--require-preflight"))
    assert "拒絕執行" in str(ei.value.code) and "fault_rate" in str(ei.value.code)
    with pytest.raises(SystemExit) as ei:
        rx.main(run_argv(tmp_path / "bare", snap, "--require-preflight"))
    assert "找不到預檢 manifest" in str(ei.value.code)
    assert not (out / "seed0").exists() and not (tmp_path / "bare").exists()


def test_without_flag_behaviour_is_unchanged(tmp_path, snap, monkeypatch, capsys):
    """未加旗標：沒有 manifest、甚至有不相符的 manifest，都照原本方式執行，也不呼叫預檢。"""
    monkeypatch.setattr(pf, "verify_run", lambda *a, **k: pytest.fail("未加旗標時不可檢查預檢"))
    out = tmp_path / "out"
    preflight(out, snap, fault_rate=0.9)                              # 刻意不符
    for target in (tmp_path / "bare", out / "seed0"):
        rx.main(run_argv(target, snap))
        recs = rx.latest_by_trial(rx.read_results(target / rx.RESULTS))
        assert [r["status"] for r in recs.values()] == ["done"]
    assert "預檢" not in capsys.readouterr().out
    assert rx.main.__defaults__ == (None,)                            # 函式介面不變


def test_end_to_end_preflight_run_audit(tmp_path, snap, capsys):
    out = tmp_path / "formal"
    assert pf.main(["--out", str(out), "--seeds", "0,1", "--reps", "1", "--fault-rate", "0.5",
                    "--tasks", "D1", "--zones", "canteen", "--snapshot", str(snap)]) == 0
    assert ra.main(["--out", str(out)]) == ra.EXIT_INCOMPLETE         # 還沒跑：全部缺漏
    for seed in (0, 1):
        rx.main(["run", "--snapshot", str(snap), "--out", str(out / f"seed{seed}"), "--tasks", "D1",
                 "--zones", "canteen", "--reps", "1", "--seed", str(seed), "--fault-rate", "0.5",
                 "--no-summary", "--require-preflight"])
    printed = capsys.readouterr().out
    assert printed.count("預檢 manifest 相符") == 2
    assert ra.main(["--out", str(out)]) == ra.EXIT_COMPLETE
    assert "完整" in capsys.readouterr().out
