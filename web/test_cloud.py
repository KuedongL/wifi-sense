"""Check the deployed entry point with temporary storage, never the user's database."""

import time

import pytest
from cloud import cloud_app, storage
from fastapi.testclient import TestClient
from serve import build_snapshot

ADMIN = "A" * 42
MOBILE = "B" * 42
ADMIN_HEADERS = {"Authorization": "Bearer " + ADMIN}
PHONE_HEADERS = {"Authorization": "Bearer " + MOBILE}


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory):
    path = tmp_path_factory.mktemp("cloud-snapshot")
    build_snapshot.build(path)
    return path


def test_no_implicit_login_or_public_replay(tmp_path, snapshot, monkeypatch):
    apk = tmp_path / "test.apk"
    apk.write_bytes(b"test apk")
    monkeypatch.setenv("WIFI_SENSE_APK", str(apk))
    with TestClient(
        cloud_app(tmp_path, ADMIN, MOBILE, snapshot),
        base_url="https://localhost",
        client=("127.0.0.1", 4201),
    ) as c:
        assert c.get("/health").json()["ok"]
        assert c.get("/api/bootstrap").json() == {
            "cloud": True,
            "token": None,
            "local": False,
        }
        for path in ["/", "/console", "/api/bootstrap", "/openapi.json"]:
            response = c.get(path)
            assert ADMIN not in response.text and MOBILE not in response.text
        assert "agent-dev" not in c.get("/console").text
        for headers in [{}, {"Authorization": "Bearer agent-dev"}, PHONE_HEADERS]:
            for path in [
                "/api/admin/overview",
                "/api/snapshot",
                "/v1/zones",
                "/downloads/WiFiSense.apk",
            ]:
                assert c.get(path, headers=headers).status_code == 401
        assert (
            c.get("/downloads/WiFiSense.apk", headers=ADMIN_HEADERS).content
            == b"test apk"
        )
        assert c.get("/v1/zones", headers=ADMIN_HEADERS).status_code == 200
        connection = c.get("/api/admin/overview", headers=ADMIN_HEADERS)
        assert (
            connection.json()["environment"] == "雲端" and MOBILE not in connection.text
        )
        assert connection.headers["cache-control"] == "no-store"
        assert (
            c.post(
                "/api/ingest", headers=PHONE_HEADERS, content=b"x" * 1_048_577
            ).status_code
            == 413
        )


def test_collector_persists_on_restart(tmp_path, snapshot):
    with TestClient(cloud_app(tmp_path, ADMIN, MOBILE, snapshot)) as c:
        room = c.get("/api/rooms", headers=PHONE_HEADERS).json()[0]["id"]
        data = {
            "measurements": [
                {
                    "id": "m1",
                    "timestamp": int(time.time()) - 2,
                    "device_id": "t",
                    "room_id": room,
                    "method": "http",
                    "rssi": -75,
                    "latency_ms": 15,
                    "loss_pct": 0,
                }
            ]
        }
        assert (
            c.post("/api/ingest", headers=PHONE_HEADERS, json=data).json()["inserted"]
            == 1
        )
    with TestClient(cloud_app(tmp_path, ADMIN, MOBILE, snapshot)) as c:
        assert c.get("/api/snapshot", headers=ADMIN_HEADERS).status_code == 401
        assert (
            c.get("/api/admin/overview", headers=ADMIN_HEADERS).json()["customers"][0][
                "devices"
            ]
            == 1
        )
        assert (
            c.post("/api/ingest", headers=PHONE_HEADERS, json=data).json()["duplicates"]
            == 1
        )


def test_storage_and_keys_required(tmp_path, monkeypatch):
    monkeypatch.delenv("RAILWAY_VOLUME_MOUNT_PATH", raising=False)
    monkeypatch.delenv("WIFI_SENSE_VOLUME", raising=False)
    with pytest.raises(RuntimeError):
        storage()
    for invalid in ["", ADMIN, "agent-dev", "contains spaces" * 4]:
        with pytest.raises(ValueError):
            cloud_app(tmp_path, ADMIN, invalid)
