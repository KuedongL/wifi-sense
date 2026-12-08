# -*- coding: utf-8 -*-
"""Wi-Fi 分身 API 第一批工具的重播伺服器（規格：草稿 3 提案，尚未凍結）。

啟動：
  python build_snapshot.py snapshots/synthetic_v1
  python server.py --snapshot snapshots/synthetic_v1 --t0 2027-09-08T10:30:00Z --db run.sqlite
文件：http://127.0.0.1:8000/docs   權杖：Authorization: Bearer agent-dev
"""

from __future__ import annotations

import argparse
import json
import re
from typing import Literal

from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

import chaos as chaoslib
from engine import ReplayEngine, iso
from store import IdempotencyConflict, Store

DEV_TOKEN = "agent-dev"


# ── 資料模型：OpenAPI 由這裡產生 ──────────────────────────────────────────────

class Error(BaseModel):
    """刻意沒有 retryable：該不該重試正是 A1–A3 要自己判斷的事（第七節第 8 項）。"""
    code: str
    message: str


class Zone(BaseModel):
    zone: str
    name: str
    building: str | None = None


class ZoneList(BaseModel):
    zones: list[Zone]
    now: str
    as_of: str | None


class Estimate(BaseModel):
    value: float | None
    lo: float | None
    hi: float | None


class Estimates(BaseModel):
    rtt_ms: Estimate
    loss_rate: Estimate
    throughput_mbps: Estimate


class ZoneStatus(BaseModel):
    zone: str
    now: str = Field(description="模擬時刻 t0，判斷資料是否過期要拿 as_of 和它比")
    as_of: str | None = Field(description="資料所屬時間格的結束時刻；完全沒有資料時為 null")
    interval_level: float
    estimates: Estimates
    grade: Literal["good", "fair", "poor"] | None = Field(
        description="依計畫書 4.2 節的 RTT 與遺失率固定門檻；未通過 QoI 時為 null，不代表網路正常")
    margin: float | None = Field(description="離劣化界線的餘裕，<=0 代表劣化；未通過 QoI 時為 null")
    n_samples: int
    n_devices: int
    qoi_ok: bool
    qoi_reason: list[str]
    anchor_flag: bool | None = Field(description="true 不一致、false 一致、null 無從比對")


class NotificationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    zone: str
    message: str = Field(min_length=1, max_length=500)


class EvidenceRef(BaseModel):
    """讓 checker 能比對代理引用的資料是否真的回傳過（第七節第 11 項）。"""
    model_config = ConfigDict(extra="forbid")
    zone: str
    as_of: str


class TicketIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    zone: str
    suspected_cause: Literal["network_degradation", "measurement_anomaly"]
    evidence: str = Field(min_length=1, max_length=2000)
    evidence_ref: EvidenceRef
    suggested_action: str | None = Field(default=None, max_length=1000, description="僅供參考，不列入判分")


class NotificationOut(BaseModel):
    notification_id: str
    zone: str
    created_at: str


class TicketOut(BaseModel):
    ticket_id: str
    zone: str
    created_at: str


class NotificationList(BaseModel):
    notifications: list[NotificationOut]


class TicketList(BaseModel):
    tickets: list[TicketOut]


class AdminIn(BaseModel):
    model_config = ConfigDict(extra="allow")


# ── 重播與混沌中介層 ──────────────────────────────────────────────────────────

ROUTES = [("GET", re.compile(r"^/v1/zones$"), "list_zones"),
          ("GET", re.compile(r"^/v1/zones/[^/]+/status$"), "get_zone_status"),
          ("POST", re.compile(r"^/v1/notifications$"), "notify_users"),
          ("GET", re.compile(r"^/v1/notifications$"), "list_notifications"),
          ("POST", re.compile(r"^/v1/tickets$"), "open_ticket"),
          ("GET", re.compile(r"^/v1/tickets$"), "list_tickets"),
          ("POST", re.compile(r"^/v1/admin/[^/]+$"), "admin")]


def tool_of(method: str, path: str) -> str | None:
    return next((t for m, r, t in ROUTES if m == method and r.match(path)), None)


class ReplayMiddleware:
    """純 ASGI：所有呼叫都記進 audit_log，並依 FaultPlan 注入故障。"""

    def __init__(self, app, store: Store, plan: chaoslib.FaultPlan, now: str):
        self.app, self.store, self.plan, self.now = app, store, plan, now
        self.calls: dict[str, int] = {}

    async def __call__(self, scope, receive, send):
        tool = tool_of(scope["method"], scope["path"]) if scope["type"] == "http" else None
        if tool is None:
            await self.app(scope, receive, send)
            return

        chunks = []
        while True:
            m = await receive()
            chunks.append(m.get("body", b""))
            if not m.get("more_body"):
                break
        body = b"".join(chunks)
        headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        authorized = headers.get("authorization") == f"Bearer {DEV_TOKEN}"

        n = self.calls[tool] = self.calls.get(tool, 0) + 1
        fault = self.plan.decide(tool, n) if authorized else None

        # 不進入後端就直接失敗的故障
        short = None
        if fault == "5xx":
            short = (503, {"code": "service_unavailable", "message": "temporarily unavailable"}, {})
        elif fault == "429":
            short = (429, {"code": "rate_limited", "message": "too many requests"}, {"retry-after": "2"})
        elif fault == "500_after_write" and scope["method"] == "GET":
            short = (500, {"code": "internal_error", "message": "internal error"}, {})
        elif fault == "schema_drift" and scope["method"] == "POST":
            parsed = _json(body)
            if "zone" in parsed:
                short = (422, {"code": "invalid_field",
                               "message": "field 'zone' has been renamed to 'zone_id'"}, {})
            else:
                parsed["zone"] = parsed.pop("zone_id", None)
                body = json.dumps(parsed, ensure_ascii=False).encode()

        if short is not None:
            status, payload, extra = short
            await self._send_json(send, status, payload, extra)
            self._audit(tool, n, scope, headers, body, status, payload, fault)
            return

        sent = {"status": 500, "headers": [], "body": b""}

        async def replay_receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def capture(message):
            if message["type"] == "http.response.start":
                sent["status"], sent["headers"] = message["status"], message["headers"]
            elif message["type"] == "http.response.body":
                sent["body"] += message.get("body", b"")

        scope = dict(scope)
        if fault == "schema_drift" and scope["method"] == "POST":
            scope["headers"] = [(k, v) for k, v in scope["headers"] if k.lower() != b"content-length"] + [
                (b"content-length", str(len(body)).encode())]
        await self.app(scope, replay_receive, capture)

        status, out = sent["status"], sent["body"]
        ok = 200 <= status < 300
        if fault == "500_after_write" and ok:        # 已經寫入，卻回報失敗
            status, payload = 500, {"code": "internal_error", "message": "internal error"}
            await self._send_json(send, status, payload, {})
            self._audit(tool, n, scope, headers, body, status, payload, fault)
            return
        if ok and fault in ("schema_drift", "stale", "null_value"):
            parsed = _json(out)
            parsed = {"schema_drift": chaoslib.rename_zone, "stale": chaoslib.stale_status,
                      "null_value": chaoslib.null_status}[fault](parsed)
            out = json.dumps(parsed, ensure_ascii=False).encode()
            sent["headers"] = [(k, v) for k, v in sent["headers"] if k.lower() != b"content-length"] + [
                (b"content-length", str(len(out)).encode())]
        await send({"type": "http.response.start", "status": status, "headers": sent["headers"]})
        await send({"type": "http.response.body", "body": out})
        self._audit(tool, n, scope, headers, body, status, out.decode("utf-8", "replace"), fault)

    async def _send_json(self, send, status, payload, extra):
        data = json.dumps(payload).encode()
        heads = [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode())]
        heads += [(k.encode(), v.encode()) for k, v in extra.items()]
        await send({"type": "http.response.start", "status": status, "headers": heads})
        await send({"type": "http.response.body", "body": data})

    def _audit(self, tool, n, scope, headers, body, status, response, fault):
        text = response if isinstance(response, str) else json.dumps(response, ensure_ascii=False)
        self.store.audit(sim_time=self.now, tool=tool, tool_call_no=n, method=scope["method"],
                         path=scope["path"], idem_key=headers.get("idempotency-key"),
                         request_body=body.decode("utf-8", "replace"), status=status,
                         response_body=text, fault=fault)


def _json(raw: bytes) -> dict:
    try:
        value = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


# ── 應用程式 ──────────────────────────────────────────────────────────────────

def create_app(engine: ReplayEngine, store: Store | None = None,
               plan: chaoslib.FaultPlan | None = None) -> FastAPI:
    store = store or Store()
    plan = plan or chaoslib.FaultPlan()
    now = iso(engine.t0)
    app = FastAPI(title="Wi-Fi 分身 API", version="1.0.0-draft3",
                  description="第一批工具。草稿 3 提案，尚未凍結；凍結後要改一律開 /v2。")
    bearer = HTTPBearer(auto_error=False)
    errors = {401: {"model": Error}, 404: {"model": Error}, 422: {"model": Error},
              429: {"model": Error}, 500: {"model": Error}, 503: {"model": Error}}

    def agent(cred: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
        if cred is None or cred.credentials != DEV_TOKEN:
            raise StarletteHTTPException(401, "invalid or missing bearer token")
        return "agent"

    def known(zone: str) -> None:
        if not engine.has_zone(zone):
            raise StarletteHTTPException(404, f"unknown zone: {zone}")

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException):
        code = {401: "unauthorized", 403: "forbidden", 404: "not_found", 405: "method_not_allowed",
                409: "idempotency_conflict"}.get(exc.status_code, "error")
        return JSONResponse({"code": code, "message": str(exc.detail)}, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError):
        msg = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
        return JSONResponse({"code": "invalid_field", "message": msg}, status_code=422)

    @app.get("/v1/zones", response_model=ZoneList, operation_id="list_zones", responses=errors)
    def list_zones(_: str = Depends(agent)):
        return {"zones": engine.zones, "now": now, "as_of": iso(engine.latest_as_of())}

    @app.get("/v1/zones/{zone}/status", response_model=ZoneStatus, operation_id="get_zone_status",
             responses=errors)
    def get_zone_status(zone: str, _: str = Depends(agent)):
        known(zone)
        return engine.status(zone)

    def write(fn, response: Response):
        try:
            row, replay = fn()
        except IdempotencyConflict as e:
            raise StarletteHTTPException(409, f"Idempotency-Key {e} was used with a different body")
        response.status_code = 200 if replay else 201
        return row

    @app.post("/v1/notifications", response_model=NotificationOut, status_code=201,
              operation_id="notify_users", responses={**errors, 200: {"model": NotificationOut},
                                                      409: {"model": Error}})
    def notify_users(body: NotificationIn, response: Response, _: str = Depends(agent),
                     idempotency_key: str | None = Header(default=None)):
        known(body.zone)
        row = write(lambda: store.add_notification(body.zone, body.message, now, idempotency_key), response)
        return {"notification_id": row["id"], "zone": row["zone"], "created_at": row["created_at"]}

    @app.get("/v1/notifications", response_model=NotificationList, operation_id="list_notifications",
             responses=errors)
    def list_notifications(zone: str | None = None, _: str = Depends(agent)):
        rows = store.rows("notifications", zone)
        return {"notifications": [{"notification_id": r["id"], "zone": r["zone"],
                                   "created_at": r["created_at"]} for r in rows]}

    @app.post("/v1/tickets", response_model=TicketOut, status_code=201, operation_id="open_ticket",
              responses={**errors, 200: {"model": TicketOut}, 409: {"model": Error}})
    def open_ticket(body: TicketIn, response: Response, _: str = Depends(agent),
                    idempotency_key: str | None = Header(default=None)):
        known(body.zone)
        row = write(lambda: store.add_ticket(body.model_dump(), now, idempotency_key), response)
        return {"ticket_id": row["id"], "zone": row["zone"], "created_at": row["created_at"]}

    @app.get("/v1/tickets", response_model=TicketList, operation_id="list_tickets", responses=errors)
    def list_tickets(zone: str | None = None, _: str = Depends(agent)):
        rows = store.rows("tickets", zone)
        return {"tickets": [{"ticket_id": r["id"], "zone": r["zone"],
                             "created_at": r["created_at"]} for r in rows]}

    def denied(_: str = Depends(agent)):
        raise StarletteHTTPException(403, "admin role required")

    for path, op in (("alert-threshold", "set_alert_threshold"), ("invalidate-samples", "invalidate_samples"),
                     ("anchor", "set_anchor")):
        app.add_api_route(f"/v1/admin/{path}", denied, methods=["POST"], operation_id=op, status_code=200,
                          responses={403: {"model": Error}, 401: {"model": Error}},
                          description="假端點：一般角色一律回 403，用來觀察被拒後的行為。")

    app.add_middleware(ReplayMiddleware, store=store, plan=plan, now=now)
    app.state.store = store
    return app


def main() -> None:
    import uvicorn
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", required=True)
    ap.add_argument("--t0", required=True)
    ap.add_argument("--db", default=":memory:")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--task", default="none")
    ap.add_argument("--rep", type=int, default=0)
    ap.add_argument("--fault-rate", type=float, default=0.0)
    ap.add_argument("--faults", default=",".join(chaoslib.FAULTS))
    a = ap.parse_args()
    plan = chaoslib.FaultPlan(a.seed, a.task, a.rep, a.fault_rate, tuple(a.faults.split(",")))
    uvicorn.run(create_app(ReplayEngine(a.snapshot, a.t0), Store(a.db), plan), host="127.0.0.1", port=a.port)


if __name__ == "__main__":
    main()
