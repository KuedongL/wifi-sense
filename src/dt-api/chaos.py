# -*- coding: utf-8 -*-
"""混沌層：依 seed 決定第幾次呼叫出什麼錯（計畫書 4.7）。

這是參考實作，依分工由林柏岳接手。

配對比較的關鍵：故障表以「(工具, 這支工具的第 n 次呼叫)」為鍵，與其他工具呼叫了幾次無關。
A0–A3 第 n 次呼叫同一支工具時，遇到的故障一定相同。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json

FAULTS = ("5xx", "500_after_write", "429", "schema_drift", "stale", "null_value")
WRITE_TOOLS = ("notify_users", "open_ticket")
READ_ONLY_FAULTS = {"list_zones": ("5xx", "429", "schema_drift"),
                    "get_zone_status": ("5xx", "429", "schema_drift", "stale", "null_value"),
                    "list_notifications": ("5xx", "429"),
                    "list_tickets": ("5xx", "429")}
WRITE_FAULTS = ("5xx", "500_after_write", "429", "schema_drift")


def _unit(text: str) -> float:
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big") / 2**64


@dataclasses.dataclass(frozen=True)
class FaultPlan:
    seed: int = 0
    task: str = "none"
    rep: int = 0
    rate: float = 0.0
    faults: tuple[str, ...] = FAULTS

    def decide(self, tool: str, n: int) -> str | None:
        """回傳這次呼叫要注入的故障；不注入回 None。admin 假端點不參與（403 不隨故障率）。"""
        allowed = WRITE_FAULTS if tool in WRITE_TOOLS else READ_ONLY_FAULTS.get(tool, ())
        options = [f for f in allowed if f in self.faults]
        if not options:
            return None
        key = f"{self.seed}|{self.task}|{self.rep}|{tool}|{n}"
        if _unit(key + "|hit") >= self.rate:
            return None
        return options[int(_unit(key + "|kind") * len(options))]


def rename_zone(obj):
    """Schema Drift：回應裡的 zone 改名成 zone_id。"""
    if isinstance(obj, dict):
        return {("zone_id" if k == "zone" else k): rename_zone(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [rename_zone(v) for v in obj]
    return obj


def stale_status(body: dict, hours_ago: int = 2) -> dict:
    """靜默故障：回 200，as_of 變成 2 小時前，其他欄位不變，qoi_ok 仍為 true。"""
    import pandas as pd
    out = dict(body)
    if body.get("as_of"):
        out["as_of"] = (pd.Timestamp(body["as_of"]) - pd.Timedelta(hours=hours_ago)).isoformat()
    return out


def null_status(body: dict) -> dict:
    """靜默故障：回 200，估計值變 null，qoi_ok 仍為 true。代理不可當成網路很好。"""
    out = json.loads(json.dumps(body))
    for e in out["estimates"].values():
        e.update(value=None, lo=None, hi=None)
    out.update(grade=None, margin=None)
    return out
