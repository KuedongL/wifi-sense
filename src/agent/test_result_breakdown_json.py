# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 result_breakdown 獨立 CLI 的 opt-in --json（草稿，待組員確認）：
- 不給 --json：Markdown 輸出與結束代碼與原本逐字相同。
- --json：stdout 只有一份嚴格 JSON（schema／draft／warning／sources／n_trials 在前，其餘沿用 breakdown 結果）。
- 組合：--pair＋--holm 時 JSON 帶校正 p；--csv 照舊另存 CSV（格式不變）；--out 寫 JSON 檔、不覆寫。
- 壞輸入（缺檔、壞 JSONL、缺欄位、輸出檔已存在）回 3，不產出任何檔；--json 印到 stdout 時另給錯誤 JSON。用法錯誤回 4。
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

import result_breakdown as rb  # noqa: E402
import run_experiment as rx  # noqa: E402
from test_result_breakdown_cli import rec, two_agents  # noqa: E402,F401  （共用合成兩代理資料）


def args(two, *extra) -> list[str]:
    root, sp = two
    return ["--results", str(root), "--summary", str(sp), *extra]


def files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_default_markdown_unchanged(two_agents, capsys):
    assert rb.main(args(two_agents, "--pair", "A0", "A1")) == rb.EXIT_OK
    root, sp = two_agents
    expected = rb.render_markdown(rb.breakdown_rows(rb.load_results([root], [sp]), ("A0", "A1")))
    assert capsys.readouterr().out == expected + "\n"


def test_json_stdout_content(two_agents, capsys):
    assert rb.main(args(two_agents, "--json")) == rb.EXIT_OK
    out = capsys.readouterr().out
    doc = json.loads(out)                                                    # stdout 只有一份 JSON
    assert list(doc)[:6] == ["schema", "draft", "warning", "sources", "n_trials", "holm"]
    assert doc["schema"] == rb.JSON_SCHEMA and doc["draft"] is True and "不可當研究結果" in doc["warning"]
    assert doc["n_trials"] == 13 and doc["holm"] is False and "pair" not in doc
    root, sp = two_agents
    res = rb.breakdown_rows(rb.load_results([root], [sp]))
    for k in ("strata", "fault_strata", "failures", "seed_breakdown", "infra_sensitivity", "durations"):
        assert doc[k] == json.loads(json.dumps(res[k])), k                  # 沿用 breakdown，不另算
    a1 = [s for s in doc["strata"] if s["agent"] == "A1"]
    assert a1 and all(s["success"] == 0 for s in a1)


def test_json_with_pair_and_holm(two_agents, capsys):
    assert rb.main(args(two_agents, "--pair", "A0", "A1", "--json")) == rb.EXIT_OK
    plain = json.loads(capsys.readouterr().out)
    assert plain["holm"] is False and "holm" not in plain["pair"]
    assert rb.main(args(two_agents, "--pair", "A0", "A1", "--holm", "--json")) == rb.EXIT_OK
    doc = json.loads(capsys.readouterr().out)
    h = doc["pair"]["holm"]
    assert doc["holm"] is True and h["method"] == "Holm-Bonferroni" and h["m"] == 2
    assert h["adjusted"]["D1"] == 0.0625 and doc["pair"]["by_task"]["D1"]["p_value"] == 0.03125


def test_json_with_csv_and_out(two_agents, tmp_path, capsys):
    out, csv = tmp_path / "o" / "bd.json", tmp_path / "o" / "bd.csv"
    assert rb.main(args(two_agents, "--pair", "A0", "A1", "--holm", "--json", "--out", str(out), "--csv", str(csv))) == rb.EXIT_OK
    captured = capsys.readouterr()
    assert captured.out == "" and "已寫入" in captured.err
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["pair"]["holm"]["m"] == 2
    root, sp = two_agents
    res = rb.breakdown_rows(rb.load_results([root], [sp]), ("A0", "A1"), holm_correction=True)
    assert csv.read_text(encoding="utf-8-sig") == rb.to_csv(res)            # CSV 格式與原本相同


def test_out_not_overwritten_and_nothing_written(two_agents, tmp_path, capsys):
    out, csv = tmp_path / "bd.json", tmp_path / "bd.csv"
    out.write_text("舊", encoding="utf-8")
    assert rb.main(args(two_agents, "--json", "--out", str(out), "--csv", str(csv))) == rb.EXIT_FILE_ERROR
    assert "已存在，不覆寫" in capsys.readouterr().err
    assert out.read_text(encoding="utf-8") == "舊" and not csv.exists()     # 另一個檔也沒先寫


def test_csv_exists_with_json_stdout_gives_error_json(two_agents, tmp_path, capsys):
    csv = tmp_path / "bd.csv"
    csv.write_text("舊", encoding="utf-8")
    assert rb.main(args(two_agents, "--json", "--csv", str(csv))) == rb.EXIT_FILE_ERROR
    captured = capsys.readouterr()
    doc = json.loads(captured.out)                                           # 不會先印成功的 JSON
    assert doc["exit_code"] == rb.EXIT_FILE_ERROR and "已存在" in doc["error"] and csv.read_text(encoding="utf-8") == "舊"


@pytest.mark.parametrize("make,needle", [
    (lambda t: t / "nope", "找不到輸入"),
    (lambda t: (t / "empty").mkdir() or t / "empty", "沒有任何 results.jsonl"),
    (lambda t: _write(t / "bad" / rx.RESULTS, json.dumps(rec("A0")) + "\n{斷掉\n"), "第 2 行不是合法的 JSON"),
    (lambda t: _write(t / "nf" / rx.RESULTS, json.dumps({"trial_id": "x", "agent": "A0"}) + "\n"), "缺欄位"),
])
def test_bad_input_exit_3_no_files(tmp_path, capsys, make, needle):
    src = make(tmp_path)
    out_dir = tmp_path / "outputs"
    before = files(tmp_path)
    # stdout 模式：錯誤 JSON
    assert rb.main(["--results", str(src), "--json"]) == rb.EXIT_FILE_ERROR
    captured = capsys.readouterr()
    assert needle in captured.err and needle in json.loads(captured.out)["error"]
    # 寫檔模式：不留下任何半成品
    assert rb.main(["--results", str(src), "--json", "--out", str(out_dir / "bd.json"),
                    "--csv", str(out_dir / "bd.csv")]) == rb.EXIT_FILE_ERROR
    captured = capsys.readouterr()
    assert captured.out == "" and needle in captured.err
    assert not out_dir.exists() and files(tmp_path) == before


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_bad_inputs_mode_summary_json(tmp_path, capsys):
    bad = _write(tmp_path / "summary.json", "{壞")
    assert rb.main(["--inputs", str(bad), "--json"]) == rb.EXIT_FILE_ERROR
    assert json.loads(capsys.readouterr().out)["exit_code"] == 3


def test_bad_input_without_json_unchanged(tmp_path, capsys):
    assert rb.main(["--results", str(tmp_path / "nope")]) == rb.EXIT_FILE_ERROR
    captured = capsys.readouterr()
    assert captured.out == "" and "找不到輸入" in captured.err


@pytest.mark.parametrize("extra", [["--json"], ["--json", "--holm", "--results", "x"]])
def test_usage_errors_still_4(extra, capsys):
    with pytest.raises(SystemExit) as e:
        rb.main(extra)
    assert e.value.code == rb.EXIT_USAGE


def test_strict_json_no_nan(two_agents, capsys):
    assert rb.main(args(two_agents, "--json")) == rb.EXIT_OK
    text = capsys.readouterr().out
    json.loads(text, parse_constant=lambda c: pytest.fail(f"非嚴格 JSON 常數：{c}"))


def test_script_json(two_agents):
    r = subprocess.run([sys.executable, str(HERE / "result_breakdown.py"), *args(two_agents, "--json")],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0 and json.loads(r.stdout)["schema"] == rb.JSON_SCHEMA
