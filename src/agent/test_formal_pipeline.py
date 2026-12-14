# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 formal_pipeline（草稿）：dry-run 不產檔、小矩陣端到端（真的啟動伺服器）、續跑不覆寫、
稽核不完整停在稽核、指紋不符拒絕（預檢與執行兩處）、用法與 LLM 預留、各步結束代碼。
⚠️ 合成資料只驗證程式流通，這裡的任何結果都不是研究結果。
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
import result_audit as ra  # noqa: E402
import run_experiment as rx  # noqa: E402


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_pipeline")
    build_snapshot.build(d, days=2)
    return d


def argv(out: Path, snap: Path, *extra) -> list[str]:
    return ["--out", str(out), "--snapshot", str(snap), "--seeds", "0,1", "--reps", "1",
            "--fault-rate", "0.5", "--tasks", "D1", "--zones", "canteen", *extra]


def files(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()) if root.exists() else []


# ── dry-run ───────────────────────────────────────────────────────────────────

def test_dry_run_prints_plan_and_writes_nothing(tmp_path, snap, capsys):
    out = tmp_path / "out"
    before = files(tmp_path)
    assert fp.main(argv(out, snap, "--dry-run")) == fp.EXIT_OK
    printed = capsys.readouterr().out
    assert "不可當研究結果" in printed and "共 2 回合" in printed and "seed1：1 回合" in printed
    assert "沒有產生任何檔案" in printed
    assert not out.exists() and files(tmp_path) == before


def test_dry_run_still_validates(tmp_path, snap, capsys):
    assert fp.main(argv(tmp_path / "out", snap, "--dry-run", "--tasks", "D2")) == fp.EXIT_PREFLIGHT
    err = capsys.readouterr().err
    assert "停在「預檢」" in err and "尚無定義" in err
    assert not (tmp_path / "out").exists()


# ── 端到端 ────────────────────────────────────────────────────────────────────

def test_end_to_end_small_matrix_then_resume(tmp_path, snap, capsys):
    out = tmp_path / "formal"
    assert fp.main(argv(out, snap)) == fp.EXIT_OK
    printed = capsys.readouterr().out
    for tag in ("[1/4 預檢]", "[2/4 執行]", "[3/4 稽核]", "[4/4 報告]", "完成。"):
        assert tag in printed
    assert {"preflight_manifest.json", "seed0/results.jsonl", "seed1/results.jsonl", "seed0/summary.json",
            "audit.json", "audit_summary.txt", "report.md"} <= set(files(out))
    audit = json.loads((out / "audit.json").read_text(encoding="utf-8"))
    assert audit["complete"] and audit["counts"]["done"] == 2
    assert "完整" in (out / "audit_summary.txt").read_text(encoding="utf-8")
    report = (out / "report.md").read_text(encoding="utf-8")
    assert report.startswith("# 正式實驗流水線報告（草稿）") and "不可當研究結果" in report
    assert "| A0 | D1 | 2／2 |" in report
    m = json.loads((out / "preflight_manifest.json").read_text(encoding="utf-8"))
    assert m["config_fingerprint"] in report

    # 再跑一次：沒有 --resume 會被預檢拒絕，且什麼都不改
    snapshot_before = {f: (out / f).read_bytes() for f in files(out)}
    assert fp.main(argv(out, snap)) == fp.EXIT_PREFLIGHT
    assert "拒絕覆蓋" in capsys.readouterr().err
    assert {f: (out / f).read_bytes() for f in files(out)} == snapshot_before

    # --resume：跳過已完成回合，新檔另存 .1，舊檔不變
    assert fp.main(argv(out, snap, "--resume")) == fp.EXIT_OK
    assert "已完成 1，本次執行 0" in capsys.readouterr().out
    after = set(files(out))
    assert {"preflight_manifest.1.json", "audit.1.json", "audit_summary.1.txt", "report.1.md"} <= after
    for f, data in snapshot_before.items():
        if not f.endswith(("results.jsonl", "summary.json")):   # summarize 會重寫各 seed 的 summary.json
            assert (out / f).read_bytes() == data, f
    assert (out / "seed0" / rx.RESULTS).read_bytes() == snapshot_before["seed0/results.jsonl"]


# ── 稽核不完整 ────────────────────────────────────────────────────────────────

def test_incomplete_audit_stops_before_report(tmp_path, snap, monkeypatch, capsys):
    """執行步驟只寫 infra_error（模擬伺服器起不來），稽核判不完整，報告不產生。"""
    def fake_run(cfg, trials, out_dir, log=print):
        out_dir.mkdir(parents=True, exist_ok=True)
        for t in trials:
            rx.append_result(out_dir / rx.RESULTS, {
                "schema": 1, "config_id": cfg.config_id(), "trial_id": t.trial_id, "agent": t.agent,
                "task": t.task, "zone": t.zone, "rep": t.rep, "seed": cfg.seed, "fault_rate": cfg.fault_rate,
                "faults": list(cfg.faults), "status": "infra_error", "error": "模擬",
                "seconds": {"server_start": None, "agent": None, "total": 0.1}})
        return {"done": 0, "infra_error": len(trials), "skipped": 0}
    monkeypatch.setattr(rx, "run", fake_run)
    out = tmp_path / "out"
    assert fp.main(argv(out, snap)) == fp.EXIT_AUDIT_INCOMPLETE
    err = capsys.readouterr().err
    assert "停在「稽核」" in err and "缺漏 2 項" in err and "--resume" in err
    assert (out / "audit_summary.txt").exists() and not (out / "report.md").exists()


def test_audit_file_error_has_its_own_code(tmp_path, snap, monkeypatch):
    monkeypatch.setattr(rx, "run", lambda *a, **k: {"done": 0, "infra_error": 0, "skipped": 0})
    def broken(*a, **k):
        raise ra.AuditFileError("模擬 manifest 讀不到")
    monkeypatch.setattr(ra, "audit", broken)
    r = fp.pipeline(pf.PreflightConfig(out_dir=tmp_path / "o", seeds=(0,), reps=1, fault_rate=0.0,
                                       tasks=("D1",), zones=("canteen",), snapshot=snap), log=lambda m: None)
    assert (r.code, r.step) == (fp.EXIT_AUDIT_FILE, "稽核") and "讀不到" in r.reasons[0]


# ── 指紋不符 ──────────────────────────────────────────────────────────────────

def test_resume_with_different_config_is_refused_at_preflight(tmp_path, snap, monkeypatch, capsys):
    monkeypatch.setattr(rx, "run", lambda *a, **k: pytest.fail("預檢失敗時不可執行"))
    out = tmp_path / "out"
    c = pf.PreflightConfig(out_dir=out, seeds=(0, 1), reps=1, fault_rate=0.5, tasks=("D1",),
                           zones=("canteen",), snapshot=snap)
    pf.write_manifest(pf.build_manifest(c), out / pf.MANIFEST_NAME)
    assert fp.main(argv(out, snap, "--resume", "--fault-rate", "0.3")) == fp.EXIT_PREFLIGHT
    assert "config_fingerprint 不符" in capsys.readouterr().err


def test_manifest_mismatch_is_refused_at_run_step(tmp_path, snap, monkeypatch, capsys):
    """manifest 寫出後被改動（指紋不符）：執行步驟的比對要拒絕，且不啟動任何回合。"""
    real_write = pf.write_manifest
    def tampered(manifest, path):
        return real_write({**manifest, "config_fingerprint": "0" * 16}, path)
    monkeypatch.setattr(pf, "write_manifest", tampered)
    monkeypatch.setattr(rx, "run", lambda *a, **k: pytest.fail("指紋不符時不可執行"))
    out = tmp_path / "out"
    assert fp.main(argv(out, snap)) == fp.EXIT_RUN
    err = capsys.readouterr().err
    assert "停在「執行」" in err and "seed0 與預檢 manifest 不符" in err and "config_fingerprint 不符" in err
    assert not (out / "seed0").exists() and not (out / "report.md").exists()


def test_run_step_exception_has_its_own_code(tmp_path, snap, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("模擬磁碟滿")
    monkeypatch.setattr(rx, "run", boom)
    r = fp.pipeline(pf.PreflightConfig(out_dir=tmp_path / "o", seeds=(3,), reps=1, fault_rate=0.0,
                                       tasks=("D1",), zones=("canteen",), snapshot=snap), log=lambda m: None)
    assert (r.code, r.step) == (fp.EXIT_RUN, "執行") and "seed3" in r.reasons[0] and "磁碟滿" in r.reasons[0]
    assert "manifest" in r.outputs                                    # 預檢已完成的產出仍回報


def test_report_step_failure_has_its_own_code(tmp_path, snap, monkeypatch):
    monkeypatch.setattr(rx, "run", lambda *a, **k: {"done": 0, "infra_error": 0, "skipped": 0})
    monkeypatch.setattr(ra, "audit", lambda *a, **k: {"complete": True, "counts": {}})
    monkeypatch.setattr(fp.ra, "format_summary", lambda r: "ok")
    def boom(*a, **k):
        raise KeyError("trials")
    monkeypatch.setattr(rx, "summarize", boom)
    r = fp.pipeline(pf.PreflightConfig(out_dir=tmp_path / "o", seeds=(0,), reps=1, fault_rate=0.0,
                                       tasks=("D1",), zones=("canteen",), snapshot=snap), log=lambda m: None)
    assert (r.code, r.step) == (fp.EXIT_REPORT, "報告")


# ── 用法、LLM 預留、快照 ──────────────────────────────────────────────────────

def test_usage_errors_exit_4(tmp_path, snap, capsys):
    for bad in ([], ["--out", "x"], argv(tmp_path / "o", snap, "--bogus"),
                ["--out", "x", "--snapshot", str(snap), "--seeds", "a", "--reps", "1", "--fault-rate", "0"]):
        with pytest.raises(SystemExit) as ei:
            fp.main(bad)
        assert ei.value.code == fp.EXIT_USAGE
    assert "用法錯誤" in capsys.readouterr().err


def test_llm_agent_is_reserved_not_implemented(tmp_path, snap, capsys):
    assert fp.main(argv(tmp_path / "o", snap, "--agents", "llm")) == fp.EXIT_PREFLIGHT
    assert "預留給 LLM" in capsys.readouterr().err
    assert "llm" not in rx.AGENTS and fp.llm_agent not in rx.AGENTS.values()
    with pytest.raises(NotImplementedError):
        fp.llm_agent(None, "D1", "canteen", {})


def test_missing_snapshot_is_a_preflight_error(tmp_path, capsys):
    assert fp.main(argv(tmp_path / "o", tmp_path / "nosnap")) == fp.EXIT_PREFLIGHT
    assert "快照目錄不完整" in capsys.readouterr().err
    assert not (tmp_path / "o").exists()


def test_write_new_never_overwrites(tmp_path):
    a = fp.write_new(tmp_path / "r.md", "1")
    b = fp.write_new(tmp_path / "r.md", "2")
    c = fp.write_new(tmp_path / "r.md", "3")
    assert [p.name for p in (a, b, c)] == ["r.md", "r.1.md", "r.2.md"] and a.read_text() == "1"
