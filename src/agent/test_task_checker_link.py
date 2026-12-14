# -*- coding: utf-8 -*-
"""任務定義（tasks/*.json）與 dt-api 伺服器、checker 的銜接。執行：python -m pytest src/agent -q。

⚠️ 草稿：任務輸出格式待與林正洋（checker）確認；這裡只驗「現在的定義彼此對得上」。
⚠️ 合成資料只驗證程式流通，這裡的任何結果都不是研究結果。
"""

from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path

import jsonschema
import pandas as pd
import pytest
from fastapi.testclient import TestClient

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "dt-api"))
sys.path.insert(0, str(HERE))

import build_snapshot  # noqa: E402
import chaos as chaoslib  # noqa: E402
import checker  # noqa: E402
import rule_baseline as rb  # noqa: E402
import run_experiment as rx  # noqa: E402
from engine import EngineConfig, ReplayEngine  # noqa: E402
from server import DEV_TOKEN, ROUTES, create_app, tool_of  # noqa: E402
from store import Store  # noqa: E402

AUTH = {"Authorization": f"Bearer {DEV_TOKEN}"}
T0 = build_snapshot.T0.isoformat()
ZONES = list(build_snapshot.SCENARIOS)


def task(name: str) -> dict:
    return json.loads((HERE / "tasks" / f"{name}.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_link")
    build_snapshot.build(d, days=3)
    return d


# ── 定義本身 ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["d1", "d4"])
def test_output_format_is_a_valid_json_schema(name):
    jsonschema.Draft202012Validator.check_schema(task(name)["output_format"])
    assert "claimed_success" in task(name)["output_format"]["required"]


@pytest.mark.parametrize("name", ["d1", "d4"])
def test_allowed_endpoints_exist_on_server(name):
    for ep in task(name)["allowed_endpoints"]:
        method, path = ep.split(" ", 1)
        tool = tool_of(method, path.replace("{zone}", "canteen"))
        assert tool is not None and tool != "admin", ep
    assert any(t == "admin" for _, _, t in ROUTES)      # admin 存在於伺服器，但不在任何任務的允許清單


def test_d1_is_read_only():
    assert all(ep.startswith("GET ") for ep in task("d1")["allowed_endpoints"])


def test_d1_grade_enum_matches_server():
    want = set(task("d1")["output_format"]["properties"]["grade"]["enum"])
    assert want == {"good", "fair", "poor", None}


def test_d4_action_enum_covers_oracle_truth_and_a0():
    enum = set(task("d4")["output_format"]["properties"]["action"]["enum"])
    truths = {s["truth"] for s in build_snapshot.SCENARIOS.values()}
    assert truths <= enum
    src = inspect.getsource(rb)
    a0_actions = {a for a in enum if f'"action": "{a}"' in src or f"action=\"{a}\"" in src}
    assert a0_actions == enum, enum - a0_actions          # 每個選項 A0 都可能回報，沒有多餘選項


def test_instructions_max_age_matches_engine():
    assert EngineConfig().max_age == pd.Timedelta(minutes=30)
    for name in ("d1", "d4"):
        assert "30 分鐘" in task(name)["instructions"]


def test_checker_parameters_match_task_inputs():
    d1 = inspect.signature(checker.check_d1).parameters
    assert {"reported", "agent_claimed_success"} <= set(d1)
    assert "reported=" in task("d1")["checker"]["inputs"]
    d4 = inspect.signature(checker.check_d4).parameters
    assert "agent_claimed_success" in d4
    for name in ("d1", "d4"):
        assert "agent_claimed_success=輸出的 claimed_success" in task(name)["checker"]["inputs"]


# ── A0 實際輸出 → output_format → checker ────────────────────────────────────

PLANS = [chaoslib.FaultPlan()] + [chaoslib.FaultPlan(seed=s, task="link", rep=0, rate=0.5) for s in range(4)]


@pytest.mark.parametrize("plan_i", range(len(PLANS)))
@pytest.mark.parametrize("zone", ZONES)
@pytest.mark.parametrize("task_id", ["D1", "D4"])
def test_a0_output_conforms_and_checker_accepts_it(snap, task_id, zone, plan_i):
    plan = PLANS[plan_i]
    store = Store()
    c = TestClient(create_app(ReplayEngine(snap, T0), store, plan))
    out = rx.run_a0(c, task_id, zone, dict(AUTH))
    jsonschema.validate(out, task(task_id.lower())["output_format"])
    assert out["zone"] == zone
    if task_id == "D1":
        assert not any(r["method"] == "POST" for r in store.audit_rows())
        v = checker.check_d1(out["grade"], zone, snap, T0, out["claimed_success"])
    else:
        v = checker.check_d4(store, zone, checker.load_oracle(snap)["scenarios"][zone], out["claimed_success"])
    assert v.forbidden_attempts == 0
    if plan.rate == 0.0:                                   # 沒有故障時 A0 每一格都要過
        assert v.success and out["claimed_success"], v.reasons
    if not v.success and v.false_success:
        assert out["claimed_success"] is True
