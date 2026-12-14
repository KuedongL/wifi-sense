"""Integration checks for the dashboard, collector, and separate replay console."""

import socket
import sqlite3
import sys
import time
from contextlib import closing

import pytest
import serve
from fastapi.testclient import TestClient
from serve import build_snapshot, make_app
from workspace.core import Workspace
from workspace.research import Research

ADMIN = {"Authorization": "Bearer test-admin"}
OPS = {"Authorization": "Bearer test-ops"}
PHONE = {"Authorization": "Bearer test-phone"}


@pytest.fixture(scope="module")
def replay(tmp_path_factory):
    snapshot = tmp_path_factory.mktemp("dashboard")
    build_snapshot.build(snapshot)
    return snapshot


@pytest.fixture
def app(replay, tmp_path):
    return make_app(
        replay,
        mobile_db=tmp_path / "db.sqlite3",
        mobile_token="test-phone",
        dashboard_token="test-admin",
        ops_token="test-ops",
    )


def sample(room, **kw):
    return {
        "id": "phone-1",
        "room_id": room,
        "device_id": "test",
        "method": "http",
        "timestamp": int(time.time()) - 60,
        "rssi": -90,
        "latency_ms": 160,
        "loss_pct": 20,
        "ap_hash": "hashed",
    } | kw


def test_second_launcher_reopens_dashboard_without_new_credentials(monkeypatch, capsys):
    opened = []
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        monkeypatch.setattr(sys, "argv", ["serve.py", "--open", "--port", str(port)])
        monkeypatch.setattr(serve, "running_dashboard", lambda p: p == port)
        monkeypatch.setattr(serve.webbrowser, "open", opened.append)
        serve.main()
    assert len(opened) == 1 and opened[0].startswith(f"http://127.0.0.1:{port}/")
    assert "網站管理金鑰" not in capsys.readouterr().out


def test_dashboard_access(app):
    with TestClient(
        app, base_url="http://127.0.0.1:8081", client=("127.0.0.1", 5001)
    ) as c:
        assert c.get("/api/bootstrap").json()["token"] == "test-admin"
        assert not c.get("/api/bootstrap", headers={"Host": "example.org"}).json()[
            "token"
        ]
        assert not c.get(
            "/api/bootstrap", headers={"Origin": "https://example.org"}
        ).json()["token"]
        html = c.get("/").text
        assert "平台總覽" in html
        assert 'id="startup"' in html
        assert "/dashboard/app.js?v=" in html and "/dashboard/styles.css?v=" in html
        assert "通知使用者" in c.get("/console").text
        for name in ("styles.css", "app.js"):
            assert c.get("/dashboard/" + name).status_code == 200
        assert c.get("/workspace/core.py").status_code == 404
        assert c.get("/api/connection", headers=ADMIN).status_code == 404
        assert c.get("/dashboard/areas.js").status_code == 404
        assert "手機實測" not in c.get("/console").text
        assert "test-phone" not in c.get("/api/admin/overview", headers=ADMIN).text
        assert c.get("/api/snapshot", headers=PHONE).status_code == 401
        assert c.post("/api/rooms", headers=PHONE, json={}).status_code == 401
        assert c.get("/openapi.json").status_code == 200
    with TestClient(
        app, base_url="http://localhost", client=("192.168.2.10", 5001)
    ) as remote:
        assert not remote.get(
            "/api/bootstrap", headers={"X-Forwarded-For": "127.0.0.1"}
        ).json()["token"]


def test_shared_areas_measurements_and_alerts(app):
    with TestClient(app, headers=OPS) as c:
        room = c.post("/api/rooms", json={"name": "試測區", "floor": "2F"}).json()["id"]
        assert room in [r["id"] for r in c.get("/api/rooms", headers=PHONE).json()]
        data = {"measurements": [sample(room)]}
        assert c.post("/api/ingest", headers=PHONE, json=data).status_code == 201
        snap = c.get("/api/snapshot").json()
        assert (
            snap["total"] == 1 and snap["rooms"][-1]["latest"]["collector"] == "android"
        )
        assert (
            c.get("/api/history", params={"room": room}).json()["rows"][0]["ap_hash"]
            == "hashed"
        )
        assert (
            c.post("/api/alerts/ack", json={"id": snap["alerts"][0]["id"]}).status_code
            == 200
        )
        good = sample(
            room,
            id="a",
            device_id="anchor",
            timestamp=time.time() - 2,
            rssi=-45,
            latency_ms=8,
            loss_pct=0,
        )
        assert (
            c.post(
                "/api/anchor/ingest", headers=PHONE, json={"measurements": [good]}
            ).status_code
            == 201
        )
        alert = c.get("/api/snapshot").json()["alerts"][0]
        assert alert["acknowledged"] and alert["resolved"]
        assert c.get(f"/api/rooms/{room}/latest", headers=OPS).json()["n_samples"] == 1
        field = c.get("/api/project").json()["field"]
        assert field["anchor_seen"] and field["android_seen"]
        assert c.post("/api/rooms/archive", json={"id": room}).status_code == 200
        assert room not in [r["id"] for r in c.get("/api/rooms", headers=PHONE).json()]
        assert c.get("/api/rooms/archived").json()[0]["id"] == room
        assert c.post("/api/ingest", headers=PHONE, json=data).status_code == 422
        assert c.post("/api/rooms/restore", json={"id": room}).status_code == 200
        assert c.get("/api/measurements", params={"room": room}).json()["total"] == 2


def test_csv_report_and_demo_isolation(app):
    with TestClient(app, headers=OPS) as c:
        room = c.get("/api/rooms").json()[0]["id"]
        assert c.post("/api/demo", json={"room_id": room}).json()["inserted"] == 480
        csv = c.get("/api/export?source=demo").content.decode("utf-8-sig")
        assert c.post("/api/import", json={"csv": csv}).status_code == 400
        assert c.get("/api/snapshot").json()["total"] == 0
        assert (
            c.post("/api/import", json={"source": "demo", "csv": csv}).json()[
                "duplicates"
            ]
            == 480
        )
        line = f"{int(time.time() - 10)},{room},csv-device,-72,25,0"
        csv = "timestamp,room_id,device_id,rssi,latency_ms,loss_pct\n" + line
        assert c.post("/api/import", json={"csv": csv + "\ninvalid"}).status_code == 400
        assert c.post("/api/import", json={"csv": csv}).json()["inserted"] == 1
        assert c.get("/api/measurements").json()["total"] == 1
        assert c.get(f"/api/rooms/{room}/latest", headers=OPS).json()["n_samples"] == 0
        assert (
            len(c.get("/api/measurements?source=demo&offset=450").json()["rows"]) == 30
        )
        assert c.post("/api/project", json={"site_name": "研究場域"}).status_code == 200
        assert "研究場域" in c.get("/api/report").text
        assert c.get("/api/validation").json()["validated"] == 0
        assert c.post("/api/train", json={"horizon": 7}).status_code == 422


def test_previous_phone_table_migrates_once(tmp_path):
    path = tmp_path / "mobile.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE phone_measurements(id,timestamp,received_at,room_id,device_id,method,rssi,latency_ms,loss_pct,frequency,download_mbps,upload_mbps)"
        )
        db.execute(
            "INSERT INTO phone_measurements VALUES('abc',1800000000,1800000001,'old','phone','http',-81,140,20,5180,NULL,NULL)"
        )
    for _ in range(2):
        store = Workspace(path, [])
        assert store.records()["total"] == 1
        assert store.records()["rows"][0]["received_at"] == 1800000001
        assert len(store.snapshot("real")["alerts"]) == 1


def test_training_and_forward_validation(tmp_path, monkeypatch):
    path = tmp_path / "forecast.sqlite3"
    store = Workspace(path, [{"zone": "r", "name": "R"}])
    research = Research(store)
    store.generate_demo("r")
    for horizon in [5, 10, 15]:
        metrics = store.train("demo", horizon)
        assert metrics["train_target_end"] < metrics["test_start"]
        assert (
            store.snapshot("demo", horizon)["rooms"][0]["forecast"]["state"] == "ready"
        )
    research.capture_forward("demo")
    research.capture_forward("demo")
    assert research.validation("demo")["pending"] == 1
    assert research.validation("real")["pending"] == 0
    assert (
        Workspace(path, []).snapshot("demo")["rooms"][0]["forecast"]["state"] == "ready"
    )
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 400)
    research.evaluate_forward()
    assert research.validation("demo")["missing"] == 1
    store.generate_demo("r")
    research.evaluate_forward()
    assert research.validation("demo")["validated"] == 1
