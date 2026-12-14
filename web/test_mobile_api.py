"""Contract checks for the Android collector and the separate replay data."""

import time

import pytest
from fastapi.testclient import TestClient
from serve import build_snapshot, make_app

TOKEN = "test-mobile-bearer-not-for-lan"
MOBILE_AUTH = {"Authorization": f"Bearer {TOKEN}"}
OPS_AUTH = {"Authorization": "Bearer ops-test"}
REPLAY_AUTH = {"Authorization": "Bearer agent-dev"}


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory):
    path = tmp_path_factory.mktemp("mobile-replay")
    build_snapshot.build(path)
    return path


def sample(room_id, **overrides):
    result = {
        "id": "phone-sample-1",
        "timestamp": int(time.time()) - 30,
        "room_id": room_id,
        "device_id": "phone-test-1",
        "method": "http",
        "rssi": -66,
        "latency_ms": 32.5,
        "loss_pct": 20,
        "frequency": 5180,
        "ap_hash": "ignored-test-hash",
    }
    return result | overrides


def post(client, *rows, headers=MOBILE_AUTH):
    return client.post(
        "/api/ingest",
        headers=headers,
        json={
            "collector_type": "android",
            "measurements": list(rows),
        },
    )


def test_android_upload_is_idempotent_and_survives_restart(snapshot, tmp_path):
    db = tmp_path / "measurements.sqlite3"
    with TestClient(
        make_app(snapshot, mobile_token=TOKEN, ops_token="ops-test", mobile_db=db)
    ) as client:
        rooms = client.get("/api/rooms", headers=MOBILE_AUTH).json()
        room = rooms[0]
        assert {"id", "name", "floor"} <= room.keys()
        assert client.get("/api/ping", headers=MOBILE_AUTH).json()["ok"]
        latest = f"/api/rooms/{room['id']}/latest"
        assert client.get(latest, headers=OPS_AUTH).json()["measurement"] is None

        assert client.get(latest, headers=MOBILE_AUTH).status_code == 401
        first = sample(room["id"])
        assert post(client, first).status_code == 201
        assert post(client, first).json() == {"inserted": 0, "duplicates": 1}
        earlier = sample(
            room["id"], id="earlier-offline-sample", timestamp=first["timestamp"] - 10
        )
        assert post(client, earlier).json()["inserted"] == 1

    with TestClient(
        make_app(snapshot, mobile_token=TOKEN, ops_token="ops-test", mobile_db=db)
    ) as restarted:
        response = restarted.get(latest, headers=OPS_AUTH).json()
        assert response["n_samples"] == 2
        assert response["measurement"]["timestamp"] == first["timestamp"]
        assert response["measurement"]["loss_pct"] == 20
        assert response["measurement"]["method"] == "http"
        assert "ap_hash" not in response["measurement"]
        assert "device_id" not in response["measurement"]


def test_mobile_data_is_separate_and_invalid_batches_write_nothing(snapshot, tmp_path):
    with TestClient(
        make_app(
            snapshot,
            mobile_token=TOKEN,
            ops_token="ops-test",
            mobile_db=tmp_path / "mobile.db",
        )
    ) as client:
        room = client.get("/api/rooms", headers=MOBILE_AUTH).json()[0]["id"]
        latest = f"/api/rooms/{room}/latest"
        demo = f"/v1/zones/{room}/status"
        before = client.get(demo, headers=REPLAY_AUTH).json()
        assert client.get(latest, headers=REPLAY_AUTH).status_code == 401
        assert client.get(demo, headers=MOBILE_AUTH).status_code == 401
        assert post(client, sample(room), headers={}).status_code == 401
        assert post(client, sample(room), sample("unknown-room")).status_code == 422
        assert post(client, sample(room, loss_pct=101)).status_code == 422
        assert client.get(latest, headers=OPS_AUTH).json()["n_samples"] == 0

        assert post(client, sample(room)).status_code == 201
        assert client.get(demo, headers=REPLAY_AUTH).json() == before
        assert client.get("/mobile_api.py").status_code == 404


def test_existing_app_can_run_optional_probes(snapshot, tmp_path):
    with TestClient(
        make_app(
            snapshot,
            mobile_token=TOKEN,
            ops_token="ops-test",
            mobile_db=tmp_path / "mobile.db",
        )
    ) as client:
        download = client.get("/api/probe/download", headers=MOBILE_AUTH)
        assert download.headers["content-type"] == "application/octet-stream"
        assert len(download.content) == 1_048_576
        path = "/api/probe/upload"
        assert client.post(
            path, headers=MOBILE_AUTH, content=b"0" * 262_144
        ).json() == {"bytes": 262_144}
        assert (
            client.post(path, headers=MOBILE_AUTH, content=b"0" * 262_145).status_code
            == 413
        )
