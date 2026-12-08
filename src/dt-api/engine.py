# -*- coding: utf-8 -*-
"""數位分身的查詢引擎：只用 t0 當下已到達的資料回答「這一區現在如何」。

門檻與 QoI 一律取自 pipeline.py，不在這裡另寫一份，否則兩邊會慢慢分岔。

三個刻意的選擇：
1. 伺服器啟動時就把未到達的樣本丟掉，後面的程式碼拿不到未來資料。
2. 只用已結束的時間格。14:05 時 14:00 那格還沒結束，內容不完整。
3. 沒通過 QoI 時回 null，不猜。沒有資料不等於網路很好。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis"))
import pipeline  # noqa: E402

BIN = pd.Timedelta(pipeline.BIN)
TZ = "Asia/Taipei"


@dataclasses.dataclass(frozen=True)
class EngineConfig:
    """以下三個值都是提案，由負責的組員定案後修改（見 專題/API實作說明.md 第六節）。"""
    qoi: pipeline.QoISpec = dataclasses.field(default_factory=pipeline.QoISpec)
    max_age: pd.Timedelta = pd.Timedelta(minutes=30)   # 超過就視為資料過期（林柏璋）
    anchor_ratio: float = 2.0     # 錨點與一般手機 RTT 相差幾倍算不一致（莊育綸）
    anchor_min_diff_ms: float = 50.0  # 而且差距至少幾 ms，避免低延遲時放大雜訊（莊育綸）
    level: float = 0.9
    bootstrap: int = 1000


def iso(ts: pd.Timestamp | None) -> str | None:
    return None if ts is None else ts.tz_convert(TZ).isoformat()


def visible_samples(raw: pd.DataFrame, t0: pd.Timestamp) -> pd.DataFrame:
    """t0 當下伺服器真的看得到的樣本：已量測，而且已經上傳到達。"""
    df = raw.copy()
    df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True, format="mixed")
    delay = pd.to_timedelta(df.get("upload_delay_s", pd.Series(0.0, index=df.index)).fillna(0.0),
                            unit="s")
    return df[(df["ts_utc"] < t0) & (df["ts_utc"] + delay <= t0) & (df["method"] != "error")]


def margin(rtt_ms: float, loss_rate: float) -> float:
    """品質餘裕：離「劣化」界線還有多遠，以界線為 1 正規化，取兩個指標中較緊的。

    > 0 表示未劣化，<= 0 表示劣化，與 pipeline._grade 的 FAIR 界線完全一致。
    這是提案，正式定義由林柏璋決定。
    """
    return float(min((pipeline.FAIR["rtt_ms"] - rtt_ms) / pipeline.FAIR["rtt_ms"],
                     (pipeline.FAIR["loss_rate"] - loss_rate) / pipeline.FAIR["loss_rate"]))


def grade(rtt_ms: float, loss_rate: float) -> str:
    return str(pipeline._grade(pd.Series([rtt_ms]), pd.Series([loss_rate])).iloc[0])


def cluster_bootstrap(values: pd.Series, devices: pd.Series, level: float, b: int,
                      seed_text: str) -> tuple[float | None, float | None]:
    """以手機為單位重抽樣的區間。同一支手機的樣本彼此相關，逐筆重抽會把區間算得太窄。

    少於兩支手機時無從估計手機之間的差異，回 (None, None)。
    這是現況平均值的不確定度，不是預測區間；預測區間在第二批以 conformal 校準。
    """
    mask = values.notna()
    grouped = values[mask].groupby(devices[mask]).agg(["sum", "count"])
    if len(grouped) < 2:
        return None, None
    seed = int.from_bytes(hashlib.sha256(seed_text.encode()).digest()[:8], "big")
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(grouped), size=(b, len(grouped)))
    sums, counts = grouped["sum"].to_numpy(float), grouped["count"].to_numpy(float)
    means = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    tail = (1 - level) / 2
    return float(np.quantile(means, tail)), float(np.quantile(means, 1 - tail))


def anchor_flag(cell: pd.DataFrame, cfg: EngineConfig) -> bool | None:
    """錨點與一般手機是否不一致。少了任一方就無從比對，回 null，與 false 意義不同。"""
    is_anchor = cell["is_anchor"].astype(bool)
    a, c = cell.loc[is_anchor, "rtt_ms"].dropna(), cell.loc[~is_anchor, "rtt_ms"].dropna()
    if a.empty or c.empty:
        return None
    a_m, c_m = float(a.mean()), float(c.mean())
    low, high = sorted((a_m, c_m))
    return bool(high - low >= cfg.anchor_min_diff_ms and high >= cfg.anchor_ratio * max(low, 1e-9))


class ReplayEngine:
    def __init__(self, snapshot_dir: Path | str, t0: str | pd.Timestamp,
                 cfg: EngineConfig | None = None, raw: pd.DataFrame | None = None):
        self.dir = Path(snapshot_dir)
        self.t0 = pd.Timestamp(t0)
        if self.t0.tzinfo is None:
            raise ValueError("t0 必須帶時區")
        self.t0 = self.t0.tz_convert("UTC")
        self.cfg = cfg or EngineConfig()
        self.zones = json.loads((self.dir / "zones.json").read_text(encoding="utf-8"))
        path = self.dir / "samples.csv"
        self.snapshot_sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
        if raw is None:
            raw = pd.read_csv(path)
        # 從這一行以後，整個物件都拿不到 t0 之後的資料
        self._samples = visible_samples(raw, self.t0)
        del raw

    def has_zone(self, zone: str) -> bool:
        return any(z["zone"] == zone for z in self.zones)

    def latest_as_of(self) -> pd.Timestamp | None:
        done = self._samples[self._samples["ts_utc"].dt.floor(BIN) + BIN <= self.t0]
        return None if done.empty else done["ts_utc"].max().floor(BIN) + BIN

    def status(self, zone: str) -> dict:
        """一區的現況，欄位對應 ZoneStatus（server.py）。"""
        df = self._samples[self._samples["zone"] == zone]
        bins = df["ts_utc"].dt.floor(BIN)
        done = df[bins + BIN <= self.t0]
        result = {"zone": zone, "now": iso(self.t0), "as_of": None, "interval_level": self.cfg.level,
                  "estimates": {"rtt_ms": _empty(), "loss_rate": _empty(), "throughput_mbps": _empty()},
                  "grade": None, "margin": None, "n_samples": 0, "n_devices": 0,
                  "qoi_ok": False, "qoi_reason": ["no_data"], "anchor_flag": None}
        if done.empty:
            return result

        last_bin = done["ts_utc"].dt.floor(BIN).max()
        cell = done[done["ts_utc"].dt.floor(BIN) == last_bin]
        as_of = last_bin + BIN
        row = pipeline.add_qoi(pipeline.to_bins(cell), self.cfg.qoi).iloc[0]

        reasons = []
        if row["n_samples"] < self.cfg.qoi.min_samples:
            reasons.append("insufficient_samples")
        if row["n_devices"] < self.cfg.qoi.min_devices:
            reasons.append("insufficient_devices")
        if not row["qoi_timeliness_ok"]:
            reasons.append("late_upload")
        if not row["qoi_completeness_ok"]:
            reasons.append("missing_fields")
        if not row["qoi_accuracy_ok"]:
            reasons.append("anchor_mismatch")
        if self.t0 - as_of > self.cfg.max_age:
            reasons.append("stale")

        result.update(as_of=iso(as_of), n_samples=int(row["n_samples"]),
                      n_devices=int(row["n_devices"]), qoi_ok=not reasons, qoi_reason=reasons,
                      anchor_flag=anchor_flag(cell, self.cfg))
        if reasons:                       # 與 pipeline.apply_qoi_filter 一致：未達標就不給值
            return result

        rtt, loss = float(row["rtt_mean"]), float(row["loss_rate"])
        result["grade"] = grade(rtt, loss)
        result["margin"] = round(margin(rtt, loss), 4)
        base = f"{self.snapshot_sha256}|{zone}|{as_of.isoformat()}"
        lost = cell["lost"].astype(float)
        est = {"rtt_ms": (rtt, cell["rtt_ms"]), "loss_rate": (loss, lost)}
        for name, (value, series) in est.items():
            lo, hi = cluster_bootstrap(series, cell["device_id"], self.cfg.level,
                                       self.cfg.bootstrap, f"{base}|{name}")
            result["estimates"][name] = {"value": round(value, 4), "lo": _round(lo), "hi": _round(hi)}
        tp = row["throughput_mean"]
        if pd.notna(tp):
            result["estimates"]["throughput_mbps"] = {"value": round(float(tp), 4), "lo": None, "hi": None}
        return result


def _empty() -> dict:
    return {"value": None, "lo": None, "hi": None}


def _round(x: float | None) -> float | None:
    return None if x is None else round(x, 4)
