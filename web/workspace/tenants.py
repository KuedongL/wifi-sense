"""Use separate databases and model directories for each customer."""

import hashlib
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from fastapi import Depends, HTTPException, Response
from fastapi.security import HTTPBearer

from .core import TZ, Workspace
from .research import Research


def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()


def status(row):
    if not row["enabled"]:
        return "paused"
    if row["expires"] and row["expires"] < datetime.now(TZ).date().isoformat():
        return "expired"
    return "active" if row["bound"] else "pending"


def record(db, event, subject):
    db.execute(
        "INSERT INTO events(at,event,subject) VALUES(?,?,?)",
        (time.time(), event, subject),
    )


class Platform:
    def __init__(self, path: Path, zones, admin, phone, ops=None):
        self.path = path
        self.metadata = path.with_suffix(".platform.sqlite3")
        self.lock = threading.Lock()
        self.workspaces = {"default": Research(Workspace(path, zones))}
        self.admin = digest(admin)
        self.legacy = {digest(phone): "phone"}
        if ops:
            self.legacy[digest(ops)] = "ops"
        if len(set(self.legacy) | {self.admin, digest("agent-dev")}) != (
            4 if ops else 3
        ):
            raise ValueError("管理、維運、量測與合成測試金鑰必須不同。")
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS tenants(
                id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,
                expires TEXT, enabled INTEGER NOT NULL, bound INTEGER NOT NULL);
            INSERT OR IGNORE INTO tenants VALUES('default','既有工作區','內部',NULL,1,1);
            CREATE TABLE IF NOT EXISTS credentials(
                hash TEXT PRIMARY KEY, tenant TEXT REFERENCES tenants(id),
                role TEXT NOT NULL, UNIQUE(tenant,role));
            CREATE TABLE IF NOT EXISTS events(
                id INTEGER PRIMARY KEY, at REAL, event TEXT, subject TEXT);
            CREATE TABLE IF NOT EXISTS releases(
                product TEXT PRIMARY KEY, version TEXT, sha TEXT, notes TEXT, at REAL);
            """)
            if db.execute(
                "SELECT 1 FROM credentials WHERE hash IN (?,?,?)",
                (self.admin, digest(phone), digest(ops or "")),
            ).fetchone():
                raise ValueError("系統金鑰與客戶金鑰衝突。")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.metadata, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute("PRAGMA foreign_keys=ON")
                yield db
        finally:
            db.close()

    def update(self, item, tenant_id=None):
        creating = tenant_id is None
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if creating:
                tenant_id = secrets.token_hex(16)
                db.execute(
                    "INSERT INTO tenants VALUES(?,?,?,NULL,1,0)",
                    (tenant_id, item.name, item.kind),
                )
            row = db.execute(
                "SELECT * FROM tenants WHERE id=?", (tenant_id,)
            ).fetchone()
            if not row:
                raise HTTPException(404, "查無組織。")
            if item.registration:
                if row["bound"]:
                    raise HTTPException(409, "已綁定的組織不能從網站更換金鑰。")
                for role, value in zip(
                    ("phone", "ops"), item.registration.split("."), strict=True
                ):
                    if value in self.legacy or value in {
                        self.admin,
                        digest("agent-dev"),
                    }:
                        raise HTTPException(409, "註冊碼不可使用。")
                    db.execute(
                        "INSERT INTO credentials VALUES(?,?,?)",
                        (value, tenant_id, role),
                    )
            db.execute(
                """UPDATE tenants SET name=?,kind=?,expires=?,enabled=?,bound=?
                          WHERE id=?""",
                (
                    item.name,
                    item.kind,
                    item.expires.isoformat() if item.expires else None,
                    item.enabled,
                    row["bound"] or bool(item.registration),
                    tenant_id,
                ),
            )
            record(db, "新增組織" if creating else "更新授權", item.name)
            if item.registration:
                record(db, "綁定客戶金鑰", item.name)
        return {"id": tenant_id}

    def identify(self, key):
        hashed = digest(key)
        with self.connect() as db:
            if hashed in self.legacy:
                tenant, role = "default", self.legacy[hashed]
            else:
                auth = db.execute(
                    "SELECT tenant,role FROM credentials WHERE hash=?", (hashed,)
                ).fetchone()
                if not auth:
                    return None
                tenant, role = auth
            row = db.execute("SELECT * FROM tenants WHERE id=?", (tenant,)).fetchone()
            if status(row) != "active":
                raise HTTPException(403, "組織授權已暫停或到期。")
            return tenant, role

    def database(self, tenant):
        if tenant == "default":
            return self.path
        return (
            self.path.parent / (self.path.name + ".tenants") / tenant / "mobile.sqlite3"
        )

    def workspace(self, tenant):
        with self.lock:
            if tenant not in self.workspaces:
                self.workspaces[tenant] = Research(Workspace(self.database(tenant), []))
            return self.workspaces[tenant]

    def authorize(self, *roles):
        bearer = Depends(HTTPBearer(auto_error=False, scheme_name="CustomerBearer"))

        def resolve(response: Response, credentials=bearer):
            identity = self.identify(credentials.credentials) if credentials else None
            if not identity or identity[1] not in roles:
                raise HTTPException(401, "請使用所屬組織及角色的金鑰。")
            response.headers["Cache-Control"] = "no-store"
            return self.workspace(identity[0])

        return resolve

    def customers(self):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM tenants ORDER BY rowid DESC").fetchall()
        result = []
        for row in rows:
            path = self.database(row["id"])
            devices = 0
            if path.exists():
                con = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
                try:
                    devices = con.execute(
                        "SELECT COUNT(*) FROM collector_registry"
                    ).fetchone()[0]
                except sqlite3.OperationalError:
                    devices = None
                finally:
                    con.close()
            result.append(dict(row, devices=devices, status=status(row)))
        return result

    def monitor(self, stop):
        while not stop.is_set():
            with self.lock:
                loaded = list(self.workspaces.items())
            with self.connect() as db:
                active = {
                    r["id"]
                    for r in db.execute("SELECT * FROM tenants")
                    if status(r) == "active"
                }
            for tenant, research in loaded:
                if tenant in active:
                    try:
                        research.capture_forward("real")
                        research.capture_forward("demo")
                    except Exception:  # noqa: BLE001 - keep the worker alive across tenants
                        # Do not print exception text containing customer content.
                        print("Forward-validation task failed.", flush=True)
            stop.wait(30)
