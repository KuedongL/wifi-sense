"""End-to-end role boundaries for the team and two unrelated organizations."""

import time

import pytest
from cloud import cloud_app
from fastapi.testclient import TestClient
from serve import build_snapshot, make_app
from workspace.tenants import digest

ADMIN = "A" * 40
PHONE = "B" * 40


def auth(key):
    return {"Authorization": "Bearer " + key}


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory):
    path = tmp_path_factory.mktemp("tenants")
    build_snapshot.build(path)
    return path


def register(c, name, phone, ops):
    item = {
        "name": name,
        "kind": "學校",
        "registration": digest(phone) + "." + digest(ops),
    }
    r = c.post("/api/admin/customers", json=item, headers=auth(ADMIN))
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.mark.parametrize("cloud", [True, False])
def test_tenants(snapshot, tmp_path, cloud):
    def open_app():
        if cloud:
            return cloud_app(tmp_path, ADMIN, PHONE, snapshot)
        return make_app(
            snapshot,
            mobile_db=tmp_path / "mobile.sqlite3",
            dashboard_token=ADMIN,
            mobile_token=PHONE,
        )

    with TestClient(open_app()) as c:
        a = register(c, "甲", "phone1", "ops1")
        b = register(c, "乙", "phone2", "ops2")

        def room(key):
            assert c.get("/api/rooms", headers=auth(key)).json() == []
            return c.post(
                "/api/rooms",
                json={"name": "二樓", "floor": "機密樓層"},
                headers=auth(key),
            ).json()["id"]

        ra, rb = room("ops1"), room("ops2")
        for key in [PHONE, "phone1", "ops1", "ops2"]:
            assert c.get("/api/admin/overview", headers=auth(key)).status_code == 401
        for url in [
            "rooms",
            "snapshot",
            "report",
            "export",
            "history?room=" + ra,
            "measurements",
            "project",
            "validation",
            "job",
            "rooms/" + ra + "/latest",
            "rooms/archived",
        ]:
            assert c.get("/api/" + url, headers=auth(ADMIN)).status_code == 401
        row = {
            "id": "same",
            "device_id": "private-device",
            "timestamp": int(time.time()) - 3,
            "method": "http",
            "latency_ms": 18,
            "loss_pct": 0,
            "rssi": -62,
            "room_id": ra,
        }
        for key, code in [
            ("phone1", 201),
            ("phone2", 422),
            ("ops1", 401),
            (ADMIN, 401),
        ]:
            response = c.post(
                "/api/ingest",
                json={"measurements": [row], "tenant_id": b},
                headers=auth(key),
            )
            assert response.status_code == code, response.text
        assert (
            c.get("/api/rooms/" + ra + "/latest", headers=auth("ops2")).status_code
            == 404
        )
        assert (
            c.get("/api/snapshot?tenant_id=" + a, headers=auth("ops2")).json()["total"]
            == 0
        )
        for endpoint in ("validation", "measurements"):
            assert (
                c.get(
                    "/api/" + endpoint, params={"room": ra}, headers=auth("ops2")
                ).status_code
                == 404
            )
        assert c.get("/api/rooms", headers=auth("phone2")).json()[0]["id"] == rb
        summary = c.get("/api/admin/overview", headers=auth(ADMIN))
        assert all(
            value not in summary.text
            for value in [
                "二樓",
                "機密樓層",
                "private-device",
                ra,
                "rssi",
                digest("ops1"),
                "phone1",
            ]
        )
        assert [t["devices"] for t in summary.json()["customers"]] == [0, 1, 0]
        change = {"name": "甲", "kind": "學校"}

        def update(**kw):
            return c.put(
                "/api/admin/customers/" + a, json=change | kw, headers=auth(ADMIN)
            )

        assert (
            update(registration=digest("new") + "." + digest("sample")).status_code
            == 409
        )
        for kw in [{"enabled": False}, {"expires": "2020-01-01"}]:
            assert update(**kw).status_code == 200
            assert c.get("/api/rooms", headers=auth("phone1")).status_code == 403
            assert c.get("/api/snapshot", headers=auth("ops1")).status_code == 403
        assert update().status_code == 200
    with TestClient(open_app()) as c:
        assert c.get("/api/snapshot", headers=auth("ops1")).json()["total"] == 1
        assert c.get("/api/snapshot", headers=auth("ops2")).json()["total"] == 0


def test_release_lifecycle(snapshot, tmp_path, monkeypatch):
    apk = tmp_path / "test.apk"
    apk.write_bytes(b"first")
    monkeypatch.setenv("WIFI_SENSE_APK", str(apk))
    with TestClient(cloud_app(tmp_path, ADMIN, PHONE, snapshot)) as c:
        path = "/api/admin/releases/collector"
        app = "/api/updates/collector"
        info = c.get("/api/admin/overview", headers=auth(ADMIN)).json()["artifacts"][
            "collector"
        ]
        item = {"version": "1.3", "notes": "測試", "sha": info["sha"]}
        assert c.get(app, headers=auth(PHONE)).status_code == 404
        assert c.put(path, headers=auth(PHONE), json=item).status_code == 401
        assert c.put(path, headers=auth(ADMIN), json=item).status_code == 200
        assert c.get(app, headers=auth(PHONE)).json()["version"] == "1.3"
        assert c.get(app + "/apk", headers=auth(PHONE)).content == b"first"
        apk.write_bytes(b"second")
        assert c.get(app + "/apk", headers=auth(PHONE)).status_code == 404
        assert c.delete(path, headers=auth(ADMIN)).status_code == 200
        assert not c.get("/api/admin/overview", headers=auth(ADMIN)).json()["releases"]


def test_pending_registration_and_unique_roles(snapshot, tmp_path):
    with TestClient(cloud_app(tmp_path, ADMIN, PHONE, snapshot)) as c:
        path = "/api/admin/customers"
        item = {"name": "測試飯店", "kind": "飯店"}
        saved = c.post(path, json=item, headers=auth(ADMIN))
        assert saved.status_code == 201
        update = path + "/" + saved.json()["id"]

        def register_keys(x, y):
            return c.put(
                update,
                json=item | {"registration": digest(x) + "." + digest(y)},
                headers=auth(ADMIN),
            )

        assert register_keys(ADMIN, "ops").status_code == 409
        assert register_keys("new", PHONE).status_code == 409
        assert register_keys("new", "new").status_code == 409
        assert c.get("/api/rooms", headers=auth("new")).status_code == 401
        assert register_keys("new", "ops").status_code == 200
        assert c.get("/api/rooms", headers=auth("new")).json() == []
        assert c.get("/api/ping", headers=auth("ops")).status_code == 401
        assert c.post("/api/rooms", headers=auth("new"), json={}).status_code == 401
        assert (
            c.put(
                "/api/admin/releases/model",
                json={"version": "0.1", "notes": "測試"},
                headers=auth(ADMIN),
            ).status_code
            == 200
        )
        assert (
            c.get("/api/updates/model", headers=auth("ops")).json()["version"] == "0.1"
        )
        assert c.get("/api/updates/model", headers=auth("new")).status_code == 401
