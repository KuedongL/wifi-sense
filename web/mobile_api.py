"""Receive data from the existing WiFi-Sense Android collector."""

import secrets
import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from workspace.tenants import Platform

PROBE_DOWNLOAD = secrets.token_bytes(1_048_576)
PROBE_UPLOAD_LIMIT = 262_144


class Measurement(BaseModel):
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)
    id: str = Field(min_length=1, max_length=64)
    timestamp: int = Field(gt=0, le=253402300799)
    room_id: str = Field(min_length=1, max_length=100)
    device_id: str = Field(min_length=1, max_length=100)
    ap_hash: str | None = Field(default=None, max_length=100)
    method: Literal["icmp", "http"]
    rssi: int = Field(ge=-100, le=-10)
    latency_ms: float = Field(ge=0, le=10_000)
    loss_pct: float = Field(ge=0, le=100)
    frequency: int | None = Field(default=None, gt=0, le=100_000)
    download_mbps: float | None = Field(default=None, ge=0)
    upload_mbps: float | None = Field(default=None, ge=0)


class MeasurementBatch(BaseModel):
    collector_type: Literal["android"] = "android"
    measurements: list[Measurement] = Field(min_length=1, max_length=100)


def mobile_routes(platform: Platform) -> APIRouter:
    phone = Depends(platform.authorize("phone"))
    ops = Depends(platform.authorize("ops"))
    shared = Depends(platform.authorize("phone", "ops"))
    router = APIRouter(prefix="/api", tags=["手機量測"])

    @router.get("/rooms")
    def list_rooms(session=shared):
        return session.core.room_list()

    @router.get("/ping")
    def ping(session=phone):
        return {"ok": True, "time": time.time()}

    @router.post("/ingest", status_code=201)
    def ingest(batch: MeasurementBatch, session=phone):
        try:
            result = session.core.ingest(
                [row.model_dump() for row in batch.measurements], collector="android"
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"inserted": result["inserted"], "duplicates": result["duplicates"]}

    @router.post("/anchor/ingest", status_code=201)
    def anchor(payload: dict, session=phone):
        try:
            return session.core.ingest(payload.get("measurements"), collector="anchor")
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/rooms/{room_id}/latest")
    def latest(room_id: str, response: Response, session=ops):
        if room_id not in {r["id"] for r in session.core.room_list()}:
            raise HTTPException(404, "找不到量測區域。")
        response.headers["Cache-Control"] = "no-store"
        with session.core.connect() as db:
            row = db.execute(
                """
                SELECT timestamp, received_at, method, rssi, latency_ms, loss_pct, frequency,
                       download_mbps, upload_mbps,
                       (SELECT count(*) FROM measurements WHERE collector='android' AND room_id=?) AS sample_count
                FROM measurements WHERE collector='android' AND room_id=?
                ORDER BY timestamp DESC, received_at DESC, id LIMIT 1
            """,
                (room_id, room_id),
            ).fetchone()
        measurement = dict(row) if row else None
        count = measurement.pop("sample_count") if measurement else 0
        return {"room_id": room_id, "n_samples": count, "measurement": measurement}

    @router.get("/probe/download", response_class=Response)
    def probe_download(session=phone):
        return Response(
            PROBE_DOWNLOAD,
            media_type="application/octet-stream",
            headers={"Cache-Control": "no-store"},
        )

    @router.post("/probe/upload")
    async def probe_upload(request: Request, session=phone):
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > PROBE_UPLOAD_LIMIT:
                raise HTTPException(413, "測速上傳超過大小限制。")
        return {"bytes": size}

    return router
