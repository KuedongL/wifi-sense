# -*- coding: utf-8 -*-
"""在本機啟動 WiFi-Sense 網頁＋數位分身 API（同一個伺服器、同一個網址）。

網頁放在 web/，API 直接沿用老師的參考實作 src/dt-api，不修改它的程式：
這支只是把 web/ 掛到同一個 FastAPI 應用的根目錄。網頁和 API 同源，瀏覽器不會擋跨網域請求。
之後若學校提供網域，用 --host 0.0.0.0 啟動，再由學校的反向代理指過來即可。

用法（在專案根目錄）：
    pip install -r src/dt-api/requirements.txt
    python web/serve.py
然後打開 http://127.0.0.1:8000/ （API 說明頁：/docs）

注入故障（混沌測試）：
    python web/serve.py --seed 1 --task D4 --rep 0 --fault-rate 0.5
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = Path(__file__).resolve().parent
API_DIR = ROOT / "src" / "dt-api"
sys.path.insert(0, str(API_DIR))

from fastapi.staticfiles import StaticFiles  # noqa: E402

import build_snapshot  # noqa: E402
import chaos as chaoslib  # noqa: E402
from engine import ReplayEngine  # noqa: E402
from server import create_app  # noqa: E402
from store import Store  # noqa: E402

DEFAULT_SNAPSHOT = API_DIR / "snapshots" / "synthetic_v1"
DEFAULT_T0 = "2027-09-08T10:30:00Z"


def make_app(snapshot: Path = DEFAULT_SNAPSHOT, t0: str = DEFAULT_T0, db: str = ":memory:",
             plan: chaoslib.FaultPlan | None = None):
    if not (snapshot / "samples.csv").exists():
        print(f"找不到快照，先產生合成資料：{snapshot}")
        build_snapshot.build(snapshot)
    app = create_app(ReplayEngine(snapshot, t0), Store(db), plan or chaoslib.FaultPlan())
    # 放在所有 API 路由之後：只有沒對到 API 的網址才會由網頁接手
    app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
    return app


def main() -> None:
    import uvicorn
    ap = argparse.ArgumentParser(description="WiFi-Sense 網頁與數位分身 API")
    ap.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    ap.add_argument("--t0", default=DEFAULT_T0)
    ap.add_argument("--db", default=":memory:", help="資料庫檔；預設放記憶體，關掉就清空")
    ap.add_argument("--host", default="127.0.0.1", help="只給自己用 127.0.0.1；要給別人連用 0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--task", default="none")
    ap.add_argument("--rep", type=int, default=0)
    ap.add_argument("--fault-rate", type=float, default=0.0)
    ap.add_argument("--faults", default=",".join(chaoslib.FAULTS))
    a = ap.parse_args()
    plan = chaoslib.FaultPlan(a.seed, a.task, a.rep, a.fault_rate, tuple(a.faults.split(",")))
    app = make_app(a.snapshot, a.t0, a.db, plan)
    print(f"網頁：http://{a.host}:{a.port}/    API 說明：http://{a.host}:{a.port}/docs")
    uvicorn.run(app, host=a.host, port=a.port)


if __name__ == "__main__":
    main()
