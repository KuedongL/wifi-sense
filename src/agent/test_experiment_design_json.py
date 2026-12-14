# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 experiment_design CLI 的 opt-in --json（草稿，待組員確認）：
- 不給 --json：文字輸出與結束代碼不變（表格數字與 JSON 同一份計算）。
- --json：stdout 只有一份嚴格 JSON（輸入參數、目標反推的 n／reps／總回合／時長、對照表、假設、草稿警語），取代文字。
- 壞輸入沿用既有慣例回 4（stderr 照舊；--json 時 stdout 另給錯誤 JSON）；argparse 用法錯誤也回 4。
⚠️ 規劃用估算；預期成功率是假設不是結果；合成數字不可當研究結果。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import experiment_design as ed  # noqa: E402

FULL = ["--target-half-width", "0.1", "--p", "0.7,0.5", "--seeds", "3", "--seconds-per-trial", "1.5"]


def run_json(capsys, *argv) -> dict:
    assert ed.main([*argv, "--json"]) == ed.EXIT_OK
    captured = capsys.readouterr()
    assert captured.err == ""
    return json.loads(captured.out)                                          # stdout 只有一份 JSON


def test_default_text_unchanged_shape(capsys):
    assert ed.main(FULL) == ed.EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith(f"⚠️ {ed.WARNING}\n設定：seeds=3、區域=4、任務=2、代理=1；信賴水準 95%（Wilson）")
    assert "目標半寬 0.1：" in out and "不同 reps 的對照：" in out and "\n假設：\n" in out and "{" not in out


def test_json_content_full(capsys):
    doc = run_json(capsys, *FULL)
    assert doc["schema"] == ed.JSON_SCHEMA and doc["draft"] is True
    assert "不可當研究結果" in doc["warning"] and doc["synthetic_note"] == "合成數字不可當研究結果"
    assert doc["confidence_level"] == 0.95 and doc["interval"] == "wilson"
    assert doc["inputs"] == {"p": [0.7, 0.5], "target_half_width": 0.1, "seeds": 3, "zones": 4, "tasks": 2,
                             "agents": 1, "reps": list(ed.DEFAULT_REPS), "seconds_per_trial": 1.5}
    for t in doc["targets"]:
        reps = ed.min_reps(0.1, t["p"], 3, 4)
        total = ed.total_trials(3, reps, 4, 2, 1)
        assert t == {"p": t["p"], "required_n": ed.required_n(0.1, t["p"]), "min_reps": reps,
                     "n_per_group": ed.per_group_n(3, reps, 4), "total_trials": total, "seconds": total * 1.5}
    assert [t["p"] for t in doc["targets"]] == [0.7, 0.5]
    rows = ed.design_table((0.7, 0.5), 3, 4, 2, 1, ed.DEFAULT_REPS, 1.5)
    assert [r["reps"] for r in doc["table"]] == list(ed.DEFAULT_REPS)
    for got, want in zip(doc["table"], rows):
        assert (got["n_per_group"], got["total_trials"], got["seconds"]) == (want["n_per_group"], want["total_trials"], want["seconds"])
        assert got["half_width"] == [{"p": p, "half_width": want["half_width"][p]} for p in (0.7, 0.5)]
    assert doc["assumptions"] == list(ed.ASSUMPTIONS)


def test_json_without_target_or_seconds(capsys):
    doc = run_json(capsys)
    assert doc["targets"] == [] and doc["inputs"]["target_half_width"] is None
    assert doc["inputs"]["seconds_per_trial"] is None and all(r["seconds"] is None for r in doc["table"])
    assert doc["inputs"]["p"] == [0.5]


def test_text_and_json_same_numbers(capsys):
    assert ed.main(FULL) == ed.EXIT_OK
    text = capsys.readouterr().out
    doc = run_json(capsys, *FULL)
    for t in doc["targets"]:
        assert f"- p={t['p']:g}：每組至少 n={t['required_n']}" in text and f"需 reps≥{t['min_reps']}" in text
        assert f"總回合 {t['total_trials']}" in text
    for r in doc["table"]:
        hw = " | ".join(f"{h['half_width']:.4f}" for h in r["half_width"])
        assert f"| {r['reps']} | {r['n_per_group']} | {hw} | {r['total_trials']} |" in text


@pytest.mark.parametrize("argv,needle", [
    (["--p", "2"], "預期成功率必須在 [0, 1]"),
    (["--target-half-width", "0.0001"], "過小"),
    (["--target-half-width", "0.6"], "過大"),
    (["--seconds-per-trial", "-1"], "每回合秒數必須大於 0"),
    (["--seconds-per-trial", "inf"], "每回合秒數必須大於 0"),
    (["--reps", "x"], "invalid literal"),
    (["--p", ","], "至少要有一個值"),
    (["--seeds", "0"], "seeds 必須是正整數"),
])
def test_bad_input_exit_4(capsys, argv, needle):
    assert ed.main(argv) == ed.EXIT_USAGE                                    # 預設：照舊
    captured = capsys.readouterr()
    assert captured.out == "" and needle in captured.err
    assert ed.main([*argv, "--json"]) == ed.EXIT_USAGE                       # --json：另給錯誤 JSON
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert needle in captured.err and needle in doc["error"] and doc["exit_code"] == ed.EXIT_USAGE
    assert set(doc) == {"schema", "draft", "warning", "synthetic_note", "exit_code", "error"}


def test_argparse_usage_error_still_4(capsys):
    with pytest.raises(SystemExit) as e:
        ed.main(["--seeds", "x", "--json"])
    captured = capsys.readouterr()
    assert e.value.code == ed.EXIT_USAGE and captured.out == "" and "用法錯誤" in captured.err


def test_strict_json(capsys):
    assert ed.main([*FULL, "--json"]) == ed.EXIT_OK
    json.loads(capsys.readouterr().out, parse_constant=lambda c: pytest.fail(f"非嚴格 JSON：{c}"))


def test_script_json_and_no_files(tmp_path):
    r = subprocess.run([sys.executable, str(HERE / "experiment_design.py"), *FULL, "--json"], cwd=tmp_path,
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0 and json.loads(r.stdout)["schema"] == ed.JSON_SCHEMA and r.stderr == ""
    assert list(tmp_path.iterdir()) == []                                    # 只印 stdout，不寫檔
