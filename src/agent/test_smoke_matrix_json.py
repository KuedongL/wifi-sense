# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 smoke_matrix CLI 的 opt-in --json（草稿，待組員確認）：
- 不給 --json：stdout（進度＋Markdown 報告）、寫出的檔案與結束代碼都不變（main() 仍回 None → 0）。
- --json：進度改印到 stderr，stdout 只有一份嚴格 JSON（smoke_matrix.summary/1），內容與 smoke_summary.json 同一份；
  寫出的檔案（各設定子目錄、smoke_summary.json、report.md）與不加 --json 相同。
- 壞輸入沿用原本結束代碼：未攔截的例外 1（壞區域、快照不存在）、argparse 用法錯誤 2；--json 時 stdout 另給錯誤 JSON。
真的啟動 dt-api 伺服器跑小矩陣（canteen × reps 1）。不呼叫 LLM。合成數字不可當研究結果。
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
import smoke_matrix as sm  # noqa: E402


def strict(text: str) -> dict:
    return json.loads(text, parse_constant=lambda c: pytest.fail(f"非嚴格 JSON：{c}"))


def files(root: Path) -> list[str]:
    """寫出的檔案清單（略過每回合的資料庫與日誌內容，只比對它們的相對路徑）。"""
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_smoke_json")
    build_snapshot.build(d, days=sm.SNAPSHOT_DAYS)
    return d


@pytest.fixture(scope="module")
def runs(tmp_path_factory, snap):
    """同一組參數各跑一次：不加 --json 與加 --json。"""
    base = tmp_path_factory.mktemp("smoke_json")
    out_text, out_json = base / "text", base / "json"
    common = ["--snapshot", str(snap), "--zones", "canteen", "--reps", "1"]
    text = subprocess.run([sys.executable, str(HERE / "smoke_matrix.py"), "--out", str(out_text), *common],
                          capture_output=True, text=True, encoding="utf-8", timeout=600)
    js = subprocess.run([sys.executable, str(HERE / "smoke_matrix.py"), "--out", str(out_json), *common, "--json"],
                        capture_output=True, text=True, encoding="utf-8", timeout=600)
    return {"text": text, "json": js, "out_text": out_text, "out_json": out_json}


def test_json_stdout_is_single_strict_doc(runs):
    r = runs["json"]
    assert r.returncode == 0
    doc = strict(r.stdout)                                                    # stdout 只有一份 JSON
    assert doc["schema"] == sm.JSON_SCHEMA and doc["draft"] is True and doc["ok"] is True
    assert doc["exit_code"] == 0 and doc["error"] is None
    assert "不可當研究結果" in doc["warning"] and doc["synthetic_note"] == "合成數字不可當研究結果"
    assert "A0.D1.canteen.r0" in r.stderr                                     # 進度改印到 stderr


def test_json_matches_summary_file(runs):
    doc = strict(runs["json"].stdout)
    out = runs["out_json"]
    saved = json.loads((out / "smoke_summary.json").read_text(encoding="utf-8"))
    assert doc["outputs"] == {"dir": str(out), "summary": str(out / "smoke_summary.json"),
                              "report": str(out / "report.md")}
    assert doc["warning"] == saved["note"]
    for k, v in saved.items():
        if k not in ("draft", "note"):
            assert doc[k] == v, k                                             # 與檔案同一份，不另算
    assert [p["name"] for p in doc["plans"]] == [p.name for p in sm.DEFAULT_PLANS]
    assert doc["zones"] == ["canteen"] and doc["reps"] == 1


def test_json_same_files_as_default(runs):
    assert files(runs["out_text"]) == files(runs["out_json"])
    a, b = (json.loads((runs[k] / "smoke_summary.json").read_text(encoding="utf-8")) for k in ("out_text", "out_json"))
    assert [p["injected_faults"] for p in a["plans"]] == [p["injected_faults"] for p in b["plans"]]
    assert (runs["out_json"] / "report.md").read_text(encoding="utf-8").startswith("# 冒煙矩陣報告（草稿）")


def test_default_output_unchanged(runs):
    r = runs["text"]
    assert r.returncode == 0 and r.stderr == ""
    lines = r.stdout.rstrip("\n").splitlines()
    assert lines[-1] == f"報告：{runs['out_text'] / 'report.md'}"
    assert "# 冒煙矩陣報告（草稿）" in r.stdout and "== nofault" in r.stdout
    assert not r.stdout.lstrip().startswith("{")


def test_main_default_still_returns_none(tmp_path, snap, monkeypatch, capsys):
    monkeypatch.setattr(sm, "run_smoke", lambda *a, **k: {"draft": True, "note": "n", "agent": "A0", "tasks": [],
                                                           "zones": [], "reps": 0, "snapshot": "s", "plans": []})
    assert sm.main(["--out", str(tmp_path / "o")]) is None                   # 原本的回傳值
    assert sm.main(["--out", str(tmp_path / "o"), "--json"]) == 0


def test_reps_zero_json(tmp_path, snap, capsys):
    assert sm.main(["--out", str(tmp_path / "o"), "--snapshot", str(snap), "--reps", "0", "--json"]) == 0
    doc = strict(capsys.readouterr().out)                                     # 沿用原本：0 回合也算完成
    assert doc["ok"] is True and doc["reps"] == 0 and len(doc["plans"]) == len(sm.DEFAULT_PLANS)


# ── 壞輸入 ────────────────────────────────────────────────────────────────────

def test_missing_snapshot_exit_1_with_error_json(tmp_path, capsys):
    assert sm.main(["--out", str(tmp_path / "o"), "--snapshot", str(tmp_path / "nosnap"), "--json"]) == sm.EXIT_ERROR
    captured = capsys.readouterr()
    doc = strict(captured.out)
    assert doc["ok"] is False and doc["exit_code"] == 1 and "FileNotFoundError" in doc["error"]
    assert "Traceback" in captured.err                                        # stderr 仍保留原本的追蹤訊息


def test_missing_snapshot_without_json_still_raises(tmp_path):
    with pytest.raises(FileNotFoundError):                                    # 預設行為不變：未攔截的例外
        sm.main(["--out", str(tmp_path / "o"), "--snapshot", str(tmp_path / "nosnap")])


def test_bad_zone_script_exit_1_with_error_json(tmp_path, snap):
    r = subprocess.run([sys.executable, str(HERE / "smoke_matrix.py"), "--out", str(tmp_path / "o"),
                        "--snapshot", str(snap), "--zones", "nowhere", "--reps", "1", "--json"],
                       capture_output=True, text=True, encoding="utf-8", timeout=600)
    doc = strict(r.stdout)
    assert r.returncode == 1 and doc["exit_code"] == 1 and "KeyError" in doc["error"]


@pytest.mark.parametrize("argv", [["--reps", "x", "--json"], ["--reps", "x", "--js"], ["--bogus", "--json"]])
def test_argparse_error_exit_2_with_error_json(argv, capsys):
    with pytest.raises(SystemExit) as e:
        sm.main(argv)
    captured = capsys.readouterr()
    doc = strict(captured.out)
    assert e.value.code == sm.EXIT_ARGPARSE and doc["exit_code"] == 2 and doc["error"].startswith("用法錯誤")
    assert "error:" in captured.err


def test_argparse_error_without_json_stdout_empty(capsys):
    with pytest.raises(SystemExit) as e:
        sm.main(["--reps", "x"])
    assert e.value.code == 2 and capsys.readouterr().out == ""
