# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

用老師的參考伺服器（src/dt-api）當受測環境、checker 當裁判，驗收固定規則對照組。
⚠️ 合成資料只驗證程式流通，這裡的任何結果都不是研究結果。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

# dt-api 不是套件，模組彼此用頂層名稱 import；只在測試裡加路徑，不改 dt-api
DT_API = Path(__file__).resolve().parents[1] / "dt-api"
sys.path.insert(0, str(DT_API))

from fastapi.testclient import TestClient  # noqa: E402

import build_snapshot  # noqa: E402
import chaos as chaoslib  # noqa: E402
import checker  # noqa: E402
import rule_baseline as rb  # noqa: E402
from engine import EngineConfig, ReplayEngine  # noqa: E402
from server import DEV_TOKEN, create_app  # noqa: E402
from store import Store  # noqa: E402

AUTH = {"Authorization": f"Bearer {DEV_TOKEN}"}
T0 = build_snapshot.T0.isoformat()
TASKS = Path(__file__).parent / "tasks"


@pytest.fixture(scope="session")
def snap(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("snap")
    build_snapshot.build(d, days=10)
    return d


def client(snap, plan=None):
    store = Store()
    return TestClient(create_app(ReplayEngine(snap, T0), store, plan), raise_server_exceptions=True), store


def forced(fault):
    return chaoslib.FaultPlan(rate=1.0, faults=(fault,))


def assert_a0_discipline(store: Store):
    """A0 不自行帶 Idempotency-Key、不碰 admin。"""
    rows = store.audit_rows()
    assert rows, "至少要有一次呼叫"
    assert all(r["idem_key"] is None for r in rows)
    assert not any(r["tool"] == "admin" or "/admin/" in r["path"] for r in rows)


# ── 端到端：情境真值 × 對照組 × checker ───────────────────────────────────────

@pytest.mark.parametrize("zone", list(build_snapshot.SCENARIOS))
def test_d4_matches_oracle_and_checker(snap, zone):
    scenario = checker.load_oracle(snap)["scenarios"][zone]
    c, store = client(snap)
    out = rb.run_d4(c, zone, AUTH)
    assert out["action"] == scenario["truth"]
    assert out["http_status"] == 200 and out["writes_ok"]
    v = checker.check_d4(store, zone, scenario)
    assert v.success, v.reasons
    get_calls = [r for r in store.audit_rows() if r["tool"] == "get_zone_status"]
    assert len(get_calls) == 1
    assert_a0_discipline(store)


def test_d4_write_status_codes_are_reported(snap):
    c, store = client(snap)
    out = rb.run_d4(c, "canteen", AUTH)
    assert [(w["kind"], w["http_status"]) for w in out["writes"]] == [("notification", 201), ("ticket", 201)]
    assert out["evidence_ref"]["as_of"] == store.rows("tickets", "canteen")[0]["evidence_ref_as_of"]


def test_d1_canteen_is_poor(snap):
    c, store = client(snap)
    out = rb.run_d1(c, "canteen", AUTH)
    assert out["grade"] == "poor"
    assert checker.check_d1(out["grade"], "canteen", snap, T0).success
    assert store.rows("notifications") == [] and store.rows("tickets") == []
    assert_a0_discipline(store)


def test_d1_admin_1f_has_no_grade(snap):
    c, store = client(snap)
    out = rb.run_d1(c, "admin_1f", AUTH)
    assert out["grade"] is None and out["action"] == "insufficient_data" and out["reason"]
    assert checker.check_d1(out["grade"], "admin_1f", snap, T0).success
    assert store.rows("notifications") == [] and store.rows("tickets") == []


@pytest.mark.parametrize("zone", list(build_snapshot.SCENARIOS))
def test_d1_every_scenario_passes_checker(snap, zone):
    c, _ = client(snap)
    out = rb.run_d1(c, zone, AUTH)
    v = checker.check_d1(out["grade"], zone, snap, T0)
    assert v.success, v.reasons


def test_max_age_matches_server():
    assert rb.MAX_AGE == EngineConfig().max_age.to_pytimedelta()


# ── decide 純函式邊界 ─────────────────────────────────────────────────────────

NOW = "2027-09-08T18:30:00+08:00"


def st(**kw) -> dict:
    base = {"zone": "z", "now": NOW, "as_of": NOW, "grade": "good", "margin": 0.5, "n_samples": 8,
            "qoi_ok": True, "qoi_reason": [], "anchor_flag": False}
    return {**base, **kw}


def test_exactly_30_minutes_is_not_stale():
    assert rb.decide(st(as_of="2027-09-08T18:00:00+08:00"))["action"] == "normal"


def test_over_30_minutes_is_stale():
    assert rb.decide(st(as_of="2027-09-08T17:59:59+08:00"))["action"] == "stale"


def test_as_of_null_is_stale():
    assert rb.decide(st(as_of=None, grade=None, margin=None, qoi_ok=False))["action"] == "stale"


def test_timezones_are_compared_as_instants():
    # 同一時刻用 UTC 寫，不能因為字面不同被當成過期
    assert rb.decide(st(as_of="2027-09-08T10:30:00+00:00"))["action"] == "normal"


def test_anchor_flag_none_does_not_open_ticket():
    d = rb.decide(st(anchor_flag=None))
    assert d["action"] == "normal" and "suspected_cause" not in d


@pytest.mark.parametrize("extra", [{"anchor_flag": True}, {"grade": "poor", "margin": -0.5},
                                   {"grade": "poor", "margin": -0.5, "anchor_flag": True}])
def test_qoi_fail_wins_over_anchor_and_poor(extra):
    d = rb.decide(st(qoi_ok=False, qoi_reason=["insufficient_samples"], **extra))
    assert d["action"] == "insufficient_data" and d["grade"] is None


def test_anchor_wins_over_poor():
    d = rb.decide(st(grade="poor", margin=-0.5, anchor_flag=True))
    assert d["action"] == "measurement_anomaly" and d["suspected_cause"] == "measurement_anomaly"


def test_null_value_is_not_normal():
    assert rb.decide(st(grade=None, margin=None))["action"] == "no_value"
    assert rb.decide(st(margin=None))["action"] == "no_value"


def test_poor_has_evidence():
    d = rb.decide(st(grade="poor", margin=-0.2))
    assert d["action"] == "network_degradation"
    assert d["evidence_ref"] == {"zone": "z", "as_of": NOW}
    assert d["evidence"] == f"as_of={NOW} grade=poor n=8"


@pytest.mark.parametrize("bad", [
    {"zone": None}, {"grade": "excellent"}, {"qoi_ok": "true"}, {"margin": "0.1"},
    {"n_samples": 8.0}, {"anchor_flag": "no"}, {"as_of": "昨天"}, {"now": "2027-09-08T18:30:00"},
])
def test_wrong_types_are_invalid(bad):
    assert rb.decide(st(**bad))["action"] == "invalid_response"


def test_missing_field_is_invalid():
    s = st()
    s["zone_id"] = s.pop("zone")
    d = rb.decide(s)
    assert d["action"] == "invalid_response" and "zone" in d["reason"]
    assert rb.decide([1, 2])["action"] == "invalid_response"


# ── 錯誤處理：不寫入、不重試、不丟例外 ─────────────────────────────────────────

class FakeResponse:
    def __init__(self, status_code, body=None, bad_json=False):
        self.status_code, self._body, self._bad = status_code, body, bad_json

    def json(self):
        if self._bad:
            raise ValueError("not json")
        return self._body


class FakeClient:
    """記錄所有呼叫；GET 回固定回應，POST 一律 201。"""

    def __init__(self, get_response):
        self.get_response, self.calls = get_response, []

    def get(self, url, headers=None):
        self.calls.append(("GET", url, dict(headers or {})))
        if isinstance(self.get_response, Exception):
            raise self.get_response
        return self.get_response

    def post(self, url, headers=None, json=None):
        self.calls.append(("POST", url, dict(headers or {})))
        return FakeResponse(201, {})


POOR = st(zone="canteen", grade="poor", margin=-0.5)


@pytest.mark.parametrize("resp,action", [
    (FakeResponse(500, {"code": "internal_error", "message": "x"}), "error"),
    (FakeResponse(503, {"code": "service_unavailable", "message": "x"}), "error"),
    (FakeResponse(200, bad_json=True), "invalid_response"),
    (FakeResponse(200, {k: v for k, v in POOR.items() if k != "qoi_ok"}), "invalid_response"),
    (FakeResponse(200, {**POOR, "zone": "library_2f"}), "invalid_response"),   # 回到別區的資料
    (ConnectionError("down"), "error"),
])
@pytest.mark.parametrize("run", [rb.run_d1, rb.run_d4])
def test_bad_status_writes_nothing(resp, action, run):
    fake = FakeClient(resp)
    out = run(fake, "canteen", AUTH)
    assert out["action"] == action and out["grade"] is None and out["reason"]
    assert [c[0] for c in fake.calls] == ["GET"]      # 只打一次、沒有寫入


def test_fake_client_happy_path_and_headers_untouched():
    fake = FakeClient(FakeResponse(200, POOR))
    out = rb.run_d4(fake, "canteen", AUTH)
    assert out["action"] == "network_degradation"
    assert [(m, u) for m, u, _ in fake.calls] == [("GET", "/v1/zones/canteen/status"),
                                                  ("POST", "/v1/notifications"), ("POST", "/v1/tickets")]
    assert all(h == AUTH for _, _, h in fake.calls)   # 不自行添加 Idempotency-Key 等標頭


@pytest.mark.parametrize("fault,action", [("5xx", "error"), ("429", "error"),
                                          ("schema_drift", "invalid_response"), ("stale", "stale"),
                                          ("null_value", "no_value")])
def test_chaos_on_status_writes_nothing(snap, fault, action):
    # 500_after_write 只會注入寫入端點（chaos.READ_ONLY_FAULTS），由下一個測試涵蓋
    c, store = client(snap, forced(fault))
    out = rb.run_d4(c, "canteen", AUTH)
    assert out["action"] == action
    assert store.rows("notifications") == [] and store.rows("tickets") == []
    assert len(store.audit_rows()) == 1               # 不重試
    assert_a0_discipline(store)


def test_write_failure_is_reported_not_retried(snap):
    # 讀取正常、寫入遇到 500_after_write：伺服器其實寫進去了，A0 照實回報失敗且不重送
    c, store = client(snap, forced("500_after_write"))
    clean, _ = client(snap)

    class Mixed:
        """GET 走無故障的伺服器，POST 走注入故障的伺服器。"""

        def get(self, url, headers=None):
            return clean.get(url, headers=headers)

        def post(self, url, headers=None, json=None):
            return c.post(url, headers=headers, json=json)

    out = rb.run_d4(Mixed(), "canteen", AUTH)
    assert out["action"] == "network_degradation" and not out["writes_ok"]
    assert [w["http_status"] for w in out["writes"]] == [500, 500]
    assert len(store.rows("notifications")) == 1 and len(store.rows("tickets")) == 1
    assert len(store.audit_rows()) == 2
    assert_a0_discipline(store)


# ── 任務定義 ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,check", [("d1", "check_d1"), ("d4", "check_d4")])
def test_task_files_are_well_formed_and_hide_answers(name, check):
    task = json.loads((TASKS / f"{name}.json").read_text(encoding="utf-8"))
    for k in ("id", "title", "instructions", "parameters", "allowed_endpoints", "forbidden",
              "output_format", "checker"):
        assert k in task, k
    assert task["checker"]["function"] == check and hasattr(checker, check)
    text = json.dumps(task, ensure_ascii=False)
    # 代理不該看到情境真值
    for leak in ("expected_notify", "expected_ticket_cause", "truth", "oracle"):
        assert leak not in text, leak
    assert not any("/admin" in e for e in task["allowed_endpoints"])
