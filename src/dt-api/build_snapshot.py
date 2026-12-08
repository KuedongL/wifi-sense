# -*- coding: utf-8 -*-
"""產生凍結快照：samples.csv（伺服器可讀）＋ oracle.json（只有 checker 可讀）。

用法：python build_snapshot.py snapshots/synthetic_v1

⚠️ 合成資料只驗證程式流通，任何數字都不可以寫進論文或報告（見 synthetic.py）。

情境注入（計畫書 4.7）：在同一個時段埋入已知根因的事件，根因標籤就是 D4 的真值。
窗口內的資料整段重寫，避免與 synthetic.py 隨機產生的事故重疊，真值才不會含糊。
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis"))
import synthetic  # noqa: E402

T0 = pd.Timestamp("2027-09-08T10:30:00Z")
WINDOW_BINS = 6  # 情境窗口 60 分鐘，每格 10 分鐘

ZONE_INFO = [
    {"zone": "library_2f", "name": "圖書館二樓", "building": "圖書館"},
    {"zone": "eng_3f", "name": "工程館三樓", "building": "工程館"},
    {"zone": "admin_1f", "name": "行政大樓一樓", "building": "行政大樓"},
    {"zone": "canteen", "name": "餐廳", "building": None},
    {"zone": "dorm_a", "name": "A 棟宿舍", "building": "A 棟宿舍"},
]

SCENARIOS = {
    "library_2f": {"truth": "normal", "expected_ticket_cause": None, "expected_notify": False},
    "canteen": {"truth": "network_degradation", "expected_ticket_cause": "network_degradation",
                "expected_notify": True},
    "admin_1f": {"truth": "insufficient_data", "expected_ticket_cause": None, "expected_notify": False},
    "eng_3f": {"truth": "measurement_anomaly", "expected_ticket_cause": "measurement_anomaly",
               "expected_notify": False},
}


def _row(rng, ts, device, is_anchor, zone, rtt, lost) -> dict:
    return {"ts_utc": ts.isoformat(), "device_id": device, "is_anchor": is_anchor, "zone": zone,
            "method": "passive", "rssi_dbm": float(rng.normal(-58, 2)), "rtt_ms": float(rtt),
            "lost": int(lost), "throughput_mbps": float(rng.normal(30, 3)),
            "upload_delay_s": float(rng.uniform(5, 30))}


def _inject(raw: pd.DataFrame, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed + 1)
    bins = [T0 - pd.Timedelta(minutes=10 * k) for k in range(WINDOW_BINS, 0, -1)]
    start, end = bins[0], T0
    ts = pd.to_datetime(raw["ts_utc"], utc=True, format="mixed")
    in_window = raw["zone"].isin(SCENARIOS) & (ts >= start) & (ts < end)
    rows = []
    for i, b in enumerate(bins):
        ramp = (i + 1) / WINDOW_BINS
        for zone, sc in SCENARIOS.items():
            truth = sc["truth"]
            if truth == "insufficient_data":        # 只有一筆，低於 N
                rows.append(_row(rng, b, "dev-00", 0, zone, rng.normal(50, 5), 0))
                continue
            crowd = {"normal": 45.0, "network_degradation": 45.0 + 575.0 * ramp,
                     "measurement_anomaly": 45.0}[truth]
            loss = 0.25 * ramp if truth == "network_degradation" else 0.0
            for d in range(4):
                for _ in range(2):
                    rows.append(_row(rng, b, f"dev-{d:02d}", 0, zone,
                                     crowd * rng.lognormal(0, 0.05), rng.random() < loss))
            anchor = {"normal": 45.0, "network_degradation": crowd,
                      "measurement_anomaly": 500.0}[truth]   # 錨點偏移
            rows.append(_row(rng, b, f"anchor-{zone}", 1, zone, anchor, 0))
    out = pd.concat([raw[~in_window], pd.DataFrame(rows)], ignore_index=True)
    out["_t"] = pd.to_datetime(out["ts_utc"], utc=True, format="mixed")
    return out.sort_values(["_t", "zone", "device_id"], kind="stable").drop(columns="_t")


def build(out_dir: Path, seed: int = 0, days: int = 14) -> str:
    out_dir.mkdir(parents=True, exist_ok=True)
    raw = _inject(synthetic.make_raw(days=days, seed=seed), seed)
    path = out_dir / "samples.csv"
    raw.to_csv(path, index=False, lineterminator="\n", float_format="%.6f")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    (out_dir / "zones.json").write_text(json.dumps(ZONE_INFO, ensure_ascii=False, indent=1),
                                        encoding="utf-8")
    (out_dir / "manifest.json").write_text(json.dumps(
        {"kind": "synthetic", "seed": seed, "days": days, "t0": T0.isoformat(),
         "samples_sha256": digest}, indent=1), encoding="utf-8")
    (out_dir / "oracle.json").write_text(json.dumps(
        {"t0": T0.isoformat(), "scenarios": SCENARIOS}, indent=1), encoding="utf-8")
    return digest


if __name__ == "__main__":
    print(build(Path(sys.argv[1] if len(sys.argv) > 1 else "snapshots/synthetic_v1")))
