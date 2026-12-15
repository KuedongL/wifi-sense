# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

跨 CLI --json 錯誤輸出一致性驗收（草稿，待組員確認）：
對 9 個支援 opt-in --json 的 CLI（run_experiment 的 run／summarize／stats 各算一種）各餵一種壞輸入，
以腳本方式在空的暫存目錄執行，加與不加 --json 各跑一次，驗證：
- 結束代碼非零，且加不加 --json 相同；
- 加 --json：stdout 只有一份嚴格 JSON，含 schema、draft、warning（寫明「不可當研究結果」）、exit_code（等於實際結束代碼）
  與錯誤訊息欄位（error 字串或 errors 清單，依現況），不含可否重試欄位；stderr 仍有同一段錯誤文字；
- 不加 --json：stdout 不是 JSON（預設輸出不變）；
- 兩種模式都不在工作目錄留下任何檔案（smoke_matrix 照現況會留下空的 --out 目錄，見 LEFTOVER_EMPTY_DIRS）。
另記錄 argparse 用法錯誤的現況（見 USAGE_CASES 註解）：結束代碼與 JSON 位置各 CLI 不同，照現況驗證，不改慣例。
只加驗收，不改任何 CLI 行為；不啟動伺服器、不呼叫 LLM。合成數字不可當研究結果。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
RESEARCH_NOTE = "不可當研究結果"

# 名稱 → (argv, 現況結束代碼, JSON 錯誤欄位, stderr 是否有 Traceback)
#   errors：formal_pipeline 與 experiment_preflight 沿用正常輸出的 errors 清單；其餘是 error 字串。
#   Traceback：run_experiment run／summarize 與 smoke_matrix 遇到缺檔是未攔截例外（結束代碼 1），
#   加 --json 時一樣印 Traceback 到 stderr，另在 stdout 給錯誤 JSON（現況，記錄不改）。
BAD_INPUT_CASES = {
    "formal_pipeline": (["formal_pipeline.py", "--out", "out", "--snapshot", "nosnap", "--seeds", "0", "--reps", "1",
                         "--fault-rate", "0"], 10, "errors", False),
    "run_experiment.run": (["run_experiment.py", "run", "--snapshot", "nosnap", "--out", "out"], 1, "error", True),
    "run_experiment.summarize": (["run_experiment.py", "summarize", "--out", "noout"], 1, "error", True),
    "run_experiment.stats": (["run_experiment.py", "stats", "--out", "noout"], 1, "error", False),
    "smoke_matrix": (["smoke_matrix.py", "--out", "out", "--snapshot", "nosnap"], 1, "error", True),
    "result_audit": (["result_audit.py", "--out", "noout"], 3, "error", False),
    "result_stats": (["result_stats.py", "--inputs", "noout"], 3, "error", False),
    "result_breakdown": (["result_breakdown.py", "--inputs", "noout"], 3, "error", False),
    "experiment_design": (["experiment_design.py", "--p", "1.5"], 4, "error", False),
    "experiment_preflight": (["experiment_preflight.py", "--out", "out", "--seeds", "0", "--reps", "1",
                              "--fault-rate", "3"], 2, "errors", False),
    "rule_baseline": (["rule_baseline.py", "--status", "bad.json"], 3, "error", False),
}

# 現況：smoke_matrix 讀快照前先建立 --out 目錄，所以壞快照時留下一個空的 out/（沒有任何檔案）；記錄不改。
LEFTOVER_EMPTY_DIRS = {"smoke_matrix": ["out/"]}

# argparse 用法錯誤（例如 --reps x）的現況：名稱 → (argv, 結束代碼, --json 時 stdout 的錯誤欄位；None 表示 stdout 沒有 JSON)
#   結束代碼：formal_pipeline、result_*、experiment_design、rule_baseline 自訂為 4；
#            run_experiment、smoke_matrix、experiment_preflight 沿用 argparse 預設 2（preflight 的 2 也是「預檢失敗」）。
#   JSON 位置：result_audit／result_stats／result_breakdown 的用法錯誤只印 stderr，stdout 是空的；其餘 stdout 有錯誤 JSON。
#   錯誤欄位：experiment_preflight 沿用 errors 清單，其餘是 error 字串。
#   以上不一致只記錄，不擅自改結束代碼或輸出位置（待組員確認是否統一）。
USAGE_CASES = {
    "formal_pipeline": (["formal_pipeline.py", "--out", "o", "--snapshot", "s", "--seeds", "0", "--reps", "x",
                         "--fault-rate", "0"], 4, "error"),
    "run_experiment.run": (["run_experiment.py", "run", "--snapshot", "s", "--out", "o", "--reps", "x"], 2, "error"),
    "smoke_matrix": (["smoke_matrix.py", "--reps", "x"], 2, "error"),
    "result_audit": (["result_audit.py"], 4, None),
    "result_stats": (["result_stats.py"], 4, None),
    "result_breakdown": (["result_breakdown.py"], 4, None),
    "experiment_design": (["experiment_design.py", "--reps", "x"], 4, "error"),
    "experiment_preflight": (["experiment_preflight.py", "--out", "o", "--seeds", "0", "--reps", "x",
                              "--fault-rate", "0"], 2, "errors"),
    "rule_baseline": (["rule_baseline.py", "--timeout", "x"], 4, "error"),
}


def strict(text: str) -> dict:
    return json.loads(text, parse_constant=lambda c: pytest.fail(f"非嚴格 JSON：{c}"))


def no_retry_field(doc) -> bool:
    if isinstance(doc, dict):
        return all(not any(w in k.lower() for w in ("retryable", "can_retry", "可否重試", "可重試"))
                   and no_retry_field(v) for k, v in doc.items())
    if isinstance(doc, list):
        return all(no_retry_field(v) for v in doc)
    return True


def run_in(tmp: Path, argv: list[str], json_flag: bool) -> tuple[subprocess.CompletedProcess, list[str]]:
    """在空目錄執行（只放一個壞的 bad.json 給 rule_baseline 用），回傳結果與執行後多出的檔案。"""
    tmp.mkdir()
    (tmp / "bad.json").write_text("{not json", encoding="utf-8")
    p = subprocess.run([sys.executable, str(HERE / argv[0]), *argv[1:], *(["--json"] if json_flag else [])],
                       cwd=tmp, capture_output=True, text=True, encoding="utf-8", timeout=300)
    created = sorted(str(f.relative_to(tmp)) + ("/" if f.is_dir() else "") for f in tmp.rglob("*")
                     if f.name != "bad.json")
    return p, created


def is_json(text: str) -> bool:
    try:
        json.loads(text)
    except ValueError:
        return False
    return True


@pytest.fixture(scope="module")
def bad_runs(tmp_path_factory):
    base = tmp_path_factory.mktemp("cli_json_errors")
    return {name: {mode: run_in(base / f"{name}.{mode}", argv, mode == "json") for mode in ("text", "json")}
            for name, (argv, *_rest) in BAD_INPUT_CASES.items()}


@pytest.mark.parametrize("name", sorted(BAD_INPUT_CASES))
def test_exit_code_nonzero_and_same_with_json(bad_runs, name):
    expected = BAD_INPUT_CASES[name][1]
    text, _ = bad_runs[name]["text"]
    js, _ = bad_runs[name]["json"]
    assert expected != 0
    assert text.returncode == js.returncode == expected, (text.stderr, js.stderr)


@pytest.mark.parametrize("name", sorted(BAD_INPUT_CASES))
def test_json_error_is_strict_and_marked(bad_runs, name):
    _, code, field, _ = BAD_INPUT_CASES[name]
    p, _ = bad_runs[name]["json"]
    doc = strict(p.stdout)                                                   # stdout 只有一份 JSON
    assert isinstance(doc.get("schema"), str) and doc["schema"].startswith(name.split(".")[0] + ".")
    assert doc["draft"] is True and RESEARCH_NOTE in doc["warning"] and "草稿" in doc["warning"]
    assert doc["exit_code"] == code == p.returncode
    msg = doc[field]
    if field == "errors":
        assert isinstance(msg, list) and msg and all(isinstance(m, str) and m for m in msg)
        assert doc.get("ok") is False
        assert all(m in p.stderr for m in msg)                               # stderr 仍有同一段錯誤文字
    else:
        assert isinstance(msg, str) and msg
        assert msg.split("：", 1)[-1][:20] in p.stderr
    assert no_retry_field(doc)
    if "ok" in doc:
        assert doc["ok"] is False


@pytest.mark.parametrize("name", sorted(BAD_INPUT_CASES))
def test_default_output_unchanged_and_no_json(bad_runs, name):
    p, _ = bad_runs[name]["text"]
    assert not is_json(p.stdout) and not p.stdout.lstrip().startswith("{")
    assert p.stderr.strip()                                                  # 錯誤原因照舊印在 stderr


@pytest.mark.parametrize("name", sorted(BAD_INPUT_CASES))
def test_traceback_matches_current_behaviour(bad_runs, name):
    tb = BAD_INPUT_CASES[name][3]
    for mode in ("text", "json"):
        assert ("Traceback" in bad_runs[name][mode][0].stderr) is tb, mode


@pytest.mark.parametrize("name", sorted(BAD_INPUT_CASES))
def test_no_side_effect_files(bad_runs, name):
    for mode in ("text", "json"):
        assert bad_runs[name][mode][1] == LEFTOVER_EMPTY_DIRS.get(name, []), mode   # 沒有檔案；空目錄照現況


def test_all_json_clis_covered():
    import test_cli_json_index
    covered = {n.split(".")[0] for n in BAD_INPUT_CASES}
    assert covered == set(test_cli_json_index.JSON_CLIS) == {n.split(".")[0] for n in USAGE_CASES}
    assert {n.split(".", 1)[1] for n in BAD_INPUT_CASES if "." in n} == \
        set(test_cli_json_index.SUBCOMMANDS["run_experiment"])


# ── argparse 用法錯誤：照現況記錄 ─────────────────────────────────────────────

@pytest.mark.parametrize("name", sorted(USAGE_CASES))
def test_usage_error_current_behaviour(tmp_path, name):
    argv, code, field = USAGE_CASES[name]
    text, created_text = run_in(tmp_path / "text", argv, False)
    js, created_json = run_in(tmp_path / "json", argv, True)
    assert text.returncode == js.returncode == code
    assert text.stdout == "" and ("用法錯誤" in text.stderr or "usage:" in text.stderr)
    assert created_text == created_json == []
    if field is not None:
        doc = strict(js.stdout)
        assert doc["draft"] is True and RESEARCH_NOTE in doc["warning"] and doc["exit_code"] == code
        msg = doc[field]
        assert msg and (isinstance(msg, str) or all(isinstance(m, str) for m in msg)) and no_retry_field(doc)
    else:
        assert js.stdout == "" and "用法錯誤" in js.stderr
