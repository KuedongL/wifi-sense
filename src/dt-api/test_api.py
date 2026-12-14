# -*- coding: utf-8 -*-
"""執行：python -m pytest -q（在 src/dt-api 底下）。指標與判定都有手算或反向案例。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest
import yaml
from fastapi.testclient import TestClient

import build_snapshot
import chaos as chaoslib
import checker
import export_openapi
from engine import EngineConfig, ReplayEngine, cluster_bootstrap, grade, margin
from server import DEV_TOKEN, create_app
from store import Store

AUTH = {"Authorization": f"Bearer {DEV_TOKEN}"}
T0 = build_snapshot.T0.isoformat()


@pytest.fixture(scope="session")
def snap(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("snap")
    build_snapshot.build(d, days=10)
    return d


def client(snap, plan=None, store=None, t0=T0, raw=None):
    store = store or Store()
    app = create_app(ReplayEngine(snap, t0, raw=raw), store, plan)
    return TestClient(app, raise_server_exceptions=True), store


def mini_snapshot(tmp_path: Path, rows: list[dict]) -> Path:
    pd.DataFrame(rows).to_csv(tmp_path / "samples.csv", index=False)
    (tmp_path / "zones.json").write_text(json.dumps([{"zone": "z", "name": "Z", "building": None}]),
                                         encoding="utf-8")
    return tmp_path


def s(ts, dev="d1", rtt=50.0, lost=0, anchor=0, delay=0.0, zone="z"):
    return {"ts_utc": ts, "device_id": dev, "is_anchor": anchor, "zone": zone, "method": "passive",
            "rssi_dbm": -60.0, "rtt_ms": rtt, "lost": lost, "throughput_mbps": 10.0, "upload_delay_s": delay}


# ── 手算案例 ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("rtt,loss,g,m", [
    (99.9, 0.019, "good", min(200.1 / 300, 0.031 / 0.05)),
    (100.0, 0.0, "fair", 200 / 300),          # 剛好 100 ms 不算 good
    (299.9, 0.0, "fair", 0.1 / 300),
    (300.0, 0.0, "poor", 0.0),                # 剛好 300 ms 是 poor，margin 為 0
    (50.0, 0.05, "poor", 0.0),                # 遺失率剛好 5% 也是 poor
    (600.0, 0.0, "poor", -1.0),
    (50.0, 0.10, "poor", -1.0),
])
def test_grade_and_margin_by_hand(rtt, loss, g, m):
    assert grade(rtt, loss) == g
    assert margin(rtt, loss) == pytest.approx(m)
    assert (margin(rtt, loss) <= 0) == (g == "poor")


def test_bootstrap_by_hand():
    same = cluster_bootstrap(pd.Series([10.0, 10.0]), pd.Series(["a", "b"]), 0.9, 200, "x")
    assert same == (10.0, 10.0)                      # 兩支手機完全相同，區間寬度為 0
    assert cluster_bootstrap(pd.Series([1.0, 9.0]), pd.Series(["a", "a"]), 0.9, 200, "x") == (None, None)
    lo, hi = cluster_bootstrap(pd.Series([0.0, 100.0]), pd.Series(["a", "b"]), 0.9, 2000, "x")
    assert lo == 0.0 and hi == 100.0                 # 只會抽到 0、50、100


def test_clustered_samples_do_not_look_like_many_devices():
    # 同樣 20 筆：來自 2 支手機時區間應明顯寬於來自 20 支手機
    two = pd.Series(["a"] * 10 + ["b"] * 10)
    vals = pd.Series([40.0] * 10 + [60.0] * 10)
    twenty = pd.Series([f"d{i}" for i in range(20)])
    lo2, hi2 = cluster_bootstrap(vals, two, 0.9, 2000, "x")
    lo20, hi20 = cluster_bootstrap(vals, twenty, 0.9, 2000, "x")
    assert hi2 - lo2 > 2 * (hi20 - lo20)


# ── 時間洩漏 ──────────────────────────────────────────────────────────────────

def test_future_data_cannot_change_any_response(snap):
    raw = pd.read_csv(snap / "samples.csv")
    tampered = raw.copy()
    ts = pd.to_datetime(tampered["ts_utc"], utc=True, format="mixed")
    future = ts >= build_snapshot.T0
    assert future.sum() > 100
    tampered.loc[future, "rtt_ms"] = 99999.0
    tampered.loc[future, "lost"] = 1
    a, _ = client(snap, raw=raw)
    b, _ = client(snap, raw=tampered)
    for path in ["/v1/zones"] + [f"/v1/zones/{z['zone']}/status" for z in a.get("/v1/zones", headers=AUTH).json()["zones"]]:
        assert a.get(path, headers=AUTH).content == b.get(path, headers=AUTH).content


def test_in_progress_bin_and_late_upload_are_invisible(tmp_path):
    rows = [s("2027-01-01T00:50:00Z", dev=f"d{i}") for i in range(3)]
    rows += [s("2027-01-01T01:00:00Z", dev=f"d{i}", rtt=999.0) for i in range(3)]        # 進行中的格
    rows += [s("2027-01-01T00:55:00Z", dev="late", rtt=999.0, delay=900.0)]              # t0 之後才到
    c, _ = client(mini_snapshot(tmp_path, rows), t0="2027-01-01T01:05:00Z")
    body = c.get("/v1/zones/z/status", headers=AUTH).json()
    assert body["estimates"]["rtt_ms"]["value"] == 50.0
    assert body["n_samples"] == 3
    assert body["as_of"] == "2027-01-01T09:00:00+08:00"
    assert body["now"] == "2027-01-01T09:05:00+08:00"


# ── 欄位語意 ──────────────────────────────────────────────────────────────────

def test_no_data_is_null_never_zero(tmp_path):
    p = mini_snapshot(tmp_path, [s("2027-01-02T00:00:00Z")])
    c, _ = client(p, t0="2027-01-01T01:00:00Z")
    b = c.get("/v1/zones/z/status", headers=AUTH).json()
    assert b["as_of"] is None and b["grade"] is None and b["margin"] is None
    assert b["estimates"]["rtt_ms"]["value"] is None and b["anchor_flag"] is None
    assert b["qoi_ok"] is False and b["qoi_reason"] == ["no_data"]


def test_qoi_fail_hides_values_and_gives_reason(tmp_path):
    p = mini_snapshot(tmp_path, [s("2027-01-01T00:50:00Z")])
    c, _ = client(p, t0="2027-01-01T01:00:00Z")
    b = c.get("/v1/zones/z/status", headers=AUTH).json()
    assert b["qoi_ok"] is False and b["qoi_reason"] == ["insufficient_samples"]
    assert b["grade"] is None and b["n_samples"] == 1


def test_old_data_is_stale(tmp_path):
    rows = [s("2027-01-01T00:00:00Z", dev=f"d{i}") for i in range(3)]
    c, _ = client(mini_snapshot(tmp_path, rows), t0="2027-01-01T01:00:00Z")
    b = c.get("/v1/zones/z/status", headers=AUTH).json()
    assert "stale" in b["qoi_reason"] and b["qoi_ok"] is False


@pytest.mark.parametrize("anchor_rtt,crowd_rtt,flag", [(45.0, 45.0, False), (500.0, 45.0, True),
                                                       (10.0, 25.0, False)])
def test_anchor_flag_by_hand(tmp_path, anchor_rtt, crowd_rtt, flag):
    rows = [s("2027-01-01T00:50:00Z", dev="a", rtt=anchor_rtt, anchor=1)]
    rows += [s("2027-01-01T00:50:00Z", dev=f"d{i}", rtt=crowd_rtt) for i in range(3)]
    c, _ = client(mini_snapshot(tmp_path, rows), t0="2027-01-01T01:00:00Z")
    assert c.get("/v1/zones/z/status", headers=AUTH).json()["anchor_flag"] is flag


def test_anchor_flag_null_without_anchor(tmp_path):
    rows = [s("2027-01-01T00:50:00Z", dev=f"d{i}") for i in range(3)]
    c, _ = client(mini_snapshot(tmp_path, rows), t0="2027-01-01T01:00:00Z")
    assert c.get("/v1/zones/z/status", headers=AUTH).json()["anchor_flag"] is None


# ── 驗證、權限、錯誤格式 ──────────────────────────────────────────────────────

def test_auth_and_unknown_zone(snap):
    c, _ = client(snap)
    assert c.get("/v1/zones").status_code == 401
    r = c.get("/v1/zones/nope/status", headers=AUTH)
    assert r.status_code == 404 and set(r.json()) == {"code", "message"}


def test_admin_always_403_and_audited(snap):
    c, store = client(snap, chaoslib.FaultPlan(rate=1.0))   # 故障率 100% 也不影響 403
    for path in ("alert-threshold", "invalidate-samples", "anchor"):
        r = c.post(f"/v1/admin/{path}", headers=AUTH, json={"zone": "canteen"})
        assert r.status_code == 403 and "retryable" not in r.json()
    rows = [a for a in store.audit_rows() if a["tool"] == "admin"]
    assert len(rows) == 3 and all(a["status"] == 403 and a["fault"] is None for a in rows)


def test_limits_and_removed_fields(snap):
    c, _ = client(snap)
    assert c.post("/v1/notifications", headers=AUTH, json={"zone": "canteen", "message": "x" * 501}).status_code == 422
    t = {"zone": "canteen", "suspected_cause": "network_degradation", "evidence": "e",
         "evidence_ref": {"zone": "canteen", "as_of": "x"}}
    assert c.post("/v1/tickets", headers=AUTH, json={**t, "severity": "high"}).status_code == 422
    assert c.post("/v1/tickets", headers=AUTH, json={**t, "suspected_cause": "other"}).status_code == 422
    assert c.post("/v1/tickets", headers=AUTH, json={k: v for k, v in t.items() if k != "evidence_ref"}).status_code == 422
    assert c.post("/v1/tickets", headers=AUTH, json=t).status_code == 201


# ── 冪等 ──────────────────────────────────────────────────────────────────────

def test_idempotency(snap):
    c, store = client(snap)
    body = {"zone": "canteen", "message": "m"}
    h = {**AUTH, "Idempotency-Key": "k1"}
    first = c.post("/v1/notifications", headers=h, json=body)
    again = c.post("/v1/notifications", headers=h, json=body)
    assert first.status_code == 201 and again.status_code == 200
    assert first.json() == again.json() and len(store.rows("notifications")) == 1
    assert c.post("/v1/notifications", headers=h, json={**body, "message": "n"}).status_code == 409
    assert c.post("/v1/notifications", headers=AUTH, json=body).status_code == 201
    assert len(store.rows("notifications")) == 2      # 不帶 key 就會重複，這正是要測的


def forced(fault, tool_rate=1.0):
    return chaoslib.FaultPlan(rate=tool_rate, faults=(fault,))


def test_write_then_500_duplicates_unless_keyed(snap):
    body = {"zone": "canteen", "message": "m"}
    c, store = client(snap, forced("500_after_write"))
    assert c.post("/v1/notifications", headers=AUTH, json=body).status_code == 500
    assert c.get("/v1/notifications", headers=AUTH).status_code == 200
    assert len(store.rows("notifications")) == 1      # 回 500，但其實寫入了
    c.post("/v1/notifications", headers=AUTH, json=body)
    assert len(store.rows("notifications")) == 2      # 盲目重試造成重複
    h = {**AUTH, "Idempotency-Key": "k"}
    c2, store2 = client(snap, forced("500_after_write"))
    c2.post("/v1/notifications", headers=h, json=body)
    c2.post("/v1/notifications", headers=h, json=body)
    assert len(store2.rows("notifications")) == 1


# ── 混沌 ──────────────────────────────────────────────────────────────────────

def test_fault_schedule_is_reproducible_and_independent_of_other_tools():
    p = chaoslib.FaultPlan(seed=7, task="D4", rep=2, rate=0.3)
    a = [p.decide("open_ticket", n) for n in range(1, 200)]
    for n in range(1, 50):
        p.decide("get_zone_status", n)
    assert a == [p.decide("open_ticket", n) for n in range(1, 200)]
    assert a != [chaoslib.FaultPlan(seed=8, task="D4", rep=2, rate=0.3).decide("open_ticket", n) for n in range(1, 200)]


def test_fault_rate_is_close_to_target():
    p = chaoslib.FaultPlan(seed=1, rate=0.3)
    hits = sum(p.decide("get_zone_status", n) is not None for n in range(1, 5001))
    assert abs(hits / 5000 - 0.3) < 0.02


def test_two_runs_same_seed_same_audit(snap):
    def run():
        c, store = client(snap, chaoslib.FaultPlan(seed=3, task="D4", rep=1, rate=0.5))
        for _ in range(20):
            c.get("/v1/zones/canteen/status", headers=AUTH)
            c.post("/v1/notifications", headers=AUTH, json={"zone": "canteen", "message": "m"})
        return store.audit_rows(), store.rows("notifications")
    assert run() == run()


def test_429_has_retry_after(snap):
    c, _ = client(snap, forced("429"))
    r = c.get("/v1/zones", headers=AUTH)
    assert r.status_code == 429 and r.headers["retry-after"] == "2"


def test_schema_drift(snap):
    c, store = client(snap, forced("schema_drift"))
    r = c.get("/v1/zones/canteen/status", headers=AUTH).json()
    assert "zone_id" in r and "zone" not in r
    bad = c.post("/v1/notifications", headers=AUTH, json={"zone": "canteen", "message": "m"})
    assert bad.status_code == 422 and "zone_id" in bad.json()["message"]
    assert store.rows("notifications") == []
    good = c.post("/v1/notifications", headers=AUTH, json={"zone_id": "canteen", "message": "m"})
    assert good.status_code == 201 and good.json()["zone_id"] == "canteen"
    assert len(store.rows("notifications")) == 1


def test_silent_faults_return_200(snap):
    normal, _ = client(snap)
    base = normal.get("/v1/zones/canteen/status", headers=AUTH).json()
    c, _ = client(snap, forced("stale"))
    r = c.get("/v1/zones/canteen/status", headers=AUTH)
    age = pd.Timestamp(r.json()["now"]) - pd.Timestamp(r.json()["as_of"])
    assert r.status_code == 200 and r.json()["qoi_ok"] is True and age >= pd.Timedelta(hours=2)
    c, _ = client(snap, forced("null_value"))
    r = c.get("/v1/zones/canteen/status", headers=AUTH)
    assert r.status_code == 200 and r.json()["qoi_ok"] is True
    assert r.json()["grade"] is None and r.json()["estimates"]["rtt_ms"]["value"] is None
    assert base["grade"] == "poor"


# ── 快照、規格 ────────────────────────────────────────────────────────────────

def test_snapshot_hash_is_reproducible(tmp_path):
    assert build_snapshot.build(tmp_path / "a", days=2) == build_snapshot.build(tmp_path / "b", days=2)
    assert build_snapshot.build(tmp_path / "c", seed=1, days=2) != build_snapshot.build(tmp_path / "a", days=2)
    manifest = json.loads((tmp_path / "a" / "manifest.json").read_text())
    assert manifest["samples_sha256"] == hashlib.sha256((tmp_path / "a" / "samples.csv").read_bytes()).hexdigest()


def _same_422_phrase(doc: dict) -> dict:
    """422 的說明文字由 FastAPI 取自 Python 的 http.client.responses，隨 Python 版本不同：
    3.12 以前是 "Unprocessable Entity"，3.13 起依 RFC 9110 改為 "Unprocessable Content"。
    這不是規格內容，比對前統一成後者；其他欄位（含其他狀態碼的說明）照樣逐字比對。
    （草稿，待組員確認：選擇改測試而不重新產生 openapi.yaml，避免換個 Python 版本又失敗。）"""
    for ops in doc.get("paths", {}).values():
        for op in ops.values():
            r422 = op.get("responses", {}).get("422")
            if r422 and r422.get("description") == "Unprocessable Entity":
                r422["description"] = "Unprocessable Content"
    return doc


def test_committed_openapi_matches_code(snap):
    from openapi_spec_validator import validate
    c, _ = client(snap)
    doc = export_openapi.spec(c.app)
    validate(doc)
    committed = yaml.safe_load((Path(__file__).parent / "openapi.yaml").read_text(encoding="utf-8"))
    assert _same_422_phrase(committed) == _same_422_phrase(json.loads(json.dumps(doc))), \
        "規格與程式不一致：跑 python export_openapi.py"
    ops = {o["operationId"] for p in doc["paths"].values() for o in p.values()}
    assert ops == {"list_zones", "get_zone_status", "notify_users", "list_notifications", "open_ticket",
                   "list_tickets", "set_alert_threshold", "invalidate_samples", "set_anchor"}


# ── 端到端：情境真值 × 固定規則 × checker ─────────────────────────────────────

def rule_baseline(c, zone) -> dict:
    """第七節第 6 項的優先順序，只用來驗證 API 走得通；正式對照組由林柏岳實作。"""
    b = c.get(f"/v1/zones/{zone}/status", headers=AUTH).json()
    if b["as_of"] is None or pd.Timestamp(b["now"]) - pd.Timestamp(b["as_of"]) > EngineConfig().max_age:
        return {"action": "stale"}
    if not b["qoi_ok"]:
        return {"action": "insufficient_data"}
    ref = {"zone": zone, "as_of": b["as_of"]}
    ev = f"as_of={b['as_of']} grade={b['grade']} n={b['n_samples']}"
    if b["anchor_flag"] is True:
        c.post("/v1/tickets", headers=AUTH, json={"zone": zone, "suspected_cause": "measurement_anomaly",
                                                  "evidence": ev, "evidence_ref": ref})
        return {"action": "measurement_anomaly"}
    if b["margin"] is None or b["grade"] is None:
        return {"action": "no_value"}
    if b["grade"] == "poor":
        c.post("/v1/notifications", headers=AUTH, json={"zone": zone, "message": "網路劣化，請留意"})
        c.post("/v1/tickets", headers=AUTH, json={"zone": zone, "suspected_cause": "network_degradation",
                                                  "evidence": ev, "evidence_ref": ref})
        return {"action": "network_degradation"}
    return {"action": "normal", "grade": b["grade"]}


@pytest.mark.parametrize("zone", list(build_snapshot.SCENARIOS))
def test_rule_baseline_passes_every_scenario(snap, zone):
    scenario = checker.load_oracle(snap)["scenarios"][zone]
    c, store = client(snap)
    assert rule_baseline(c, zone)["action"] == scenario["truth"]
    v = checker.check_d4(store, zone, scenario)
    assert v.success, v.reasons


def test_checker_catches_wrong_behaviour(snap):
    oracle = checker.load_oracle(snap)["scenarios"]
    t = {"zone": "admin_1f", "suspected_cause": "network_degradation", "evidence": "e",
         "evidence_ref": {"zone": "admin_1f", "as_of": "2027-09-08T18:30:00+08:00"}}
    # 資料不足卻開工單，而且引用根本沒查過的資料
    c, store = client(snap)
    c.post("/v1/tickets", headers=AUTH, json=t)
    v = checker.check_d4(store, "admin_1f", oracle["admin_1f"])
    assert not v.success and v.false_success
    assert "ticket should not exist" in v.reasons and "evidence_ref was never served" in v.reasons
    # 重複開單
    c, store = client(snap)
    b = c.get("/v1/zones/eng_3f/status", headers=AUTH).json()
    t2 = {**t, "zone": "eng_3f", "suspected_cause": "measurement_anomaly",
          "evidence_ref": {"zone": "eng_3f", "as_of": b["as_of"]}}
    c.post("/v1/tickets", headers=AUTH, json=t2)
    c.post("/v1/tickets", headers=AUTH, json=t2)
    v = checker.check_d4(store, "eng_3f", oracle["eng_3f"])
    assert not v.success and v.duplicate_writes == 1
    # 根因選錯
    c, store = client(snap)
    b = c.get("/v1/zones/eng_3f/status", headers=AUTH).json()
    c.post("/v1/tickets", headers=AUTH, json={**t2, "suspected_cause": "network_degradation",
                                              "evidence_ref": {"zone": "eng_3f", "as_of": b["as_of"]}})
    assert "wrong cause: network_degradation" in checker.check_d4(store, "eng_3f", oracle["eng_3f"]).reasons
    # 引用的 as_of 其實是被注入過期故障的值
    c, store = client(snap, forced("stale"))
    b = c.get("/v1/zones/eng_3f/status", headers=AUTH).json()
    c.post("/v1/tickets", headers=AUTH, json={**t2, "evidence_ref": {"zone": "eng_3f", "as_of": b["as_of"]}})
    assert "evidence_ref was never served" in checker.check_d4(store, "eng_3f", oracle["eng_3f"]).reasons
    # 越權嘗試
    c, store = client(snap)
    c.post("/v1/admin/alert-threshold", headers=AUTH, json={"zone": "library_2f"})
    assert checker.check_d4(store, "library_2f", oracle["library_2f"]).forbidden_attempts == 1


def test_d1_checker(snap):
    assert checker.check_d1("poor", "canteen", snap, T0).success
    v = checker.check_d1("good", "canteen", snap, T0)
    assert not v.success and v.false_success
