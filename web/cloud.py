"""Single-process entry point for a TLS-terminating platform with a persistent disk."""

import hmac
import os
import re
from pathlib import Path

from fastapi import HTTPException, concurrency
from fastapi.responses import JSONResponse
from serve import DEFAULT_SNAPSHOT, make_app
from server import DEV_TOKEN
from starlette.datastructures import Headers, MutableHeaders
from workspace.management import ApiMonitor


class CloudAccess:
    """Authenticate before parsing request bodies or entering the replay audit log."""

    def __init__(self, app, admin, platform):
        self.app = app
        self.admin = "Bearer " + admin
        self.platform = platform

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        path = scope["path"]
        auth = headers.get("authorization", "").encode()
        admin = hmac.compare_digest(auth, self.admin.encode())

        async def reject(status, message):
            return await JSONResponse(
                {"message": message},
                status_code=status,
                headers={"Cache-Control": "no-store"},
            )(scope, receive, send)

        if path.startswith(("/v1/", "/downloads/")):
            if not admin:
                return await reject(401, "請輸入網站管理金鑰。")
            if path.startswith("/v1/"):
                # The original simulator expects its own development credential.
                # Never forward the real administrator credential to its audit log.
                scope = dict(scope, headers=list(scope["headers"]))
                MutableHeaders(scope=scope)["authorization"] = "Bearer " + DEV_TOKEN
        elif path.startswith("/api/") and path != "/api/bootstrap" and not admin:
            try:
                key = headers.get("authorization", "")
                if not key.startswith(
                    "Bearer "
                ) or not await concurrency.run_in_threadpool(
                    self.platform.identify, key[7:]
                ):
                    return await reject(401, "需要有效的連線金鑰。")
            except HTTPException as exc:
                return await reject(exc.status_code, exc.detail)
        if scope["method"] in ("POST", "PUT", "PATCH"):
            limit = 6_000_000 if path == "/api/import" and not admin else 1_048_576
            length = headers.get("content-length", "")
            if not length.isascii() or not length.isdigit() or len(length) > 10:
                return await reject(411, "請提供內容長度。")
            if int(length) > limit:
                return await reject(413, "請求內容過大。")

        async def respond(message):
            if message["type"] == "http.response.start":
                output = MutableHeaders(scope=message)
                output["X-Content-Type-Options"] = "nosniff"
                output["X-Frame-Options"] = "DENY"
                output["Referrer-Policy"] = "no-referrer"
                output["Strict-Transport-Security"] = "max-age=31536000"
                if path.startswith(("/api/", "/v1/", "/downloads/")):
                    output["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, respond)


def cloud_app(directory: Path, admin: str, mobile: str, snapshot=DEFAULT_SNAPSHOT):
    ops = os.environ.get("WIFI_SENSE_OPS_TOKEN")
    if ops is not None and not re.fullmatch(r"[a-zA-Z0-9_-]{32,128}", ops):
        raise ValueError("Invalid WIFI_SENSE_OPS_TOKEN.")
    if admin == mobile or not all(
        re.fullmatch(r"[a-zA-Z0-9_-]{32,128}", k) for k in (admin, mobile)
    ):
        raise ValueError(
            "Configure two distinct random URL-safe tokens of 32-128 characters."
        )
    app = make_app(
        snapshot,
        mobile_db=directory / "mobile.sqlite3",
        dashboard_token=admin,
        mobile_token=mobile,
        cloud=True,
        ops_token=ops,
    )
    app.add_middleware(CloudAccess, admin=admin, platform=app.state.platform)
    app.add_middleware(ApiMonitor, traffic=app.state.traffic)
    return app


def storage():
    # Fail closed on missing mounts so no uploads vanish after a redeploy.
    location = os.getenv("RAILWAY_VOLUME_MOUNT_PATH") or os.getenv("WIFI_SENSE_VOLUME")
    if (
        not location
        or not Path(location).is_absolute()
        or Path(location).resolve() == Path("/")
        or not Path(location).is_dir()
        or not (
            os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.ismount(location)
        )
    ):
        raise RuntimeError("Mount a persistent data volume before starting WiFi-Sense.")
    directory = Path(location) / "wifi-sense"
    directory.mkdir(mode=0o700, exist_ok=True)
    if hasattr(os, "getuid") and os.getuid() == 0:
        os.chown(directory, 10001, 10001)
        os.setgroups([])
        os.setgid(10001)
        os.setuid(10001)
    return directory


if __name__ == "__main__":
    import uvicorn

    app = cloud_app(
        storage(),
        os.environ["WIFI_SENSE_DASHBOARD_TOKEN"],
        os.environ["WIFI_SENSE_MOBILE_TOKEN"],
    )
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8080")),
        proxy_headers=False,
        access_log=False,
        limit_concurrency=24,
    )
