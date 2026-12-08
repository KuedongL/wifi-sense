# -*- coding: utf-8 -*-
"""分析管線骨架：原始量測 → 時間格 → QoI → N 過濾 → temporal split → 模型 → 指標。

概念解釋見 `相關資料/名詞與方法解釋.md`，本檔只寫「怎麼做」與「為什麼這樣做」。

## 為什麼在拿到真實資料之前就寫這支

1. **它會逼出還缺什麼欄位。** 寫到「算每格的相異裝置數」才會發現需要 device_id
   ——2026-08-05 就是這樣補上 `device_id` 與 `is_anchor` 的。
   資料一開始累積，欄位就補不回來了。
2. **可以用合成資料跑通**（見 `synthetic.py`），不必等真資料就把程式的錯抓完。
3. ⭐ **把評估協定釘死在看到結果之前。** 若分析程式是看完資料才寫的，
   人會不自覺往「結果好看」的方向調——調時間格大小、調 N、調報哪一折。
   先寫好就沒有這個空間。計畫書已承諾 temporal split 與 persistence 底線，
   **這支程式讓那個承諾變成不可事後修改的。**

## 不可更動的設計（計畫書方法論底線）

- **temporal split，絕不隨機切分**——時序自相關強，隨機切分會造成時間洩漏
- **任何模型必須顯著優於 naive persistence 才算有效**
- **未達 QoI 規格的時間格標記為缺失，不補值**
- **N 是分析階段的可調參數**，不是蒐集階段的硬門檻

## 一個 Wi-Fi 特有的禁則

**缺測絕對不可以填 0。** RTT＝0、封包遺失＝0 是合法讀值且代表「品質極好」，
填 0 會讓模型把「沒資料」學成「網路很好」，而且完全不報錯。
（Sparse MCS 的 [34] 就是這樣編碼，在他們的溫度／車速資料上沒問題，在這裡是災難。）
本檔一律用 `NaN` 表示缺測。
"""

from __future__ import annotations

import dataclasses
import sys

import numpy as np
import pandas as pd

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass


# ── 資料契約 ────────────────────────────────────────────────────────────────
# 這裡列的欄位就是 App 端必須送上來的東西。**改這裡等於改 App 的 schema**，
# 而 schema 在正式量測開始後就改不動了（要寫 Migration，且已收的資料補不回來）。

RAW_COLUMNS = {
    "ts_utc": "量測時刻（ISO8601）",
    "device_id": "跨 session 穩定的裝置 ID —— QoI「資訊數量」維度的前提",
    "is_anchor": "是否為 MTP 錨點裝置（0/1）—— QoI「準確度」維度的比對基準",
    "zone": "區域標籤",
    "method": "scan / passive / rtt / throughput / error",
    "rssi_dbm": "訊號強度",
    "rtt_ms": "來回時間",
    "lost": "該次探測是否遺失（0/1）",
    "throughput_mbps": "吞吐量",
    "upload_delay_s": "量測到上傳的延遲 —— QoI「時效性」維度（App 端尚未提供，見 TODO）",
}

# 品質等級門檻（2026-08-04 定案，以應用需求錨定而非統計分位數）
GOOD = {"rtt_ms": 100.0, "loss_rate": 0.02}
FAIR = {"rtt_ms": 300.0, "loss_rate": 0.05}

BIN = "10min"          # 時間格大小（計畫書 4.1）
HORIZONS = [1, 3, 6]   # 預測時距 = 10 / 30 / 60 分鐘（以格數表示）


@dataclasses.dataclass
class QoISpec:
    """QoI 規格。**N 刻意是參數而非常數**——整個方法貢獻就建立在掃描它上面。"""
    min_samples: int = 3          # N：每格最低有效樣本數
    min_devices: int = 1          # 每格最低相異裝置數
    max_upload_delay_s: float = 300.0
    # ⚠️ 這裡是**聚合後**的欄位名（rssi_mean），不是原始欄位名（rssi_dbm）。
    # 2026-08-05 首次跑合成資料時就是踩在這裡：填原始欄位名會 KeyError，
    # 而錯誤訊息只說「欄位不存在」，看不出是「用錯了階段的名字」。
    required_fields: tuple = ("rssi_mean", "rtt_mean")


# ── ① 聚合成時間格 ──────────────────────────────────────────────────────────

def to_bins(raw: pd.DataFrame, bin_size: str = BIN) -> pd.DataFrame:
    """把逐筆量測聚合成「區域 × 時間格」。

    缺測一律留 NaN。**不要用 fillna(0)**（見檔頭禁則）。
    """
    df = raw.copy()
    df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True, format="mixed")
    df = df[df["method"] != "error"]
    df["bin"] = df["ts_utc"].dt.floor(bin_size)

    g = df.groupby(["zone", "bin"], sort=True)
    out = pd.DataFrame({
        # QoI 資訊數量：樣本數與**相異裝置數**要分開算，兩者意義完全不同
        # （20 筆來自 1 台 vs 20 台各 1 筆，可信度天差地遠）
        "n_samples": g.size(),
        "n_devices": g["device_id"].nunique(),
        "n_anchor_samples": g["is_anchor"].sum(),
        "rssi_mean": g["rssi_dbm"].mean(),
        "rssi_std": g["rssi_dbm"].std(),
        "rtt_mean": g["rtt_ms"].mean(),
        "rtt_p90": g["rtt_ms"].quantile(0.9),
        "loss_rate": g["lost"].mean(),
        "throughput_mean": g["throughput_mbps"].mean(),
        "upload_delay_max": g["upload_delay_s"].max() if "upload_delay_s" in df else np.nan,
    }).reset_index()

    # 補上完全沒有任何樣本的格子（那些格 groupby 根本不會產生）
    # —— 沒有它們，覆蓋率會被高估，因為分母少算了空白時段
    full = _full_grid(out, bin_size)
    out = full.merge(out, on=["zone", "bin"], how="left")
    out["n_samples"] = out["n_samples"].fillna(0).astype(int)
    out["n_devices"] = out["n_devices"].fillna(0).astype(int)
    return out


def _full_grid(binned: pd.DataFrame, bin_size: str) -> pd.DataFrame:
    zones = sorted(binned["zone"].unique())
    idx = pd.date_range(binned["bin"].min(), binned["bin"].max(), freq=bin_size)
    return pd.MultiIndex.from_product([zones, idx], names=["zone", "bin"]).to_frame(index=False)


# ── ② QoI 分數 ──────────────────────────────────────────────────────────────

def add_qoi(bins: pd.DataFrame, spec: QoISpec) -> pd.DataFrame:
    """算 QoI 四維度。每個維度給一個布林（是否達標），另給一個連續分數供分析用。

    分四個維度而非給一個總分，是因為**失敗原因不同，處置也不同**：
    樣本不足要加派錨點，時效性差要查上傳管線，準確度差要查裝置。
    混成一個分數就看不出來了。
    """
    df = bins.copy()
    df["qoi_quantity_ok"] = (df["n_samples"] >= spec.min_samples) & \
                            (df["n_devices"] >= spec.min_devices)
    df["qoi_timeliness_ok"] = df["upload_delay_max"].isna() | \
                              (df["upload_delay_max"] <= spec.max_upload_delay_s)
    df["qoi_completeness_ok"] = df[list(spec.required_fields)].notna().all(axis=1)

    # 準確度：與同格錨點讀值的差距。TODO 錨點資料到位後改成真的比對；
    # 現在只在「該格有錨點樣本」時視為可驗證，沒有錨點時不當作失敗（避免懲罰無錨點區域）
    df["qoi_accuracy_ok"] = True

    df["qoi_ok"] = (df["qoi_quantity_ok"] & df["qoi_timeliness_ok"]
                    & df["qoi_completeness_ok"] & df["qoi_accuracy_ok"])
    return df


# ── ③ 依 N 過濾（標記缺失，不補值） ─────────────────────────────────────────

def apply_qoi_filter(bins: pd.DataFrame, spec: QoISpec) -> pd.DataFrame:
    """未達規格的格子，把**量測值**設為 NaN，但保留該列。

    保留列很重要：不然時間軸會出現不等距的洞，滯後特徵會靜默錯位
    （第 t-1 列不再是「十分鐘前」）。
    """
    df = add_qoi(bins, spec)
    value_cols = ["rssi_mean", "rssi_std", "rtt_mean", "rtt_p90",
                  "loss_rate", "throughput_mean"]
    df.loc[~df["qoi_ok"], value_cols] = np.nan
    return df


def coverage(filtered: pd.DataFrame) -> dict:
    """覆蓋率 = 有效格 / 全部格。**掃描 N 時一定要同時報它**——它是 N 的直接代價。"""
    total = len(filtered)
    valid = int(filtered["qoi_ok"].sum())
    return {"total_bins": total, "valid_bins": valid,
            "coverage": valid / total if total else 0.0}


# ── ④ 特徵與預測目標 ────────────────────────────────────────────────────────

def add_features(df: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """滯後特徵、滑動視窗、時間特徵，以及 horizon 格之後的預測目標。

    **每個 zone 各自 shift**，不可跨區域——否則 A 區的未來會變成 B 區的特徵。
    """
    out = []
    for zone, g in df.sort_values("bin").groupby("zone", sort=True):
        g = g.copy()
        for lag in (1, 2, 3, 6):
            g[f"rtt_lag{lag}"] = g["rtt_mean"].shift(lag)
            g[f"rssi_lag{lag}"] = g["rssi_mean"].shift(lag)
        g["rtt_roll6_mean"] = g["rtt_mean"].rolling(6, min_periods=2).mean()
        g["rtt_roll6_std"] = g["rtt_mean"].rolling(6, min_periods=2).std()
        g["hour"] = g["bin"].dt.hour
        g["dow"] = g["bin"].dt.dayofweek
        # 預測目標：horizon 格之後的值
        g["y_rtt"] = g["rtt_mean"].shift(-horizon)
        g["y_loss"] = g["loss_rate"].shift(-horizon)
        g["y_grade"] = _grade(g["y_rtt"], g["y_loss"])
        # persistence 的預測就是「現在的值」——放進來當基線欄
        g["persistence"] = g["rtt_mean"]
        out.append(g)
    return pd.concat(out, ignore_index=True)


def _grade(rtt: pd.Series, loss: pd.Series) -> pd.Series:
    """品質等級（2026-08-04 定案）。任一為 NaN 則等級為 NaN，不猜。"""
    good = (rtt < GOOD["rtt_ms"]) & (loss < GOOD["loss_rate"])
    fair = (rtt < FAIR["rtt_ms"]) & (loss < FAIR["loss_rate"])
    g = pd.Series(np.where(good, "good", np.where(fair, "fair", "poor")), index=rtt.index)
    return g.mask(rtt.isna() | loss.isna())


# ── ⑤ temporal split + rolling origin ──────────────────────────────────────

def rolling_origin(df: pd.DataFrame, n_folds: int = 5,
                   min_train_frac: float = 0.5) -> list[tuple[pd.Index, pd.Index]]:
    """回傳 n_folds 組 (訓練索引, 測試索引)，切點依**時間**逐折後移。

    ⚠️ **絕不隨機切分。** Wi-Fi 品質短期自相關強，隨機切分會讓模型看到
    測試時段旁邊那一格，成績虛高——這叫時間洩漏，是時序研究最常見的致命錯誤。

    每折都只用「過去」預測「未來」。要比較的每個設定（每個 N、每個模型、
    每個 horizon）都要跑過**全部的折**；挑一折來報等於挑一個對自己有利的時段。
    """
    times = np.sort(df["bin"].unique())
    n = len(times)
    start = int(n * min_train_frac)
    step = max(1, (n - start) // (n_folds + 1))
    folds = []
    for k in range(1, n_folds + 1):
        cut = times[min(start + k * step, n - 1)]
        end = times[min(start + (k + 1) * step, n - 1)]
        tr = df.index[df["bin"] < cut]
        te = df.index[(df["bin"] >= cut) & (df["bin"] < end)]
        if len(tr) and len(te):
            folds.append((tr, te))
    return folds


# ── ⑥ 模型 ─────────────────────────────────────────────────────────────────

FEATURES = ["rssi_mean", "rssi_std", "rtt_mean", "rtt_p90", "loss_rate",
            "rtt_lag1", "rtt_lag2", "rtt_lag3", "rtt_lag6",
            "rssi_lag1", "rtt_roll6_mean", "rtt_roll6_std", "hour", "dow",
            "n_samples", "n_devices"]


def fit_predict(train: pd.DataFrame, test: pd.DataFrame, model: str) -> np.ndarray:
    """回傳 test 上的預測值。缺測的列由呼叫端剔除，這裡不補值。

    `persistence` 不是一個模型——它沒有訓練、沒有參數，就是「預測未來 = 現在」。
    它是**底線**：任何模型沒有顯著贏過它就不算有效（計畫書方法論底線）。
    """
    if model == "persistence":
        return test["persistence"].to_numpy()

    from sklearn.ensemble import RandomForestRegressor
    from sklearn.linear_model import Ridge

    cols = [c for c in FEATURES if c in train.columns]
    xtr, ytr = train[cols].to_numpy(), train["y_rtt"].to_numpy()
    xte = test[cols].to_numpy()
    est = {"ridge": Ridge(alpha=1.0),
           "rf": RandomForestRegressor(n_estimators=200, random_state=0, n_jobs=-1)}[model]
    est.fit(xtr, ytr)
    return est.predict(xte)


# ── ⑦ 指標 ─────────────────────────────────────────────────────────────────

def regression_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict:
    e = np.abs(y_true - y_pred)
    return {"MAE": float(np.mean(e)),
            "RMSE": float(np.sqrt(np.mean((y_true - y_pred) ** 2))),
            "n": int(len(y_true))}


def find_events(degraded: np.ndarray, max_gap: int = 1) -> list[tuple[int, int]]:
    """把逐格的劣化旗標合併成「事件」，回傳 [(起始索引, 結束索引)]（含頭含尾）。

    **為什麼要合併**：使用者感受到的是「這段時間網路很爛」，不是「第 37 格很爛」。
    逐格算召回率會把一次 40 分鐘的劣化算成 4 個獨立事件，
    抓到其中 3 格就報 75% 召回——但使用者的體驗是「有被警告到」或「沒有」，
    **那是一次，不是四次**。

    `max_gap`：中間夾雜幾格正常仍視為同一事件。設 1 是因為單格的短暫回穩
    （量測抖動、一台裝置剛好回報了好數字）不該把一次事件切成兩半。
    設 0 會讓事件數被雜訊灌水，設太大則會把不相關的兩次事件黏在一起。
    """
    events: list[list[int]] = []
    for i, d in enumerate(degraded):
        if not d:
            continue
        if events and i - events[-1][1] - 1 <= max_gap:
            events[-1][1] = i
        else:
            events.append([i, i])
    return [(s, e) for s, e in events]


def lead_times(alert: np.ndarray, degraded: np.ndarray, bin_minutes: int = 10,
               max_gap: int = 1, max_lookback: int | None = 18,
               warn_gap: int = 1, horizon: int = 0) -> dict:
    """每個劣化事件的提前量（分鐘），以及事件層級的抓到／漏掉統計。

    ## 定義

    對每個事件（起始格 s），往回找**最早的、一路持續到事件開始的警告**：

        lead time ＝ (s − 該警告的格 + horizon) × 每格分鐘數

    ⚠️ **`horizon` 那一項不可以漏。** 陣列索引 i 上的警告，
    代表「預測 i+horizon 那一格會劣化」，而使用者是**在 i 這一刻**被通知的。
    漏掉它會把「準時發出的 30 分鐘預警」算成 0 分鐘——
    2026-08-05 第一版就是這樣，跑出來 event_recall 幾乎全是 0，
    看起來像模型完全沒用，其實是指標定義錯了。

    ```
    格號    30  31  32  33  34  35  36  37  38
    警告     .   .   ▲   ▲   ▲   ▲   ▲   .   .
    實際     .   .   .   .   .   .   ✖   ✖   ✖   ← 事件從 36 開始
                     └──── 從 32 就開始警告 ────┘
             lead time = (36 − 32) × 10 = 40 分鐘
    ```

    ## 三個刻意的設計選擇

    1. **要「持續到事件開始」，不是「事件前有出現過」。**
       否則三小時前一次無關的誤報，會被算成 180 分鐘的漂亮提前量。
       `warn_gap` 允許中間斷幾格（警告閃爍不該歸零）。
    2. **`max_lookback` 設上界**（預設 18 格＝3 小時）。
       沒有上界的話，一個從早上就一直亮著的警告會拿到荒謬的 lead time，
       而那其實是「一直在誤報」不是「預測得早」。
    3. **沒有任何前置警告的事件 ＝ 漏報**，不計入 lead time 分布，
       但要計入事件層級召回率。**不可以把漏報當成 lead time = 0 丟進分布裡**——
       那會讓分布看起來有很多「來不及」的案例，混淆了「沒抓到」與「抓到但太晚」。
    """
    events = find_events(degraded, max_gap=max_gap)
    leads: list[float] = []
    caught = 0
    for s, _e in events:
        lo = 0 if max_lookback is None else max(0, s - max_lookback)
        gap = 0
        first = None
        # ⚠️ **從 s 開始（含），不是 s-1。** 索引 s 上的警告代表
        # 「使用者在 s 這一刻被告知、事件在 s+horizon 發生」——
        # 那正是一次準時的 horizon 分鐘預警，不是漏報。
        # 2026-08-05 第一版寫成 range(s-1, ...)，把所有準時預警都算成沒抓到，
        # 跑出來 event_recall 幾乎全是 0，看起來像模型完全無效。
        for i in range(s, lo - 1, -1):
            if alert[i]:
                first = i
                gap = 0
            else:
                gap += 1
                if gap > warn_gap:
                    break
        if first is None:
            continue                      # 完全沒被警告到 → 漏報
        lead = (s - first + horizon) * bin_minutes
        if lead <= 0:
            continue    # horizon=0 時「同格才警告」等於零提前量，對使用者沒有價值
        caught += 1
        leads.append(lead)
    arr = np.asarray(leads, dtype=float)
    return {
        "n_events": len(events),
        "n_events_caught": caught,
        "event_recall": caught / len(events) if events else float("nan"),
        "lead_mean": float(arr.mean()) if arr.size else float("nan"),
        "lead_median": float(np.median(arr)) if arr.size else float("nan"),
        "lead_p10": float(np.percentile(arr, 10)) if arr.size else float("nan"),
        "lead_values": arr,
    }


def alert_metrics(df: pd.DataFrame, y_pred: np.ndarray, threshold_ms: float,
                  bin_minutes: int = 10, horizon: int = 0) -> dict:
    """預警指標：逐格 Precision／Recall ＋ **事件層級**召回率與 lead time 分布。

    **lead time 才是預警系統的價值所在**——precision 再高，如果總是在劣化前
    30 秒才警告，使用者什麼都來不及做。而且要報分布不是平均：
    平均 60 分鐘但 P10 只有 5 分鐘的系統沒有實用價值（判準 2 用 P10 ≥ 10 分鐘）。

    ⚠️ **沒有正例時回傳 NaN 並附上 `n_events`／`n_pos`**，呼叫端要據此決定
    這一折算不算數。2026-08-05 首次跑合成資料時就是踩在這裡：
    某些折完全沒有劣化事件，precision／recall 靜默變成 NaN，
    再跨折平均就把整欄污染成 NaN——**不報錯、有欄位、值看起來只是「沒算出來」**。
    """
    y_true = df["y_rtt"].to_numpy()
    ok = ~np.isnan(y_true)
    alert = np.asarray(y_pred)[ok] >= threshold_ms
    degraded = y_true[ok] >= threshold_ms

    tp = int(np.sum(alert & degraded)); fp = int(np.sum(alert & ~degraded))
    fn = int(np.sum(~alert & degraded))
    lt = lead_times(alert, degraded, bin_minutes=bin_minutes, horizon=horizon)
    lt.pop("lead_values", None)
    return {
        "n_bins": int(ok.sum()), "n_pos": int(degraded.sum()),
        "precision": tp / (tp + fp) if tp + fp else float("nan"),
        "recall": tp / (tp + fn) if tp + fn else float("nan"),
        "TP": tp, "FP": fp, "FN": fn, **lt,
    }


# ── ⑧ N 掃描（表 5 的來源） ─────────────────────────────────────────────────

def sweep_n(bins: pd.DataFrame, n_values=(1, 2, 3, 5, 8, 12),
            horizon: int = 3, models=("persistence", "ridge", "rf"),
            n_folds: int = 5) -> pd.DataFrame:
    """對每個 N 跑完整流程，回傳 N × 模型 的結果表。

    **這就是整篇論文的招牌貢獻**：N 調高，資料變少但變乾淨；
    預測誤差會呈 U 型（N 太小雜訊多、N 太大資料少），中間有個谷底。
    同時要報覆蓋率——它是 N 的代價。

    ⚠️ **N 的清單、模型清單、指標都必須在看到結果之前釘死。**
    不可以因為某個 N 好看就回頭改別的設定，那是挑結果不是評估。
    """
    rows = []
    for n in n_values:
        spec = QoISpec(min_samples=n)
        filt = apply_qoi_filter(bins, spec)
        cov = coverage(filt)
        feat = add_features(filt, horizon)
        usable = feat.dropna(subset=["y_rtt", "rtt_mean"])
        if len(usable) < 50:
            rows.append({"N": n, **cov, "model": "—", "note": "有效樣本不足，跳過"})
            continue
        for m in models:
            fold_stats = []
            for tr, te in rolling_origin(usable, n_folds=n_folds):
                train, test = usable.loc[tr], usable.loc[te]
                train = train.dropna(subset=FEATURES + ["y_rtt"], how="any") \
                    if m != "persistence" else train
                # ⚠️ 所有模型（含 persistence）都要用同一批測試列。2026-11-05 查到這裡原本讓
                # persistence 多算特徵不齊的列（178 對 93），基線被算得比實際差，
                # 模型「贏過 persistence」的幅度因此被灌水，而且不會報錯。
                test_ = test.dropna(subset=FEATURES, how="any")
                if len(train) < 20 or len(test_) < 5:
                    continue
                pred = fit_predict(train, test_, m)
                fold_stats.append({
                    **regression_metrics(test_["y_rtt"].to_numpy(), pred),
                    **alert_metrics(test_, pred, FAIR["rtt_ms"], horizon=horizon),
                })
            if not fold_stats:
                continue
            rows.append({"N": n, **cov, "model": m, **_aggregate_folds(fold_stats)})
    return pd.DataFrame(rows)


def _aggregate_folds(fold_stats: list[dict]) -> dict:
    """跨折彙總。

    ⚠️ **預警類指標只能拿「該折真的有事件」的折來平均。**
    沒有事件的折，precision／recall／lead 都是 NaN；直接 `mean()` 會讓整欄變 NaN
    （pandas 預設 skipna=True 反而更糟——它會靜默地只用有值的折平均，
    卻在欄位裡看不出樣本數不同）。所以這裡把兩類指標分開算，
    並且**明確報出各自用了幾折**。

    2026-08-05 首次跑合成資料時就是踩在這裡：整欄 NaN，看起來像程式壞了。
    """
    df = pd.DataFrame(fold_stats)
    out: dict = {"folds": len(df)}
    for c in ("MAE", "RMSE"):
        if c in df:
            out[c] = float(df[c].mean())
    has_ev = df["n_events"] > 0 if "n_events" in df else pd.Series(dtype=bool)
    out["folds_with_events"] = int(has_ev.sum())
    sub = df[has_ev]
    for c in ("precision", "recall", "event_recall",
              "lead_mean", "lead_median", "lead_p10"):
        out[c] = float(sub[c].mean()) if len(sub) and c in sub else float("nan")
    for c in ("n_events", "n_events_caught", "n_pos"):
        if c in df:
            out[c] = int(df[c].sum())
    return out


__all__ = ["QoISpec", "to_bins", "add_qoi", "apply_qoi_filter", "coverage",
           "add_features", "rolling_origin", "fit_predict",
           "regression_metrics", "alert_metrics", "sweep_n",
           "RAW_COLUMNS", "GOOD", "FAIR", "BIN", "HORIZONS"]
