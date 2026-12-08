# -*- coding: utf-8 -*-
"""合成資料產生器：讓分析管線在真實資料到來之前就能跑通、被測試。

## 為什麼需要它

管線寫完卻沒資料可跑，等於沒寫——錯誤會累積到真實資料進來的那天才一次爆發，
而那時已經沒有時間慢慢修。合成資料讓程式的錯**現在**就抓完。

## 它刻意模擬的三件事

1. **不均勻的覆蓋**——各區域、各時段的樣本數差很多，有些格完全沒有。
   這是機會式群眾感測的本質，也正是 Sparse MCS 的靜態感測器資料**沒有**的性質。
2. **裝置數與樣本數不成比例**——某些格是同一台裝置狂送，某些格是多台各送一筆。
   沒有這個，`n_devices` 這條路徑永遠測不到。
3. **會劣化的時段**——午休與傍晚人多時 RTT 上升，讓預警任務有東西可預警。

## ⚠️ 這不是模擬研究

合成資料**只用來驗證程式流通**，任何數字都不可以出現在論文或報告裡。
本研究與 Chen [8] 的差異化之一就是「[8] 僅模擬驗證」，
拿合成資料當結果等於自己拆掉那條。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

ZONES = ["library_2f", "eng_3f", "admin_1f", "canteen", "dorm_a"]


def _incident_windows(rng, days: int, per_day: float = 0.8) -> dict[tuple[int, str, int], float]:
    """隨機產生「事故時段」：某區某天某段時間網路真的爛掉（RTT 衝破 300ms）。

    **沒有這個，預警路徑根本測不到。** 2026-08-05 首次跑合成資料時，
    RTT 幾乎不超過 FAIR 門檻（300ms），於是 precision／recall 大量 NaN——
    看起來像程式有問題，其實是**資料裡沒有東西可以預警**。

    事故長度 3–9 格（30–90 分鐘），足以形成「事件」而不只是單格抖動。

    ⚠️ **事故前要有漸進期。** 第一版讓 RTT 從 45ms 瞬間跳到 620ms，
    結果 `event_recall` 幾乎是 0——**那不是模型爛，是瞬間發生的事件本來就預測不到**。
    真實的壅塞是慢慢累積的（人陸續進來、流量逐步上升），
    預警系統能成立正是因為有這段徵兆期。

    回傳 {(天, 區, 格): 嚴重度 0–1}：徵兆期由 0 爬到 1，全面劣化期固定為 1。
    """
    out: dict[tuple[int, str, int], float] = {}
    for d in range(days):
        for _ in range(rng.poisson(per_day)):
            zone = ZONES[rng.integers(len(ZONES))]
            start_bin = int(rng.integers(6 * 6, 22 * 6))     # 06:00–22:00 之間
            ramp = int(rng.integers(3, 7))       # 漸進期 30–60 分鐘
            length = int(rng.integers(3, 10))    # 全面劣化 30–90 分鐘
            for k in range(ramp):                # 徵兆期：嚴重度由 0 爬到 1
                out[(d, zone, start_bin + k)] = (k + 1) / (ramp + 1)
            for k in range(length):
                out[(d, zone, start_bin + ramp + k)] = 1.0
    return out


def make_raw(days: int = 14, seed: int = 0, n_devices: int = 12,
             n_anchors: int = 5) -> pd.DataFrame:
    """產生逐筆量測，欄位與 `pipeline.RAW_COLUMNS` 一致。"""
    rng = np.random.default_rng(seed)
    start = pd.Timestamp("2027-09-01 00:00", tz="UTC")
    incidents = _incident_windows(rng, days)
    rows = []

    # 錨點：每區一台，固定回報 → 保證每格至少有它
    for d in range(days):
        for zi, zone in enumerate(ZONES):
            for minute in range(0, 24 * 60, 10):
                ts = start + pd.Timedelta(days=d, minutes=minute)
                if rng.random() < 0.9:      # 錨點也會偶爾漏（斷電、重開機）
                    bad = incidents.get((d, zone, minute // 10), 0.0)
                    rows.append(_sample(rng, ts, f"anchor-{zi}", 1, zone, minute, bad))

    # 一般參與者：只在有人的時段出現，且分布極不均勻
    for d in range(days):
        for zone in ZONES:
            for minute in range(0, 24 * 60, 10):
                ts = start + pd.Timedelta(days=d, minutes=minute)
                k = _crowd_size(rng, zone, minute, (start + pd.Timedelta(days=d)).day_of_week)
                if k == 0:
                    continue
                # 刻意讓「樣本數」與「裝置數」脫鉤：
                # 一半的格子是少數裝置狂送，另一半是多台各送一兩筆
                if rng.random() < 0.5:
                    devs = rng.choice(n_devices, size=1)
                    reps = k
                else:
                    devs = rng.choice(n_devices, size=min(k, n_devices), replace=False)
                    reps = 1
                bad = incidents.get((d, zone, minute // 10), 0.0)
                for dev in devs:
                    for _ in range(reps):
                        rows.append(_sample(rng, ts, f"dev-{dev:02d}", 0, zone, minute, bad))

    df = pd.DataFrame(rows)
    return df.sort_values("ts_utc").reset_index(drop=True)


def _crowd_size(rng, zone: str, minute: int, dow: int) -> int:
    """幾個人在這一格量測。刻意做出時段與星期的結構，讓模型有東西可學。"""
    hour = minute // 60
    if dow >= 5:                       # 週末人少
        base = 0.4
    elif 8 <= hour < 18:
        base = 3.0
    elif 18 <= hour < 22:
        base = 1.5
    else:
        base = 0.15
    mult = {"library_2f": 1.6, "eng_3f": 1.2, "admin_1f": 0.5,
            "canteen": 1.0, "dorm_a": 0.8}[zone]
    if zone == "canteen" and hour in (11, 12, 17, 18):
        mult *= 4                      # 用餐尖峰
    if zone == "admin_1f" and not (8 <= hour < 17):
        mult *= 0.05                   # 下班後幾乎沒人 → 製造大量空格
    return int(rng.poisson(base * mult))


def _sample(rng, ts, device_id: str, is_anchor: int, zone: str, minute: int,
            incident: float = 0.0) -> dict:
    """一筆量測。

    三種狀態：正常、尖峰壅塞、**事故**。只有事故會穩定衝破 FAIR 門檻（300ms），
    形成可預警的「事件」；尖峰只是變慢。
    """
    hour = minute // 60
    congested = (11 <= hour < 13) or (17 <= hour < 20)
    if incident > 0:
        # 徵兆期 severity<1：RTT 由正常水準漸進拉高到 620ms，讓模型有東西可學
        base = 45.0 + (620.0 - 45.0) * incident
        sigma = 0.30
    elif congested:
        base, sigma = 140.0, 0.45
    else:
        base, sigma = 45.0, 0.45
    rtt = rng.lognormal(mean=np.log(base), sigma=sigma)
    loss = rng.random() < (0.25 * incident if incident > 0
                           else 0.06 if congested else 0.01)
    rssi = rng.normal(-58 if zone != "dorm_a" else -68, 6)
    return {
        "ts_utc": ts.isoformat(),
        "device_id": device_id,
        "is_anchor": is_anchor,
        "zone": zone,
        "method": "passive",
        "rssi_dbm": float(rssi),
        "rtt_ms": float(rtt),
        "lost": int(loss),
        "throughput_mbps": float(max(0.5, rng.normal(45 if not congested else 12, 8))),
        "upload_delay_s": float(abs(rng.normal(20, 15))),
    }


if __name__ == "__main__":
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    raw = make_raw(days=7)
    print(f"合成 {len(raw):,} 筆，{raw['zone'].nunique()} 區，"
          f"{raw['device_id'].nunique()} 台裝置")
