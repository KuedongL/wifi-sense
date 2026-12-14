# -*- coding: utf-8 -*-
"""冒煙矩陣整合測試（草稿）：真的啟動 src/dt-api/server.py 子行程，驗證整條鏈跑得通。

伺服器每回合重啟 → FaultPlan 注入 → checker 判定 → result_stats 統計 → Markdown 報告，以及續跑。
不依賴網路：只連 127.0.0.1；環境變數故意設成連不上的 proxy，若有任何請求走 proxy 就會失敗。
⚠️ 合成資料只驗證程式流通，這裡的任何數字都不是研究結果。
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import run_experiment as rx  # noqa: E402
import smoke_matrix as sm  # noqa: E402

QUIET = lambda _msg: None  # noqa: E731
ZONE = "canteen"           # 劣化情境：D4 需要通知＋開單，故障最容易造成差異
REPS = 2


def audit(db: Path) -> list[dict]:
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute("SELECT * FROM audit_log ORDER BY seq")]
    finally:
        con.close()


@pytest.fixture(scope="module")
def smoke(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        mp.setenv(var, "http://127.0.0.1:9")      # discard 埠：走 proxy 的請求必定失敗
    mp.delenv("NO_PROXY", raising=False)
    mp.delenv("no_proxy", raising=False)
    out = tmp_path_factory.mktemp("smoke")
    try:
        combined = sm.run_smoke(out, zones=[ZONE], reps=REPS, log=QUIET)
        yield out, combined
    finally:
        mp.undo()


def test_matrix_shape(smoke):
    out, combined = smoke
    assert len(sm.DEFAULT_PLANS) >= 3
    assert [p["name"] for p in combined["plans"]] == [p.name for p in sm.DEFAULT_PLANS]
    per_plan = len(sm.TASKS) * REPS
    for p in combined["plans"]:
        assert p["last_invocation"] == {"done": per_plan, "infra_error": 0, "skipped": 0}
        for t in ("results.jsonl", "summary.json", "run_config.json"):
            assert (out / p["dir"] / t).exists(), (p["name"], t)
    assert (out / "smoke_summary.json").exists() and (out / "report.md").exists()
    assert combined["draft"] is True and "不可當研究結果" in combined["note"]


def test_every_trial_restarted_server_with_fresh_db(smoke):
    out, combined = smoke
    ports, dbs = set(), set()
    for p in combined["plans"]:
        recs = rx.latest_by_trial(rx.read_results(out / p["dir"] / rx.RESULTS))
        assert len(recs) == len(sm.TASKS) * REPS
        for rec in recs.values():
            assert rec["status"] == "done" and rec["agent"] == "A0"
            log = (out / p["dir"] / rec["log"]).read_text(encoding="utf-8", errors="replace")
            port = re.search(r"http://127\.0\.0\.1:(\d+)", log)
            assert port, log                                       # 每回合都有自己的伺服器行程紀錄
            ports.add(port.group(1))
            db = out / p["dir"] / rec["db"]
            dbs.add(db)
            rows = audit(db)
            assert rows and rows[0]["tool_call_no"] == 1           # 新行程：工具呼叫計數從 1 開始
            assert all(r["idem_key"] is None for r in rows)        # 不替代理補 Idempotency-Key
            assert not any(r["tool"] == "admin" for r in rows)
            s = rec["seconds"]
            assert s["server_start"] > 0 and s["agent"] > 0 and s["total"] > 0
    n = len(combined["plans"]) * len(sm.TASKS) * REPS
    assert len(dbs) == n, "每回合要有自己的資料庫"
    assert len(ports) >= 2, "伺服器應在不同回合各自啟動"


def test_faults_follow_each_plan(smoke):
    out, combined = smoke
    by = {p["name"]: p for p in combined["plans"]}
    assert by["nofault"]["injected_faults"] == {}
    injected_any = False
    for plan in sm.DEFAULT_PLANS:
        got = set(by[plan.name]["injected_faults"])
        assert got <= set(plan.faults), (plan.name, got)            # 只注入該組允許的故障
        injected_any |= bool(got)
    assert injected_any, "rate=0.5 的設定至少要注入一次故障"


def test_checker_judged_every_trial_and_stats_match(smoke):
    out, combined = smoke
    for p in combined["plans"]:
        summary = json.loads((out / p["dir"] / "summary.json").read_text(encoding="utf-8"))
        assert list(summary)[:3] == ["note", "groups", "trials"]   # 既有欄位不變
        assert all("verdict" in t for t in summary["trials"])
        groups = {(g["agent"], g["task"]): g for g in p["stats"]["groups"]}
        assert set(groups) == {("A0", t) for t in sm.TASKS}
        for (_, task), g in groups.items():
            verdicts = [t["verdict"] for t in summary["trials"] if t["task"] == task]
            assert g["judged"] == g["trials"] == REPS
            assert g["success"] == sum(v["success"] for v in verdicts)
            assert g["success_ci_low"] is not None and g["success_ci_high"] is not None
            assert g["forbidden_attempts"] == 0
        if p["name"] == "nofault":                                 # 無故障時 A0 每格都要過
            assert all(g["success"] == g["judged"] for g in groups.values())
            assert all(g["false_success"] == 0 for g in groups.values())


def test_report_has_warning_and_tables(smoke):
    out, combined = smoke
    md = (out / "report.md").read_text(encoding="utf-8")
    lines = md.splitlines()
    assert lines[0].startswith("# ") and "草稿" in lines[0]
    assert lines[2].startswith("> ⚠️") and "合成資料" in lines[2] and "不可當研究結果" in lines[2]
    assert lines[-1].startswith("⚠️") and "不可當研究結果" in lines[-1]
    for p in combined["plans"]:
        section = md.split(f"## {p['name']}\n", 1)[1].split("\n## ", 1)[0]
        assert f"seed={p['seed']}" in section and "實際注入的故障" in section
        for task in sm.TASKS:
            assert re.search(rf"^\| A0 \| {task} \| {REPS}／{REPS} \|", section, re.M), (p["name"], task)


def test_rerun_resumes_without_restarting_servers(smoke):
    out, combined = smoke
    before = (out / "report.md").read_text(encoding="utf-8")
    again = sm.run_smoke(out, zones=[ZONE], reps=REPS, log=QUIET)
    per_plan = len(sm.TASKS) * REPS
    assert all(p["last_invocation"] == {"done": 0, "infra_error": 0, "skipped": per_plan}
               for p in again["plans"])
    assert (out / "report.md").read_text(encoding="utf-8") == before   # 同樣的紀錄 → 同樣的報告
    for p in again["plans"]:
        lines = (out / p["dir"] / rx.RESULTS).read_text(encoding="utf-8").splitlines()
        assert len(lines) == per_plan                                   # 沒有多跑、沒有重複紀錄
