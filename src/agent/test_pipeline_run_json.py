# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 formal_pipeline 實際執行（非 dry-run）的 opt-in --json（草稿，待組員確認）：
- 不給 --json：stdout、寫出的檔案與結束代碼不變。
- --json：照常跑完預檢→執行→稽核→報告、檔案照寫；進度改印 stderr；stdout 只有一份嚴格 JSON（formal_pipeline.run/1），
  含各步驟結束代碼、輸出目錄、manifest／report 路徑、稽核完整性、config_source（有 --config 時）。
- 失敗路徑（預檢 10、執行 20、稽核不完整 30、報告 40、未攔截例外 1、用法錯誤 4）：結束代碼不變，stdout 附錯誤 JSON。
- 不附「可否重試」欄位；--dry-run --json 不變（仍是 plan/1）。
真的啟動 dt-api 伺服器跑 canteen × D1/D4 × seed 0 × 1 回合。不呼叫 LLM。合成數字不可當研究結果。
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
import formal_pipeline as fp  # noqa: E402

KEYS = ["schema", "draft", "warning", "synthetic_note", "dry_run", "ok", "exit_code", "failed_step", "errors",
        "warnings", "out_dir", "config_source", "effective_config", "config_sources", "steps", "manifest", "audit",
        "report", "outputs"]


def strict(text: str) -> dict:
    return json.loads(text, parse_constant=lambda c: pytest.fail(f"非嚴格 JSON：{c}"))


def files(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def args(out: Path, snap: Path, *extra) -> list[str]:
    return ["--out", str(out), "--snapshot", str(snap), "--seeds", "0", "--reps", "1", "--fault-rate", "0",
            "--zones", "canteen", *extra]


def call(capsys, argv) -> tuple[int, dict, str]:
    code = fp.main(argv)
    captured = capsys.readouterr()
    return code, strict(captured.out), captured.err


def no_retry_field(doc) -> bool:
    if isinstance(doc, dict):
        return all("retryable" not in k and "can_retry" not in k and no_retry_field(v) for k, v in doc.items())
    if isinstance(doc, list):
        return all(no_retry_field(v) for v in doc)
    return True


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_pipeline_run_json")
    build_snapshot.build(d, days=2)
    return d


@pytest.fixture(scope="module")
def runs(tmp_path_factory, snap):
    base = tmp_path_factory.mktemp("pipeline_run_json")
    script = [sys.executable, str(HERE / "formal_pipeline.py")]
    text = subprocess.run(script + args(base / "text", snap), capture_output=True, text=True, encoding="utf-8",
                          timeout=600)
    js = subprocess.run(script + args(base / "json", snap, "--json"), capture_output=True, text=True,
                        encoding="utf-8", timeout=600)
    return {"text": text, "json": js, "out_text": base / "text", "out_json": base / "json"}


# ── 成功 ──────────────────────────────────────────────────────────────────────

def test_run_json_content(runs):
    r = runs["json"]
    assert r.returncode == 0
    doc = strict(r.stdout)                                                    # stdout 只有一份 JSON
    out = runs["out_json"]
    assert list(doc) == KEYS and doc["schema"] == fp.RUN_SCHEMA and doc["draft"] is True
    assert "不可當研究結果" in doc["warning"] and doc["synthetic_note"] == "合成數字不可當研究結果"
    assert doc["dry_run"] is False and doc["ok"] is True and doc["exit_code"] == 0
    assert doc["failed_step"] is None and doc["errors"] == [] and doc["out_dir"] == str(out)
    assert [(s["name"], s["status"], s["exit_code"]) for s in doc["steps"]] == \
        [("預檢", "ok", 0), ("執行", "ok", 0), ("稽核", "ok", 0), ("報告", "ok", 0)]
    manifest = json.loads((out / "preflight_manifest.json").read_text(encoding="utf-8"))
    assert doc["manifest"] == {"path": str(out / "preflight_manifest.json"),
                               "config_fingerprint": manifest["config_fingerprint"],
                               "total_trials": manifest["plan"]["total_trials"]}
    audit = json.loads((out / fp.AUDIT_JSON).read_text(encoding="utf-8"))
    assert doc["audit"]["complete"] is True and doc["audit"]["counts"] == audit["counts"]
    assert doc["report"] == str(out / fp.REPORT_NAME) and Path(doc["report"]).exists()
    assert doc["outputs"]["results_seed0"] == str(out / "seed0" / "results.jsonl")
    assert doc["config_source"] is None and no_retry_field(doc)
    assert "[1/4 預檢]" in r.stderr and "完成。" in r.stderr                  # 進度改印 stderr


def test_run_json_same_files_as_default(runs):
    assert files(runs["out_text"]) == files(runs["out_json"])


def test_default_output_unchanged(runs):
    r = runs["text"]
    assert r.returncode == 0 and r.stderr == ""
    assert r.stdout.startswith("[1/4 預檢]") and r.stdout.rstrip().endswith(f"完成。⚠️ {fp.WARNING}")
    assert "{\n" not in r.stdout


def test_run_json_with_config(tmp_path, snap, capsys):
    cfg = tmp_path / "c.json"
    cfg.write_text(json.dumps({"out": str(tmp_path / "out"), "snapshot": str(snap), "seeds": [0], "reps": 1,
                               "fault_rate": 0, "zones": ["canteen"], "no_breakdown": True}), encoding="utf-8")
    code, doc, _ = call(capsys, ["--config", str(cfg), "--json"])
    assert code == 0 and doc["config_source"]["sha256"] == hashlib.sha256(cfg.read_bytes()).hexdigest()
    assert doc["config_sources"]["no_breakdown"] == "設定檔"
    manifest = json.loads((tmp_path / "out" / "preflight_manifest.json").read_text(encoding="utf-8"))
    assert manifest["config_source"]["sha256"] == doc["config_source"]["sha256"]


def test_breakdown_csv_step(tmp_path, snap, capsys):
    code, doc, _ = call(capsys, args(tmp_path / "out", snap, "--breakdown-csv", "--json"))
    assert code == 0 and doc["steps"][-1] == {"name": "CSV 匯出", "status": "ok", "exit_code": 0}
    assert doc["outputs"]["breakdown_csv"] == str(tmp_path / "out" / fp.BREAKDOWN_CSV)


# ── 失敗路徑 ──────────────────────────────────────────────────────────────────

def _assert_failed(doc, code, step):
    assert doc["ok"] is False and doc["exit_code"] == code and doc["failed_step"] == step and doc["errors"]
    names = [s["name"] for s in doc["steps"]]
    i = names.index(step)
    assert all(s["status"] == "ok" for s in doc["steps"][:i])
    assert doc["steps"][i] == {"name": step, "status": "failed", "exit_code": code}
    assert all(s["status"] == "not_run" and s["exit_code"] is None for s in doc["steps"][i + 1:])
    assert no_retry_field(doc)


def test_preflight_failure_10(tmp_path, snap, capsys):
    argv = args(tmp_path / "out", snap) + ["--fault-rate", "3"]
    assert fp.main(argv) == fp.EXIT_PREFLIGHT
    plain = capsys.readouterr()
    code, doc, err = call(capsys, argv + ["--json"])
    assert code == fp.EXIT_PREFLIGHT and err == plain.out + plain.err         # 原本 stdout 的進度改到 stderr，其餘相同
    _assert_failed(doc, 10, "預檢")
    assert doc["manifest"] is None and doc["audit"] is None and not (tmp_path / "out").exists()


def test_existing_results_without_resume_10(runs, snap, capsys):
    code, doc, _ = call(capsys, args(runs["out_json"], snap, "--json"))
    assert code == 10
    _assert_failed(doc, 10, "預檢")


def test_run_step_failure_20(tmp_path, snap, capsys, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("模擬執行失敗")
    monkeypatch.setattr(fp.rx, "run", boom)
    code, doc, _ = call(capsys, args(tmp_path / "out", snap, "--json"))
    assert code == fp.EXIT_RUN
    _assert_failed(doc, 20, "執行")
    assert "模擬執行失敗" in doc["errors"][0] and doc["manifest"]["path"]       # manifest 已寫出


def test_audit_incomplete_30(tmp_path, snap, capsys, monkeypatch):
    orig = fp.ra.audit

    def incomplete(*a, **k):
        res = orig(*a, **k)
        res["complete"] = False
        res["counts"]["missing"] = 1
        return res
    monkeypatch.setattr(fp.ra, "audit", incomplete)
    code, doc, _ = call(capsys, args(tmp_path / "out", snap, "--json"))
    assert code == fp.EXIT_AUDIT_INCOMPLETE
    _assert_failed(doc, 30, "稽核")
    assert doc["audit"]["complete"] is False and doc["report"] is None


def test_report_failure_40(tmp_path, snap, capsys, monkeypatch):
    def boom(*a, **k):
        raise ValueError("模擬報告失敗")
    monkeypatch.setattr(fp, "build_report", boom)
    code, doc, _ = call(capsys, args(tmp_path / "out", snap, "--json"))
    assert code == fp.EXIT_REPORT
    _assert_failed(doc, 40, "報告")
    assert doc["audit"]["complete"] is True and doc["report"] is None


def test_uncaught_exception_exit_1(tmp_path, snap, capsys, monkeypatch):
    def boom(*a, **k):
        raise OSError("模擬未攔截例外")
    monkeypatch.setattr(fp, "pipeline", boom)
    code, doc, err = call(capsys, args(tmp_path / "out", snap, "--json"))
    assert code == 1 and doc["schema"] == fp.RUN_SCHEMA and doc["exit_code"] == 1
    assert "模擬未攔截例外" in doc["error"] and "Traceback" in err


def test_argparse_error_exit_4(tmp_path, snap, capsys):
    with pytest.raises(SystemExit) as e:
        fp.main(["--out", str(tmp_path / "o"), "--snapshot", str(snap), "--seeds", "x", "--reps", "1",
                 "--fault-rate", "0", "--json"])
    doc = strict(capsys.readouterr().out)
    assert e.value.code == fp.EXIT_USAGE and doc["exit_code"] == 4 and "--seeds" in doc["error"]


def test_dry_run_json_unchanged(tmp_path, snap, capsys):
    code, doc, _ = call(capsys, args(tmp_path / "out", snap, "--dry-run", "--json"))
    assert code == 0 and doc["schema"] == fp.PLAN_SCHEMA and doc["dry_run"] is True
    assert not (tmp_path / "out").exists()
