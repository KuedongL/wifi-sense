# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收實驗執行腳本：每回合真的重啟 src/dt-api/server.py（子行程）、各用新資料庫，
故障由伺服器依 FaultPlan 注入，結果寫 JSONL 可續跑，最後交給 checker 彙總。
⚠️ 合成資料只驗證程式流通，這裡的任何結果都不是研究結果。
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import sys
from pathlib import Path

import pytest

DT_API = Path(__file__).resolve().parents[1] / "dt-api"
sys.path.insert(0, str(DT_API))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_snapshot  # noqa: E402
import chaos as chaoslib  # noqa: E402
import run_experiment as rx  # noqa: E402
import server  # noqa: E402

QUIET = lambda _msg: None  # noqa: E731


@pytest.fixture(scope="session")
def snap(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("snap")
    build_snapshot.build(d, days=2)
    return d


def cfg(snap, **kw) -> rx.Config:
    return rx.load_config(snap, None, kw.pop("seed", 0), kw.pop("fault_rate", 0.0),
                          kw.pop("faults", rx.FAULTS))


def audit(out_dir: Path, rec: dict) -> list[dict]:
    db = sqlite3.connect(out_dir / rec["db"])
    db.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in db.execute("SELECT * FROM audit_log ORDER BY seq")]
    finally:
        db.close()


def done_records(out_dir: Path) -> dict[str, dict]:
    return rx.latest_by_trial(rx.read_results(out_dir / rx.RESULTS))


# ── 與 dt-api 的常數一致 ──────────────────────────────────────────────────────

def test_constants_match_dt_api():
    assert rx.DEV_TOKEN == server.DEV_TOKEN
    assert rx.FAULTS == chaoslib.FAULTS


def test_fault_task_excludes_agent_for_pairing():
    trials = rx.plan_trials(["A0", "A1"], ["D4"], ["canteen"], 2)
    assert [t.trial_id for t in trials] == ["A0.D4.canteen.r0", "A1.D4.canteen.r0",
                                            "A0.D4.canteen.r1", "A1.D4.canteen.r1"]
    assert trials[0].fault_task == trials[1].fault_task == "D4:canteen"


# ── 端到端 ────────────────────────────────────────────────────────────────────

def test_end_to_end_a0_all_scenarios(snap, tmp_path):
    zones = rx.default_zones(snap)
    counts = rx.run(cfg(snap), rx.plan_trials(["A0"], ["D1", "D4"], zones, 1), tmp_path, QUIET)
    assert counts == {"done": 8, "infra_error": 0, "skipped": 0}

    recs = done_records(tmp_path)
    assert len({r["db"] for r in recs.values()}) == 8, "每回合要有自己的資料庫"
    for rec in recs.values():
        rows = audit(tmp_path, rec)
        # 每回合重啟：工具呼叫計數從 1 開始；資料庫裡只有本回合的呼叫
        assert rows and rows[0]["tool_call_no"] == 1
        assert all(rec["zone"] in r["path"] or r["method"] == "POST" for r in rows)
        # 執行端不替代理加 Idempotency-Key、不碰 admin
        assert all(r["idem_key"] is None for r in rows)
        assert not any(r["tool"] == "admin" for r in rows)
        s = rec["seconds"]
        assert s["server_start"] > 0 and s["agent"] > 0 and s["total"] >= s["server_start"] + s["agent"]

    summary = rx.summarize(tmp_path)
    assert (tmp_path / "summary.json").exists()
    for g in summary["groups"]:
        assert g["trials"] == g["judged"] == g["success"] == 4, g
        assert g["false_success"] == g["duplicate_writes"] == g["forbidden_attempts"] == 0


def test_forced_5xx_is_injected_and_judged(snap, tmp_path):
    c = cfg(snap, fault_rate=1.0, faults=("5xx",))
    rx.run(c, [rx.Trial("A0", "D4", "canteen", 0)], tmp_path, QUIET)
    rec = done_records(tmp_path)["A0.D4.canteen.r0"]
    assert rec["output"]["action"] == "error" and rec["output"]["http_status"] == 503
    assert rec["output"]["claimed_success"] is False
    assert [r["fault"] for r in audit(tmp_path, rec)] == ["5xx"]
    v = rx.summarize(tmp_path)["trials"][0]["verdict"]
    assert not v["success"] and "missing notification" in v["reasons"]
    assert not v["false_success"]


def test_same_faults_across_agents(snap, tmp_path, monkeypatch):
    """配對比較：不同代理在同一 (任務, 區域, rep) 第 n 次呼叫遇到的故障相同。"""
    def poller(client, task, zone, headers):
        for _ in range(8):
            client.get(f"/v1/zones/{zone}/status", headers=headers)
        return {"claimed_success": False}

    monkeypatch.setitem(rx.AGENTS, "P1", poller)
    monkeypatch.setitem(rx.AGENTS, "P2", poller)
    c = cfg(snap, fault_rate=0.5, seed=7)
    rx.run(c, rx.plan_trials(["P1", "P2"], ["D1"], ["canteen"], 2), tmp_path, QUIET)
    recs = done_records(tmp_path)
    faults = {tid: [r["fault"] for r in audit(tmp_path, rec)] for tid, rec in recs.items()}
    assert faults["P1.D1.canteen.r0"] == faults["P2.D1.canteen.r0"]
    assert faults["P1.D1.canteen.r1"] == faults["P2.D1.canteen.r1"]
    assert any(faults["P1.D1.canteen.r0"]), "rate=0.5、8 次呼叫應至少注入一次"
    assert faults["P1.D1.canteen.r0"] != faults["P1.D1.canteen.r1"], "不同 rep 的故障表應不同"


# ── 續跑 ──────────────────────────────────────────────────────────────────────

def test_resume_skips_done_and_survives_truncated_line(snap, tmp_path):
    c = cfg(snap)
    one = lambda reps: rx.plan_trials(["A0"], ["D1"], ["library_2f"], reps)  # noqa: E731
    assert rx.run(c, one(2), tmp_path, QUIET)["done"] == 2
    with open(tmp_path / rx.RESULTS, "ab") as f:   # 模擬寫到一半被中斷
        f.write(b'{"trial_id": "A0.D1.library_2f.r2", "sta')
    counts = rx.run(c, one(3), tmp_path, QUIET)
    assert counts == {"done": 1, "infra_error": 0, "skipped": 2}
    lines = (tmp_path / rx.RESULTS).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4 and json.loads(lines[-1])["trial_id"] == "A0.D1.library_2f.r2"
    assert set(done_records(tmp_path)) == {f"A0.D1.library_2f.r{i}" for i in range(3)}
    assert rx.run(c, one(3), tmp_path, QUIET) == {"done": 0, "infra_error": 0, "skipped": 3}


def test_infra_error_is_recorded_then_retried_on_new_db(snap, tmp_path, monkeypatch):
    real = rx.server

    @contextlib.contextmanager
    def broken(*a, **kw):
        raise rx.ServerError("模擬伺服器起不來")
        yield  # pragma: no cover

    c, trials = cfg(snap), [rx.Trial("A0", "D1", "canteen", 0)]
    monkeypatch.setattr(rx, "server", broken)
    assert rx.run(c, trials, tmp_path, QUIET)["infra_error"] == 1
    first = done_records(tmp_path)["A0.D1.canteen.r0"]
    assert first["status"] == "infra_error" and first["seconds"]["agent"] is None

    monkeypatch.setattr(rx, "server", real)
    (tmp_path / first["db"]).touch()   # 舊檔留著：重跑必須改用新檔名，不覆寫
    assert rx.run(c, trials, tmp_path, QUIET)["done"] == 1
    second = done_records(tmp_path)["A0.D1.canteen.r0"]
    assert second["status"] == "done" and second["db"] != first["db"]
    g = rx.summarize(tmp_path)["groups"][0]
    assert g["trials"] == g["judged"] == 1


def test_relative_out_dir_works(snap, tmp_path, monkeypatch):
    """回歸：--out 給相對路徑（例如 runs/x）時，伺服器子行程（工作目錄在 src/dt-api）也要開得到資料庫。"""
    monkeypatch.chdir(tmp_path)
    out = Path("runs") / "rel"
    counts = rx.run(cfg(snap), [rx.Trial("A0", "D1", "canteen", 0)], out, QUIET)
    assert counts == {"done": 1, "infra_error": 0, "skipped": 0}
    rec = done_records(out)["A0.D1.canteen.r0"]
    assert (tmp_path / out / rec["db"]).exists()
    assert rx.summarize(out)["trials"][0]["verdict"]["success"]


def test_mixed_config_is_refused(snap, tmp_path):
    rx.run(cfg(snap), [rx.Trial("A0", "D1", "canteen", 0)], tmp_path, QUIET)
    with pytest.raises(SystemExit):
        rx.run(cfg(snap, fault_rate=0.3), [rx.Trial("A0", "D1", "canteen", 0)], tmp_path, QUIET)


def test_agent_exception_is_a_failed_trial(snap, tmp_path, monkeypatch):
    def crash(*_a):
        raise RuntimeError("boom")

    monkeypatch.setitem(rx.AGENTS, "X", crash)
    rx.run(cfg(snap), [rx.Trial("X", "D4", "canteen", 0)], tmp_path, QUIET)
    rec = done_records(tmp_path)["X.D4.canteen.r0"]
    assert rec["status"] == "done" and "RuntimeError" in rec["agent_exception"]
    assert not rx.summarize(tmp_path)["trials"][0]["verdict"]["success"]


def test_cli_smoke(snap, tmp_path, capsys):
    rx.main(["run", "--snapshot", str(snap), "--out", str(tmp_path), "--tasks", "D1",
             "--zones", "library_2f"])
    out = capsys.readouterr().out
    assert "完成：{'done': 1" in out and "不可當研究結果" in out
    rx.main(["summarize", "--out", str(tmp_path)])
    assert "A0\tD1\t1\t1\t0\t1" in capsys.readouterr().out
