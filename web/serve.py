"""在本機啟動 WiFi-Sense 網頁＋數位分身 API（同一個伺服器、同一個網址）。

同一個 FastAPI 應用提供網頁、老師的重播 API，以及獨立的手機量測 API。

用法（在專案根目錄）：
    pip install -r web/requirements.txt
    python web/serve.py
然後打開 http://127.0.0.1:8000/ （API 說明頁：/docs）

注入故障（混沌測試）：
    python web/serve.py --seed 1 --task D4 --rep 0 --fault-rate 0.5
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import sys
import webbrowser
from http.client import HTTPConnection
from http.client import HTTPException as HTTPClientError
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = Path(__file__).resolve().parent
API_DIR = ROOT / "src" / "dt-api"
sys.path.insert(0, str(API_DIR))

import build_snapshot
import chaos as chaoslib
from engine import ReplayEngine
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from mobile_api import mobile_routes
from server import create_app
from store import Store
from workspace.api import bootstrap, operations_routes
from workspace.management import ApiMonitor, Traffic, management_routes
from workspace.tenants import Platform

DEFAULT_SNAPSHOT = API_DIR / "snapshots" / "synthetic_v1"
DEFAULT_T0 = "2027-09-08T10:30:00Z"
DEFAULT_MOBILE_DB = ROOT / "data" / "mobile.sqlite3"


def make_app(
    snapshot: Path = DEFAULT_SNAPSHOT,
    t0: str = DEFAULT_T0,
    db: str = ":memory:",
    plan: chaoslib.FaultPlan | None = None,
    *,
    mobile_token: str | None = None,
    mobile_db: Path = DEFAULT_MOBILE_DB,
    dashboard_token: str | None = None,
    ops_token: str | None = None,
    lan: bool = False,
    cloud: bool = False,
):
    if cloud and (
        not mobile_token or not dashboard_token or mobile_token == dashboard_token
    ):
        raise ValueError("雲端版需要兩組不同的金鑰。")
    if not (snapshot / "samples.csv").exists():
        print(f"找不到快照，先產生合成資料：{snapshot}")
        build_snapshot.build(snapshot)
    engine = ReplayEngine(snapshot, t0)
    app = create_app(engine, Store(db), plan or chaoslib.FaultPlan())
    if mobile_token is not None:
        dashboard_token = dashboard_token or secrets.token_urlsafe(24)
        platform = Platform(
            mobile_db.resolve(), engine.zones, dashboard_token, mobile_token, ops_token
        )
        app.title = "WiFi-Sense"
        app.description = (
            "管理網站使用 TeamBearer。App 1 與 App 2 使用所屬組織的 CustomerBearer，"
            "各自具備量測或維運權限。/v1 僅提供合成資料重播。"
        )
        app.state.platform = platform
        app.state.traffic = Traffic()
        if not cloud:
            app.add_middleware(ApiMonitor, traffic=app.state.traffic)
        app.include_router(mobile_routes(platform))
        app.include_router(operations_routes(platform))
        app.include_router(management_routes(platform, app.state.traffic, cloud, lan))

        @app.get("/api/bootstrap", include_in_schema=False)
        def session(request: Request):
            if cloud:
                return JSONResponse(
                    {"token": None, "local": False, "cloud": True},
                    headers={"Cache-Control": "no-store"},
                )
            return bootstrap(request, dashboard_token)

        @app.exception_handler(ValueError)
        async def validation_error(request: Request, exc: ValueError):
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.get("/health", include_in_schema=False)
    def health():
        return {"ok": True, "product": "WiFi-Sense"}

    @app.get("/dashboard/{asset}", include_in_schema=False)
    def asset_file(asset: str):
        if asset not in ("styles.css", "app.js", "icon.svg"):
            raise HTTPException(404)
        return FileResponse(
            WEB / "admin" / asset, headers={"Cache-Control": "no-cache"}
        )

    @app.api_route("/console", methods=["GET", "HEAD"], include_in_schema=False)
    def console():
        if cloud:
            from fastapi.responses import HTMLResponse

            html = (WEB / "index.html").read_text(encoding="utf-8")
            html = html.replace(
                'value="agent-dev"', 'type="password" placeholder="網站管理金鑰"'
            )
            return HTMLResponse(html, headers={"Cache-Control": "no-store"})
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    @app.api_route("/index.html", methods=["GET", "HEAD"], include_in_schema=False)
    def index():
        if mobile_token is None:
            return console()
        return FileResponse(
            WEB / "admin/index.html",
            headers={
                "Cache-Control": "no-cache",
                "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'",
            },
        )

    @app.api_route("/styles.css", methods=["GET", "HEAD"], include_in_schema=False)
    def styles():
        return FileResponse(WEB / "styles.css", headers={"Cache-Control": "no-cache"})

    return app


def running_dashboard(port: int) -> bool:
    """Only reuse a local port if it is the current WiFi-Sense dashboard."""
    client = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        client.request("GET", "/health")
        result = client.getresponse()
        if result.status != 200 or json.loads(result.read(512)) != {
            "ok": True,
            "product": "WiFi-Sense",
        }:
            return False
        client.request("GET", "/")
        result = client.getresponse()
        return result.status == 200 and b'id="shell"' in result.read(16384)
    except (OSError, HTTPClientError, ValueError):
        return False
    finally:
        client.close()


def main() -> None:
    import uvicorn

    ap = argparse.ArgumentParser(description="WiFi-Sense 網頁與數位分身 API")
    ap.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    ap.add_argument("--t0", default=DEFAULT_T0)
    ap.add_argument(
        "--db", default=":memory:", help="資料庫檔；預設放記憶體，關掉就清空"
    )
    ap.add_argument(
        "--mobile-db",
        type=Path,
        default=DEFAULT_MOBILE_DB,
        help="手機量測 SQLite 資料庫",
    )
    ap.add_argument(
        "--host", default="127.0.0.1", help="只給自己用 127.0.0.1；要給別人連用 0.0.0.0"
    )
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--open", action="store_true", help="啟動成功後自動開啟網站")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--task", default="none")
    ap.add_argument("--rep", type=int, default=0)
    ap.add_argument("--fault-rate", type=float, default=0.0)
    ap.add_argument("--faults", default=",".join(chaoslib.FAULTS))
    a = ap.parse_args()
    # Reserve the port before initializing storage or printing new credentials.
    # On Windows, avoid overlapping wildcard and loopback listeners.
    listener = socket.socket(socket.AF_INET6 if ":" in a.host else socket.AF_INET)
    if os.name == "nt":
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind((a.host, a.port))
    except OSError as exc:
        listener.close()
        if (
            a.open
            and a.host in ("127.0.0.1", "0.0.0.0", "localhost")
            and running_dashboard(a.port)
        ):
            print("WiFi-Sense 已啟動，沿用現有服務與連線模式，不會產生新金鑰。")
            webbrowser.open(f"http://127.0.0.1:{a.port}/?view=platform-2")
            return
        ap.error(f"無法使用連接埠 {a.port}，請確認是否已有其他服務在執行。{exc}")
    a.port = listener.getsockname()[1]
    plan = chaoslib.FaultPlan(
        a.seed, a.task, a.rep, a.fault_rate, tuple(a.faults.split(","))
    )
    token = os.environ.get("WIFI_SENSE_MOBILE_TOKEN") or secrets.token_urlsafe(24)
    if len(token) < 16 or not token.isascii() or any(char.isspace() for char in token):
        ap.error("WIFI_SENSE_MOBILE_TOKEN 須為至少 16 個不含空白的 ASCII 字元。")
    dashboard_token = secrets.token_urlsafe(24)
    ops_token = os.environ.get("WIFI_SENSE_OPS_TOKEN")
    if ops_token and (
        len(ops_token) < 16
        or not ops_token.isascii()
        or any(c.isspace() for c in ops_token)
    ):
        ap.error("WIFI_SENSE_OPS_TOKEN 須為至少 16 個不含空白的 ASCII 字元。")
    app = make_app(
        a.snapshot,
        a.t0,
        a.db,
        plan,
        mobile_token=token,
        mobile_db=a.mobile_db,
        dashboard_token=dashboard_token,
        ops_token=ops_token,
        lan=a.host == "0.0.0.0",
    )
    local_host = "127.0.0.1" if a.host == "0.0.0.0" else a.host
    print(
        f"網頁：http://{local_host}:{a.port}/    API 說明：http://{local_host}:{a.port}/docs"
    )
    if a.host == "0.0.0.0":
        print(f"手機 App 的伺服器網址：http://<這台電腦的區網 IPv4>:{a.port}")
    print(f"網站管理金鑰（本機自動登入）：{dashboard_token}")
    print(f"既有工作區量測金鑰（限 App 1）：{token}", flush=True)
    server = uvicorn.Server(
        uvicorn.Config(
            app, host=a.host, port=a.port, proxy_headers=False, access_log=False
        )
    )
    if a.open:
        import threading
        import time

        def open_when_ready():
            while not server.started and not server.should_exit:
                time.sleep(0.1)
            if server.started:
                webbrowser.open(f"http://{local_host}:{a.port}/?view=platform-2")

        threading.Thread(target=open_when_ready, daemon=True).start()
    with listener:
        server.run(sockets=[listener])


if __name__ == "__main__":
    main()
