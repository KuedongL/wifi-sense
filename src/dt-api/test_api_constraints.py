# -*- coding: utf-8 -*-
"""API 契約約束測試。執行：python -m pytest -q（在 src/dt-api 底下）。

⚠️ 草稿，待組員（林正洋）確認。只新增測試，不改 server.py 行為。
⚠️ 合成資料只驗證程式流通，這裡的任何數字都不是研究結果。

test_draft4_contract.py 已涵蓋：9 種錯誤狀態 body 只有 code/message、Error schema 無 retryable、
伺服器不補 Idempotency-Key、資料不足／過期仍接受寫入。這裡只補：
1. 錯誤回應一律是 JSON（content-type），body 與標頭都沒有「可否重試」欄位。
2. openapi：沒有任何必填標頭；兩個寫入端點的 Idempotency-Key 為選填；不帶 key 的寫入成功。
3. 實際觀察到的狀態碼都在 openapi 對該操作的宣告之中。
4. 「沒有資料」或可疑資料的情境（no_data、insufficient_samples、錨點不一致）開單仍被接受，
   伺服器不檢查 evidence_ref 是否回傳過（那是 checker 的事）。
"""

from __future__ import annotations

import re

import pytest

import build_snapshot
import chaos as chaoslib
import export_openapi
from server import ROUTES
from test_api import AUTH, client, forced, mini_snapshot, s

RETRY_WORDS = re.compile(r"retry(able)?|can_retry|should_retry|transient", re.I)


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_constraints")
    build_snapshot.build(d, days=3)
    return d


def error_responses(snap) -> list:
    note = {"zone": "canteen", "message": "m"}
    rs = []
    c, _ = client(snap)
    rs += [c.get("/v1/zones"), c.post("/v1/admin/anchor", headers=AUTH, json={}),
           c.get("/v1/zones/nope/status", headers=AUTH),
           c.post("/v1/notifications", headers=AUTH, json={"zone": "canteen"}),
           c.post("/v1/notifications", headers=AUTH, json={"zone": "nope", "message": "m"})]
    k = {**AUTH, "Idempotency-Key": "k"}
    c.post("/v1/notifications", headers=k, json=note)
    rs.append(c.post("/v1/notifications", headers=k, json={**note, "message": "x"}))
    for fault in ("5xx", "429", "500_after_write", "schema_drift"):
        fc, _ = client(snap, forced(fault))
        rs += [fc.post("/v1/notifications", headers=AUTH, json=note), fc.get("/v1/zones", headers=AUTH)]
    return [r for r in rs if r.status_code >= 400]


# ── 1. 錯誤回應 ───────────────────────────────────────────────────────────────

def test_errors_are_json_and_carry_no_retry_hint_in_body(snap):
    rs = error_responses(snap)
    assert {r.status_code for r in rs} >= {401, 403, 404, 409, 422, 429, 500, 503}
    for r in rs:
        assert r.headers["content-type"].startswith("application/json"), r.status_code
        body = r.json()
        assert set(body) == {"code", "message"}
        assert not RETRY_WORDS.search(body["code"]), body      # code 也不暗示可否重試


def test_only_429_carries_retry_after_header(snap):
    """現況：429 帶標準 Retry-After 標頭（HTTP 語意，不是 body 欄位）；其他錯誤沒有任何重試相關標頭。
    Retry-After 是否違反「錯誤不附可否重試」待確認（AUDIT G7）。"""
    for r in error_responses(snap):
        retry_headers = {h for h in r.headers if RETRY_WORDS.search(h)}
        assert retry_headers == ({"retry-after"} if r.status_code == 429 else set()), (r.status_code, retry_headers)


def test_error_schema_and_components_have_no_retry_fields(snap):
    c, _ = client(snap)
    doc = export_openapi.spec(c.app)
    for name, schema in doc["components"]["schemas"].items():
        for prop in schema.get("properties", {}):
            assert not RETRY_WORDS.search(prop), (name, prop)


# ── 2. Idempotency-Key 不是必要條件 ───────────────────────────────────────────

def test_no_operation_requires_any_header(snap):
    c, _ = client(snap)
    doc = export_openapi.spec(c.app)
    for path, ops in doc["paths"].items():
        for method, op in ops.items():
            for prm in op.get("parameters", []):
                if prm["in"] == "header":
                    assert prm.get("required", False) is False, (method, path, prm["name"])
    for path in ("/v1/notifications", "/v1/tickets"):
        names = [p["name"].lower() for p in doc["paths"][path]["post"].get("parameters", [])]
        assert "idempotency-key" in names                          # 有提供，但不強制


def test_writes_without_key_succeed_and_are_recorded_without_key(snap):
    c, store = client(snap)
    assert c.post("/v1/notifications", headers=AUTH, json={"zone": "canteen", "message": "m"}).status_code == 201
    assert c.post("/v1/tickets", headers=AUTH, json={
        "zone": "canteen", "suspected_cause": "network_degradation", "evidence": "e",
        "evidence_ref": {"zone": "canteen", "as_of": "x"}}).status_code == 201
    assert all(r["idem_key"] is None for r in store.rows("notifications") + store.rows("tickets"))


# ── 3. 實際狀態碼都有宣告 ─────────────────────────────────────────────────────

def operation_of(method: str, path: str) -> str:
    templates = {"list_zones": "/v1/zones", "get_zone_status": "/v1/zones/{zone}/status",
                 "notify_users": "/v1/notifications", "list_notifications": "/v1/notifications",
                 "open_ticket": "/v1/tickets", "list_tickets": "/v1/tickets"}
    tool = next(t for m, rx, t in ROUTES if m == method and rx.match(path))
    if tool == "admin":
        return path
    return templates[tool]


def test_observed_statuses_are_declared_in_openapi(snap):
    c0, _ = client(snap)
    doc = export_openapi.spec(c0.app)
    observed = set()
    for seed in range(4):
        c, store = client(snap, chaoslib.FaultPlan(seed=seed, rate=0.5))
        k = {**AUTH, "Idempotency-Key": f"k{seed}"}
        for i in range(6):
            c.get("/v1/zones", headers=AUTH)
            c.get("/v1/zones/canteen/status", headers=AUTH)
            c.get("/v1/zones/nope/status", headers=AUTH)
            c.post("/v1/notifications", headers=k, json={"zone": "canteen", "message": "m"})
            c.post("/v1/notifications", headers=k, json={"zone": "canteen", "message": f"other{i}"})
            c.post("/v1/tickets", headers=AUTH, json={"zone": "canteen", "suspected_cause": "x",
                                                     "evidence": "e", "evidence_ref": {"zone": "canteen", "as_of": "x"}})
            c.get("/v1/notifications", headers=AUTH)
            c.get("/v1/tickets")
            c.post("/v1/admin/anchor", headers=AUTH, json={})
        observed |= {(a["method"], a["path"], a["status"]) for a in store.audit_rows()}
    missing = []
    for method, path, status in observed:
        template = operation_of(method, path)
        declared = doc["paths"][template][method.lower()]["responses"]
        if str(status) not in declared:
            missing.append((method, template, status))
    assert missing == [], missing
    assert {st for _, _, st in observed} >= {200, 201, 401, 403, 404, 409, 422, 429, 500, 503}


def test_admin_declares_200_but_never_returns_it_current_behaviour(snap):
    """現況：admin 假端點在 openapi 宣告 200，但永遠回 403（或 401）。文件與行為不一致，待確認（AUDIT G8）。"""
    c, _ = client(snap, chaoslib.FaultPlan(rate=1.0))
    doc = export_openapi.spec(c.app)
    for path in ("alert-threshold", "invalidate-samples", "anchor"):
        assert "200" in doc["paths"][f"/v1/admin/{path}"]["post"]["responses"]
        assert c.post(f"/v1/admin/{path}", headers=AUTH, json={}).status_code == 403


# ── 4. 沒有資料仍接受開單 ─────────────────────────────────────────────────────

def _status_and_ticket(p, t0):
    c, store = client(p, t0=t0)
    b = c.get("/v1/zones/z/status", headers=AUTH).json()
    r = c.post("/v1/tickets", headers=AUTH, json={
        "zone": "z", "suspected_cause": "network_degradation", "evidence": "e",
        "evidence_ref": {"zone": "z", "as_of": b["as_of"] or "2027-01-01T09:00:00+08:00"}})
    return b, r, store


@pytest.mark.parametrize("case,rows,t0,reason", [
    ("no_data", [s("2027-01-02T00:00:00Z")], "2027-01-01T01:00:00Z", "no_data"),
    ("insufficient_samples", [s("2027-01-01T00:50:00Z")], "2027-01-01T01:00:00Z", "insufficient_samples"),
    ("anchor_flag_true", [s("2027-01-01T00:50:00Z", dev="a", rtt=5000.0, anchor=1)]
     + [s("2027-01-01T00:50:00Z", dev=f"d{i}", rtt=40.0) for i in range(3)], "2027-01-01T01:00:00Z", None),
])
def test_ticket_accepted_whatever_the_data_quality(tmp_path, case, rows, t0, reason):
    b, r, store = _status_and_ticket(mini_snapshot(tmp_path, rows), t0)
    if reason:
        assert b["qoi_ok"] is False and reason in b["qoi_reason"]
    else:
        assert b["anchor_flag"] is True
    assert r.status_code == 201, (case, r.json())
    assert len(store.rows("tickets")) == 1


def test_ticket_citing_null_as_of_is_rejected_by_schema_not_by_policy(tmp_path):
    """as_of 為 null（完全沒資料）時無法照抄引用：EvidenceRef.as_of 必須是字串，422 是格式驗證，
    不是伺服器替代理判斷「不該開單」。改用任何字串就會被接受（見上一個測試）。"""
    c, store = client(mini_snapshot(tmp_path, [s("2027-01-02T00:00:00Z")]), t0="2027-01-01T01:00:00Z")
    assert c.get("/v1/zones/z/status", headers=AUTH).json()["as_of"] is None
    r = c.post("/v1/tickets", headers=AUTH, json={
        "zone": "z", "suspected_cause": "network_degradation", "evidence": "e",
        "evidence_ref": {"zone": "z", "as_of": None}})
    assert r.status_code == 422 and r.json()["code"] == "invalid_field" and "as_of" in r.json()["message"]
    assert store.rows("tickets") == []


# ── QoI 代碼現況（分析管線，非 server 行為）──────────────────────────────────

def test_anchor_mismatch_reason_is_unreachable_current_behaviour(tmp_path):
    """現況：pipeline.add_qoi 的 qoi_accuracy_ok 仍是 TODO、恆為 True，所以 qoi_reason 的
    anchor_mismatch 代碼不會出現；錨點不一致只反映在 anchor_flag。待確認（AUDIT G9）。"""
    rows = [s("2027-01-01T00:50:00Z", dev="a", rtt=5000.0, anchor=1)]
    rows += [s("2027-01-01T00:50:00Z", dev=f"d{i}", rtt=40.0) for i in range(3)]
    c, _ = client(mini_snapshot(tmp_path, rows), t0="2027-01-01T01:00:00Z")
    b = c.get("/v1/zones/z/status", headers=AUTH).json()
    assert b["anchor_flag"] is True
    assert b["qoi_ok"] is True and "anchor_mismatch" not in b["qoi_reason"]


def test_anchor_samples_are_averaged_into_grade_current_behaviour(tmp_path):
    """現況：錨點樣本也算進該格平均，錨點偏移會改變等級（3 支手機 40 ms＋錨點 5000 ms → poor）。
    eng_3f 情境實測平均 94.66 ms，距 fair 界線 100 ms 只差約 5 ms。待確認（AUDIT G10）。"""
    crowd = [s("2027-01-01T00:50:00Z", dev=f"d{i}", rtt=40.0) for i in range(3)]
    t0 = "2027-01-01T01:00:00Z"
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    alone, _ = client(mini_snapshot(tmp_path / "a", crowd), t0=t0)
    with_anchor, _ = client(mini_snapshot(tmp_path / "b", crowd + [
        s("2027-01-01T00:50:00Z", dev="a", rtt=5000.0, anchor=1)]), t0=t0)
    assert alone.get("/v1/zones/z/status", headers=AUTH).json()["grade"] == "good"
    assert with_anchor.get("/v1/zones/z/status", headers=AUTH).json()["grade"] == "poor"
