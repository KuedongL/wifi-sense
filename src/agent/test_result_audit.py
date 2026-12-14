# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 result_audit（草稿）：完整、缺漏、重跑、重複、多餘、壞行、欄位缺失、設定不符、
檔案錯誤與用法錯誤的結束代碼。紀錄是照 run_experiment 的格式手寫的，不啟動伺服器。
⚠️ 合成資料只驗證程式流通，這裡的任何結果都不是研究結果。
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import experiment_preflight as pf  # noqa: E402
import result_audit as ra  # noqa: E402
import run_experiment as rx  # noqa: E402

NOW = dt.datetime(2026, 12, 14, tzinfo=dt.timezone.utc)
SEEDS, ZONES, REPS, RATE = (0, 1), ("canteen", "eng_3f"), 2, 0.3
PER_SEED = 1 * 2 * len(ZONES) * REPS           # 代理 × 任務 × 區域 × rep


def make_plan(out: Path) -> dict:
    c = pf.PreflightConfig(out_dir=out, seeds=SEEDS, reps=REPS, fault_rate=RATE, zones=ZONES)
    m = pf.build_manifest(c, now=NOW)
    pf.write_manifest(m, out / pf.MANIFEST_NAME)
    return m


def record(trial_id: str, seed: int, status: str = "done", **over) -> dict:
    agent, task, zone, rep = trial_id.split(".")
    rec = {"schema": 1, "config_id": "x", "trial_id": trial_id, "agent": agent, "task": task, "zone": zone,
           "rep": int(rep[1:]), "fault_task": f"{task}:{zone}", "seed": seed, "fault_rate": RATE,
           "faults": list(rx.FAULTS), "t0": "2027-09-08T10:30:00+00:00",
           "db": f"dbs/{trial_id}.a0.sqlite", "log": f"logs/{trial_id}.a0.log", "status": status,
           "seconds": {"server_start": 1.0, "agent": 0.1 if status == "done" else None, "total": 1.2}}
    if status == "done":
        rec["output"] = {"claimed_success": True}
    else:
        rec["error"] = "模擬伺服器起不來"
    rec.update(over)
    return rec


def write(out: Path, seed: int, recs: list[dict]) -> Path:
    path = out / f"seed{seed}" / rx.RESULTS
    for r in recs:
        rx.append_result(path, r)
    return path


def all_trials() -> list[str]:
    return [t.trial_id for t in rx.plan_trials(["A0"], ["D1", "D4"], list(ZONES), REPS)]


@pytest.fixture
def full(tmp_path) -> Path:
    out = tmp_path / "out"
    make_plan(out)
    for s in SEEDS:
        write(out, s, [record(t, s) for t in all_trials()])
    return out


def kinds(result: dict) -> dict[str, int]:
    return {k: v for k, v in result["counts"].items() if k in ra.ISSUE_KINDS and v}


# ── 完整 ──────────────────────────────────────────────────────────────────────

def test_complete_run(full, capsys):
    r = ra.audit(full)
    assert r["complete"] and kinds(r) == {}
    assert r["counts"]["expected"] == r["counts"]["done"] == r["counts"]["records"] == PER_SEED * len(SEEDS)
    assert r["draft"] is True and "不可當研究結果" in r["warning"]
    assert ra.main(["--out", str(full)]) == ra.EXIT_COMPLETE
    out = capsys.readouterr().out
    assert out.startswith("⚠️") and "不可當研究結果" in out and "完整" in out


def test_infra_error_then_done_is_a_normal_retry(full):
    t = all_trials()[0]
    path = full / "seed0" / rx.RESULTS
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join([json.dumps(record(t, 0, "infra_error"))] + lines) + "\n", encoding="utf-8")
    r = ra.audit(full)
    assert r["complete"] and r["counts"]["retried"] == 1 and r["retried"][0]["attempts"] == 2


# ── 缺漏 ──────────────────────────────────────────────────────────────────────

def test_missing_trial_and_infra_only_trial(tmp_path):
    out = tmp_path / "out"
    make_plan(out)
    trials = all_trials()
    write(out, 0, [record(t, 0) for t in trials[:-2]] + [record(trials[-1], 0, "infra_error")])
    write(out, 1, [record(t, 1) for t in trials])
    r = ra.audit(out)
    assert not r["complete"] and kinds(r) == {"missing": 2}
    reasons = {m["trial_id"]: m["reason"] for m in r["issues"]["missing"]}
    assert reasons[trials[-2]] == "沒有任何紀錄" and "infra_error" in reasons[trials[-1]]
    assert ra.main(["--out", str(out)]) == ra.EXIT_INCOMPLETE


def test_seed_directory_not_started(tmp_path):
    out = tmp_path / "out"
    make_plan(out)
    write(out, 0, [record(t, 0) for t in all_trials()])
    r = ra.audit(out)
    assert r["counts"]["missing"] == PER_SEED and {m["seed"] for m in r["issues"]["missing"]} == {1}


# ── 重複 ──────────────────────────────────────────────────────────────────────

def test_two_done_records_are_duplicates(full):
    t = all_trials()[3]
    write(full, 1, [record(t, 1)])
    r = ra.audit(full)
    assert kinds(r) == {"duplicates": 1}
    (d,) = r["issues"]["duplicates"]
    assert d["trial_id"] == t and d["seed"] == 1 and len(d["lines"]) == 2


# ── 多餘 ──────────────────────────────────────────────────────────────────────

def test_unplanned_trial_and_unplanned_files(full):
    write(full, 0, [record("A0.D1.library_2f.r0", 0), record("A0.D1.canteen.r5", 0)])
    write(full, 9, [record(all_trials()[0], 9)])                      # 規劃外的 seed 子目錄
    rx.append_result(full / rx.RESULTS, record(all_trials()[0], 0))   # 根目錄的結果檔
    r = ra.audit(full)
    assert kinds(r) == {"extra": 4}
    tids = {e.get("trial_id") for e in r["issues"]["extra"]}
    assert {"A0.D1.library_2f.r0", "A0.D1.canteen.r5"} <= tids
    files = {Path(e["file"]).parent.name for e in r["issues"]["extra"] if "trial_id" not in e}
    assert files == {"seed9", "out"}


# ── 壞行 ──────────────────────────────────────────────────────────────────────

def test_unparseable_lines(full):
    path = full / "seed0" / rx.RESULTS
    with open(path, "a", encoding="utf-8") as f:
        f.write("[1, 2, 3]\n\n")                                       # 合法 JSON 但不是物件；空白行略過
        f.write('{"trial_id": "A0.D1.canteen.r0", "sta')              # 中斷時寫到一半
    r = ra.audit(full)
    assert kinds(r) == {"bad_lines": 2}
    assert sorted(b["line"] for b in r["issues"]["bad_lines"]) == [PER_SEED + 1, PER_SEED + 3]


# ── 欄位缺失 ──────────────────────────────────────────────────────────────────

def test_missing_fields(tmp_path):
    out = tmp_path / "out"
    make_plan(out)
    trials = all_trials()
    recs = [record(t, 0) for t in trials]
    del recs[0]["seconds"]
    recs[1]["output"] = {}
    del recs[2]["db"]
    no_id = record(trials[3], 0)
    del no_id["trial_id"]
    write(out, 0, recs + [no_id])
    write(out, 1, [record(t, 1) for t in trials])
    r = ra.audit(out)
    assert kinds(r) == {"missing_fields": 4}
    by_line = {m["line"]: m["fields"] for m in r["issues"]["missing_fields"]}
    assert "seconds" in by_line[1] and "seconds.total" in by_line[1]
    assert by_line[2] == ["output.claimed_success"]
    assert by_line[3] == ["db"]
    assert by_line[PER_SEED + 1] == ["trial_id"]


# ── 設定不符 ──────────────────────────────────────────────────────────────────

def test_mismatched_values(full):
    t = all_trials()
    path = full / "seed1" / rx.RESULTS
    recs = [record(x, 1) for x in t]
    recs[0]["seed"] = 0                       # 放錯 seed 子目錄
    recs[1]["fault_rate"] = 0.5               # 與規劃不同的故障率
    recs[2]["rep"] = 9                        # 與 trial_id 不一致
    recs[3]["faults"] = ["5xx"]
    path.write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")
    r = ra.audit(full)
    assert kinds(r) == {"mismatched": 4}
    assert sorted((m["field"], repr(m["got"])) for m in r["issues"]["mismatched"]) == sorted([
        ("seed", "0"), ("fault_rate", "0.5"), ("rep", "9"), ("faults", "['5xx']")])


# ── 摘要 ──────────────────────────────────────────────────────────────────────

def test_summary_lists_every_issue_kind(full):
    write(full, 0, [record("A0.D1.library_2f.r0", 0), record(all_trials()[0], 0)])
    with open(full / "seed1" / rx.RESULTS, "a", encoding="utf-8") as f:
        f.write("garbage\n")
    text = ra.format_summary(ra.audit(full))
    assert "不完整" in text and "多餘 1 項" in text and "重複 1 項" in text and "壞行 1 項" in text
    assert text.splitlines()[0].startswith("⚠️")


def test_summary_truncates_long_lists(tmp_path):
    out = tmp_path / "out"
    make_plan(out)
    text = ra.format_summary(ra.audit(out), limit=3)
    assert f"缺漏 {PER_SEED * len(SEEDS)} 項" in text and f"另有 {PER_SEED * len(SEEDS) - 3} 項" in text


# ── 結束代碼：檔案錯誤（3）與用法錯誤（4）────────────────────────────────────

def test_file_errors_exit_3(tmp_path, capsys):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert ra.main(["--out", str(empty)]) == ra.EXIT_FILE_ERROR                    # 沒有 manifest
    assert ra.main(["--out", str(tmp_path / "nope")]) == ra.EXIT_FILE_ERROR        # 目錄不存在
    assert ra.main(["--out", str(empty), "--manifest", str(tmp_path / "m.json")]) == ra.EXIT_FILE_ERROR
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    assert ra.main(["--out", str(empty), "--manifest", str(tmp_path / "bad.json")]) == ra.EXIT_FILE_ERROR
    err = capsys.readouterr().err
    assert err.count("檔案錯誤") == 4


def test_manifest_without_zones_is_a_file_error(tmp_path, capsys):
    out = tmp_path / "out"
    m = pf.build_manifest(pf.PreflightConfig(out_dir=out, seeds=(0,), reps=1, fault_rate=0.3), now=NOW)
    pf.write_manifest(m, out / pf.MANIFEST_NAME)
    assert ra.main(["--out", str(out)]) == ra.EXIT_FILE_ERROR
    assert "沒有記錄區域" in capsys.readouterr().err


def test_usage_error_exits_4(capsys):
    with pytest.raises(SystemExit) as ei:
        ra.main([])
    assert ei.value.code == ra.EXIT_USAGE and "用法錯誤" in capsys.readouterr().err
    with pytest.raises(SystemExit) as ei:
        ra.main(["--out", "x", "--bogus"])
    assert ei.value.code == ra.EXIT_USAGE


def test_json_output_and_no_overwrite(full, capsys):
    target = full / "audit.json"
    assert ra.main(["--out", str(full), "--json", str(target)]) == ra.EXIT_COMPLETE
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["complete"] is True and data["draft"] is True
    before = target.read_bytes()
    assert ra.main(["--out", str(full), "--json", str(target)]) == ra.EXIT_FILE_ERROR
    assert target.read_bytes() == before and "不覆寫" in capsys.readouterr().err


def test_explicit_manifest_and_latest_manifest(full):
    """有多份 manifest 時預設取編號最大的；也可用 --manifest 指定。"""
    second = pf.build_manifest(pf.PreflightConfig(out_dir=full, seeds=SEEDS, reps=REPS, fault_rate=RATE,
                                                  zones=ZONES, resume=True), now=NOW)
    p2 = pf.write_manifest(second, full / pf.MANIFEST_NAME)
    assert p2.name == "preflight_manifest.1.json"
    assert ra.audit(full)["manifest"] == str(p2)
    assert ra.audit(full, full / pf.MANIFEST_NAME)["manifest"] == str(full / pf.MANIFEST_NAME)


def test_audit_never_writes_into_out_dir(full):
    before = sorted((p, p.stat().st_mtime_ns) for p in full.rglob("*"))
    ra.audit(full)
    ra.main(["--out", str(full)])
    assert sorted((p, p.stat().st_mtime_ns) for p in full.rglob("*")) == before
