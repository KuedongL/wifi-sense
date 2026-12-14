# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收每回合故障紀錄與依故障類型分層（草稿）：
- runner 依同一組 FaultPlan 參數重算的故障，與伺服器實際注入（audit_log）一致（真的啟動伺服器）。
- fault_events／fault_types／any_fault 正確；未授權呼叫也推進序號但不注入；admin 不參與故障；
  對應不到工具的請求標 unknown。
- 向後相容：config_id 不變、舊格式 results 可續跑、舊 summary 分層歸 not_recorded。
- 故障分層：多故障在每種各計一次、無故障歸 none、Markdown 有章節。
⚠️ 合成資料只驗證程式流通，這裡的任何結果都不是研究結果。
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import httpx
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "dt-api"))

import build_snapshot  # noqa: E402
import chaos  # noqa: E402
import fault_events as fe  # noqa: E402
import result_breakdown as rb  # noqa: E402
import run_experiment as rx  # noqa: E402
import server  # noqa: E402

AUTH = {"Authorization": f"Bearer {server.DEV_TOKEN}"}


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_faults")
    build_snapshot.build(d, days=2)
    return d


def cfg_for(snap: Path, seed: int, rate: float, faults=rx.FAULTS) -> rx.Config:
    return rx.load_config(snap, None, seed, rate, tuple(faults))


def audit_rows(out_dir: Path, rec: dict) -> list[dict]:
    con = sqlite3.connect(out_dir / rec["db"])
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute("SELECT tool, tool_call_no, status, fault FROM audit_log ORDER BY seq")]
    finally:
        con.close()


# ── 與伺服器實際注入一致（真的啟動伺服器）──────────────────────────────────────

@pytest.mark.parametrize("task", ["D1", "D4"])
def test_rate_one_matches_server_audit(tmp_path, snap, task):
    """故障率 1.0：每個授權工具呼叫都會被注入；runner 的事件要與 audit_log 逐筆相同（含 HTTP 狀態）。"""
    rec = rx.run_trial(cfg_for(snap, 7, 1.0), rx.Trial("A0", task, "canteen", 0), tmp_path)
    assert rec["status"] == "done" and rec["fault_check"]["status"] == "match"
    rows = audit_rows(tmp_path, rec)
    assert rows and all(r["fault"] for r in rows)                        # rate=1：每次都有故障
    assert [(e["tool"], e["n"], e["fault"], e["http_status"]) for e in rec["fault_events"]] == \
        [(r["tool"], r["tool_call_no"], r["fault"], r["status"]) for r in rows]
    assert rec["fault_types"] == sorted({r["fault"] for r in rows}) and rec["any_fault"] is True
    assert rec["tool_calls"] == {t: sum(r["tool"] == t for r in rows) for t in {r["tool"] for r in rows}}


def test_rate_zero_records_no_faults(tmp_path, snap):
    rec = rx.run_trial(cfg_for(snap, 0, 0.0), rx.Trial("A0", "D4", "canteen", 0), tmp_path)
    assert rec["fault_events"] == [] and rec["fault_types"] == [] and rec["any_fault"] is False
    assert rec["fault_check"] == {"status": "match", "audit_faults": 0}
    assert sum(rec["tool_calls"].values()) == len(audit_rows(tmp_path, rec)) > 0


def test_partial_rate_matches_across_seeds_and_reps(tmp_path, snap):
    """故障率 0.5、不同 seed／rep／區域：每回合都與 audit_log 一致，且至少有一回合有、有一回合沒有故障。"""
    seen_any = []
    for seed, zone, rep in [(1, "canteen", 0), (2, "eng_3f", 1), (3, "admin_1f", 0), (4, "library_2f", 2)]:
        cfg = cfg_for(snap, seed, 0.5)
        for task in ("D1", "D4"):
            rec = rx.run_trial(cfg, rx.Trial("A0", task, zone, rep), tmp_path)
            assert rec["fault_check"]["status"] == "match", (seed, zone, task, rec["fault_check"])
            assert rec["fault_types"] == sorted({e["fault"] for e in rec["fault_events"]})
            seen_any.append(rec["any_fault"])
    assert any(seen_any) and not all(seen_any)


def test_restricted_fault_list_is_respected(tmp_path, snap):
    rec = rx.run_trial(cfg_for(snap, 5, 1.0, faults=("stale",)), rx.Trial("A0", "D1", "canteen", 0), tmp_path)
    assert rec["fault_check"]["status"] == "match"
    assert set(rec["fault_types"]) <= {"stale"}                           # 只有 get_zone_status 可能 stale


def test_infra_error_trial_has_empty_fault_fields(tmp_path, snap, monkeypatch):
    def broken(*a, **k):
        raise rx.ServerError("模擬起不來")
    monkeypatch.setattr(rx, "server", broken)
    rec = rx.run_trial(cfg_for(snap, 0, 1.0), rx.Trial("A0", "D1", "canteen", 0), tmp_path)
    assert rec["status"] == "infra_error" and rec["fault_events"] == [] and rec["any_fault"] is False
    assert rec["fault_check"]["status"] == "unavailable"


def test_cross_check_detects_mismatch(tmp_path, snap):
    rec = rx.run_trial(cfg_for(snap, 7, 1.0), rx.Trial("A0", "D1", "canteen", 0), tmp_path)
    forged = {**rec, "fault_events": rec["fault_events"][1:]}            # 少一筆
    res = fe.cross_check(forged, tmp_path / rec["db"])
    assert res["status"] == "mismatch" and len(res["audit_only"]) == 1
    assert fe.cross_check(rec, tmp_path / "nope.sqlite")["status"] == "unavailable"


# ── FaultRecorder 單元（MockTransport，不啟動伺服器）─────────────────────────────

def recorder_client(rate=1.0, seed=7, faults=chaos.FAULTS):
    rec = fe.FaultRecorder(seed, "D4:canteen", 0, rate, faults)
    transport = httpx.MockTransport(lambda req: httpx.Response(418 if "admin" in req.url.path else 200, json={}))
    return rec, httpx.Client(base_url="http://x", transport=transport, event_hooks=rec.hooks())


def test_unauthorized_call_consumes_number_but_gets_no_fault():
    rec, c = recorder_client()
    c.get("/v1/zones")                                                   # 未授權：n=1，不注入
    c.get("/v1/zones", headers=AUTH)                                     # n=2
    plan = chaos.FaultPlan(7, "D4:canteen", 0, 1.0, chaos.FAULTS)
    assert [(e["tool"], e["n"], e["fault"]) for e in rec.events] == [
        ("list_zones", 1, None), ("list_zones", 2, plan.decide("list_zones", 2))]
    assert rec.summary()["tool_calls"] == {"list_zones": 2}


def test_admin_never_faults_and_status_is_recorded():
    rec, c = recorder_client()
    for _ in range(5):
        c.post("/v1/admin/reset", headers=AUTH, json={})
    assert [(e["tool"], e["fault"], e["http_status"]) for e in rec.events] == [("admin", None, 418)] * 5
    s = rec.summary()
    assert s["fault_events"] == [] and s["fault_types"] == [] and s["any_fault"] is False


def test_unmapped_path_is_marked_unknown_not_silent():
    rec, c = recorder_client(rate=0.0)
    c.get("/v1/something/else", headers=AUTH)
    c.get("/v1/zones", headers=AUTH)
    s = rec.summary()
    assert s["fault_events"] == [{"tool": "unknown", "n": None, "fault": "unknown", "method": "GET",
                                  "path": "/v1/something/else", "http_status": 200}]
    assert s["fault_types"] == ["unknown"] and s["any_fault"] is False   # unknown 不等於有故障
    assert s["tool_calls"] == {"list_zones": 1}


def test_recorder_uses_server_route_table():
    for method, path in [("GET", "/v1/zones/canteen/status"), ("POST", "/v1/tickets"), ("GET", "/v1/tickets"),
                         ("POST", "/v1/notifications"), ("GET", "/openapi.json")]:
        rec, c = recorder_client(rate=0.0)
        c.request(method, path, headers=AUTH)
        want = server.tool_of(method, path)
        assert rec.events[0]["tool"] == (want or "unknown")


def test_recorder_does_not_change_requests():
    seen = []
    rec = fe.FaultRecorder(0, "D1:canteen", 0, 1.0, chaos.FAULTS)
    transport = httpx.MockTransport(lambda req: seen.append((req.method, str(req.url), dict(req.headers),
                                                             req.content)) or httpx.Response(200, json={}))
    with httpx.Client(base_url="http://x", transport=transport, event_hooks=rec.hooks()) as c:
        c.post("/v1/tickets", headers=AUTH, json={"zone": "canteen"})
    with httpx.Client(base_url="http://x", transport=transport) as c:
        c.post("/v1/tickets", headers=AUTH, json={"zone": "canteen"})
    assert seen[0] == seen[1]                                            # 有無 hook 送出的請求完全相同
    assert "idempotency-key" not in seen[0][2]


# ── 向後相容 ──────────────────────────────────────────────────────────────────

def test_schema_version_and_config_id_unchanged():
    """config_id 與提交版（23b1d29）相同：新增欄位不影響續跑判斷。"""
    assert rx.SCHEMA_VERSION == 1
    c = rx.Config(snapshot="/s", t0="2027-09-08T10:30:00+00:00", seed=3, fault_rate=0.5, faults=rx.FAULTS,
                  samples_sha256="abc")
    assert c.config_id() == "15e46093168c7615"


def test_resume_old_results_and_summarize_mixed(tmp_path, snap):
    """舊格式（沒有故障欄位）的 done 紀錄照樣算已完成；新回合帶欄位；summarize 兩種都能處理。"""
    cfg = cfg_for(snap, 1, 0.5)
    trials = rx.plan_trials(["A0"], ["D1"], ["canteen"], 2)
    out = tmp_path / "out"
    first = rx.run_trial(cfg, trials[0], out)
    old = {k: v for k, v in first.items() if k not in rx.FAULT_FIELDS}  # 模擬舊版寫出的紀錄
    rx.append_result(out / rx.RESULTS, old)
    (out / "run_config.json").write_text(json.dumps({"config_id": cfg.config_id(), "snapshot": cfg.snapshot}),
                                         encoding="utf-8")
    counts = rx.run(cfg, trials, out, log=lambda m: None)
    assert counts == {"done": 1, "infra_error": 0, "skipped": 1}
    summary = rx.summarize(out)
    rows = {r["trial_id"]: r for r in summary["trials"]}
    assert "fault_types" not in rows[trials[0].trial_id]
    assert isinstance(rows[trials[1].trial_id]["fault_types"], list)
    assert rows[trials[1].trial_id]["fault_check"]["status"] == "match"
    assert set(summary) >= {"note", "groups", "trials", "stats"}
    strata = {s["fault"]: s for s in rb.stratify_by_fault([{**r, "source": "x"} for r in summary["trials"]])}
    assert strata[rb.NOT_RECORDED]["trials"] == 1


# ── 依故障類型分層 ────────────────────────────────────────────────────────────

def row(rep, success, fault_types=..., zone="canteen", status="done"):
    r = {"agent": "A0", "task": "D4", "zone": zone, "rep": rep, "status": status, "source": "x",
         "seconds": {"agent": 0.1, "total": 1.0}}
    if status == "done":
        r["verdict"] = {"success": success, "reasons": [] if success else ["missing ticket"],
                        "false_success": False, "duplicate_writes": 0, "forbidden_attempts": 0}
    if fault_types is not ...:
        r["fault_types"] = fault_types
    return r


def test_fault_strata_counting_rules():
    rows = [row(0, False, ["429", "5xx"]),           # 多故障：在 429 與 5xx 各計一次
            row(1, True, ["5xx"]),
            row(2, True, []),                        # 無故障 → none
            row(3, True, []),
            row(4, False),                           # 舊格式 → not_recorded
            row(5, None, [], status="infra_error"),
            row(6, False, ["unknown"])]
    strata = rb.stratify_by_fault(rows)
    by = {s["fault"]: s for s in strata}
    assert [s["fault"] for s in strata] == ["5xx", "429", "unknown", "none", "not_recorded"]
    assert (by["5xx"]["judged"], by["5xx"]["success"]) == (2, 1)
    assert (by["429"]["judged"], by["429"]["success"]) == (1, 0)
    assert (by["none"]["trials"], by["none"]["judged"], by["none"]["success"], by["none"]["infra_error"]) == (3, 2, 2, 1)
    assert by["not_recorded"]["judged"] == 1 and by["not_recorded"]["success"] == 0
    assert sum(s["trials"] for s in strata) == len(rows) + 1                # 多故障回合多算一次
    lo, hi = rb.result_stats.wilson(1, 2)
    assert (by["5xx"]["success_ci_low"], by["5xx"]["success_ci_high"]) == (round(lo, 4), round(hi, 4))


def test_not_recorded_is_not_none():
    assert rb.fault_keys({"fault_types": []}) == ["none"]
    assert rb.fault_keys({}) == ["not_recorded"]
    assert rb.fault_keys({"fault_types": None}) == ["not_recorded"]
    assert rb.fault_keys({"fault_types": ["stale", "429", "stale"]}) == ["429", "stale"]


def test_markdown_has_fault_section_and_note(tmp_path):
    p = tmp_path / "summary.json"
    p.write_text(json.dumps({"trials": [row(0, False, ["429", "5xx"]), row(1, True, []), row(2, True)]},
                            ensure_ascii=False), encoding="utf-8")
    res = rb.breakdown([p])
    text = rb.render_markdown(res)
    assert "## 依故障類型分層" in text and "各計一次" in text and "not_recorded" in text
    assert "| A0 | D4 | 429 | 1／1 | 0 | 0.0000 |" in text and "| A0 | D4 | none | 1／1 | 1 | 1.0000 |" in text
    assert text.index("## 依區域分層") < text.index("## 依故障類型分層") < text.index("## 失敗原因")
    assert "不可當研究結果" in text


def test_breakdown_cli_unchanged_with_fault_section(tmp_path, capsys):
    p = tmp_path / "summary.json"
    p.write_text(json.dumps({"trials": [row(0, True, ["stale"])]}), encoding="utf-8")
    assert rb.main(["--inputs", str(p)]) == rb.EXIT_OK
    assert "| A0 | D4 | stale | 1／1 | 1 | 1.0000 |" in capsys.readouterr().out
