# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 result_audit 的獨立 CLI 補齊（草稿）：檔案模式（--manifest＋--results）與目錄模式結果一致、
各類問題計數與明細、--report／--json 不覆寫、缺檔與壞輸入回 3、不完整回 2、用法錯誤回 4（三者可區分）、
直接以腳本執行。紀錄沿用 test_result_audit 的手寫格式，不啟動伺服器。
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
import test_result_audit as base  # noqa: E402  （共用手寫紀錄的輔助函式）


@pytest.fixture
def full(tmp_path) -> Path:
    out = tmp_path / "out"
    base.make_plan(out)
    for s in base.SEEDS:
        base.write(out, s, [base.record(t, s) for t in base.all_trials()])
    return out


def files_args(out: Path, *seeds) -> list[str]:
    return ["--manifest", str(out / pf.MANIFEST_NAME), "--results",
            *[str(out / f"seed{s}" / rx.RESULTS) for s in (seeds or base.SEEDS)]]


def strip_paths(result: dict) -> dict:
    """比較兩種模式時略過只跟呼叫方式有關的欄位。"""
    return {k: v for k, v in result.items() if k not in ("out_dir", "mode", "results_by_seed")}


# ── 檔案模式與目錄模式一致 ────────────────────────────────────────────────────

def test_file_mode_complete_matches_directory_mode(full, capsys):
    assert ra.main(files_args(full)) == ra.EXIT_COMPLETE
    out = capsys.readouterr().out
    assert "結果：完整" in out and "不可當研究結果" in out and "檔案模式" in out
    by_files = ra.audit_files(full / pf.MANIFEST_NAME, [full / f"seed{s}" / rx.RESULTS for s in base.SEEDS])
    assert strip_paths(by_files) == strip_paths(ra.audit(full))
    assert by_files["results_by_seed"] == {str(s): str(full / f"seed{s}" / rx.RESULTS) for s in base.SEEDS}


def test_file_mode_every_issue_kind_counts_and_details(full, capsys):
    trials = base.all_trials()
    path = full / "seed0" / rx.RESULTS
    lines = path.read_text(encoding="utf-8").splitlines()
    rec_missing_field = json.loads(lines[2])
    del rec_missing_field["db"]
    rec_mismatch = base.record(trials[3], 0, fault_rate=0.9)
    keep = [l for l in lines if json.loads(l)["trial_id"] not in (trials[0], trials[2], trials[3])]
    path.write_text("\n".join(keep + [lines[1], json.dumps(rec_missing_field), json.dumps(rec_mismatch),
                                      '{"trial_id": "A0.D1.canteen.r0", "sta', json.dumps(base.record("A0.D9.x.r0", 0))])
                    + "\n", encoding="utf-8")
    assert ra.main(files_args(full)) == ra.EXIT_INCOMPLETE
    out = capsys.readouterr().out
    res = ra.audit_files(full / pf.MANIFEST_NAME, [full / f"seed{s}" / rx.RESULTS for s in base.SEEDS])
    assert base.kinds(res) == {"missing": 1, "duplicates": 1, "extra": 1, "bad_lines": 1,
                               "missing_fields": 1, "mismatched": 1}
    for label in ("缺漏 1 項", "重複 1 項", "多餘 1 項", "壞行 1 項", "欄位缺失 1 項", "設定不符 1 項"):
        assert label in out
    assert trials[0] in out and "fault_rate 應為 0.3" in out


def test_seed_not_given_counts_as_missing(full):
    res = ra.audit_files(full / pf.MANIFEST_NAME, [full / "seed0" / rx.RESULTS])
    assert not res["complete"] and res["counts"]["missing"] == base.PER_SEED
    assert all(it["seed"] == 1 for it in res["issues"]["missing"])


def test_unplanned_seed_file_is_extra(full, tmp_path):
    extra = tmp_path / "other" / "seed7" / rx.RESULTS
    base.write(tmp_path / "other", 7, [base.record(base.all_trials()[0], 7)])
    res = ra.audit_files(full / pf.MANIFEST_NAME, [full / f"seed{s}" / rx.RESULTS for s in base.SEEDS] + [extra])
    assert res["counts"]["extra"] == 1 and "規劃外 seed" in res["issues"]["extra"][0]["reason"]


def test_single_seed_file_outside_seed_dir(tmp_path):
    out = tmp_path / "one"
    c = pf.PreflightConfig(out_dir=out, seeds=(5,), reps=base.REPS, fault_rate=base.RATE, zones=base.ZONES)
    pf.write_manifest(pf.build_manifest(c, now=base.NOW), out / pf.MANIFEST_NAME)
    flat = tmp_path / "flat.jsonl"
    for t in base.all_trials():
        rx.append_result(flat, base.record(t, 5))
    res = ra.audit_files(out / pf.MANIFEST_NAME, [flat])
    assert res["complete"] and res["results_by_seed"] == {"5": str(flat)}


# ── --report／--json 不覆寫 ───────────────────────────────────────────────────

def test_report_and_json_written_without_overwrite(full, tmp_path, capsys):
    rep, js = tmp_path / "r" / "audit.txt", tmp_path / "r" / "audit.json"
    assert ra.main(files_args(full, 0) + ["--report", str(rep), "--json", str(js)]) == ra.EXIT_INCOMPLETE
    text = rep.read_text(encoding="utf-8")
    assert "不可當研究結果" in text and f"缺漏 {base.PER_SEED} 項" in text and "…另有" not in text   # 報告檔列全部明細
    assert json.loads(js.read_text(encoding="utf-8"))["counts"]["missing"] == base.PER_SEED
    capsys.readouterr()
    before = (rep.read_bytes(), js.read_bytes())
    assert ra.main(files_args(full) + ["--report", str(rep)]) == ra.EXIT_FILE_ERROR
    assert "已存在，不覆寫" in capsys.readouterr().err
    assert (rep.read_bytes(), js.read_bytes()) == before


def test_report_in_directory_mode(full, tmp_path):
    rep = tmp_path / "dir_audit.txt"
    assert ra.main(["--out", str(full), "--report", str(rep)]) == ra.EXIT_COMPLETE
    assert "結果：完整" in rep.read_text(encoding="utf-8")


# ── 壞輸入／缺檔（3）、不完整（2）、用法（4）可區分 ──────────────────────────

def test_missing_results_file_exits_3(full, capsys):
    assert ra.main(["--manifest", str(full / pf.MANIFEST_NAME), "--results", str(full / "nope.jsonl")]) \
        == ra.EXIT_FILE_ERROR
    assert "找不到 results 檔" in capsys.readouterr().err


@pytest.mark.parametrize("content,needle", [("{bad", "無法讀取 manifest"), ('{"x": 1}', "缺少 config")])
def test_bad_manifest_exits_3(full, tmp_path, capsys, content, needle):
    m = tmp_path / "m.json"
    m.write_text(content, encoding="utf-8")
    assert ra.main(["--manifest", str(m), "--results", str(full / "seed0" / rx.RESULTS)]) == ra.EXIT_FILE_ERROR
    assert needle in capsys.readouterr().err


def test_missing_manifest_exits_3(full, capsys):
    assert ra.main(["--manifest", str(full / "none.json"), "--results", str(full / "seed0" / rx.RESULTS)]) \
        == ra.EXIT_FILE_ERROR
    assert "找不到 manifest" in capsys.readouterr().err


def test_ambiguous_seed_and_duplicate_seed_exit_3(full, tmp_path, capsys):
    flat = tmp_path / "flat.jsonl"
    flat.write_text("", encoding="utf-8")
    assert ra.main(["--manifest", str(full / pf.MANIFEST_NAME), "--results", str(flat)]) == ra.EXIT_FILE_ERROR
    assert "無法判斷" in capsys.readouterr().err
    dup = tmp_path / "x" / "seed0" / rx.RESULTS
    dup.parent.mkdir(parents=True)
    dup.write_text("", encoding="utf-8")
    assert ra.main(files_args(full, 0) + [str(dup)]) == ra.EXIT_FILE_ERROR
    assert "都對應到 seed0" in capsys.readouterr().err


@pytest.mark.parametrize("args", [
    [],                                                       # 兩種模式都沒給
    ["--out", "x", "--results", "y"],                         # 兩種模式都給
    ["--results", "y"],                                       # 檔案模式缺 --manifest
])
def test_usage_errors_exit_4(args, capsys):
    with pytest.raises(SystemExit) as e:
        ra.main(args)
    assert e.value.code == ra.EXIT_USAGE and "用法錯誤" in capsys.readouterr().err


def test_exit_codes_are_distinct():
    assert len({ra.EXIT_COMPLETE, ra.EXIT_INCOMPLETE, ra.EXIT_FILE_ERROR, ra.EXIT_USAGE}) == 4
    assert ra.EXIT_COMPLETE == 0 and 0 not in (ra.EXIT_INCOMPLETE, ra.EXIT_FILE_ERROR, ra.EXIT_USAGE)


def test_runs_as_script(full):
    cmd = [sys.executable, str(HERE / "result_audit.py")]
    p = subprocess.run(cmd + files_args(full), capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0 and "結果：完整" in p.stdout
    p = subprocess.run(cmd + files_args(full, 0), capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == ra.EXIT_INCOMPLETE and "結果：不完整" in p.stdout
