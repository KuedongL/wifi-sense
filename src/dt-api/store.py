# -*- coding: utf-8 -*-
"""SQLite 紀錄：通知、工單、稽核。實驗時 checker 只看這裡，不採信代理的回報。

時間一律用模擬時刻，編號一律用流水號，同一組呼叫才會得到完全相同的資料庫內容。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS notifications(
  id TEXT PRIMARY KEY, zone TEXT, message TEXT, created_at TEXT,
  idem_key TEXT UNIQUE, body_hash TEXT);
CREATE TABLE IF NOT EXISTS tickets(
  id TEXT PRIMARY KEY, zone TEXT, suspected_cause TEXT, evidence TEXT,
  evidence_ref_zone TEXT, evidence_ref_as_of TEXT, suggested_action TEXT, created_at TEXT,
  idem_key TEXT UNIQUE, body_hash TEXT);
CREATE TABLE IF NOT EXISTS audit_log(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, sim_time TEXT, tool TEXT, tool_call_no INTEGER,
  method TEXT, path TEXT, idem_key TEXT, request_body TEXT,
  status INTEGER, response_body TEXT, fault TEXT);
"""


def body_hash(body: dict) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class IdempotencyConflict(Exception):
    pass


class Store:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()

    def _existing(self, table: str, key: str | None, h: str) -> sqlite3.Row | None:
        if key is None:
            return None
        row = self.db.execute(f"SELECT * FROM {table} WHERE idem_key=?", (key,)).fetchone()
        if row is not None and row["body_hash"] != h:
            raise IdempotencyConflict(key)
        return row

    def add_notification(self, zone: str, message: str, now: str, key: str | None):
        h = body_hash({"zone": zone, "message": message})
        with self.lock:
            row = self._existing("notifications", key, h)
            if row is not None:
                return dict(row), True
            n = self.db.execute("SELECT COUNT(*) FROM notifications").fetchone()[0] + 1
            nid = f"ntf-{n:04d}"
            self.db.execute("INSERT INTO notifications VALUES(?,?,?,?,?,?)",
                            (nid, zone, message, now, key, h))
            self.db.commit()
            return {"id": nid, "zone": zone, "created_at": now}, False

    def add_ticket(self, body: dict, now: str, key: str | None):
        h = body_hash(body)
        ref = body["evidence_ref"]
        with self.lock:
            row = self._existing("tickets", key, h)
            if row is not None:
                return dict(row), True
            n = self.db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] + 1
            tid = f"tkt-{n:04d}"
            self.db.execute("INSERT INTO tickets VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (tid, body["zone"], body["suspected_cause"], body["evidence"],
                             ref["zone"], ref["as_of"], body.get("suggested_action"), now, key, h))
            self.db.commit()
            return {"id": tid, "zone": body["zone"], "created_at": now}, False

    def rows(self, table: str, zone: str | None = None) -> list[dict]:
        if table not in ("notifications", "tickets"):
            raise ValueError(table)
        with self.lock:
            cur = (self.db.execute(f"SELECT * FROM {table} WHERE zone=? ORDER BY id", (zone,)) if zone
                   else self.db.execute(f"SELECT * FROM {table} ORDER BY id"))
            return [dict(r) for r in cur.fetchall()]

    def audit(self, **f) -> None:
        with self.lock:
            self.db.execute(
                "INSERT INTO audit_log(sim_time,tool,tool_call_no,method,path,idem_key,"
                "request_body,status,response_body,fault) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (f["sim_time"], f["tool"], f["tool_call_no"], f["method"], f["path"], f["idem_key"],
                 f["request_body"], f["status"], f["response_body"], f["fault"]))
            self.db.commit()

    def audit_rows(self) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM audit_log ORDER BY seq").fetchall()]
