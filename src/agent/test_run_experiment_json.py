# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 run_experiment CLI 的 opt-in --json（草稿，待組員確認）：
- 不給 --json：run／summarize／stats 的 stdout、寫出的檔案與結束代碼不變（main() 仍回 None）。
- --json（三個子指令都有）：進度改印 stderr，stdout 只有一份嚴格 JSON（run_experiment.summary/1）；
  run／summarize 照常寫 run_config.json、results.jsonl、summary.json；stats 照常不寫檔。數字取自既有 summarize／build_stats。
- 壞輸入沿用原本結束代碼：SystemExit(訊息)／未攔截例外 1、argparse 用法錯誤 2；--json 時 stdout 另給錯誤 JSON。
- 摘要不附「可否重試」欄位。
真的啟動 dt-api 伺服器跑 canteen × D1/D4 × 1 回合。不呼叫 LLM。合成數字不可當研究結果。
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
import result_stats  # noqa: E402
import run_experiment as rx  # noqa: E402

KEYS = ["schema", "draft", "warning", "synthetic_note", "command", "ok", "exit_code", "error", "out", "run", "summary"]


def strict(text: str) -> dict:
    return json.loads(text, parse_constant=lambda c: pytest.fail(f"非嚴格 JSON：{c}"))


def files(root: Path) -> list[str]:
    """寫出的檔案（資料庫與日誌檔名含回合編號，只比相對路徑）。"""
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def call(capsys, argv) -> tuple[int | None, dict, str]:
    code = rx.main(argv)
    captured = capsys.readouterr()
    return code, strict(captured.out), captured.err


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_rx_json")
    build_snapshot.build(d, days=2)
    return d


@pytest.fixture(scope="module")
def runs(tmp_path_factory, snap):
    """同一組參數各跑一次（腳本方式）：不加 --json 與加 --json。"""
    base = tmp_path_factory.mktemp("rx_json")
    common = ["run", "--snapshot", str(snap), "--zones", "canteen"]
    text = subprocess.run([sys.executable, str(HERE / "run_experiment.py"), *common, "--out", str(base / "text")],
                          capture_output=True, text=True, encoding="utf-8", timeout=600)
    js = subprocess.run([sys.executable, str(HERE / "run_experiment.py"), *common, "--out", str(base / "json"),
                         "--json"], capture_output=True, text=True, encoding="utf-8", timeout=600)
    return {"text": text, "json": js, "out_text": base / "text", "out_json": base / "json"}


# ── run ───────────────────────────────────────────────────────────────────────

def test_run_json_content(runs):
    r = runs["json"]
    assert r.returncode == 0
    doc = strict(r.stdout)                                                    # stdout 只有一份 JSON
    assert list(doc) == KEYS and doc["schema"] == rx.JSON_SCHEMA and doc["draft"] is True
    assert "不可當研究結果" in doc["warning"] and doc["synthetic_note"] == "合成數字不可當研究結果"
    assert doc["command"] == "run" and doc["ok"] is True and doc["exit_code"] == 0 and doc["error"] is None
    out = runs["out_json"]
    run_cfg = json.loads((out / "run_config.json").read_text(encoding="utf-8"))
    assert doc["run"]["config"] == run_cfg                                    # 與 run_config.json 同一份
    assert doc["run"]["counts"] == {"done": 2, "infra_error": 0, "skipped": 0}
    assert doc["run"]["planned_trials"] == 2 and doc["run"]["zones"] == ["canteen"]
    assert doc["run"]["preflight_manifest"] is None
    saved = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert doc["summary"]["stats"] == saved["stats"] and doc["summary"]["groups"] == saved["groups"]
    assert doc["summary"]["n_trials"] == 2 and doc["summary"]["file"] == str(out / "summary.json")
    assert "retry" not in json.dumps(doc)                                     # 不附可否重試
    assert "A0.D1.canteen.r0" in r.stderr                                     # 進度改印 stderr


def test_run_json_same_files_as_default(runs):
    assert files(runs["out_text"]) == files(runs["out_json"])


def test_default_run_output_unchanged(runs):
    r = runs["text"]
    assert r.returncode == 0 and r.stderr == ""
    lines = r.stdout.rstrip("\n").splitlines()
    assert lines[0] == "共 2 回合，已完成 0，本次執行 2"
    assert any(l.startswith("完成：{'done': 2") for l in lines)
    assert lines[-1].startswith("⚠️") and "{" not in r.stdout.split("完成：")[0]


def test_resume_json_skips(runs, snap, capsys):
    code, doc, err = call(capsys, ["run", "--snapshot", str(snap), "--zones", "canteen",
                                   "--out", str(runs["out_json"]), "--json", "--no-summary"])
    assert code == 0 and doc["run"]["counts"] == {"done": 0, "infra_error": 0, "skipped": 2}
    assert doc["summary"] is None and "已完成 2" in err


# ── summarize／stats ──────────────────────────────────────────────────────────

def test_summarize_json(runs, capsys):
    out = runs["out_json"]
    code, doc, _ = call(capsys, ["summarize", "--out", str(out), "--json"])
    saved = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert code == 0 and doc["command"] == "summarize" and doc["run"] is None
    assert doc["summary"]["stats"] == saved["stats"] and doc["summary"]["note"] == saved["note"]


def test_stats_json_reads_only(runs, capsys):
    out = runs["out_json"]
    before = {p: p.stat().st_mtime_ns for p in out.rglob("*") if p.is_file()}
    code, doc, _ = call(capsys, ["stats", "--out", str(out), "--json"])
    saved = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert code == 0 and doc["command"] == "stats" and doc["summary"]["groups"] is None
    assert doc["summary"]["stats"] == result_stats.build_stats(saved["trials"])
    assert {p: p.stat().st_mtime_ns for p in out.rglob("*") if p.is_file()} == before    # 不寫檔


def test_default_stats_unchanged(runs, capsys):
    assert rx.main(["stats", "--out", str(runs["out_json"])]) is None        # 原本的回傳值
    out = capsys.readouterr().out
    saved = json.loads((runs["out_json"] / "summary.json").read_text(encoding="utf-8"))
    assert out == result_stats.format_table(result_stats.build_stats(saved["trials"])) + "\n"


# ── 壞輸入 ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("extra,needle", [
    (["--agents", "A9"], "未登錄的代理"),
    (["--tasks", "D3"], "找不到任務定義"),
    (["--fault-rate", "2"], "--fault-rate 必須在 0 到 1 之間"),
    (["--faults", "boom"], "未知的故障類型"),
    (["--zones", "canteen", "--require-preflight"], "--require-preflight"),
])
def test_run_bad_input_exit_1(tmp_path, snap, capsys, extra, needle):
    argv = ["run", "--snapshot", str(snap), "--out", str(tmp_path / "o"), *extra]
    with pytest.raises(SystemExit) as e:                                      # 預設：照舊 SystemExit(訊息)
        rx.main(argv)
    assert isinstance(e.value.code, str) and needle in e.value.code
    capsys.readouterr()
    code, doc, err = call(capsys, argv + ["--json"])
    assert code == rx.EXIT_ERROR and doc["ok"] is False and doc["exit_code"] == 1
    assert doc["error"] == e.value.code and e.value.code in err               # stderr 是同一段訊息
    assert doc["run"] is None and doc["summary"] is None
    assert not (tmp_path / "o").exists()                                      # 檢查在開跑前，不產生檔案


def test_config_mismatch_exit_1(runs, snap, capsys):
    code, doc, _ = call(capsys, ["run", "--snapshot", str(snap), "--zones", "canteen", "--seed", "5",
                                 "--out", str(runs["out_json"]), "--json"])
    assert code == 1 and "請換一個 --out" in doc["error"]


@pytest.mark.parametrize("cmd", ["stats", "summarize"])
def test_missing_out_exit_1(tmp_path, capsys, cmd):
    code, doc, err = call(capsys, [cmd, "--out", str(tmp_path / "none"), "--json"])
    assert code == 1 and doc["command"] == cmd and doc["exit_code"] == 1 and doc["error"]


def test_missing_snapshot_traceback_exit_1(tmp_path, capsys):
    code, doc, err = call(capsys, ["run", "--snapshot", str(tmp_path / "nosnap"), "--out", str(tmp_path / "o"),
                                   "--json"])
    assert code == 1 and "FileNotFoundError" in doc["error"] and "Traceback" in err


@pytest.mark.parametrize("argv", [["run", "--reps", "x", "--json"], ["stats", "--json"], ["stats", "--js"],
                                  ["bogus", "--json"]])
def test_argparse_error_exit_2_with_json(argv, capsys):
    with pytest.raises(SystemExit) as e:
        rx.main(argv)
    captured = capsys.readouterr()
    doc = strict(captured.out)
    assert e.value.code == rx.EXIT_ARGPARSE and doc["exit_code"] == 2 and doc["error"].startswith("用法錯誤")
    assert "error:" in captured.err


def test_argparse_error_without_json_stdout_empty(capsys):
    with pytest.raises(SystemExit) as e:
        rx.main(["stats"])
    assert e.value.code == 2 and capsys.readouterr().out == ""
