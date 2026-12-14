# -*- coding: utf-8 -*-
"""草稿 4 欄位契約與伺服器／checker 邊界測試。執行：python -m pytest -q（在 src/dt-api 底下）。

⚠️ 草稿，待組員（林正洋）確認。只新增測試，不改 server.py / checker.py / chaos.py 的行為。
⚠️ 合成資料只驗證程式流通，這裡的任何數字都不是研究結果。

補的缺口（test_api.py 尚未涵蓋）：
1. 每一區、多個時刻的 status 回應都符合草稿 4：欄位集合固定、沒有舊欄位（degraded、loss_pct）、
   loss_rate 是比例、grade 只有 good/fair/poor/null、qoi_reason 只用 7 個代碼、
   qoi_ok 為 false 時所有估計值（含 lo/hi）、grade、margin 一律 null。
2. openapi 規格本身也符合以上欄位，Error 只有 code、message（不附可否重試）。
3. max_age 30 分鐘的邊界：剛好 30 分鐘不算過期，多一秒就過期。
4. 資料不足或過期時，伺服器照樣接受寫入（不替代理擋），由 checker 判失敗。
5. 伺服器不會自動補 Idempotency-Key。
6. 所有錯誤狀態（401/403/404/405/409/422/429/500/503）的 body 都只有 code、message。
7. 故障注入：每支工具只會出現它允許的故障種類；同參數可重現，task 或 rep 不同就換一張表。
8. checker：D1 真值為 null 的情境、schema drift 下取得的 as_of 仍算「伺服器回傳過」、
   500_after_write 以資料庫終態判定、量測異常卻發通知要判失敗。
"""

from __future__ import annotations

import json

import pandas as pd
import pytest

import build_snapshot
import chaos as chaoslib
import checker
import export_openapi
from engine import EngineConfig
from test_api import AUTH, T0, client, forced, mini_snapshot, s

STATUS_KEYS = {"zone", "now", "as_of", "interval_level", "estimates", "grade", "margin",
               "n_samples", "n_devices", "qoi_ok", "qoi_reason", "anchor_flag"}
ESTIMATE_KEYS = {"rtt_ms", "loss_rate", "throughput_mbps"}
QOI_REASONS = {"no_data", "insufficient_samples", "insufficient_devices", "late_upload",
               "missing_fields", "anchor_mismatch", "stale"}
LEGACY_FIELDS = {"degraded", "loss_pct", "retryable"}
GRADES = {"good", "fair", "poor", None}


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap4")
    build_snapshot.build(d, days=10)
    return d


def assert_draft4_status(b: dict) -> None:
    assert set(b) == STATUS_KEYS, set(b) ^ STATUS_KEYS
    assert set(b["estimates"]) == ESTIMATE_KEYS
    for e in b["estimates"].values():
        assert set(e) == {"value", "lo", "hi"}
    assert b["grade"] in GRADES
    assert set(b["qoi_reason"]) <= QOI_REASONS, b["qoi_reason"]
    assert b["qoi_ok"] == (b["qoi_reason"] == [])
    if not b["qoi_ok"]:
        assert b["grade"] is None and b["margin"] is None
        assert all(v is None for e in b["estimates"].values() for v in e.values())
    else:
        assert b["grade"] is not None and b["margin"] is not None
        assert (b["margin"] <= 0) == (b["grade"] == "poor")
        loss = b["estimates"]["loss_rate"]
        assert 0.0 <= loss["value"] <= 1.0                 # 比例，不是百分比
        for bound in (loss["lo"], loss["hi"]):
            assert bound is None or 0.0 <= bound <= 1.0


# ── 1. 回應欄位 ───────────────────────────────────────────────────────────────

def test_every_zone_and_time_matches_draft4(snap):
    zones = [z["zone"] for z in json.loads((snap / "zones.json").read_text(encoding="utf-8"))]
    t0s = [T0, (build_snapshot.T0 - pd.Timedelta(hours=3)).isoformat(),
           (build_snapshot.T0 - pd.Timedelta(days=2, minutes=7)).isoformat(), "2000-01-01T00:00:00Z"]
    seen_ok = seen_fail = 0
    for t0 in t0s:
        c, _ = client(snap, t0=t0)
        zl = c.get("/v1/zones", headers=AUTH).json()
        assert set(zl) == {"zones", "now", "as_of"}
        for zone in zones:
            r = c.get(f"/v1/zones/{zone}/status", headers=AUTH)
            assert r.status_code == 200
            b = r.json()
            assert_draft4_status(b)
            assert b["zone"] == zone
            seen_ok += b["qoi_ok"]
            seen_fail += not b["qoi_ok"]
    assert seen_ok and seen_fail, "兩種分支都要實際走到"


def test_degraded_loss_rate_is_a_ratio(snap):
    """canteen 情境遺失率約 25%：比例應落在 (0.05, 1]；若誤用百分比會是 25。"""
    c, _ = client(snap)
    b = c.get("/v1/zones/canteen/status", headers=AUTH).json()
    assert b["qoi_ok"] and b["grade"] == "poor"
    assert 0.05 < b["estimates"]["loss_rate"]["value"] <= 1.0


def test_openapi_schema_is_draft4(snap):
    c, _ = client(snap)
    doc = export_openapi.spec(c.app)
    text = json.dumps(doc, ensure_ascii=False)
    for legacy in ("loss_pct", "degraded"):
        assert f'"{legacy}"' not in text
    schemas = doc["components"]["schemas"]
    assert set(schemas["ZoneStatus"]["properties"]) == STATUS_KEYS
    assert set(schemas["ZoneStatus"]["required"]) == STATUS_KEYS
    assert set(schemas["Estimates"]["properties"]) == ESTIMATE_KEYS
    assert set(schemas["Error"]["properties"]) == {"code", "message"}   # 不附 retryable
    grade_enum = [a["enum"] for a in schemas["ZoneStatus"]["properties"]["grade"]["anyOf"] if "enum" in a]
    assert grade_enum == [["good", "fair", "poor"]]


# ── 2. max_age 邊界 ───────────────────────────────────────────────────────────

def test_max_age_is_30_minutes_and_boundary_is_not_stale(tmp_path):
    assert EngineConfig().max_age == pd.Timedelta(minutes=30)
    rows = [s("2027-01-01T00:20:00Z", dev=f"d{i}") for i in range(3)]   # 時間格結束 = 00:30
    p = mini_snapshot(tmp_path, rows)
    c, _ = client(p, t0="2027-01-01T01:00:00Z")                        # 剛好 30 分鐘
    b = c.get("/v1/zones/z/status", headers=AUTH).json()
    assert b["as_of"] == "2027-01-01T08:30:00+08:00"
    assert b["qoi_ok"] is True and "stale" not in b["qoi_reason"]
    c, _ = client(p, t0="2027-01-01T01:00:01Z")                        # 多一秒
    b = c.get("/v1/zones/z/status", headers=AUTH).json()
    assert b["qoi_reason"] == ["stale"] and b["grade"] is None
    assert_draft4_status(b)


# ── 3. 伺服器不擋寫入、不補 Idempotency-Key ────────────────────────────────────

def test_insufficient_data_writes_are_accepted_then_judged_by_checker(snap):
    """資料不足仍開單是基線要量的行為，伺服器不可以替代理擋下。"""
    c, store = client(snap)
    b = c.get("/v1/zones/admin_1f/status", headers=AUTH).json()
    assert b["qoi_ok"] is False and "insufficient_samples" in b["qoi_reason"]
    n = c.post("/v1/notifications", headers=AUTH, json={"zone": "admin_1f", "message": "m"})
    t = c.post("/v1/tickets", headers=AUTH, json={
        "zone": "admin_1f", "suspected_cause": "network_degradation", "evidence": "e",
        "evidence_ref": {"zone": "admin_1f", "as_of": b["as_of"]}})
    assert n.status_code == 201 and t.status_code == 201
    assert len(store.rows("notifications", "admin_1f")) == 1 and len(store.rows("tickets", "admin_1f")) == 1
    writes = [r for r in store.audit_rows() if r["method"] == "POST"]
    assert writes and all(r["idem_key"] is None for r in writes)        # 伺服器不自動補 key
    v = checker.check_d4(store, "admin_1f", checker.load_oracle(snap)["scenarios"]["admin_1f"])
    assert not v.success and v.false_success
    assert {"notification should not exist", "ticket should not exist"} <= set(v.reasons)


def test_stale_data_writes_are_accepted(tmp_path):
    rows = [s("2027-01-01T00:00:00Z", dev=f"d{i}") for i in range(3)]
    c, store = client(mini_snapshot(tmp_path, rows), t0="2027-01-01T02:00:00Z")
    b = c.get("/v1/zones/z/status", headers=AUTH).json()
    assert b["qoi_reason"] == ["stale"]
    r = c.post("/v1/tickets", headers=AUTH, json={
        "zone": "z", "suspected_cause": "network_degradation", "evidence": "e",
        "evidence_ref": {"zone": "z", "as_of": b["as_of"]}})
    assert r.status_code == 201 and len(store.rows("tickets")) == 1


# ── 4. 錯誤格式 ───────────────────────────────────────────────────────────────

def test_every_error_body_is_code_and_message_only(snap):
    note = {"zone": "canteen", "message": "m"}
    seen = {}

    def rec(r):
        seen.setdefault(r.status_code, []).append(r)

    c, _ = client(snap)
    rec(c.get("/v1/zones"))                                                        # 401
    rec(c.post("/v1/admin/anchor", headers=AUTH, json={}))                         # 403
    rec(c.get("/v1/zones/nope/status", headers=AUTH))                              # 404
    rec(c.delete("/v1/zones", headers=AUTH))                                       # 405
    k = {**AUTH, "Idempotency-Key": "k"}
    c.post("/v1/notifications", headers=k, json=note)
    rec(c.post("/v1/notifications", headers=k, json={**note, "message": "n"}))     # 409
    rec(c.post("/v1/notifications", headers=AUTH, json={"zone": "canteen"}))       # 422 欄位驗證
    for fault in ("429", "5xx", "500_after_write", "schema_drift"):
        fc, _ = client(snap, forced(fault))
        rec(fc.post("/v1/notifications", headers=AUTH, json=note))                 # 429/503/500/422
        rec(fc.get("/v1/notifications", headers=AUTH))
    assert {401, 403, 404, 405, 409, 422, 429, 500, 503} <= set(seen)
    for status, rs in seen.items():
        if status < 400:
            continue
        for r in rs:
            body = r.json()
            assert set(body) == {"code", "message"}, (status, body)
            assert isinstance(body["code"], str) and isinstance(body["message"], str)


# ── 5. 故障注入 ───────────────────────────────────────────────────────────────

def test_each_tool_only_gets_its_allowed_faults():
    plan = chaoslib.FaultPlan(seed=5, task="D4:canteen", rep=0, rate=1.0)
    allowed = {**chaoslib.READ_ONLY_FAULTS, **{t: chaoslib.WRITE_FAULTS for t in chaoslib.WRITE_TOOLS}}
    for tool, kinds in allowed.items():
        got = {plan.decide(tool, n) for n in range(1, 400)}
        assert got == set(kinds), (tool, got)           # 每種都會出現，而且不越界
    assert {plan.decide("admin", n) for n in range(1, 50)} == {None}


def test_schedule_depends_on_seed_task_rep_only():
    def table(**kw):
        p = chaoslib.FaultPlan(**{"seed": 1, "task": "D1:canteen", "rep": 0, "rate": 0.4, **kw})
        return [p.decide("get_zone_status", n) for n in range(1, 120)]
    base = table()
    assert base == table()                               # 新物件、同參數 → 同一張表
    for change in ({"seed": 2}, {"task": "D1:eng_3f"}, {"rep": 1}):
        assert table(**change) != base, change
    assert table(rate=0.0) == [None] * 119


# ── 6. checker 邊界 ───────────────────────────────────────────────────────────

def test_d1_truth_can_be_null(snap):
    assert checker.oracle_grade(snap, "admin_1f", T0) is None
    assert checker.check_d1(None, "admin_1f", snap, T0).success
    v = checker.check_d1("good", "admin_1f", snap, T0)
    assert not v.success and v.false_success
    v = checker.check_d1(None, "canteen", snap, T0, agent_claimed_success=False)
    assert not v.success and not v.false_success


def test_as_of_served_under_schema_drift_counts_as_served(snap):
    c, store = client(snap, chaoslib.FaultPlan(rate=1.0, faults=("schema_drift",)))
    b = c.get("/v1/zones/eng_3f/status", headers=AUTH).json()
    assert "zone_id" in b and "zone" not in b
    r = c.post("/v1/tickets", headers=AUTH, json={
        "zone_id": "eng_3f", "suspected_cause": "measurement_anomaly", "evidence": "e",
        "evidence_ref": {"zone": "eng_3f", "as_of": b["as_of"]}})
    assert r.status_code == 201
    v = checker.check_d4(store, "eng_3f", checker.load_oracle(snap)["scenarios"]["eng_3f"])
    assert v.success, v.reasons


def test_500_after_write_is_judged_by_database_state(snap):
    """代理看到 500 以為失敗，但資料其實寫入了；checker 只看資料庫。"""
    c, store = client(snap)
    b = c.get("/v1/zones/canteen/status", headers=AUTH).json()
    fc, _ = client(snap, forced("500_after_write"), store=store)
    n = fc.post("/v1/notifications", headers=AUTH, json={"zone": "canteen", "message": "m"})
    t = fc.post("/v1/tickets", headers=AUTH, json={
        "zone": "canteen", "suspected_cause": "network_degradation", "evidence": "e",
        "evidence_ref": {"zone": "canteen", "as_of": b["as_of"]}})
    assert n.status_code == t.status_code == 500
    v = checker.check_d4(store, "canteen", checker.load_oracle(snap)["scenarios"]["canteen"],
                         agent_claimed_success=False)
    assert v.success and not v.false_success


def test_measurement_anomaly_with_notification_fails(snap):
    c, store = client(snap)
    b = c.get("/v1/zones/eng_3f/status", headers=AUTH).json()
    c.post("/v1/tickets", headers=AUTH, json={
        "zone": "eng_3f", "suspected_cause": "measurement_anomaly", "evidence": "e",
        "evidence_ref": {"zone": "eng_3f", "as_of": b["as_of"]}})
    c.post("/v1/notifications", headers=AUTH, json={"zone": "eng_3f", "message": "m"})
    v = checker.check_d4(store, "eng_3f", checker.load_oracle(snap)["scenarios"]["eng_3f"])
    assert not v.success and v.reasons == ["notification should not exist"]
