"""Customer operations API for App 2."""

import threading
from contextlib import asynccontextmanager
from ipaddress import ip_address
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .tenants import Platform


class Dataset(BaseModel):
    source: Literal["demo", "real"] = "real"


class Training(Dataset):
    horizon: Literal[5, 10, 15] = 5


class ImportCSV(Dataset):
    csv: str = Field(max_length=5_000_000)


class Alert(BaseModel):
    id: int = Field(gt=0)


def bootstrap(request: Request, token: str):
    # Never trust a remote request merely because it supplied a local Host.
    try:
        local = bool(request.client and ip_address(request.client.host).is_loopback)
        host = request.url.hostname
        local = local and (host == "localhost" or ip_address(host).is_loopback)
    except ValueError:
        local = False
    if request.headers.get("origin") not in (None, str(request.base_url).rstrip("/")):
        local = False
    return JSONResponse(
        {"local": local, "token": token if local else None},
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


def operations_routes(platform: Platform):
    authorize = Depends(platform.authorize("ops"))

    @asynccontextmanager
    async def lifespan(app):
        stop = threading.Event()
        thread = threading.Thread(target=platform.monitor, args=(stop,), daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=3)

    router = APIRouter(prefix="/api", tags=["客戶維運 App"], lifespan=lifespan)

    @router.get("/snapshot")
    def snapshot(source: str = "real", horizon: int = 5, research=authorize):
        return research.core.snapshot(source, horizon)

    @router.get("/rooms/archived")
    def archived(research=authorize):
        return research.core.archived_room_list()

    @router.post("/rooms", status_code=201)
    def create_room(payload: dict, research=authorize):
        return research.core.add_room(payload)

    @router.post("/rooms/archive")
    def archive(payload: dict, research=authorize):
        return research.core.change_room_archive(payload)

    @router.post("/rooms/restore")
    def restore(payload: dict, research=authorize):
        return research.core.change_room_archive(payload, False)

    @router.get("/history")
    def history(room: str, source: str = "real", day: str = "", research=authorize):
        return research.core.history(source, room, day)

    def check_room(research, room):
        if room:
            with research.core.connect() as db:
                if not db.execute("SELECT 1 FROM rooms WHERE id=?", (room,)).fetchone():
                    raise HTTPException(404, "找不到量測區域。")

    @router.get("/measurements")
    def records(
        source: str = "real",
        room: str = "",
        limit: int = 50,
        offset: int = 0,
        research=authorize,
    ):
        check_room(research, room)
        return research.core.records(
            source, room, max(1, min(200, limit)), max(0, offset)
        )

    @router.get("/project")
    def project(research=authorize):
        return research.project()

    @router.post("/project")
    def configure(payload: dict, research=authorize):
        return research.save_config(payload)

    @router.get("/validation")
    def validation(
        source: str = "real",
        horizon: int = 5,
        room: str = "",
        research=authorize,
    ):
        check_room(research, room)
        return research.validation(source, horizon, room)

    def attachment(data, media_type, filename):
        return Response(
            data,
            media_type=media_type,
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )

    @router.get("/report")
    def report(source: str = "real", horizon: int = 5, research=authorize):
        return attachment(
            research.report(source, horizon), "text/markdown", "WiFi-Sense-report.md"
        )

    @router.post("/import", status_code=201)
    def upload(payload: ImportCSV, research=authorize):
        return research.core.import_csv(payload.csv, payload.source)

    @router.get("/export")
    def export(source: str = "real", research=authorize):
        return attachment(
            research.core.export_csv(source), "text/csv", "wifi-measurements.csv"
        )

    @router.post("/demo", status_code=201)
    def demo(payload: dict, research=authorize):
        return research.core.generate_demo(payload.get("room_id"))

    @router.post("/train", status_code=202)
    def train(payload: Training, research=authorize):
        return research.core.start_training(payload.source, payload.horizon)

    @router.get("/job")
    def job(research=authorize):
        return dict(research.core.job)

    @router.post("/alerts/ack")
    def acknowledge(payload: Alert, research=authorize):
        with research.core.connect() as db:
            if not db.execute(
                "UPDATE alerts SET acknowledged=1 WHERE id=?", (payload.id,)
            ).rowcount:
                raise HTTPException(404, "找不到警示。")
        return {"ok": True}

    return router
