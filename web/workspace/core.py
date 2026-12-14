"""Persistent measurements and leakage-aware time-series forecasting."""

from __future__ import annotations

import bisect
import csv
import io
import json
import math
import sqlite3
import threading
import time
import uuid
from collections import defaultdict
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8))
FEATURE_NAMES = [
    "rssi",
    "latency_ms",
    "loss_pct",
    "score",
    "score_lag1",
    "score_lag2",
    "score_lag3",
    "slope",
    "hour_sin",
    "hour_cos",
    "http_method",
]

CSV_FIELDS = [
    "id",
    "timestamp",
    "room_id",
    "device_id",
    "method",
    "rssi",
    "latency_ms",
    "loss_pct",
    "download_mbps",
    "upload_mbps",
    "frequency",
    "ap_hash",
]


class Workspace:
    def __init__(self, db: Path, zones: list[dict]):
        self.db = db
        self.models = db.parent / "models"
        self.lock = threading.Lock()
        self.job = {"running": False, "message": "尚未執行訓練"}
        self.model_cache = {}
        self.init(zones)

    @contextmanager
    def connect(self):
        con = sqlite3.connect(self.db, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        try:
            yield con
            con.commit()
        finally:
            con.close()

    def init(self, zones):
        self.db.parent.mkdir(parents=True, exist_ok=True)
        self.models.mkdir(exist_ok=True)
        with self.connect() as con:
            con.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS collector_registry(device_id TEXT PRIMARY KEY, role TEXT NOT NULL, room_id TEXT NOT NULL, seen_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS rooms(id TEXT PRIMARY KEY, name TEXT NOT NULL, floor TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS archived_rooms(room_id TEXT PRIMARY KEY REFERENCES rooms(id), archived_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS measurements(
              id TEXT PRIMARY KEY, timestamp REAL NOT NULL, received_at REAL NOT NULL,
              room_id TEXT NOT NULL REFERENCES rooms(id), device_id TEXT NOT NULL,
              source TEXT NOT NULL CHECK(source IN ('real','demo')), method TEXT NOT NULL,
              rssi REAL NOT NULL, latency_ms REAL NOT NULL, loss_pct REAL NOT NULL,
              download_mbps REAL, upload_mbps REAL, frequency INTEGER, ap_hash TEXT,
              score REAL NOT NULL, collector TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS measurements_time ON measurements(source,room_id,timestamp);
            CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY, room_id TEXT NOT NULL,
              source TEXT NOT NULL, created_at REAL NOT NULL, last_seen REAL NOT NULL,
              score REAL NOT NULL, acknowledged INTEGER NOT NULL DEFAULT 0, resolved INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS models(id TEXT PRIMARY KEY, source TEXT NOT NULL,
              horizon INTEGER NOT NULL, created_at REAL NOT NULL, metadata TEXT NOT NULL);
            """)
            for zone in zones:
                con.execute(
                    "INSERT OR IGNORE INTO rooms VALUES(?,?,?)",
                    (
                        zone["zone"],
                        zone["name"],
                        zone.get("floor") or zone.get("building") or "量測區域",
                    ),
                )
            con.execute(
                "CREATE INDEX IF NOT EXISTS by_collector ON measurements(collector,room_id,timestamp DESC)"
            )
            # Earlier versions stored Android data in a separate table. Keep it
            # untouched and copy each original ID once, including its receipt time.
            if (
                con.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='phone_measurements'"
                ).fetchone()
                and not con.execute("SELECT 1 FROM settings WHERE key='phone-migrated'").fetchone()
            ):
                con.execute(
                    "INSERT OR IGNORE INTO rooms SELECT DISTINCT room_id,room_id,'原量測區域' FROM phone_measurements"
                )
                con.create_function("quality", 3, self.quality)
                con.execute("""INSERT OR IGNORE INTO measurements
                    SELECT id,timestamp,received_at,room_id,device_id,'real',method,
                        rssi,latency_ms,loss_pct,download_mbps,upload_mbps,frequency,'',
                        quality(rssi,latency_ms,loss_pct),'android' FROM phone_measurements""")
                con.execute("""INSERT OR REPLACE INTO collector_registry
                    SELECT device_id,'android',room_id,MAX(received_at) FROM phone_measurements GROUP BY device_id""")
                for (key,) in con.execute("SELECT DISTINCT room_id FROM phone_measurements"):
                    self.refresh_alert(con, "real", key)
                con.execute("INSERT INTO settings VALUES('phone-migrated','1')")

    def room_list(self):
        with self.connect() as con:
            return [
                dict(r)
                for r in con.execute(
                    "SELECT * FROM rooms WHERE id NOT IN (SELECT room_id FROM archived_rooms) ORDER BY rowid"
                )
            ]

    def add_room(self, payload):
        name, floor = str(payload.get("name", "")).strip(), str(payload.get("floor", "")).strip()
        if not 1 <= len(name) <= 40 or not 1 <= len(floor) <= 20:
            raise ValueError("請填入區域名稱（最多 40 字）與樓層（最多 20 字）。")
        key = "r" + uuid.uuid4().hex[:10]
        with self.connect() as con:
            con.execute("INSERT INTO rooms VALUES(?,?,?)", (key, name, floor))
        return {"id": key, "name": name, "floor": floor}

    def archived_room_list(self):
        with self.connect() as con:
            return [
                dict(r)
                for r in con.execute(
                    "SELECT r.*,a.archived_at FROM rooms r JOIN archived_rooms a ON r.id=a.room_id ORDER BY a.archived_at DESC"
                )
            ]

    def change_room_archive(self, payload, archive=True):
        key = str(payload.get("id", ""))
        with self.connect() as con:
            if not con.execute("SELECT id FROM rooms WHERE id=?", (key,)).fetchone():
                raise ValueError("找不到此量測區域。")
            if archive:
                con.execute("INSERT OR IGNORE INTO archived_rooms VALUES(?,?)", (key, time.time()))
            else:
                con.execute("DELETE FROM archived_rooms WHERE room_id=?", (key,))
        return {"ok": True, "id": key, "archived": archive}

    def source_check(self, source):
        if source not in ("real", "demo"):
            raise ValueError("資料來源必須為 real 或 demo。")
        return source

    def finite(self, value, name, lo, hi, optional=False):
        if optional and (value is None or value == ""):
            return None
        if isinstance(value, bool):
            raise ValueError(f"{name} 不可為布林值。")  # noqa: TRY004 - public validation contract
        try:
            n = float(value)
        except (ValueError, TypeError):
            raise ValueError(f"{name} 必須為數值。")
        if not math.isfinite(n) or not lo <= n <= hi:
            raise ValueError(f"{name} 必須介於 {lo} 與 {hi}。")
        return n

    def quality(self, rssi, latency, loss):
        # Research proxy, not a validated MOS/QoE score. Speed remains an independent metric.
        signal = min(100, max(0, (rssi + 90) / 45 * 100))
        delay = max(0, 100 - latency / 2)
        reliability = max(0, 100 - loss * 10)
        return round(0.3 * signal + 0.4 * delay + 0.3 * reliability, 2)

    def parse_time(self, value, *, android=False):
        if isinstance(value, (int, float)):
            n = float(value)
        else:
            try:
                dt = datetime.fromisoformat(str(value))
                if dt.tzinfo is None:
                    raise ValueError("timestamp 必須包含時區，例如 +08:00。")
                n = dt.timestamp()
            except (TypeError, ValueError) as e:
                raise ValueError("timestamp 請使用帶時區的 ISO 日期或 Unix 秒數。") from e
        if android:
            # Preserve the collector endpoint's original clock-skew allowance.
            if n > time.time() + 300:
                raise ValueError("量測時間超前伺服器，請檢查手機的日期和時間。")
            return n
        if not math.isfinite(n) or n < 1577836800 or n > time.time() + 120:
            raise ValueError("量測時間必須在 2020 年之後且不可超前伺服器超過 2 分鐘。")
        return n

    def normalize(self, item, source, allowed, collector):
        if not isinstance(item, dict):
            raise ValueError("每筆量測必須為物件。")  # noqa: TRY004 - public validation contract
        key = str(item.get("room_id", ""))
        if key not in allowed:
            raise ValueError(f"未知區域：{key}；請先建立區域。")
        device = str(item.get("device_id", "")).strip()
        mid = str(item.get("id") or uuid.uuid4())
        if not 1 <= len(device) <= 100 or not 1 <= len(mid) <= 100:
            raise ValueError("device_id 與 id 必須為 1–100 字元。")
        method = item.get("method", "icmp")
        if method not in ("icmp", "http"):
            raise ValueError("method 必須為 icmp 或 http。")
        rssi = self.finite(item.get("rssi"), "rssi", -100, -10)
        latency = self.finite(item.get("latency_ms"), "latency_ms", 0, 10000)
        loss = self.finite(item.get("loss_pct"), "loss_pct", 0, 100)
        ap = str(item.get("ap_hash") or "")[:100]
        return (
            mid,
            self.parse_time(item.get("timestamp"), android=collector == "android"),
            time.time(),
            key,
            device,
            source,
            method,
            rssi,
            latency,
            loss,
            self.finite(item.get("download_mbps"), "download_mbps", 0, 100000, True),
            self.finite(item.get("upload_mbps"), "upload_mbps", 0, 100000, True),
            self.finite(item.get("frequency"), "frequency", 1, 100000, True),
            ap,
            self.quality(rssi, latency, loss),
        )

    def ingest(self, items, source="real", collector="import"):
        self.source_check(source)
        if not isinstance(items, list) or not 1 <= len(items) <= 10000:
            raise ValueError("每批需包含 1–10,000 筆量測。")
        if source == "demo":
            collector = "demo"
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            allowed = {
                r[0]
                for r in con.execute(
                    "SELECT id FROM rooms WHERE id NOT IN (SELECT room_id FROM archived_rooms)"
                )
            }
            rows = []
            for i, item in enumerate(items):
                try:
                    rows.append(self.normalize(item, source, allowed, collector))
                except ValueError as e:
                    raise ValueError(f"第 {i + 1} 筆：{e}")
            inserted = 0
            touched = set()
            for row in rows:
                cursor = con.execute(
                    "INSERT INTO measurements VALUES("
                    + ",".join(["?"] * 16)
                    + ") ON CONFLICT(id) DO NOTHING",
                    (*row, collector),
                )
                if cursor.rowcount:
                    inserted += 1
                    touched.add(row[3])
                    if collector in ("android", "anchor"):
                        con.execute(
                            """INSERT INTO collector_registry VALUES(?,?,?,?)
                            ON CONFLICT(device_id) DO UPDATE SET role=excluded.role,room_id=excluded.room_id,seen_at=excluded.seen_at""",
                            (row[4], collector, row[3], row[2]),
                        )
                else:
                    previous = con.execute(
                        "SELECT source,collector FROM measurements WHERE id=?", (row[0],)
                    ).fetchone()
                    if previous["source"] != source or (
                        collector in ("android", "anchor") and previous["collector"] != collector
                    ):
                        raise ValueError("量測 ID 已由其他資料來源使用。")
            for key in touched:
                self.refresh_alert(con, source, key)
        return {"inserted": inserted, "duplicates": len(rows) - inserted, "total": len(rows)}

    def refresh_alert(self, con, source, key):
        # A late upload must never replace a newer reading.
        last = con.execute(
            "SELECT timestamp,score FROM measurements WHERE source=? AND room_id=? ORDER BY timestamp DESC, received_at DESC, id LIMIT 1",
            (source, key),
        ).fetchone()
        alert = con.execute(
            "SELECT id,last_seen FROM alerts WHERE source=? AND room_id=? AND resolved=0 ORDER BY id DESC LIMIT 1",
            (source, key),
        ).fetchone()
        if last["score"] < 60:
            if alert:
                con.execute(
                    "UPDATE alerts SET last_seen=?,score=? WHERE id=?",
                    (last["timestamp"], last["score"], alert["id"]),
                )
            else:
                con.execute(
                    "INSERT INTO alerts(room_id,source,created_at,last_seen,score) VALUES(?,?,?,?,?)",
                    (key, source, last["timestamp"], last["timestamp"], last["score"]),
                )
        elif last["score"] >= 80 and alert:
            con.execute("UPDATE alerts SET resolved=1 WHERE id=?", (alert["id"],))

    def records(self, source="real", room="", limit=100, offset=0):
        self.source_check(source)
        where, params = "source=?", [source]
        if room:
            where += " AND room_id=?"
            params.append(room)
        with self.connect() as con:
            count = con.execute(
                "SELECT COUNT(*) FROM measurements WHERE " + where, params
            ).fetchone()[0]
            rows = con.execute(
                "SELECT * FROM measurements WHERE "
                + where
                + " ORDER BY timestamp DESC, received_at DESC, id LIMIT ? OFFSET ?",
                params + [limit, offset],
            )
            return {"total": count, "rows": [dict(r) for r in rows]}

    def model_list(self, source):
        self.source_check(source)
        with self.connect() as con:
            rows = con.execute(
                "SELECT * FROM models WHERE source=? ORDER BY created_at DESC", (source,)
            )
            result = []
            for row in rows:
                d = dict(row)
                d["metadata"] = json.loads(d["metadata"])
                result.append(d)
            return result

    def feature(self, history, room_keys):
        d = history[-1]
        prev = history[-4:]
        if len(prev) < 4:
            return None
        if any(
            prev[i + 1]["timestamp"] - prev[i]["timestamp"] > 120
            or prev[i + 1]["timestamp"] <= prev[i]["timestamp"]
            for i in range(3)
        ):
            return None
        hour = (
            datetime.fromtimestamp(d["timestamp"], UTC).hour
            + datetime.fromtimestamp(d["timestamp"], UTC).minute / 60
        )
        return [
            d["rssi"],
            d["latency_ms"],
            d["loss_pct"],
            d["score"],
            prev[-2]["score"],
            prev[-3]["score"],
            prev[-4]["score"],
            d["score"] - prev[-4]["score"],
            math.sin(hour / 24 * math.tau),
            math.cos(hour / 24 * math.tau),
            float(d["method"] == "http"),
        ] + [float(d["room_id"] == key) for key in room_keys]

    def examples(self, rows, horizon, room_keys):
        groups = defaultdict(list)
        for d in rows:
            groups[(d["room_id"], d["device_id"], d["method"])].append(d)
        output = []
        for group in groups.values():
            group.sort(key=lambda d: d["timestamp"])
            times = [d["timestamp"] for d in group]
            for i in range(3, len(group)):
                f = self.feature(group[i - 3 : i + 1], room_keys)
                if f is None:
                    continue
                target = times[i] + horizon * 60
                j = bisect.bisect_left(times, target, i + 1)
                if j >= len(group) or times[j] - target > 60:
                    continue
                # No training examples spanning long unobserved gaps.
                if any(times[k + 1] - times[k] > 120 for k in range(i, j)):
                    continue
                output.append(
                    {
                        "x": f,
                        "y": group[j]["score"],
                        "time": times[i],
                        "target_time": times[j],
                        "baseline": group[i]["score"],
                    }
                )
        return sorted(output, key=lambda d: d["time"])

    def train(self, source, horizon):
        import joblib
        import numpy as np
        from sklearn.ensemble import RandomForestRegressor
        from sklearn.metrics import mean_absolute_error, mean_squared_error

        self.source_check(source)
        if horizon not in (5, 10, 15):
            raise ValueError("預測時間須為 5、10 或 15 分鐘。")
        with self.connect() as con:
            count = con.execute(
                "SELECT COUNT(*) FROM measurements WHERE source=?", (source,)
            ).fetchone()[0]
            if count > 100000:
                raise ValueError("本機版單次訓練上限為 100,000 筆；請另行進行離線研究訓練。")
            rows = [
                dict(r)
                for r in con.execute(
                    "SELECT * FROM measurements WHERE source=? ORDER BY timestamp", (source,)
                )
            ]
        room_keys = sorted({r["room_id"] for r in rows})
        pairs = self.examples(rows, horizon, room_keys)
        if len(pairs) < 80:
            raise ValueError(
                f"只有 {len(pairs)} 組有效預測樣本，至少需 80 組。請在同區域、同裝置連續量測（間隔不超過 120 秒），並涵蓋 {horizon} 分鐘之後的資料。"
            )
        distinct = sorted({p["time"] for p in pairs})
        cutoff = distinct[int(len(distinct) * 0.8)]
        training = [p for p in pairs if p["target_time"] < cutoff]
        testing = [p for p in pairs if p["time"] >= cutoff]
        if len(training) < 40 or len(testing) < 12:
            raise ValueError("套用時間切分與預測間隔隔離後，訓練或測試樣本不足。請延長蒐集時間。")
        x = np.array([p["x"] for p in training])
        y = np.array([p["y"] for p in training])
        model = RandomForestRegressor(
            n_estimators=100, max_depth=12, min_samples_leaf=3, random_state=42, n_jobs=2
        )
        model.fit(x, y)
        truth = [p["y"] for p in testing]
        predicted = model.predict([p["x"] for p in testing])
        mae = float(mean_absolute_error(truth, predicted))
        baseline = float(mean_absolute_error(truth, [p["baseline"] for p in testing]))
        metadata = {
            "algorithm": "RandomForestRegressor",
            "source": source,
            "horizon_minutes": horizon,
            "rows": len(rows),
            "pairs": len(pairs),
            "train_samples": len(training),
            "test_samples": len(testing),
            "purged_samples": len(pairs) - len(training) - len(testing),
            "mae": round(mae, 4),
            "rmse": round(float(math.sqrt(mean_squared_error(truth, predicted))), 4),
            "baseline_mae": round(baseline, 4),
            "beats_baseline": mae < baseline,
            "cutoff": cutoff,
            "train_target_end": max(p["target_time"] for p in training),
            "test_start": min(p["time"] for p in testing),
            "data_start": rows[0]["timestamp"],
            "data_end": rows[-1]["timestamp"],
            "rooms": room_keys,
            "methods": sorted({r["method"] for r in rows}),
            "features": FEATURE_NAMES + ["room:" + r for r in room_keys],
            "feature_importances": [round(float(v), 5) for v in model.feature_importances_],
            "evaluation": "Global chronological 80/20 split; training target strictly before test feature time. No random split. Final inference model refitted on all pairs.",
            "score_version": "proxy-v1",
        }
        model.fit([p["x"] for p in pairs], [p["y"] for p in pairs])
        mid = uuid.uuid4().hex
        path = self.models / f"{mid}.joblib"
        joblib.dump({"model": model, "metadata": metadata}, path)
        with self.connect() as con:
            con.execute(
                "INSERT INTO models VALUES(?,?,?,?,?)",
                (mid, source, horizon, time.time(), json.dumps(metadata, ensure_ascii=False)),
            )
        return metadata

    def start_training(self, source, horizon):
        self.source_check(source)
        if horizon not in (5, 10, 15):
            raise ValueError("預測時間須為 5、10 或 15 分鐘。")
        with self.lock:
            if self.job["running"]:
                raise ValueError("目前已有訓練工作，請等待完成。")
            self.job.update(
                running=True,
                message="正在建立時序樣本並訓練…",
                source=source,
                horizon=horizon,
                started_at=time.time(),
                result=None,
                error=None,
            )

        def run():
            try:
                result = self.train(source, horizon)
                with self.lock:
                    self.job.update(result=result, message="訓練完成，評估結果已儲存。")
            except Exception as e:  # noqa: BLE001 - report unexpected errors at the worker boundary
                with self.lock:
                    self.job.update(error=str(e), message="未完成訓練：" + str(e))
            finally:
                with self.lock:
                    self.job["running"] = False

        threading.Thread(target=run, daemon=True).start()
        return dict(self.job)

    def predict_latest(self, rows, models, horizon, source):
        candidate = next((m for m in models if m["horizon"] == horizon), None)
        if not candidate:
            return {"state": "untrained", "message": "此資料集與預測時間尚未訓練模型。"}
        d = rows[-1]
        if time.time() - d["timestamp"] > 300:
            return {"state": "stale", "message": "最後量測超過 5 分鐘，暫停即時預測。"}
        meta = candidate["metadata"]
        if d["room_id"] not in meta["rooms"] or d["method"] not in meta["methods"]:
            return {"state": "unsupported", "message": "模型未包含此區域或量測方式，請重新訓練。"}
        f = self.feature(rows, meta["rooms"])
        if f is None:
            return {
                "state": "insufficient",
                "message": "需要同裝置連續 4 筆資料，且量測間隔不超過 120 秒。",
            }
        import joblib

        with self.lock:
            cache_key = candidate["id"]
            if not (self.models / f"{cache_key}.joblib").is_file():
                return {"state": "unavailable", "message": "缺少模型檔，請重新訓練。"}
            if cache_key not in self.model_cache:
                self.model_cache.clear()
                self.model_cache[cache_key] = joblib.load(self.models / f"{cache_key}.joblib")
            bundle = self.model_cache[cache_key]
        value = float(bundle["model"].predict([f])[0])
        return {
            "state": "ready",
            "score": round(max(0, min(100, value)), 1),
            "at": d["timestamp"] + horizon * 60,
            "model_id": candidate["id"],
            "mae": meta["mae"],
            "baseline_mae": meta["baseline_mae"],
            "beats_baseline": meta["beats_baseline"],
            "source": source,
        }

    def snapshot(self, source, horizon=5):
        self.source_check(source)
        if horizon not in (5, 10, 15):
            raise ValueError("預測時間須為 5、10 或 15 分鐘。")
        models = self.model_list(source)
        output = []
        with self.connect() as con:
            total = con.execute(
                "SELECT COUNT(*) FROM measurements WHERE source=?", (source,)
            ).fetchone()[0]
            devices = con.execute(
                "SELECT COUNT(DISTINCT device_id) FROM measurements WHERE source=?", (source,)
            ).fetchone()[0]
            for room in self.room_list():
                last = con.execute(
                    "SELECT * FROM measurements WHERE source=? AND room_id=? ORDER BY timestamp DESC, received_at DESC, id LIMIT 1",
                    (source, room["id"]),
                ).fetchone()
                counts = con.execute(
                    "SELECT COUNT(*),COUNT(DISTINCT device_id) FROM measurements WHERE source=? AND room_id=?",
                    (source, room["id"]),
                ).fetchone()
                item = {
                    **room,
                    "latest": dict(last) if last else None,
                    "forecast": None,
                    "history": [],
                    "count": counts[0],
                    "devices": counts[1],
                }
                if last:
                    recent = [
                        dict(r)
                        for r in con.execute(
                            "SELECT * FROM measurements WHERE source=? AND room_id=? AND device_id=? AND method=? ORDER BY timestamp DESC, received_at DESC, id LIMIT 120",
                            (source, room["id"], last["device_id"], last["method"]),
                        )
                    ][::-1]
                    item["history"] = recent
                    item["forecast"] = self.predict_latest(recent, models, horizon, source)
                    item["stale"] = time.time() - last["timestamp"] > 300
                output.append(item)
            alerts = [
                dict(r)
                for r in con.execute(
                    "SELECT a.*,r.name AS room_name FROM alerts a JOIN rooms r ON a.room_id=r.id WHERE source=? ORDER BY id DESC LIMIT 100",
                    (source,),
                )
            ]
        return {
            "source": source,
            "rooms": output,
            "total": total,
            "devices": devices,
            "alerts": alerts,
            "models": models,
            "job": dict(self.job),
            "server_time": time.time(),
        }

    def generate_demo(self, room_id=None):
        import random

        rng = random.Random(42)
        now = int(time.time() // 60) * 60
        items = []
        demo_rooms = (
            [r for r in self.room_list() if r["id"] == room_id] if room_id else self.room_list()[:4]
        )
        if not demo_rooms:
            raise ValueError("請先新增或選擇可用的區域。")
        for idx, room in enumerate(demo_rooms):
            for i in range(480):
                timestamp = now - (479 - i) * 60
                phase = timestamp / 60 / 23 + idx * 1.3
                load = (math.sin(phase) + 1) / 2
                rssi = -51 - idx * 4 - 10 * load + rng.uniform(-2, 2)
                latency = 10 + 105 * load + idx * 3 + rng.uniform(-5, 5)
                loss = max(0, 5 * load - 1 + rng.uniform(-0.3, 0.3))
                items.append(
                    {
                        "id": f"demo-{room['id']}-{timestamp}",
                        "timestamp": timestamp,
                        "room_id": room["id"],
                        "device_id": "demo-device-" + str(idx),
                        "method": "icmp",
                        "rssi": round(rssi, 1),
                        "latency_ms": round(latency, 1),
                        "loss_pct": round(loss, 1),
                        "download_mbps": round(150 - 100 * load, 1),
                        "upload_mbps": round(65 - 40 * load, 1),
                        "frequency": 5180,
                        "ap_hash": "demo-ap-" + str(idx),
                    }
                )
        return self.ingest(items, "demo")

    def import_csv(self, text, source):
        if len(text) > 5_000_000:
            raise ValueError("CSV 上限為 5 MB。")
        reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
        required = {"timestamp", "room_id", "device_id", "rssi", "latency_ms", "loss_pct"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError("CSV 缺少必要欄位：" + ",".join(sorted(required)))
        items = []
        for i, row in enumerate(reader):
            if i >= 10000:
                raise ValueError("CSV 單次最多 10,000 筆。")
            if not row.get("method"):
                row["method"] = "icmp"
            if row.get("source") and row["source"] != source:
                raise ValueError("CSV 資料來源與目前資料集不同，請先切換資料集。")
            if not row.get("timestamp"):
                raise ValueError("CSV 缺少量測時間。")
            if row["timestamp"].replace(".", "", 1).isdigit():
                row["timestamp"] = float(row["timestamp"])
            items.append(row)
        return self.ingest(items, source)

    def export_csv(self, source):
        self.source_check(source)
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(CSV_FIELDS + ["score", "source"])
        with self.connect() as con:
            for row in con.execute(
                "SELECT * FROM measurements WHERE source=? ORDER BY timestamp", (source,)
            ):
                d = dict(row)
                d["timestamp"] = datetime.fromtimestamp(d["timestamp"], UTC).isoformat()
                values = []
                for field in CSV_FIELDS + ["score", "source"]:
                    v = d.get(field)
                    if isinstance(v, str) and v.startswith(("=", "+", "-", "@", "\t", "\r")):
                        v = "'" + v
                    values.append(v)
                writer.writerow(values)
        return ("\ufeff" + buffer.getvalue()).encode("utf-8")

    def history(self, source, room_id, day=""):
        self.source_check(source)
        if room_id not in {r["id"] for r in self.room_list()}:
            raise ValueError("請選擇可用的量測區域。")
        if day:
            try:
                parsed = datetime.strptime(day, "%Y-%m-%d")
                if parsed.strftime("%Y-%m-%d") != day:
                    raise ValueError()
            except ValueError:
                raise ValueError("日期格式應為 YYYY-MM-DD。")
        with self.connect() as con:
            days = [
                r[0]
                for r in con.execute(
                    "SELECT DISTINCT date(timestamp,'unixepoch','+8 hours') AS day FROM measurements WHERE source=? AND room_id=? ORDER BY day DESC",
                    (source, room_id),
                )
            ]
            day = day or (days[0] if days else "")
            if not day:
                return {
                    "days": days,
                    "day": "",
                    "rows": [],
                    "device_id": None,
                    "method": None,
                    "timezone": "Asia/Taipei",
                }
            start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=TZ).timestamp()
            end = start + 86400
            last = con.execute(
                "SELECT device_id,method FROM measurements WHERE source=? AND room_id=? AND timestamp>=? AND timestamp<? ORDER BY timestamp DESC,id DESC LIMIT 1",
                (source, room_id, start, end),
            ).fetchone()
            rows = (
                [
                    dict(r)
                    for r in con.execute(
                        "SELECT * FROM measurements WHERE source=? AND room_id=? AND device_id=? AND method=? AND timestamp>=? AND timestamp<? ORDER BY timestamp,id",
                        (source, room_id, last["device_id"], last["method"], start, end),
                    )
                ]
                if last
                else []
            )
        return {
            "days": days,
            "day": day,
            "rows": rows,
            "device_id": last["device_id"] if last else None,
            "method": last["method"] if last else None,
            "timezone": "Asia/Taipei",
        }
