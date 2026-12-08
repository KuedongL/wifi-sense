# -*- coding: utf-8 -*-
"""由程式產生 openapi.yaml。yaml 不手改；test_api.py 會檢查兩者一致。"""

from pathlib import Path

import yaml
from fastapi import FastAPI

HERE = Path(__file__).parent


def spec(app: FastAPI) -> dict:
    return app.openapi()


def dump(document: dict) -> str:
    return yaml.safe_dump(document, allow_unicode=True, sort_keys=False)


if __name__ == "__main__":
    import sys
    import tempfile

    import build_snapshot
    from engine import ReplayEngine
    from server import create_app

    with tempfile.TemporaryDirectory() as d:
        build_snapshot.build(Path(d), days=1 if len(sys.argv) < 2 else int(sys.argv[1]))
        engine = ReplayEngine(d, "2027-09-01T10:30:00Z")
        (HERE / "openapi.yaml").write_text(dump(spec(create_app(engine))), encoding="utf-8")
    print("openapi.yaml 已更新")
