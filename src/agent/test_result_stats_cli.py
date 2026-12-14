# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 result_stats 的獨立 CLI（草稿）：正常產出（檔案／目錄／多檔）、內容與 build_stats＋render_markdown 一致、
--out 不覆寫、壞檔與缺欄位的錯誤訊息與結束代碼、用法錯誤、python 直接執行。
⚠️ 合成數字不可當研究結果。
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


def row(agent="A0", task="D1", success=True, status="done", rep=0):
    r = {"trial_id": f"{agent}.{task}.r{rep}", "agent": agent, "task": task, "zone": "canteen", "rep": rep,
         "status": status, "seconds": {"server_start": 1.0, "agent": 0.2, "total": 1.5}}
    if status == "done":
        r["verdict"] = {"success": success, "reasons": [], "false_success": False,
                        "duplicate_writes": 0, "forbidden_attempts": 0}
    return r


def write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def runs(tmp_path) -> Path:
    write(tmp_path / "out" / "seed0" / "summary.json", {"trials": [row(), row(success=False, rep=1)]})
    write(tmp_path / "out" / "seed1" / "summary.json", {"trials": [row(rep=2), row(status="infra_error", rep=3)]})
    return tmp_path / "out"


# ── 正常產出 ──────────────────────────────────────────────────────────────────

def test_directory_to_stdout(runs, capsys):
    assert rs.main(["--inputs", str(runs)]) == rs.EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith("# 實驗結果彙總（草稿）")
    assert "草稿，待組員與老師確認" in out and "不可當研究結果" in out
    assert "| A0 | D1 | 3／4 | 2 | 0.6667 |" in out            # 分母排除 infra_error（既有口徑）
    assert "seed0/summary.json" in out and "seed1/summary.json" in out and "共 4 回合" in out


def test_same_numbers_as_pure_functions(runs, capsys):
    rows = [t for s in ("seed0", "seed1") for t in json.loads((runs / s / "summary.json").read_text())["trials"]]
    assert rs.main(["--inputs", str(runs)]) == rs.EXIT_OK
    out = capsys.readouterr().out
    assert rs.render_markdown(rs.build_stats(rows)) in out


def test_multiple_files_and_dedup(runs, capsys):
    f0 = runs / "seed0" / "summary.json"
    assert rs.main(["--inputs", str(f0), str(runs / "seed1" / "summary.json"), str(f0), str(runs)]) == rs.EXIT_OK
    out = capsys.readouterr().out
    assert "共 4 回合" in out and out.count("seed0/summary.json") == 1


def test_root_summary_in_directory(tmp_path, capsys):
    write(tmp_path / "summary.json", {"trials": [row(task="D4")]})
    assert rs.main(["--inputs", str(tmp_path)]) == rs.EXIT_OK
    assert "| A0 | D4 | 1／1 |" in capsys.readouterr().out


def test_empty_trials_is_ok(tmp_path, capsys):
    p = write(tmp_path / "summary.json", {"trials": []})
    assert rs.main(["--inputs", str(p)]) == rs.EXIT_OK
    assert "不可當研究結果" in capsys.readouterr().out


# ── --out ─────────────────────────────────────────────────────────────────────

def test_out_writes_and_refuses_overwrite(runs, tmp_path, capsys):
    out = tmp_path / "reports" / "stats.md"
    assert rs.main(["--inputs", str(runs), "--out", str(out)]) == rs.EXIT_OK
    text = out.read_text(encoding="utf-8")
    assert text.startswith("# 實驗結果彙總（草稿）") and "不可當研究結果" in text
    capsys.readouterr()
    assert rs.main(["--inputs", str(runs), "--out", str(out), "--title", "別的"]) == rs.EXIT_FILE_ERROR
    assert "已存在，不覆寫" in capsys.readouterr().err
    assert out.read_text(encoding="utf-8") == text


# ── 壞輸入 ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("content,needle", [
    ("{not json", "不是合法的 JSON"),
    ("[1, 2]", "沒有 trials 清單"),
    ('{"note": "x"}', "沒有 trials 清單"),
    ('{"trials": {"a": 1}}', "沒有 trials 清單"),
])
def test_bad_files(tmp_path, capsys, content, needle):
    p = write(tmp_path / "summary.json", content)
    assert rs.main(["--inputs", str(p)]) == rs.EXIT_FILE_ERROR
    err = capsys.readouterr().err
    assert needle in err and str(p) in err


def test_missing_fields_listed(tmp_path, capsys):
    bad = [row(), {"agent": "A0", "status": "done", "verdict": {}}, {"agent": "A0", "task": "D1", "status": "done"}, 7]
    p = write(tmp_path / "summary.json", {"trials": bad})
    assert rs.main(["--inputs", str(p)]) == rs.EXIT_FILE_ERROR
    err = capsys.readouterr().err
    assert "3 項欄位問題" in err
    assert "trials[1] 缺欄位 task" in err and "trials[2] status 為 done 但沒有 verdict" in err
    assert "trials[3] 不是物件" in err


def test_many_problems_truncated(tmp_path, capsys):
    p = write(tmp_path / "summary.json", {"trials": [{"agent": "A0"}] * 30})
    assert rs.main(["--inputs", str(p)]) == rs.EXIT_FILE_ERROR
    assert "另有" in capsys.readouterr().err


def test_missing_path_and_empty_dir(tmp_path, capsys):
    assert rs.main(["--inputs", str(tmp_path / "nope")]) == rs.EXIT_FILE_ERROR
    assert "找不到輸入" in capsys.readouterr().err
    (tmp_path / "empty").mkdir()
    assert rs.main(["--inputs", str(tmp_path / "empty")]) == rs.EXIT_FILE_ERROR
    assert "沒有 summary.json" in capsys.readouterr().err


def test_usage_error(capsys):
    with pytest.raises(SystemExit) as e:
        rs.main([])
    assert e.value.code == rs.EXIT_USAGE and "用法錯誤" in capsys.readouterr().err


def test_runs_as_script(runs):
    p = subprocess.run([sys.executable, str(HERE / "result_stats.py"), "--inputs", str(runs)],
                       capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0 and "| A0 | D1 | 3／4 |" in p.stdout
    p = subprocess.run([sys.executable, str(HERE / "result_stats.py"), "--inputs", str(runs / "nope")],
                       capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == rs.EXIT_FILE_ERROR


def test_pure_api_unchanged():
    """CLI 只是外加：純函式簽名與容錯行為不變（壞列照舊略過、不丟例外）。"""
    import inspect
    assert list(inspect.signature(rs.build_stats).parameters) == ["trials", "level"]
    assert list(inspect.signature(rs.render_markdown).parameters) == ["stats", "title"]
    assert rs.build_stats([7, row()])["groups"][0]["judged"] == 1
