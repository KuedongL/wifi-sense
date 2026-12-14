# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 result_breakdown 的 results.jsonl 模式 CLI（草稿）：
- 真跑一個小矩陣（A0 × D1/D4 × canteen），--results 重新判分的結果與 summarize 後 --inputs 相同，且不寫任何檔、不改資料庫。
- --summary 提供判定；不一致時報錯。
- 合成兩代理資料：--pair、--holm opt-in（預設關閉）、--csv 沿用既有匯出。
- --out／--csv 已存在就拒絕（非零、什麼都不寫）；壞輸入、缺檔、缺欄位、無法判分回 3；用法錯誤回 4。
⚠️ 合成資料只驗證程式流通，任何數字都不可當研究結果。
"""

from __future__ import annotations

import csv
import io
import json
import shutil
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "dt-api"))

import build_snapshot  # noqa: E402
import result_breakdown as rb  # noqa: E402
import run_experiment as rx  # noqa: E402


# ── 真跑的小矩陣（每回合啟動一次伺服器）────────────────────────────────────────

@pytest.fixture(scope="module")
def real_run(tmp_path_factory) -> Path:
    snap = tmp_path_factory.mktemp("snap_bd_cli")
    build_snapshot.build(snap, days=2)
    out = tmp_path_factory.mktemp("bd_cli") / "runs"
    cfg = rx.load_config(snap, None, 0, 0.3, tuple(rx.FAULTS))
    rx.run(cfg, rx.plan_trials(["A0"], ["D1", "D4"], ["canteen"], 1), out / "seed0", log=lambda m: None)
    return out


def tree_state(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def without_sources(res: dict) -> dict:
    return {k: v for k, v in res.items() if k != "sources"}


def test_rejudge_matches_summarize_and_writes_nothing(real_run, tmp_path):
    before = tree_state(real_run)
    by_results = rb.breakdown_rows(rb.load_results([real_run]))
    assert tree_state(real_run) == before                     # 不寫 summary.json、不改資料庫
    copy = tmp_path / "copy"
    shutil.copytree(real_run, copy)
    rx.summarize(copy / "seed0")
    by_summary = rb.breakdown([copy])
    assert without_sources(by_results) == without_sources(by_summary)
    assert by_results["trials"] == 2 and by_results["sources"][0].endswith("seed0/results.jsonl")


def test_cli_results_mode_markdown_and_csv(real_run, tmp_path, capsys):
    md, cv = tmp_path / "o" / "b.md", tmp_path / "o" / "b.csv"
    assert rb.main(["--results", str(real_run), "--out", str(md), "--csv", str(cv)]) == rb.EXIT_OK
    printed = capsys.readouterr().out
    text = md.read_text(encoding="utf-8")
    assert printed == text + "\n"
    for h in ("## 依區域分層", "## 依故障類型分層", "## 失敗原因", "## 時長統計（秒）"):
        assert h in text
    assert "不可當研究結果" in text and "Holm" not in text
    rows = list(csv.DictReader(io.StringIO(cv.read_text(encoding="utf-8-sig"))))
    assert tuple(rows[0]) == rb.CSV_COLUMNS and all("合成數字不可當研究結果" in r["note"] for r in rows)


def test_summary_supplies_verdicts(real_run, tmp_path):
    copy = tmp_path / "copy"
    shutil.copytree(real_run, copy)
    summary = rx.summarize(copy / "seed0")
    for t in summary["trials"]:                               # 刻意改判定，證明確實取自 summary
        if "verdict" in t:
            t["verdict"]["success"] = not t["verdict"]["success"]
    sp = copy / "seed0" / "summary.json"
    sp.write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
    flipped = rb.load_results([copy], [sp])
    judged = rb.load_results([real_run])
    assert [r["verdict"]["success"] for r in flipped] == [not r["verdict"]["success"] for r in judged]


def test_summary_inconsistent_is_file_error(real_run, tmp_path, capsys):
    copy = tmp_path / "copy"
    shutil.copytree(real_run, copy)
    sp = copy / "seed0" / "summary.json"
    sp.write_text(json.dumps({"trials": []}), encoding="utf-8")
    assert rb.main(["--results", str(copy), "--summary", str(sp)]) == rb.EXIT_FILE_ERROR
    assert "沒有" in (err := capsys.readouterr().err) and "done 判定" in err


def test_rejudge_needs_run_config_and_db(real_run, tmp_path, capsys):
    copy = tmp_path / "copy"
    shutil.copytree(real_run, copy)
    (copy / "seed0" / "run_config.json").rename(copy / "seed0" / "run_config.bak")
    assert rb.main(["--results", str(copy)]) == rb.EXIT_FILE_ERROR
    assert "沒有 run_config.json" in capsys.readouterr().err
    (copy / "seed0" / "run_config.bak").rename(copy / "seed0" / "run_config.json")
    d4 = next(r for r in rx.read_results(copy / "seed0" / rx.RESULTS) if r["task"] == "D4")
    (copy / "seed0" / d4["db"]).rename(copy / "seed0" / "moved.sqlite")
    assert rb.main(["--results", str(copy)]) == rb.EXIT_FILE_ERROR
    assert "資料庫不存在" in capsys.readouterr().err
    assert not (copy / "seed0" / d4["db"]).exists()           # 沒有被 sqlite 偷偷建出空檔


# ── 合成兩代理：配對與 Holm（用 --summary 提供判定，不需要伺服器）────────────────

def rec(agent, task="D1", rep=0, status="done"):
    return {"trial_id": f"{agent}.{task}.canteen.r{rep}", "agent": agent, "task": task, "zone": "canteen",
            "rep": rep, "status": status, "seconds": {"server_start": 1.0, "agent": 0.1, "total": 1.2}}


@pytest.fixture
def two_agents(tmp_path) -> tuple[Path, Path]:
    d = tmp_path / "syn" / "seed0"
    d.mkdir(parents=True)
    recs, trials = [], []
    for i in range(6):                                        # D1：A0 才成功 6 次 → p=0.03125
        for a in ("A0", "A1"):
            r = rec(a, rep=i)
            recs.append(r)
            trials.append({**r, "verdict": {"success": a == "A0", "reasons": [] if a == "A0" else ["錯"],
                                             "false_success": False, "duplicate_writes": 0, "forbidden_attempts": 0}})
    recs.append(rec("A0", "D4", 0, "infra_error"))
    (d / rx.RESULTS).write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
    (d / "summary.json").write_text(json.dumps({"trials": trials}), encoding="utf-8")
    return d.parent, d / "summary.json"


def test_pair_and_holm_opt_in(two_agents, capsys):
    root, sp = two_agents
    assert rb.main(["--results", str(root), "--summary", str(sp), "--pair", "A0", "A1"]) == rb.EXIT_OK
    plain = capsys.readouterr().out
    assert "## 配對比較：A0（A）vs A1（B）" in plain and "Holm" not in plain
    assert rb.main(["--results", str(root), "--summary", str(sp), "--pair", "A0", "A1", "--holm"]) == rb.EXIT_OK
    holm = capsys.readouterr().out
    # 比較族＝整體＋D1（A1 沒有 D4，無配對）→ m＝2，兩個 p 都是 0.03125 → 校正後 0.0625
    assert "| D1 | 6 | 6 | 0 | 0.03125 | 0.0625 |" in holm and "Holm 校正 p＝0.0625（m＝2）" in holm
    assert "不可當研究結果" in holm


def test_results_mode_matches_inputs_mode_on_same_data(two_agents):
    root, sp = two_agents
    a = rb.breakdown_rows(rb.load_results([root], [sp]), ("A0", "A1"), holm_correction=True)
    # 同一份資料若已有 summary.json，--inputs 模式應得到相同的分層與配對（infra_error 列 summary 裡沒有，另算）
    assert a["pair"]["a_only"] == 6 and a["pair"]["holm"]["m"] == 2
    assert sum(s["infra_error"] for s in a["strata"]) == 1


def test_out_exists_refused_before_writing_anything(two_agents, tmp_path, capsys):
    root, sp = two_agents
    md, cv = tmp_path / "b.md", tmp_path / "b.csv"
    md.write_text("舊內容", encoding="utf-8")
    assert rb.main(["--results", str(root), "--summary", str(sp), "--out", str(md), "--csv", str(cv)]) \
        == rb.EXIT_FILE_ERROR
    assert "已存在，不覆寫" in capsys.readouterr().err
    assert md.read_text(encoding="utf-8") == "舊內容" and not cv.exists()


# ── 壞輸入、缺檔（3）與用法（4）──────────────────────────────────────────────

def test_bad_inputs_exit_3(tmp_path, capsys):
    assert rb.main(["--results", str(tmp_path / "nope")]) == rb.EXIT_FILE_ERROR
    assert "找不到輸入" in capsys.readouterr().err
    (tmp_path / "empty").mkdir()
    assert rb.main(["--results", str(tmp_path / "empty")]) == rb.EXIT_FILE_ERROR
    assert "沒有任何 results.jsonl" in capsys.readouterr().err
    bad = tmp_path / "bad" / rx.RESULTS
    bad.parent.mkdir()
    bad.write_text(json.dumps(rec("A0")) + "\n{斷掉\n", encoding="utf-8")
    assert rb.main(["--results", str(bad)]) == rb.EXIT_FILE_ERROR
    assert "第 2 行不是合法的 JSON" in capsys.readouterr().err
    bad.write_text(json.dumps({"trial_id": "x", "agent": "A0"}) + "\n", encoding="utf-8")
    assert rb.main(["--results", str(bad)]) == rb.EXIT_FILE_ERROR
    err = capsys.readouterr().err
    assert "缺欄位" in err and "task" in err


def test_summary_errors_exit_3(two_agents, tmp_path, capsys):
    root, sp = two_agents
    assert rb.main(["--results", str(root), "--summary", str(tmp_path / "none.json")]) == rb.EXIT_FILE_ERROR
    assert "找不到 summary" in capsys.readouterr().err
    stray = tmp_path / "elsewhere" / "summary.json"
    stray.parent.mkdir()
    stray.write_text('{"trials": []}', encoding="utf-8")
    assert rb.main(["--results", str(root), "--summary", str(stray)]) == rb.EXIT_FILE_ERROR
    assert "沒有對應的 results.jsonl" in capsys.readouterr().err
    sp.write_text("{壞", encoding="utf-8")
    assert rb.main(["--results", str(root), "--summary", str(sp)]) == rb.EXIT_FILE_ERROR
    assert "無法讀取 summary" in capsys.readouterr().err


@pytest.mark.parametrize("args", [
    [],                                                   # 兩種模式都沒給
    ["--inputs", "a", "--results", "b"],                  # 兩種都給
    ["--inputs", "a", "--summary", "s.json"],             # --summary 只能配 --results
    ["--results", "a", "--holm"],                         # --holm 需要 --pair
])
def test_usage_errors_exit_4(args, capsys):
    with pytest.raises(SystemExit) as e:
        rb.main(args)
    assert e.value.code == rb.EXIT_USAGE and "用法錯誤" in capsys.readouterr().err


def test_inputs_mode_unchanged(two_agents, capsys):
    root, _ = two_agents
    assert rb.main(["--inputs", str(root)]) == rb.EXIT_OK      # 既有 summary.json 模式照舊
    assert "## 依區域分層" in capsys.readouterr().out
