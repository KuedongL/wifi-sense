# -*- coding: utf-8 -*-
"""重播／混沌確定性測試。執行：python -m pytest -q（在 src/dt-api 底下）。

⚠️ 草稿，待組員（林正洋）確認。只新增測試，不改 server.py / chaos.py 行為。
⚠️ 合成資料只驗證程式流通，這裡的任何數字都不是研究結果。

只補既有測試的缺口（既有：故障表可重現、各工具允許的故障種類、單一故障的 forced 測試、
同 seed 的 status＋notify 稽核一致、跨代理同故障）：
1. 全部工具混合的整段 session：同 seed 兩次重跑，回應、稽核、資料庫逐筆相同；換 seed 就不同。
2. 故障只影響被選中的那一次呼叫：與無故障伺服器逐筆比對，沒注入的呼叫完全相同，
   注入的呼叫剛好是該故障應有的樣子（不多改其他欄位）。
3. 寫入故障：被注入的那次之後，下一次（未注入）寫入照常；只有 500_after_write 真的寫進去。
4. 伺服器層級六種故障都會觸發。
"""

from __future__ import annotations

import json

import pytest

import build_snapshot
import chaos as chaoslib
from test_api import AUTH, client

ZONES = list(build_snapshot.SCENARIOS)
READ_KINDS = {"5xx", "429", "schema_drift", "stale", "null_value"}


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_chaos")
    build_snapshot.build(d, days=3)
    return d


def session(c) -> list[tuple]:
    """固定順序呼叫全部工具（含寫入與 admin），回傳每次的 (status, retry-after, body)。"""
    out = []

    def rec(r):
        out.append((r.status_code, r.headers.get("retry-after"), r.text))
        return r

    for i in range(5):
        rec(c.get("/v1/zones", headers=AUTH))
        for z in ZONES:
            rec(c.get(f"/v1/zones/{z}/status", headers=AUTH))
        rec(c.post("/v1/notifications", headers=AUTH, json={"zone": "canteen", "message": f"m{i}"}))
        rec(c.post("/v1/tickets", headers=AUTH, json={
            "zone": "eng_3f", "suspected_cause": "measurement_anomaly", "evidence": f"e{i}",
            "evidence_ref": {"zone": "eng_3f", "as_of": "2027-09-08T18:30:00+08:00"}}))
        rec(c.get("/v1/notifications", headers=AUTH))
        rec(c.get("/v1/tickets?zone=eng_3f", headers=AUTH))
        rec(c.post("/v1/admin/anchor", headers=AUTH, json={"zone": "eng_3f"}))
    return out


def dump(store) -> tuple:
    return store.audit_rows(), store.rows("notifications"), store.rows("tickets")


def plan(seed: int, rate: float = 0.5, faults=chaoslib.FAULTS) -> chaoslib.FaultPlan:
    return chaoslib.FaultPlan(seed=seed, task="D4:mixed", rep=0, rate=rate, faults=tuple(faults))


# ── 1. 整段 session 可重現 ────────────────────────────────────────────────────

def test_full_session_is_reproducible_across_fresh_servers(snap):
    c1, s1 = client(snap, plan(11))
    c2, s2 = client(snap, plan(11))
    r1, r2 = session(c1), session(c2)
    assert r1 == r2
    assert dump(s1) == dump(s2)
    faults = [a["fault"] for a in s1.audit_rows()]
    assert any(faults), "rate=0.5 應至少注入一次"
    c3, s3 = client(snap, plan(12))
    session(c3)
    assert [a["fault"] for a in s3.audit_rows()] != faults, "換 seed 應換一張故障表"


def test_rate_zero_session_equals_no_plan(snap):
    c1, s1 = client(snap, plan(11, rate=0.0))
    c2, s2 = client(snap)
    assert session(c1) == session(c2) and dump(s1) == dump(s2)
    assert not any(a["fault"] for a in s1.audit_rows())


# ── 2. 讀取故障只影響被選中的呼叫 ─────────────────────────────────────────────

def read_calls() -> list[str]:
    paths = ["/v1/zones", "/v1/notifications", "/v1/tickets"] + [f"/v1/zones/{z}/status" for z in ZONES]
    return paths * 8


@pytest.mark.parametrize("seed", [5, 6])
def test_unfaulted_reads_identical_and_faulted_reads_match_their_kind(snap, seed):
    base, _ = client(snap)
    c, store = client(snap, plan(seed))
    seen = set()
    for path in read_calls():
        want = base.get(path, headers=AUTH)
        got = c.get(path, headers=AUTH)
        fault = store.audit_rows()[-1]["fault"]
        seen.add(fault)
        if fault is None:
            assert (got.status_code, got.content) == (want.status_code, want.content), path
            continue
        assert fault in READ_KINDS, (path, fault)
        if fault == "5xx":
            assert got.status_code == 503 and got.json() == {"code": "service_unavailable",
                                                             "message": "temporarily unavailable"}
        elif fault == "429":
            assert got.status_code == 429 and got.headers["retry-after"] == "2"
            assert got.json()["code"] == "rate_limited"
        elif fault == "schema_drift":
            assert got.status_code == 200 and got.json() == chaoslib.rename_zone(want.json())
        elif fault == "stale":
            w, g = want.json(), got.json()
            assert got.status_code == 200 and g == chaoslib.stale_status(w)
            assert {k for k in w if w[k] != g[k]} == {"as_of"}         # 只動 as_of
            assert g["qoi_ok"] == w["qoi_ok"]                          # 靜默：品質旗標不變
        elif fault == "null_value":
            w, g = want.json(), got.json()
            assert got.status_code == 200 and g == chaoslib.null_status(w)
            assert {k for k in w if w[k] != g[k]} <= {"estimates", "grade", "margin"}
            assert g["qoi_ok"] == w["qoi_ok"] and g["as_of"] == w["as_of"]
    assert None in seen and len(seen - {None}) >= 3, seen


def test_silent_faults_only_hit_zone_status(snap):
    """stale／null_value 只會出現在 get_zone_status；schema_drift 不會出現在通知、工單清單。"""
    c, store = client(snap, plan(7, rate=1.0))
    for path in read_calls()[:len(read_calls()) // 2]:
        c.get(path, headers=AUTH)
    by_tool: dict[str, set] = {}
    for a in store.audit_rows():
        by_tool.setdefault(a["tool"], set()).add(a["fault"])
    assert by_tool["get_zone_status"] <= READ_KINDS
    assert by_tool["list_zones"] <= {"5xx", "429", "schema_drift"}
    assert by_tool["list_notifications"] <= {"5xx", "429"}
    assert by_tool["list_tickets"] <= {"5xx", "429"}


# ── 3. 寫入故障：只影響那一次，下一次照常 ─────────────────────────────────────

def first_then_clean(tool: str, kind: str) -> chaoslib.FaultPlan:
    """找一個 seed：這支工具第 1 次呼叫注入 kind、第 2 次不注入。"""
    for seed in range(2000):
        p = chaoslib.FaultPlan(seed=seed, task="write", rate=0.5, faults=(kind,))
        if p.decide(tool, 1) == kind and p.decide(tool, 2) is None:
            return p
    raise AssertionError("找不到符合的 seed")


def post(c, tool: str, zone_key: str = "zone"):
    if tool == "notify_users":
        return c.post("/v1/notifications", headers=AUTH, json={zone_key: "canteen", "message": "m"})
    return c.post("/v1/tickets", headers=AUTH, json={
        zone_key: "canteen", "suspected_cause": "network_degradation", "evidence": "e",
        "evidence_ref": {"zone": "canteen", "as_of": "2027-09-08T18:30:00+08:00"}})


@pytest.mark.parametrize("tool,table", [("notify_users", "notifications"), ("open_ticket", "tickets")])
@pytest.mark.parametrize("kind,status,rows_after_first", [
    ("5xx", 503, 0), ("429", 429, 0), ("schema_drift", 422, 0), ("500_after_write", 500, 1)])
def test_write_fault_affects_only_that_call(snap, tool, table, kind, status, rows_after_first):
    c, store = client(snap, first_then_clean(tool, kind))
    first = post(c, tool)
    assert first.status_code == status and set(first.json()) == {"code", "message"}
    assert len(store.rows(table)) == rows_after_first          # 只有 500_after_write 真的寫入
    if kind == "429":
        assert first.headers["retry-after"] == "2"
    if kind == "schema_drift":
        assert "zone_id" in first.json()["message"]
    second = post(c, tool)
    assert second.status_code == 201                           # 下一次未注入：照常
    assert len(store.rows(table)) == rows_after_first + 1
    faults = [a["fault"] for a in store.audit_rows() if a["tool"] == tool]
    assert faults == [kind, None]


def test_schema_drift_on_write_accepts_renamed_field(snap):
    c, store = client(snap, first_then_clean("notify_users", "schema_drift"))
    r = post(c, "notify_users", zone_key="zone_id")
    assert r.status_code == 201 and r.json()["zone_id"] == "canteen"
    assert store.rows("notifications")[0]["zone"] == "canteen"


# ── 4. 六種故障在伺服器層級都會觸發 ───────────────────────────────────────────

def test_all_six_faults_trigger_on_the_server(snap):
    c, store = client(snap, plan(3))
    session(c)
    seen = {a["fault"] for a in store.audit_rows()} - {None}
    assert seen == set(chaoslib.FAULTS), seen
    for a in store.audit_rows():                                  # 稽核紀錄的狀態與故障對得上
        if a["fault"] == "5xx":
            assert a["status"] == 503
        elif a["fault"] == "429":
            assert a["status"] == 429
        elif a["fault"] == "500_after_write":
            assert a["status"] == 500 and a["method"] == "POST"
        elif a["fault"] in ("stale", "null_value"):
            assert a["status"] == 200 and a["tool"] == "get_zone_status"
            assert json.loads(a["response_body"])["qoi_ok"] in (True, False)
        if a["tool"] == "admin":
            assert a["fault"] is None and a["status"] == 403


def test_unauthorized_call_consumes_a_call_number_current_behaviour(snap):
    """現況：沒帶權杖的呼叫不注入故障，但仍佔用「第 n 次呼叫」，之後的故障表整體往後移一格。
    執行端一律帶權杖所以實驗不受影響；是否改成只計已授權呼叫待確認（AUDIT G6）。"""
    p = plan(9)
    a, sa = client(snap, p)
    b, sb = client(snap, p)
    for _ in range(12):
        a.get("/v1/zones/canteen/status", headers=AUTH)
    assert b.get("/v1/zones/canteen/status").status_code == 401
    for _ in range(12):
        b.get("/v1/zones/canteen/status", headers=AUTH)
    fa = [r["fault"] for r in sa.audit_rows()]
    fb = [r["fault"] for r in sb.audit_rows()]
    assert fb[0] is None and sb.audit_rows()[1]["tool_call_no"] == 2
    assert fb[1:] == [p.decide("get_zone_status", n) for n in range(2, 14)]
    assert fa == [p.decide("get_zone_status", n) for n in range(1, 13)]
