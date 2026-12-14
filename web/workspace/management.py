"""Only service telemetry and product metadata belong on these routes."""

import hashlib
import json
import os
import shutil
import sqlite3
import threading
import time
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse
from fastapi.security import HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from .tenants import digest, record

PRODUCTS = {"collector": "量測 App", "maintenance": "維運 App", "model": "預測模型"}
Product = Literal["collector", "maintenance", "model"]


class Customer(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=60)
    kind: Literal["學校", "飯店", "企業", "內部", "其他"]
    enabled: bool = True
    expires: date | None = None
    registration: str = Field(default="", pattern=r"^(?:[0-9a-f]{64}[.][0-9a-f]{64})?$")


class Release(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    version: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,31}$")
    notes: str = Field(min_length=1, max_length=400)
    sha: str = Field(default="", max_length=64)


class Traffic:
    """Minute buckets, without identifiers, URLs, request bodies or headers."""

    def __init__(self):
        self.buckets = {}
        self.started = time.monotonic()
        self.sample = self.started, time.process_time()
        self.cpu = None
        self.lock = threading.Lock()

    def add(self, code, elapsed):
        minute = int(time.time() // 60)
        with self.lock:
            for old in list(self.buckets):
                if old <= minute - 60:
                    del self.buckets[old]
            bucket = self.buckets.setdefault(minute, [0, 0, 0, 0])
            bucket[0] += 1
            bucket[1] += int(400 <= code < 500)
            bucket[2] += int(code >= 500)
            bucket[3] += elapsed * 1000

    def read(self, folder):
        minute = int(time.time() // 60)
        with self.lock:
            series = [
                self.buckets.get(i, [0] * 4).copy()
                for i in range(minute - 59, minute + 1)
            ]
            now = time.monotonic()
            start, old_cpu = self.sample
            if now - start >= 1:
                cpu = time.process_time()
                self.cpu = round(
                    100 * (cpu - old_cpu) / (now - start) / (os.cpu_count() or 1), 2
                )
                self.sample = now, cpu
        disk = shutil.disk_usage(folder)
        return {
            "minute": minute,
            "series": series,
            "seconds": int(now - self.started),
            "cpu": self.cpu,
            "used": disk.used,
            "total": disk.total,
        }


class ApiMonitor:
    def __init__(self, app, traffic):
        self.app = app
        self.traffic = traffic

    async def __call__(self, scope, receive, send):
        if (
            scope["type"] != "http"
            or not scope["path"].startswith(("/v1/", "/api/"))
            or scope["path"] in ("/api/bootstrap", "/api/admin/overview")
        ):
            return await self.app(scope, receive, send)
        start = time.monotonic()
        status = 500

        async def observe(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, observe)
        finally:
            self.traffic.add(status, time.monotonic() - start)


def apk_path(product):
    if product == "collector":
        return Path(
            os.environ.get("WIFI_SENSE_APK")
            or Path(__file__).resolve().parents[3]
            / "WiFi-Sense-System/android/app/build/outputs/apk/debug/app-debug.apk"
        )
    return Path(os.environ.get("WIFI_SENSE_OPS_APK", ""))


@lru_cache(maxsize=8)
def checksum(path, size, mtime, ctime):
    # A new build invalidates the cache used by periodic overview refreshes.
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def artifact(product):
    path = apk_path(product)
    if path.suffix.lower() != ".apk" or not path.is_file():
        return None
    try:
        stat = path.stat()
        sha = checksum(path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    except OSError:
        return None
    version = None
    variant = None
    try:
        metadata = json.loads(
            path.with_name("output-metadata.json").read_text(encoding="utf-8")
        )
        for item in metadata["elements"]:
            if item["outputFile"] == path.name:
                version = item["versionName"]
                variant = metadata.get("variantName")
    except (OSError, KeyError, ValueError, TypeError):
        pass
    return {
        "sha": sha,
        "size": stat.st_size,
        "version": version,
        "variant": variant,
    }


def management_routes(platform, traffic, cloud, lan):
    bearer = Depends(HTTPBearer(auto_error=False, scheme_name="TeamBearer"))
    customer = Depends(HTTPBearer(auto_error=False, scheme_name="CustomerBearer"))

    def team(response: Response, credentials=bearer):
        if not credentials or digest(credentials.credentials) != platform.admin:
            raise HTTPException(401, "請輸入正確的網站管理金鑰。")
        response.headers["Cache-Control"] = "no-store"

    router = APIRouter(tags=["平台管理"])
    admin = APIRouter(prefix="/api/admin", dependencies=[Depends(team)])

    def releases():
        with platform.connect() as db:
            return {r["product"]: dict(r) for r in db.execute("SELECT * FROM releases")}

    @admin.get("/check")
    def check():
        with platform.connect() as db:
            return {"ok": db.execute("SELECT 1").fetchone()[0] == 1}

    @admin.get("/overview")
    def overview():
        customers = platform.customers()
        with platform.connect() as db:
            events = [
                dict(r)
                for r in db.execute("SELECT * FROM events ORDER BY id DESC LIMIT 100")
            ]
        return {
            "customers": customers,
            "events": events,
            "traffic": traffic.read(platform.path.parent),
            "environment": "雲端" if cloud else "區域網路" if lan else "本機",
            "releases": releases(),
            "artifacts": {k: artifact(k) for k in ("collector", "maintenance")},
        }

    @admin.post("/customers", status_code=201)
    def create(item: Customer):
        try:
            return platform.update(item)
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "組織名稱或註冊碼重複。") from exc

    @admin.put("/customers/{tenant_id}")
    def update(tenant_id: str, item: Customer):
        try:
            return platform.update(item, tenant_id)
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "組織名稱或註冊碼重複。") from exc

    @admin.put("/releases/{product}")
    def publish(product: Product, item: Release):
        if product != "model":
            info = artifact(product)
            if (
                not info
                or item.sha != info["sha"]
                or (info["version"] and item.version != info["version"])
            ):
                raise HTTPException(409, "安裝檔或版本不符，請重新整理。")
        with platform.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO releases VALUES(?,?,?,?,?)",
                (
                    product,
                    item.version,
                    item.sha if product != "model" else "",
                    item.notes,
                    time.time(),
                ),
            )
            record(db, "發布版本資訊", PRODUCTS[product] + " " + item.version)
        return {"ok": True}

    @admin.delete("/releases/{product}")
    def withdraw(product: Product):
        with platform.connect() as db:
            if not db.execute(
                "DELETE FROM releases WHERE product=?", (product,)
            ).rowcount:
                raise HTTPException(404, "目前沒有已發布的版本。")
            record(db, "撤下版本資訊", PRODUCTS[product])
        return {"ok": True}

    def download(product):
        if product == "model" or not artifact(product):
            raise HTTPException(404, "尚未建置 APK。")
        return FileResponse(
            apk_path(product),
            media_type="application/vnd.android.package-archive",
            filename="WiFiSense.apk" if product == "collector" else "WiFiSense-Ops.apk",
            headers={"Cache-Control": "no-store"},
        )

    @router.get(
        "/downloads/WiFiSense.apk",
        dependencies=[Depends(team)],
        include_in_schema=False,
    )
    def original_download():
        return download("collector")

    @admin.get("/apk/{product}")
    def preview(product: Product):
        return download(product)

    def published(product):
        item = releases().get(product)
        if not item or (
            product != "model" and item["sha"] != (artifact(product) or {}).get("sha")
        ):
            raise HTTPException(404, "尚無可用版本。")
        return item

    def allow(product: Product, response: Response, credentials=customer):
        identity = platform.identify(credentials.credentials) if credentials else None
        if not identity or identity[1] != (
            "phone" if product == "collector" else "ops"
        ):
            raise HTTPException(401, "請使用對應的 App 金鑰。")
        response.headers["Cache-Control"] = "no-store"

    app_access = Depends(allow)

    @router.get("/api/updates/{product}")
    def version(product: Product, access=app_access):
        return published(product)

    @router.get("/api/updates/{product}/apk")
    def install(product: Product, access=app_access):
        published(product)
        return download(product)

    router.include_router(admin)
    return router
