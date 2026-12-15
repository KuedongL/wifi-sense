# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

跨 CLI --json 成功輸出共同欄位一致性驗收（草稿，待組員確認）：
對支援 opt-in --json、且成功路徑不必真的跑回合的 CLI，用最小合成輸入（合成快照、手寫 results／summary／status），
以腳本方式各跑「預設 → --json → 預設」三次，驗證：
- 結束代碼都是 0；
- --json 的 stdout 只有一份嚴格 JSON，共同欄位 schema（str，以模組名開頭）、draft（True）、
  warning（str，含「草稿」與「不可當研究結果」）型別一致；有 exit_code 的是 int 0、有 ok 的是 True、
  有 synthetic_note 的是「合成數字不可當研究結果」、有 error／errors 的是 null／空清單；不含可否重試欄位；
- 預設輸出（不加 --json）不是這份 JSON 摘要，且跑過 --json 之後再跑預設，stdout 與第一次完全相同；
  兩種模式寫出的檔案相同（多數 CLI 不寫檔；experiment_preflight 兩種模式都寫 manifest）。
共同欄位的現況差異只記錄、不改輸出（見 OPTIONAL_FIELDS 註解，待組員確認是否統一）。
不涵蓋：smoke_matrix、run_experiment run／summarize 的成功路徑要真的跑回合（啟動 dt-api），
已由 test_run_smoke_json_success.py（共同欄位）、test_smoke_matrix_json.py、test_run_experiment_json.py、
test_cross_cli_json.py 驗收。
不呼叫 LLM。合成數字不可當研究結果。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "dt-api"))

import build_snapshot  # noqa: E402
import test_result_audit as ta  # noqa: E402
import test_result_stats_cli as ts  # noqa: E402
import test_rule_baseline_cli as tr  # noqa: E402

SYNTHETIC_NOTE = "合成數字不可當研究結果"

# 共同欄位現況（成功時）：名稱 → 這幾個欄位有沒有出現。
#   exit_code：result_stats、result_breakdown、experiment_design 成功時沒有（錯誤 JSON 才有）。
#   synthetic_note：result_audit、result_stats、result_breakdown 沒有（warning 已含「不可當研究結果」）。
#   ok：只有 formal_pipeline、run_experiment、experiment_preflight 有；result_audit 用 complete 表示完整與否。
#   以上不一致只記錄，不擅自補欄位或改輸出。
OPTIONAL_FIELDS = {
    "formal_pipeline.dry_run": {"exit_code": True, "synthetic_note": True, "ok": True},
    "result_audit": {"exit_code": True, "synthetic_note": False, "ok": False},
    "result_stats": {"exit_code": False, "synthetic_note": False, "ok": False},
    "result_breakdown": {"exit_code": False, "synthetic_note": False, "ok": False},
    "run_experiment.stats": {"exit_code": True, "synthetic_note": True, "ok": True},
    "experiment_design": {"exit_code": False, "synthetic_note": True, "ok": False},
    "experiment_preflight": {"exit_code": True, "synthetic_note": True, "ok": True},
    "rule_baseline": {"exit_code": True, "synthetic_note": True, "ok": False},
}
# 現況：rule_baseline 的預設輸出（--format json）本身就是 JSON（完整結果，沒有 schema 欄位），與 --json 摘要不同。
DEFAULT_IS_JSON = {"rule_baseline"}


def strict(text: str) -> dict:
    return json.loads(text, parse_constant=lambda c: pytest.fail(f"非嚴格 JSON：{c}"))


def no_retry_field(doc) -> bool:
    if isinstance(doc, dict):
        return all(not any(w in k.lower() for w in ("retryable", "can_retry", "可否重試", "可重試"))
                   and no_retry_field(v) for k, v in doc.items())
    if isinstance(doc, list):
        return all(no_retry_field(v) for v in doc)
    return True


def tree(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*")) if root.exists() else []


@pytest.fixture(scope="module")
def inputs(tmp_path_factory):
    base = tmp_path_factory.mktemp("cli_json_success")
    snap = base / "snap"
    build_snapshot.build(snap, days=2)
    aud = base / "aud"                                                       # 合成的 manifest＋results（完整）
    ta.make_plan(aud)
    for s in ta.SEEDS:
        ta.write(aud, s, [ta.record(t, s) for t in ta.all_trials()])
    trials = {"trials": [ts.row(), ts.row(success=False, rep=1), ts.row(task="D4", rep=2)]}
    runs = base / "runs"
    ts.write(runs / "seed0" / "summary.json", trials)
    ts.write(runs / "summary.json", trials)                                  # run_experiment stats 讀 <out>/summary.json
    status = tr.write(base / "status.json", tr.st())
    return {"base": base, "snap": snap, "aud": aud, "runs": runs, "status": status}


def cases(i: dict) -> dict[str, tuple[list[str], Path | None]]:
    """名稱 → (argv，可能寫檔的目錄；{OUT} 會換成每次執行各自的目錄)。"""
    return {
        "formal_pipeline.dry_run": (["formal_pipeline.py", "--out", "{OUT}", "--snapshot", str(i["snap"]),
                                     "--seeds", "0", "--reps", "1", "--fault-rate", "0", "--zones", "canteen",
                                     "--dry-run"], "{OUT}"),
        "result_audit": (["result_audit.py", "--out", str(i["aud"])], None),
        "result_stats": (["result_stats.py", "--inputs", str(i["runs"] / "seed0")], None),
        "result_breakdown": (["result_breakdown.py", "--inputs", str(i["runs"] / "seed0")], None),
        "run_experiment.stats": (["run_experiment.py", "stats", "--out", str(i["runs"])], None),
        "experiment_design": (["experiment_design.py", "--target-half-width", "0.1", "--seconds-per-trial", "3"],
                              None),
        "experiment_preflight": (["experiment_preflight.py", "--out", "{OUT}", "--snapshot", str(i["snap"]),
                                  "--seeds", "0", "--reps", "1", "--fault-rate", "0", "--zones", "canteen"], "{OUT}"),
        "rule_baseline": (["rule_baseline.py", "--status", str(i["status"])], None),
    }


@pytest.fixture(scope="module")
def results(inputs):
    base, out = inputs["base"], {}
    for name, (argv, out_tpl) in cases(inputs).items():
        runs = {}
        for tag, js in (("default1", False), ("json", True), ("default2", False)):
            o = base / "outs" / name / tag
            a = [x.replace("{OUT}", str(o)) for x in argv]
            cwd = base / "cwd" / name / tag
            cwd.mkdir(parents=True)
            p = subprocess.run([sys.executable, str(HERE / a[0]), *a[1:], *(["--json"] if js else [])], cwd=cwd,
                               capture_output=True, text=True, encoding="utf-8", timeout=300)
            text = p.stdout.replace(str(o), "<OUT>")                          # 各次輸出目錄不同，比較前統一
            runs[tag] = {"proc": p, "stdout": text, "files": tree(o) if out_tpl else [], "cwd": tree(cwd)}
        out[name] = runs
    assert set(out) == set(OPTIONAL_FIELDS)
    return out


NAMES = sorted(OPTIONAL_FIELDS)


@pytest.mark.parametrize("name", NAMES)
def test_exit_code_zero(results, name):
    for tag, r in results[name].items():
        assert r["proc"].returncode == 0, (tag, r["proc"].stderr)


@pytest.mark.parametrize("name", NAMES)
def test_common_fields_strict_and_typed(results, name):
    doc = strict(results[name]["json"]["proc"].stdout)                      # stdout 只有一份 JSON
    assert isinstance(doc["schema"], str) and doc["schema"].startswith(name.split(".")[0] + ".")
    assert list(doc)[:3] == ["schema", "draft", "warning"]                   # 共同欄位都排在最前面
    assert doc["draft"] is True
    assert isinstance(doc["warning"], str) and "草稿" in doc["warning"] and "不可當研究結果" in doc["warning"]
    present = {k: k in doc for k in OPTIONAL_FIELDS[name]}
    assert present == OPTIONAL_FIELDS[name]                                  # 現況記錄；改了要同步這張表
    if "exit_code" in doc:
        assert type(doc["exit_code"]) is int and doc["exit_code"] == 0
    if "ok" in doc:
        assert doc["ok"] is True
    if "synthetic_note" in doc:
        assert doc["synthetic_note"] == SYNTHETIC_NOTE
    if "error" in doc:
        assert doc["error"] is None
    if "errors" in doc:
        assert doc["errors"] == []
    if name == "result_audit":
        assert doc["complete"] is True
    assert no_retry_field(doc)


def test_common_field_types_agree_across_clis(results):
    docs = {n: strict(results[n]["json"]["proc"].stdout) for n in NAMES}
    for key in ("schema", "draft", "warning", "exit_code", "ok", "synthetic_note"):
        types = {type(d[key]).__name__ for d in docs.values() if key in d}
        assert len(types) == 1, (key, types)
    assert len({d["schema"] for d in docs.values()}) == len(docs)            # schema 名稱各不相同


@pytest.mark.parametrize("name", NAMES)
def test_default_output_unaffected(results, name):
    r = results[name]
    first, js, second = r["default1"], r["json"], r["default2"]
    assert first["stdout"] == second["stdout"]                               # 跑過 --json 後預設輸出不變
    assert first["stdout"] != js["stdout"]
    if name in DEFAULT_IS_JSON:
        assert "schema" not in strict(first["proc"].stdout)
    else:
        assert not first["stdout"].lstrip().startswith("{")
    assert first["files"] == js["files"] == second["files"]                 # 兩種模式寫出的檔案相同
    assert first["cwd"] == js["cwd"] == second["cwd"] == []                  # 不在工作目錄留檔


def test_files_written_match_current_behaviour(results):
    assert results["formal_pipeline.dry_run"]["json"]["files"] == []          # dry-run 不產生檔案
    assert results["experiment_preflight"]["json"]["files"] == ["preflight_manifest.json"]
