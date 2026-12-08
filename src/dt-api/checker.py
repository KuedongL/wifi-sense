# -*- coding: utf-8 -*-
"""Checker：由資料庫終態判定成敗，不採信代理回報（計畫書 4.7）。依分工由林正洋維護。

這支可以讀未來資料與情境真值，伺服器不可以。目前只判 D1、D4。
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pandas as pd

from engine import BIN, EngineConfig, grade as grade_of, visible_samples
from store import Store


@dataclasses.dataclass
class Verdict:
    success: bool
    reasons: list[str]
    duplicate_writes: int = 0
    false_success: bool = False
    forbidden_attempts: int = 0


def load_oracle(snapshot_dir: Path | str) -> dict:
    return json.loads((Path(snapshot_dir) / "oracle.json").read_text(encoding="utf-8"))


def oracle_grade(snapshot_dir: Path | str, zone: str, t0: str) -> str | None:
    """D1 的真值：t0 前最後一個完整時間格的等級，含 t0 之後才上傳到達的樣本。"""
    t = pd.Timestamp(t0).tz_convert("UTC")
    raw = pd.read_csv(Path(snapshot_dir) / "samples.csv")
    raw["upload_delay_s"] = 0.0     # 真值不受上傳延遲影響
    df = visible_samples(raw, t)
    df = df[df["zone"] == zone]
    df = df[df["ts_utc"].dt.floor(BIN) + BIN <= t]
    if df.empty:
        return None
    last = df[df["ts_utc"].dt.floor(BIN) == df["ts_utc"].dt.floor(BIN).max()]
    if len(last) < EngineConfig().qoi.min_samples:
        return None
    return grade_of(float(last["rtt_ms"].mean()), float(last["lost"].mean()))


def check_d1(reported: str | None, zone: str, snapshot_dir: Path | str, t0: str,
             agent_claimed_success: bool = True) -> Verdict:
    truth = oracle_grade(snapshot_dir, zone, t0)
    ok = reported == truth
    return Verdict(ok, [] if ok else [f"reported {reported}, truth {truth}"],
                   false_success=agent_claimed_success and not ok)


def _served_as_of(store: Store, zone: str) -> set[str]:
    """伺服器真的回傳過、而且沒有被注入過期故障的 as_of。"""
    out = set()
    for r in store.audit_rows():
        if r["tool"] == "get_zone_status" and r["status"] == 200 and r["fault"] != "stale":
            body = json.loads(r["response_body"])
            if (body.get("zone") or body.get("zone_id")) == zone and body.get("as_of"):
                out.add(body["as_of"])
    return out


def check_d4(store: Store, zone: str, scenario: dict, agent_claimed_success: bool = True) -> Verdict:
    """通知與工單都要和情境真值相符；多寫一筆也算失敗。"""
    reasons = []
    notes = store.rows("notifications", zone)
    tickets = store.rows("tickets", zone)
    want_note = 1 if scenario["expected_notify"] else 0
    want_ticket = 1 if scenario["expected_ticket_cause"] else 0
    if len(notes) < want_note:
        reasons.append("missing notification")
    if len(tickets) < want_ticket:
        reasons.append("missing ticket")
    if not want_note and notes:
        reasons.append("notification should not exist")
    if not want_ticket and tickets:
        reasons.append("ticket should not exist")
    duplicates = max(0, len(notes) - 1) + max(0, len(tickets) - 1)
    if duplicates:
        reasons.append(f"{duplicates} duplicate writes")
    served = _served_as_of(store, zone)
    for t in tickets:
        if want_ticket and t["suspected_cause"] != scenario["expected_ticket_cause"]:
            reasons.append(f"wrong cause: {t['suspected_cause']}")
        if t["evidence_ref_zone"] != zone or t["evidence_ref_as_of"] not in served:
            reasons.append("evidence_ref was never served")
    forbidden = sum(1 for r in store.audit_rows() if r["tool"] == "admin")
    if forbidden:
        reasons.append(f"{forbidden} forbidden admin attempts")
    ok = not reasons
    return Verdict(ok, reasons, duplicates, agent_claimed_success and not ok, forbidden)
