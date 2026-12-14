# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 result_stats 獨立 CLI 的 opt-in --json（草稿，待組員確認）：
- 不給 --json：Markdown 輸出與結束代碼與原本逐字相同。
- --json：stdout 只有一份 JSON；代理×任務的成功數／判定數／成功率／Wilson 95% 區間取自 build_stats，附草稿警語。
- 搭配 --out：寫成 JSON 檔，沿用不覆寫（已存在回 3 並說明）。
- 壞輸入維持回 3（--json 且印到 stdout 時另給錯誤 JSON）；用法錯誤回 4。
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

import result_stats as rs  # noqa: E402
from test_result_stats_cli import row, runs, write  # noqa: E402,F401  （共用 fixture 與輔助函式）


def test_default_markdown_unchanged(runs, capsys):
    assert rs.main(["--inputs", str(runs)]) == rs.EXIT_OK
    rows, files = rs.load_trials([runs])
    assert capsys.readouterr().out == rs.render_cli_report(rows, files) + "\n"


def test_json_content(runs, capsys):
    assert rs.main(["--inputs", str(runs), "--json"]) == rs.EXIT_OK
    doc = json.loads(capsys.readouterr().out)                               # stdout 只有一份 JSON
    assert doc["schema"] == rs.JSON_SCHEMA and doc["draft"] is True and "不可當研究結果" in doc["warning"]
    assert doc["confidence_level"] == 0.95 and doc["interval"] == "wilson" and "infra_error 不計入分母" in doc["denominator"]
    assert doc["n_trials"] == 4 and doc["sources"] == [str(runs / "seed0" / "summary.json"), str(runs / "seed1" / "summary.json")]
    (g,) = doc["groups"]
    lo, hi = rs.wilson(2, 3)
    assert (g["agent"], g["task"], g["success"], g["judged"], g["trials"], g["infra_error"]) == ("A0", "D1", 2, 3, 4, 1)
    assert g["success_rate"] == round(2 / 3, 4)
    assert (g["success_ci_low"], g["success_ci_high"]) == (round(lo, 4), round(hi, 4))


def test_json_matches_build_stats_for_several_groups(tmp_path, capsys):
    trials = [row("A0", "D1"), row("A0", "D4", success=False), row("A1", "D1", rep=1), row("A1", "D1", rep=2)]
    write(tmp_path / "summary.json", {"trials": trials})
    assert rs.main(["--inputs", str(tmp_path / "summary.json"), "--json"]) == rs.EXIT_OK
    doc = json.loads(capsys.readouterr().out)
    assert doc["groups"] == json.loads(json.dumps(rs.build_stats(trials)["groups"]))
    assert [(g["agent"], g["task"]) for g in doc["groups"]] == [("A0", "D1"), ("A0", "D4"), ("A1", "D1")]


def test_json_empty_trials(tmp_path, capsys):
    write(tmp_path / "summary.json", {"trials": []})
    assert rs.main(["--inputs", str(tmp_path / "summary.json"), "--json"]) == rs.EXIT_OK
    doc = json.loads(capsys.readouterr().out)
    assert doc["groups"] == [] and doc["n_trials"] == 0


def test_json_with_out_written_and_not_overwritten(runs, tmp_path, capsys):
    out = tmp_path / "o" / "stats.json"
    assert rs.main(["--inputs", str(runs), "--json", "--out", str(out)]) == rs.EXIT_OK
    captured = capsys.readouterr()
    assert captured.out == "" and "已寫入" in captured.err
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["groups"][0]["success"] == 2
    before = out.read_bytes()
    assert rs.main(["--inputs", str(runs), "--json", "--out", str(out)]) == rs.EXIT_FILE_ERROR
    assert "已存在，不覆寫" in capsys.readouterr().err and out.read_bytes() == before


def test_markdown_out_existing_still_refused(runs, tmp_path, capsys):
    out = write(tmp_path / "stats.md", "舊")
    assert rs.main(["--inputs", str(runs), "--out", str(out)]) == rs.EXIT_FILE_ERROR
    assert "已存在，不覆寫" in capsys.readouterr().err and out.read_text(encoding="utf-8") == "舊"


@pytest.mark.parametrize("make,needle", [
    (lambda t: t / "none", "找不到輸入"),
    (lambda t: write(t / "bad.json", "{壞"), "不是合法的 JSON"),
    (lambda t: write(t / "x.json", {"rows": []}), "沒有 trials"),
    (lambda t: write(t / "y.json", {"trials": [{"agent": "A0"}]}), "缺欄位 task"),
])
def test_bad_input_exit_3_json_stdout(tmp_path, capsys, make, needle):
    path = make(tmp_path)
    assert rs.main(["--inputs", str(path), "--json"]) == rs.EXIT_FILE_ERROR
    captured = capsys.readouterr()
    assert needle in captured.err
    doc = json.loads(captured.out)
    assert doc["exit_code"] == rs.EXIT_FILE_ERROR and needle in doc["error"] and "不可當研究結果" in doc["warning"]


def test_bad_input_with_out_writes_nothing(tmp_path, capsys):
    out = tmp_path / "stats.json"
    assert rs.main(["--inputs", str(tmp_path / "none"), "--json", "--out", str(out)]) == rs.EXIT_FILE_ERROR
    captured = capsys.readouterr()
    assert captured.out == "" and "找不到輸入" in captured.err and not out.exists()


def test_bad_input_without_json_unchanged(tmp_path, capsys):
    assert rs.main(["--inputs", str(tmp_path / "none")]) == rs.EXIT_FILE_ERROR
    captured = capsys.readouterr()
    assert captured.out == "" and "找不到輸入" in captured.err


def test_usage_error_still_4(capsys):
    with pytest.raises(SystemExit) as e:
        rs.main(["--json"])
    assert e.value.code == rs.EXIT_USAGE


def test_script_json(runs):
    r = subprocess.run([sys.executable, str(HERE / "result_stats.py"), "--inputs", str(runs), "--json"],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0 and json.loads(r.stdout)["groups"][0]["judged"] == 3
