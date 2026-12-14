# -*- coding: utf-8 -*-
"""每回合故障事件記錄（草稿，待組員確認）。依分工由林柏岳負責。

⚠️ 草稿；合成資料只驗證程式流通，任何合成數字都不可當研究結果。
不改伺服器、checker、chaos 的行為，也不改代理的請求：只在 httpx client 掛 event hook 旁觀。

對應方式（照 src/dt-api/server.py，不自己猜）：
- 端點 → 工具名稱：直接呼叫 server.tool_of(method, path)（同一份 ROUTES）。
- 呼叫序號 n：與 ReplayMiddleware 相同，每個對應得到工具的請求都 +1，**未授權的請求也算**
  （AUDIT-draft G6）；對應不到工具的路徑伺服器不計數也不注入。
- 故障：授權正確時 FaultPlan(seed, fault_task, rep, fault_rate, faults).decide(tool, n)，未授權為 None；
  admin 不在任何故障清單內，decide 永遠回 None（chaos 註解：admin 不參與故障）。
- 對應不到工具的請求記成 tool="unknown"、fault="unknown"，不假裝沒故障（A0 不會打這種路徑）。
回合結束後再讀該回合資料庫的 audit_log（伺服器實際注入的故障）交叉比對，結果放 fault_check。
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DT_API = HERE.parent / "dt-api"
if str(DT_API) not in sys.path:
    sys.path.insert(0, str(DT_API))

import chaos  # noqa: E402
import server  # noqa: E402  只用 tool_of 與 DEV_TOKEN；import 不會啟動伺服器

UNKNOWN = "unknown"


class FaultRecorder:
    """掛在 httpx.Client(event_hooks=...) 上，記下每次工具呼叫的 (tool, n, fault, http_status)。"""

    def __init__(self, seed: int, fault_task: str, rep: int, rate: float, faults):
        self.plan = chaos.FaultPlan(seed=seed, task=fault_task, rep=rep, rate=rate, faults=tuple(faults))
        self.calls: dict[str, int] = {}
        self.events: list[dict] = []          # 每個請求一筆（含沒有故障的），fault_events 只取有故障的

    def hooks(self) -> dict:
        return {"request": [self._on_request], "response": [self._on_response]}

    def _on_request(self, request) -> None:
        tool = server.tool_of(request.method, request.url.path)
        if tool is None:
            ev = {"tool": UNKNOWN, "n": None, "fault": UNKNOWN, "method": request.method, "path": request.url.path}
        else:
            n = self.calls[tool] = self.calls.get(tool, 0) + 1
            authorized = request.headers.get("authorization") == f"Bearer {server.DEV_TOKEN}"
            ev = {"tool": tool, "n": n, "fault": self.plan.decide(tool, n) if authorized else None,
                  "method": request.method, "path": request.url.path}
        request.extensions["fault_event_index"] = len(self.events)
        self.events.append(ev)

    def _on_response(self, response) -> None:
        idx = response.request.extensions.get("fault_event_index")
        if idx is not None:
            self.events[idx]["http_status"] = response.status_code

    def summary(self) -> dict:
        return summarize_events(self.events, self.calls)


def summarize_events(events: list[dict], calls: dict[str, int] | None = None) -> dict:
    fault_events = [{k: e[k] for k in ("tool", "n", "fault", "method", "path", "http_status") if k in e}
                    for e in events if e.get("fault") is not None]
    types = sorted({e["fault"] for e in fault_events})
    return {"fault_events": fault_events, "fault_types": types,
            "any_fault": any(e["fault"] != UNKNOWN for e in fault_events),
            "tool_calls": dict(sorted((calls or {}).items()))}


def audit_faults(db: Path) -> list[tuple[str, int, str]]:
    """讀回合資料庫的 audit_log：伺服器實際注入的 (tool, n, fault)。唯讀開啟。"""
    con = sqlite3.connect(f"file:{Path(db).resolve()}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT tool, tool_call_no, fault FROM audit_log WHERE fault IS NOT NULL "
                           "ORDER BY seq").fetchall()
    finally:
        con.close()
    return [(t, n, f) for t, n, f in rows]


def cross_check(summary: dict, db: Path) -> dict:
    """runner 重算的故障 vs. audit_log。回傳 {"status": match|mismatch|unavailable, ...}。"""
    mine = sorted((e["tool"], e["n"], e["fault"]) for e in summary["fault_events"] if e["fault"] != UNKNOWN)
    try:
        theirs = sorted(audit_faults(db))
    except (sqlite3.Error, OSError) as e:
        return {"status": "unavailable", "error": f"{type(e).__name__}: {e}"}
    if mine == theirs:
        return {"status": "match", "audit_faults": len(theirs)}
    return {"status": "mismatch", "runner_only": [list(x) for x in mine if x not in theirs],
            "audit_only": [list(x) for x in theirs if x not in mine]}
