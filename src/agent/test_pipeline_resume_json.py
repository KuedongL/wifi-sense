# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

formal_pipeline --resume --json 整合驗收（草稿，待組員確認）：
真的以腳本方式跑小矩陣 rule_baseline × D1/D4 × canteen × seed 0 × 2 回合（合成快照、故障率 0）：
1. formal_pipeline --json 實際執行；
2. 相同設定加 --resume --json 重跑：嚴格 JSON、草稿／警語、回合數不重複增加（results.jsonl 行數、稽核計數不變，
   stderr 顯示「本次執行 0」）、manifest／audit／report 以 .1 新檔寫出（不覆寫第一次的檔）、JSON 裡的路徑與實際檔案一致，
   results／summary 仍是同一份；result_audit --json 讀到的最新 manifest 與 resume JSON 相同；
3. 設定不符（--reps 3）的 --resume：照現況以預檢結束代碼 10 拒絕，stdout 附錯誤 JSON，不寫任何檔；
   不加 --json 時結束代碼同樣是 10、stdout 不含 JSON（記錄現行慣例，不改）。
4. 不加 --json 的 --resume：結束代碼與寫出的檔案和 --json 版相同（預設行為不變）。
四種情況都不附可否重試欄位。只加驗收，不改任何 CLI 行為；不呼叫 LLM。合成數字不可當研究結果。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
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

REPS = 2
EXPECTED_TRIALS = 2 * REPS          # D1、D4 × 2 回合 × 1 區域 × 1 seed，rule_baseline 只有一個代理
RESUME_NOTE = "續跑模式"


def strict(text: str) -> dict:
    return json.loads(text, parse_constant=lambda c: pytest.fail(f"非嚴格 JSON：{c}"))


def no_retry_field(doc) -> bool:
    # 「retried」是稽核的重跑次數計數，不是可否重試判斷
    if isinstance(doc, dict):
        return all(not any(w in k.lower() for w in ("retryable", "can_retry", "可否重試", "可重試"))
                   and no_retry_field(v) for k, v in doc.items())
    if isinstance(doc, list):
        return all(no_retry_field(v) for v in doc)
    return True


def digest(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def lines(path: Path) -> int:
    return sum(1 for l in path.read_text(encoding="utf-8").splitlines() if l.strip())


def pipeline(out: Path, snap: Path, *extra: str, reps: int = REPS) -> subprocess.CompletedProcess:
    argv = ["--out", str(out), "--snapshot", str(snap), "--seeds", "0", "--reps", str(reps), "--fault-rate", "0",
            "--agents", "rule_baseline", "--tasks", "D1,D4", "--zones", "canteen", *extra]
    return subprocess.run([sys.executable, str(HERE / "formal_pipeline.py"), *argv], capture_output=True, text=True,
                          encoding="utf-8", timeout=600)


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    base = tmp_path_factory.mktemp("pipeline_resume_json")
    snap = base / "snap"
    build_snapshot.build(snap, days=2)
    out, out_text = base / "json", base / "text"
    r = {"first": pipeline(out, snap, "--json")}
    assert r["first"].returncode == 0, r["first"].stderr
    r["first_files"] = digest(out)
    r["resume"] = pipeline(out, snap, "--resume", "--json")
    r["resume_files"] = digest(out)
    r["mismatch"] = pipeline(out, snap, "--resume", "--json", reps=REPS + 1)
    r["mismatch_files"] = digest(out)
    r["mismatch_text"] = pipeline(out, snap, "--resume", reps=REPS + 1)
    r["mismatch_text_files"] = digest(out)
    r["audit"] = subprocess.run([sys.executable, str(HERE / "result_audit.py"), "--out", str(out), "--json"],
                                capture_output=True, text=True, encoding="utf-8", timeout=600)
    r["text_first"] = pipeline(out_text, snap)
    r["text_resume"] = pipeline(out_text, snap, "--resume")
    return {**r, "out": out, "out_text": out_text}


# ── 相同設定續跑 ──────────────────────────────────────────────────────────────

def test_resume_json_is_strict_draft_and_ok(runs):
    p = runs["resume"]
    assert p.returncode == 0, p.stderr
    doc = strict(p.stdout)
    assert doc["schema"] == fp.RUN_SCHEMA and doc["draft"] is True and doc["dry_run"] is False
    assert "不可當研究結果" in doc["warning"] and doc["synthetic_note"] == "合成數字不可當研究結果"
    assert doc["ok"] is True and doc["exit_code"] == 0 and doc["failed_step"] is None and doc["errors"] == []
    assert doc["effective_config"]["resume"] is True
    assert [s["status"] for s in doc["steps"]] == ["ok"] * 4
    assert any(w.startswith(RESUME_NOTE) for w in doc["warnings"])          # 續跑提示收進 warnings
    assert no_retry_field(doc)


def test_resume_does_not_add_trials(runs):
    first, resume = strict(runs["first"].stdout), strict(runs["resume"].stdout)
    results = runs["out"] / "seed0" / "results.jsonl"
    assert lines(results) == EXPECTED_TRIALS
    for doc in (first, resume):
        assert doc["manifest"]["total_trials"] == EXPECTED_TRIALS
        assert doc["audit"]["complete"] is True
        assert doc["audit"]["counts"]["expected"] == doc["audit"]["counts"]["done"] == EXPECTED_TRIALS
        assert doc["audit"]["counts"]["records"] == EXPECTED_TRIALS and doc["audit"]["counts"]["duplicates"] == 0
    assert resume["audit"]["counts"] == first["audit"]["counts"]
    assert resume["manifest"]["config_fingerprint"] == first["manifest"]["config_fingerprint"]
    assert f"已完成 {EXPECTED_TRIALS}，本次執行 0" in runs["resume"].stderr
    summary = json.loads((runs["out"] / "seed0" / "summary.json").read_text(encoding="utf-8"))
    assert len(summary["trials"]) == EXPECTED_TRIALS


def test_resume_keeps_first_run_files(runs):
    """第一次的 manifest／audit／report 不被覆寫；結果檔、資料庫與日誌也不被重寫。"""
    first, after = runs["first_files"], runs["resume_files"]
    assert all(after[k] == v for k, v in first.items())
    new = sorted(set(after) - set(first))
    assert new == sorted(["preflight_manifest.1.json", "audit.1.json", "audit_summary.1.txt", "report.1.md"])


def test_resume_json_paths_match_files(runs):
    out = runs["out"]
    doc = strict(runs["resume"].stdout)
    expect = {"manifest": out / "preflight_manifest.1.json", "audit_json": out / "audit.1.json",
              "audit_summary": out / "audit_summary.1.txt", "report": out / "report.1.md",
              "results_seed0": out / "seed0" / "results.jsonl"}
    assert {k: Path(v) for k, v in doc["outputs"].items()} == expect
    assert all(p.exists() for p in expect.values())
    assert Path(doc["manifest"]["path"]) == expect["manifest"] and Path(doc["report"]) == expect["report"]
    assert Path(doc["audit"]["path"]) == expect["audit_json"]
    assert Path(doc["audit"]["summary"]) == expect["audit_summary"]
    manifest = json.loads(expect["manifest"].read_text(encoding="utf-8"))
    assert manifest["config_fingerprint"] == doc["manifest"]["config_fingerprint"]
    assert manifest["plan"]["total_trials"] == doc["manifest"]["total_trials"]
    assert manifest["config"]["resume"] is True
    audit = json.loads(expect["audit_json"].read_text(encoding="utf-8"))
    assert audit["counts"] == doc["audit"]["counts"] and audit["complete"] == doc["audit"]["complete"]
    assert Path(audit["manifest"]) == expect["manifest"]                     # 稽核用的是這次續跑的 manifest
    first = strict(runs["first"].stdout)
    assert first["outputs"]["results_seed0"] == doc["outputs"]["results_seed0"]   # results／summary 是同一份


def test_result_audit_sees_latest_resume_manifest(runs):
    p = runs["audit"]
    assert p.returncode == 0, p.stderr
    au, doc = strict(p.stdout), strict(runs["resume"].stdout)
    assert au["schema"] == ra.SUMMARY_SCHEMA and au["complete"] is True and no_retry_field(au)
    assert Path(au["manifest"]) == Path(doc["manifest"]["path"])
    assert pf.latest_manifest(runs["out"])[0] == Path(doc["manifest"]["path"])
    assert au["config_fingerprint"] == doc["manifest"]["config_fingerprint"]
    assert au["counts"]["planned"] == au["counts"]["done"] == EXPECTED_TRIALS


# ── 設定不符的續跑：照現況以 10 拒絕 ──────────────────────────────────────────

def test_mismatch_resume_rejected_with_error_json(runs):
    p = runs["mismatch"]
    assert p.returncode == fp.EXIT_PREFLIGHT == 10
    doc = strict(p.stdout)
    assert doc["schema"] == fp.RUN_SCHEMA and doc["draft"] is True and "不可當研究結果" in doc["warning"]
    assert doc["ok"] is False and doc["exit_code"] == 10 and doc["failed_step"] == "預檢"
    assert any("config_fingerprint 不符" in e for e in doc["errors"])
    assert doc["steps"][0] == {"name": "預檢", "status": "failed", "exit_code": 10}
    assert all(s["status"] == "not_run" and s["exit_code"] is None for s in doc["steps"][1:])
    assert doc["manifest"] is None and doc["audit"] is None and doc["report"] is None and doc["outputs"] == {}
    assert no_retry_field(doc)
    assert runs["mismatch_files"] == runs["resume_files"]                    # 拒絕時不寫任何檔


def test_mismatch_resume_default_output_unchanged(runs):
    p = runs["mismatch_text"]
    assert p.returncode == 10 and "{" not in p.stdout
    assert p.stdout.startswith("[1/4 預檢]") and "config_fingerprint 不符" in p.stderr
    assert runs["mismatch_text_files"] == runs["resume_files"]


# ── 不加 --json 的續跑：預設行為不變 ─────────────────────────────────────────

def test_default_resume_matches_json_resume(runs):
    for key in ("text_first", "text_resume"):
        p = runs[key]
        assert p.returncode == 0 and p.stderr == "", p.stderr
        assert p.stdout.startswith("[1/4 預檢]") and p.stdout.rstrip().endswith(f"完成。⚠️ {fp.WARNING}")
        assert "{\n" not in p.stdout
    assert f"已完成 {EXPECTED_TRIALS}，本次執行 0" in runs["text_resume"].stdout
    assert sorted(digest(runs["out_text"])) == sorted(runs["resume_files"])
