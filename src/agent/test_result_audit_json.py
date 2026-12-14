# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 result_audit opt-in --json 機器可讀稽核摘要（草稿，待組員確認）：
- 不給 --json：文字輸出與結束代碼與原本相同。
- --json（不給路徑）：stdout 只有一份 JSON（規劃總數、done 與六類問題計數、結束代碼與意義），結束代碼不變。
- --json PATH：沿用原本寫檔、不覆寫；內容多一個 summary，原有欄位不變。
- 壞輸入（缺 manifest、目錄不存在、輸出檔已存在）回 3，--json 時 stdout 也是 JSON；用法錯誤仍回 4。
⚠️ 合成資料只驗證程式流通，任何數字都不可當研究結果。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import experiment_preflight as pf  # noqa: E402
import result_audit as ra  # noqa: E402
import run_experiment as rx  # noqa: E402
import test_result_audit as base  # noqa: E402
from test_result_audit_cli import files_args, full  # noqa: E402,F401  （共用 fixture）


def break_everything(out: Path):
    """seed0 做出六類問題各一項（同 test_result_audit_cli 的做法）。"""
    trials = base.all_trials()
    path = out / "seed0" / rx.RESULTS
    lines = path.read_text(encoding="utf-8").splitlines()
    rec_missing_field = json.loads(lines[2])
    del rec_missing_field["db"]
    keep = [l for l in lines if json.loads(l)["trial_id"] not in (trials[0], trials[2], trials[3])]
    path.write_text("\n".join(keep + [lines[1], json.dumps(rec_missing_field),
                                      json.dumps(base.record(trials[3], 0, fault_rate=0.9)),
                                      '{"trial_id": "A0.D1.canteen.r0", "sta',
                                      json.dumps(base.record("A0.D9.x.r0", 0))]) + "\n", encoding="utf-8")


def test_default_text_output_unchanged(full, capsys):
    assert ra.main(["--out", str(full)]) == ra.EXIT_COMPLETE
    out = capsys.readouterr().out
    assert out == ra.format_summary(ra.audit(full)) + "\n"


def test_json_stdout_complete(full, capsys):
    assert ra.main(["--out", str(full), "--json"]) == ra.EXIT_COMPLETE
    out = capsys.readouterr().out
    doc = json.loads(out)                                                    # stdout 只有一份 JSON
    assert doc["schema"] == ra.SUMMARY_SCHEMA and doc["draft"] is True and "不可當研究結果" in doc["warning"]
    assert doc["complete"] is True and doc["exit_code"] == ra.EXIT_COMPLETE
    assert doc["exit_codes"] == {"0": "完整", "2": "不完整", "3": "檔案錯誤", "4": "用法錯誤"}
    n = len(base.SEEDS) * base.PER_SEED
    assert doc["counts"] == {"planned": n, "done": n, "records": n, "retried": 0, "missing": 0, "duplicates": 0,
                             "extra": 0, "bad_lines": 0, "missing_fields": 0, "mismatched": 0}
    assert doc["mode"] == "dir" and doc["config_fingerprint"]


def test_json_stdout_every_issue_kind_and_exit_2(full, capsys):
    break_everything(full)
    assert ra.main(["--out", str(full), "--json"]) == ra.EXIT_INCOMPLETE
    doc = json.loads(capsys.readouterr().out)
    assert doc["complete"] is False and doc["exit_code"] == ra.EXIT_INCOMPLETE
    assert {k: doc["counts"][k] for k in ra.ISSUE_KINDS} == dict.fromkeys(ra.ISSUE_KINDS, 1)
    assert doc["counts"]["planned"] == len(base.SEEDS) * base.PER_SEED


def test_json_stdout_matches_audit_counts_in_both_modes(full, capsys):
    break_everything(full)
    ra.main(["--out", str(full), "--json"])
    by_dir = json.loads(capsys.readouterr().out)
    ra.main(files_args(full) + ["--json"])
    by_files = json.loads(capsys.readouterr().out)
    assert by_dir["counts"] == by_files["counts"] and by_files["mode"] == "files"
    assert by_dir == ra.summary_json(ra.audit(full))


def test_json_path_unchanged_plus_summary_and_no_overwrite(full, tmp_path, capsys):
    target = tmp_path / "a" / "audit.json"
    assert ra.main(["--out", str(full), "--json", str(target)]) == ra.EXIT_COMPLETE
    assert "結果：完整" in capsys.readouterr().out                              # 給路徑時文字摘要照印
    written = json.loads(target.read_text(encoding="utf-8"))
    original = json.loads(json.dumps(ra.audit(full), ensure_ascii=False))
    assert {k: v for k, v in written.items() if k != "summary"} == original   # 原有欄位不變
    assert written["summary"] == ra.summary_json(ra.audit(full))
    before = target.read_bytes()
    assert ra.main(["--out", str(full), "--json", str(target)]) == ra.EXIT_FILE_ERROR
    assert "已存在，不覆寫" in capsys.readouterr().err and target.read_bytes() == before


def test_json_stdout_with_report_existing_is_error_json(full, tmp_path, capsys):
    rep = tmp_path / "r.txt"
    rep.write_text("舊", encoding="utf-8")
    assert ra.main(["--out", str(full), "--json", "--report", str(rep)]) == ra.EXIT_FILE_ERROR
    captured = capsys.readouterr()
    doc = json.loads(captured.out)                                           # 不會先印一份成功的摘要
    assert doc["exit_code"] == ra.EXIT_FILE_ERROR and doc["complete"] is None and "已存在" in doc["error"]
    assert "已存在，不覆寫" in captured.err and rep.read_text(encoding="utf-8") == "舊"


@pytest.mark.parametrize("make_args,needle", [
    (lambda t, f: ["--out", str(t / "nope"), "--json"], "輸出目錄不存在"),
    (lambda t, f: ["--manifest", str(t / "none.json"), "--results", str(f / "seed0" / rx.RESULTS), "--json"], "manifest"),
])
def test_bad_input_exit_3_with_error_json(full, tmp_path, capsys, make_args, needle):
    assert ra.main(make_args(tmp_path, full)) == ra.EXIT_FILE_ERROR
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert doc["exit_code"] == 3 and needle in doc["error"] and "不可當研究結果" in doc["warning"]
    assert set(doc) == {"schema", "draft", "warning", "complete", "exit_code", "exit_codes", "error"}


def test_bad_input_without_json_unchanged(tmp_path, capsys):
    assert ra.main(["--out", str(tmp_path / "nope")]) == ra.EXIT_FILE_ERROR
    captured = capsys.readouterr()
    assert captured.out == "" and "輸出目錄不存在" in captured.err


def test_usage_errors_still_4(capsys):
    with pytest.raises(SystemExit) as e:
        ra.main(["--json"])
    assert e.value.code == ra.EXIT_USAGE


def test_script_json_stdout(full):
    r = subprocess.run([sys.executable, str(HERE / "result_audit.py"), "--out", str(full), "--json"],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0 and json.loads(r.stdout)["complete"] is True
