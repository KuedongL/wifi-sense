"""Latest project milestones, collector provenance and forward warning validation."""

import json
import time
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from itertools import pairwise

from .core import Workspace

TZ = timezone(timedelta(hours=8))
MILESTONES = [
    {
        "id": "prototype",
        "title": "原型串接完成",
        "period": "2026 年 11～12 月",
        "standard": "App、錨點裝置與儀表板串接；取得場域同意後，在臺東大學宿舍連續試測至少 14 天。",
    },
    {
        "id": "validation",
        "title": "預測驗證與系統修正",
        "period": "2027 年 1～2 月",
        "standard": "在指定提前時間發出品質預警，以後續實測驗證準確度與異常通知。",
    },
    {
        "id": "pilot",
        "title": "小規模試用",
        "period": "2027 年 2～3 月",
        "standard": "1～2 個合作場域完成安裝、資料蒐集與首份品質報告，取得管理人員回饋。",
    },
    {
        "id": "preparation",
        "title": "募資準備完成",
        "period": "2027 年 3 月",
        "standard": "完成募資頁面、影片、成本、回饋方案、交付條件及支持名單。",
    },
    {
        "id": "campaign",
        "title": "募資正式上線",
        "period": "2027 年 4～5 月",
        "standard": "目標 NT$200,000；更新進度並確認實收金額、方案數量與交付名單。",
    },
]
DEFAULT = {
    "site_name": "尚未設定場域",
    "room_id": "",
    "consent_recorded": False,
    "trial_start": "",
    "warning_threshold": 60,
    "milestones": {m["id"]: "todo" for m in MILESTONES},
    "feedback": "",
}


class Research:
    def __init__(self, core: Workspace):
        self.core = core
        self.init()

    def init(self):
        with self.core.connect() as con:
            con.executescript("""
      CREATE TABLE IF NOT EXISTS forward_predictions(
       id TEXT PRIMARY KEY, input_id TEXT NOT NULL, model_id TEXT NOT NULL, source TEXT NOT NULL,
       room_id TEXT NOT NULL, device_id TEXT NOT NULL, method TEXT NOT NULL,
       horizon INTEGER NOT NULL, input_at REAL NOT NULL, due_at REAL NOT NULL, created_at REAL NOT NULL,
       input_score REAL NOT NULL, predicted_score REAL NOT NULL, threshold REAL NOT NULL,
       actual_id TEXT,actual_score REAL,actual_at REAL,status TEXT NOT NULL DEFAULT 'pending',
       UNIQUE(input_id,model_id,horizon));
      CREATE INDEX IF NOT EXISTS forward_due ON forward_predictions(status,due_at);
      """)
            con.execute(
                "INSERT OR IGNORE INTO settings VALUES(?,?)",
                ("research-project", json.dumps(DEFAULT, ensure_ascii=False)),
            )

    def config(self):
        with self.core.connect() as con:
            row = con.execute("SELECT value FROM settings WHERE key='research-project'").fetchone()
        return json.loads(row[0]) if row else dict(DEFAULT)

    def save_config(self, body):
        old = self.config()
        new = {**old}
        for key in ("site_name", "feedback", "room_id", "trial_start"):
            if key in body:
                new[key] = str(body[key]).strip()
        if not 1 <= len(new["site_name"]) <= 80 or len(new["feedback"]) > 2000:
            raise ValueError("場域名稱需為 1–80 字，回饋最多 2,000 字。")
        if new["room_id"] and new["room_id"] not in {r["id"] for r in self.core.room_list()}:
            raise ValueError("請選擇已登錄的試測區域。")
        if new["trial_start"]:
            try:
                datetime.strptime(new["trial_start"], "%Y-%m-%d")
            except ValueError:
                raise ValueError("試測起始日期格式應為 YYYY-MM-DD。")
        if "consent_recorded" in body:
            if not isinstance(body["consent_recorded"], bool):
                raise ValueError("場域同意欄位需為布林值。")
            new["consent_recorded"] = body["consent_recorded"]
        new["warning_threshold"] = self.core.finite(
            body.get("warning_threshold", old["warning_threshold"]), "預警分數門檻", 1, 99
        )
        if "milestones" in body:
            if not isinstance(body["milestones"], dict):
                raise ValueError("里程碑格式不正確。")
            for key, value in body["milestones"].items():
                if key not in DEFAULT["milestones"] or value not in ("todo", "in_progress", "done"):
                    raise ValueError("里程碑狀態不正確。")
            new["milestones"] = {**old["milestones"], **body["milestones"]}
        with self.core.connect() as con:
            con.execute(
                "UPDATE settings SET value=? WHERE key=?",
                (json.dumps(new, ensure_ascii=False), "research-project"),
            )
        return new

    def field_stats(self):
        cfg = self.config()
        room = cfg["room_id"]
        start = (
            datetime.strptime(cfg["trial_start"], "%Y-%m-%d").replace(tzinfo=TZ).timestamp()
            if cfg["trial_start"]
            else 0
        )
        where = "m.source=? AND m.timestamp>=?"
        params = ["real", start]
        if room:
            where += " AND m.room_id=?"
            params.append(room)
        with self.core.connect() as con:
            rows = [
                dict(r)
                for r in con.execute(
                    "SELECT m.timestamp,m.device_id,m.collector AS role FROM measurements m WHERE "
                    + where
                    + " ORDER BY m.timestamp",
                    params,
                )
            ]
            devices = [
                dict(r)
                for r in con.execute(
                    "SELECT c.*,r.name AS room_name FROM collector_registry c LEFT JOIN rooms r ON r.id=c.room_id ORDER BY c.seen_at DESC"
                )
            ]
        days = {datetime.fromtimestamp(r["timestamp"], TZ).strftime("%Y-%m-%d") for r in rows}
        groups = defaultdict(list)
        for row in rows:
            groups[row["device_id"]].append(row["timestamp"])
        longest = 0
        longest_gap = 0
        for timestamps in groups.values():
            run_start = timestamps[0]
            for a, b in pairwise(timestamps):
                gap = b - a
                longest_gap = max(longest_gap, gap)
                if gap > 120:
                    longest = max(longest, a - run_start)
                    run_start = b
            longest = max(longest, timestamps[-1] - run_start)
        roles = {r["role"] for r in rows}
        span = rows[-1]["timestamp"] - rows[0]["timestamp"] if rows else 0
        return {
            "count": len(rows),
            "days_with_samples": len(days),
            "span_days": round(span / 86400, 2),
            "longest_continuous_days": round(longest / 86400, 3),
            "longest_gap_minutes": round(longest_gap / 60, 2),
            "android_seen": "android" in roles,
            "anchor_seen": "anchor" in roles,
            "fourteen_days_reached": bool(
                cfg["room_id"]
                and cfg["consent_recorded"]
                and cfg["trial_start"]
                and longest >= 14 * 86400
                and "android" in roles
                and "anchor" in roles
            ),
            "devices": devices,
            "first_at": rows[0]["timestamp"] if rows else None,
            "last_at": rows[-1]["timestamp"] if rows else None,
            "continuity_rule": "同一裝置相鄰樣本不超過 120 秒；不能用零散日期當作連續 14 天。",
        }

    def evaluate_forward(self):
        with self.core.connect() as con:
            rows = list(
                con.execute(
                    "SELECT * FROM forward_predictions WHERE status IN ('pending','missing') AND due_at<=?",
                    (time.time(),),
                )
            )
            for event in rows:
                actual = con.execute(
                    "SELECT id,score,timestamp FROM measurements WHERE source=? AND room_id=? AND device_id=? AND method=? AND timestamp>=? AND timestamp<=? ORDER BY timestamp LIMIT 1",
                    (
                        event["source"],
                        event["room_id"],
                        event["device_id"],
                        event["method"],
                        event["due_at"],
                        event["due_at"] + 60,
                    ),
                ).fetchone()
                if actual:
                    con.execute(
                        "UPDATE forward_predictions SET actual_id=?,actual_score=?,actual_at=?,status='validated' WHERE id=?",
                        (actual["id"], actual["score"], actual["timestamp"], event["id"]),
                    )
                elif time.time() > event["due_at"] + 60:
                    con.execute(
                        "UPDATE forward_predictions SET status='missing' WHERE id=?", (event["id"],)
                    )

    def capture_forward(self, source="real"):
        # Capture before target time, freeze the prediction, and validate later against a new sample.
        threshold = self.config()["warning_threshold"]
        for horizon in (5, 10, 15):
            snapshot = self.core.snapshot(source, horizon)
            with self.core.connect() as con:
                for room in snapshot["rooms"]:
                    d = room["latest"]
                    f = room["forecast"]
                    if not d or not f or f.get("state") != "ready" or f["at"] <= time.time():
                        continue
                    con.execute(
                        "INSERT OR IGNORE INTO forward_predictions(id,input_id,model_id,source,room_id,device_id,method,horizon,input_at,due_at,created_at,input_score,predicted_score,threshold) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            uuid.uuid4().hex,
                            d["id"],
                            f["model_id"],
                            source,
                            room["id"],
                            d["device_id"],
                            d["method"],
                            horizon,
                            d["timestamp"],
                            f["at"],
                            time.time(),
                            d["score"],
                            f["score"],
                            threshold,
                        ),
                    )
        self.evaluate_forward()

    def validation(self, source="real", horizon=5, room_id=""):
        self.core.source_check(source)
        if horizon not in (5, 10, 15):
            raise ValueError("預測時間須為 5、10 或 15 分鐘。")
        with self.core.connect() as con:
            clause = " AND p.room_id=?" if room_id else ""
            params = (source, horizon, room_id) if room_id else (source, horizon)
            data = [
                dict(r)
                for r in con.execute(
                    "SELECT p.*,r.name AS room_name FROM forward_predictions p JOIN rooms r ON r.id=p.room_id WHERE source=? AND horizon=?"
                    + clause
                    + " ORDER BY created_at DESC",
                    params,
                )
            ]
        checked = [r for r in data if r["status"] == "validated"]
        tp = fp = fn = tn = 0
        for r in checked:
            predicted = r["predicted_score"] < r["threshold"]
            actual = r["actual_score"] < r["threshold"]
            if predicted and actual:
                tp += 1
            elif predicted:
                fp += 1
            elif actual:
                fn += 1
            else:
                tn += 1
        mae = (
            sum(abs(r["predicted_score"] - r["actual_score"]) for r in checked) / len(checked)
            if checked
            else None
        )
        baseline = (
            sum(abs(r["input_score"] - r["actual_score"]) for r in checked) / len(checked)
            if checked
            else None
        )
        return {
            "source": source,
            "horizon": horizon,
            "rows": data[:100],
            "validated": len(checked),
            "pending": sum(r["status"] == "pending" for r in data),
            "missing": sum(r["status"] == "missing" for r in data),
            "mae": mae,
            "baseline_mae": baseline,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "tn": tn,
        }

    def project(self):
        return {
            "config": self.config(),
            "milestones": MILESTONES,
            "field": self.field_stats(),
            "version": "1.1",
            "product": "WiFi-Sense",
        }

    def report(self, source="real", horizon=5):
        snap = self.core.snapshot(source, horizon)
        val = self.validation(source, horizon)
        cfg = self.config()
        field = self.field_stats()
        now = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
        fmt = lambda value: "尚無結果" if value is None else f"{value:.2f}"
        lines = [
            "# WiFi-Sense 網路品質報告",
            "",
            f"產生時間：{now}",
            f"場域：{cfg['site_name']}",
            f"資料集：{'實測資料' if source == 'real' else '示範資料（不可作為場域驗收證據）'}",
            f"量測筆數：{snap['total']}",
            "",
            "## 各區域最後紀錄",
            "",
            "| 區域 | 品質分數 | RSSI dBm | 延遲 ms | 遺失率 % | 狀態 |",
            "| --- | ---: | ---: | ---: | ---: | --- |",
        ]
        for room in snap["rooms"]:
            name = room["name"].replace("|", "／").replace("\n", " ")
            d = room["latest"]
            if not d:
                lines.append(f"| {name} | — | — | — | — | 尚無資料 |")
                continue
            lines.append(
                f"| {name} | {d['score']:.1f} | {d['rssi']:.1f} | {d['latency_ms']:.1f} | {d['loss_pct']:.1f} | {'過期' if room.get('stale') else '五分鐘內更新'} |"
            )
        lines += [
            "",
            "## 預警後續實測驗證",
            "",
            f"提前時間：{horizon} 分鐘",
            f"已取得後續量測：{val['validated']} 組；等待：{val['pending']} 組；缺少後續量測：{val['missing']} 組。",
            f"模型 MAE：{fmt(val['mae'])}；目前值基準 MAE：{fmt(val['baseline_mae'])}。",
            f"正確預警：{val['tp']}；誤報：{val['fp']}；漏報：{val['fn']}。",
            "",
            "## 試測狀態",
            "",
            f"場域同意：{'已由使用者記錄' if cfg['consent_recorded'] else '尚未記錄'}",
            f"最長連續蒐集：{field['longest_continuous_days']} 天（同裝置相鄰樣本不超過 120 秒）。",
            f"Android 已有上傳：{field['android_seen']}；錨點已上傳：{field['anchor_seen']}。",
            "",
            "## 管理人員回饋",
            "",
            cfg["feedback"] or "尚未記錄。",
            "",
            "## 解讀",
            "",
            "品質分數為研究代理指標；HTTP 請求失敗率與 ICMP 封包遺失率定義不同。報告記錄資料與驗證結果，不自動宣稱已具備可靠預測能力。",
        ]
        return "\n".join(lines).encode("utf-8")

    def monitor(self, stop):
        while not stop.is_set():
            try:
                self.capture_forward("real")
                self.capture_forward("demo")
            except Exception as e:  # noqa: BLE001 - report unexpected errors at the worker boundary
                print("Forward-validation monitor: " + str(e), flush=True)
            stop.wait(30)
