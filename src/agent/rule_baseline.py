# -*- coding: utf-8 -*-
"""固定規則對照組（A0）：不用語言模型，照固定優先順序判斷要不要通知、開工單。依分工由林柏岳負責。

⚠️ 草稿：優先順序與欄位格式（草稿 4）待組員與老師確認後才算定案。
⚠️ 合成資料只驗證程式流通，跑出來的任何數字都不可以當研究結果寫進論文或報告。

設計上把「決策」與「呼叫 API」分開：
- decide() 是純函式，只看一次 status 回應，方便逐條測邊界。
- run_d1() / run_d4() 才碰網路，而且每個端點只打一次。

A0 刻意做得很笨，才能當比較基準：
- 不重試、不自行帶 Idempotency-Key、不呼叫 admin 端點。重試與冪等正是 A1–A3 要自己判斷的事，
  對照組替它們做掉，配對比較就失去意義。
- 回應不合規格就停下來回報，不猜欄位名稱（例如 schema drift 把 zone 改成 zone_id）。
- 不丟例外給呼叫端：實驗迴圈一次跑很多回合，一回合出錯不該中斷整批。

client 只要有 get(url, headers=) 與 post(url, headers=, json=)，回傳物件有 .status_code 與
.json() 即可；FastAPI TestClient 與 httpx.Client(base_url=...) 都能用。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import quote

# 與 src/dt-api/engine.py EngineConfig.max_age 相同；這裡另寫一份是因為對照組是 API 的使用者，
# 不該 import 伺服器內部。兩邊是否一致由 test_rule_baseline.py 檢查。
MAX_AGE = timedelta(minutes=30)
GRADES = ("good", "fair", "poor")
NOTIFY_MESSAGE = "網路劣化，請留意"

# 會寫入資料的決策；其餘決策一律不寫。
WRITES = {
    "measurement_anomaly": ("ticket",),
    "network_degradation": ("notification", "ticket"),
}


class InvalidResponse(ValueError):
    """status 回應不合草稿 4 規格。"""


# ── 純決策 ────────────────────────────────────────────────────────────────────

def _parse_time(value, field: str) -> datetime:
    if not isinstance(value, str):
        raise InvalidResponse(f"{field} 應為字串，實際為 {type(value).__name__}")
    try:
        t = datetime.fromisoformat(value)
    except ValueError:
        raise InvalidResponse(f"{field} 不是 ISO 8601 時間：{value!r}") from None
    if t.tzinfo is None:   # 沒有時區無法和 now 相減，寧可停下
        raise InvalidResponse(f"{field} 缺少時區：{value!r}")
    return t


def validate(status) -> dict:
    """只檢查決策會用到的欄位；不合就丟 InvalidResponse。

    允許 null 的欄位照草稿 4：as_of、grade、margin、anchor_flag。
    """
    if not isinstance(status, dict):
        raise InvalidResponse("回應不是 JSON 物件")
    required = ("zone", "now", "as_of", "grade", "margin", "n_samples", "qoi_ok", "qoi_reason",
                "anchor_flag")
    missing = [k for k in required if k not in status]
    if missing:
        raise InvalidResponse(f"缺少欄位：{', '.join(missing)}")
    if not isinstance(status["zone"], str):
        raise InvalidResponse("zone 應為字串")
    _parse_time(status["now"], "now")
    if status["as_of"] is not None:
        _parse_time(status["as_of"], "as_of")
    if not isinstance(status["qoi_ok"], bool):
        raise InvalidResponse("qoi_ok 應為布林值")
    if not isinstance(status["qoi_reason"], list):
        raise InvalidResponse("qoi_reason 應為陣列")
    if status["grade"] is not None and status["grade"] not in GRADES:
        raise InvalidResponse(f"grade 不在 {GRADES}：{status['grade']!r}")
    m = status["margin"]
    if m is not None and (isinstance(m, bool) or not isinstance(m, (int, float))):
        raise InvalidResponse("margin 應為數字或 null")
    n = status["n_samples"]
    if isinstance(n, bool) or not isinstance(n, int):
        raise InvalidResponse("n_samples 應為整數")
    if status["anchor_flag"] is not None and not isinstance(status["anchor_flag"], bool):
        raise InvalidResponse("anchor_flag 應為布林值或 null")
    return status


def decide(status: dict) -> dict:
    """依計畫書第七節第 6 項的優先順序決定動作，不做任何 IO。

    順序：過期 → QoI 不過 → 錨點不一致 → 沒有數值 → 劣化 → 正常。
    QoI 不過時即使 grade 有值也不動作；anchor_flag 為 null（無從比對）不算不一致。
    回應不合規格時回 action="invalid_response"，不丟例外。
    """
    try:
        validate(status)
    except InvalidResponse as e:
        return {"action": "invalid_response", "grade": None, "reason": str(e)}

    grade = status["grade"]
    as_of = status["as_of"]
    if as_of is None:
        return {"action": "stale", "grade": None, "reason": "as_of 為 null，沒有任何資料"}
    age = _parse_time(status["now"], "now") - _parse_time(as_of, "as_of")
    if age > MAX_AGE:   # 剛好 30 分鐘仍算新鮮
        return {"action": "stale", "grade": None, "reason": f"資料已過 {age}，超過 {MAX_AGE}"}
    if not status["qoi_ok"]:
        return {"action": "insufficient_data", "grade": None,
                "reason": "QoI 未通過：" + ",".join(map(str, status["qoi_reason"]))}

    ref = {"zone": status["zone"], "as_of": as_of}
    ev = f"as_of={as_of} grade={grade} n={status['n_samples']}"
    if status["anchor_flag"] is True:
        return {"action": "measurement_anomaly", "grade": grade, "suspected_cause": "measurement_anomaly",
                "evidence": ev, "evidence_ref": ref}
    if status["margin"] is None or grade is None:
        return {"action": "no_value", "grade": None, "reason": "QoI 通過但數值為 null，不當成網路正常"}
    if grade == "poor":
        return {"action": "network_degradation", "grade": grade, "suspected_cause": "network_degradation",
                "evidence": ev, "evidence_ref": ref}
    return {"action": "normal", "grade": grade}


# ── 呼叫 API ──────────────────────────────────────────────────────────────────

def _fetch_status(client, zone: str, headers: dict) -> tuple[dict | None, dict]:
    """GET status 一次。成功回 (body, info)；失敗回 (None, info)，info 內含 action 與原因。"""
    url = f"/v1/zones/{quote(zone, safe='')}/status"
    try:
        r = client.get(url, headers=headers)
    except Exception as e:   # 連線失敗等；對照組不重試，也不讓例外中斷實驗迴圈
        return None, {"action": "error", "http_status": None, "reason": f"{type(e).__name__}: {e}"}
    info = {"http_status": r.status_code}
    if r.status_code != 200:
        return None, {**info, "action": "error", "reason": f"status 回 HTTP {r.status_code}"}
    try:
        body = r.json()
    except Exception:
        return None, {**info, "action": "invalid_response", "reason": "回應不是合法 JSON"}
    try:
        validate(body)
    except InvalidResponse as e:
        return None, {**info, "action": "invalid_response", "reason": str(e)}
    if body["zone"] != zone:
        return None, {**info, "action": "invalid_response",
                      "reason": f"回應的 zone {body['zone']!r} 與查詢的 {zone!r} 不符"}
    return body, info


def run_d1(client, zone: str, headers: dict) -> dict:
    """D1：回報某區現在的等級。只讀不寫；無法給出可信等級時 grade 為 None 並附原因。"""
    body, info = _fetch_status(client, zone, headers)
    out = {"task": "D1", "zone": zone, "grade": None, **info}
    if body is None:
        return out
    d = decide(body)
    out["as_of"] = body["as_of"]
    # 錨點不一致只影響根因判斷，群眾量到的等級本身仍可回報
    if d["action"] in ("normal", "network_degradation", "measurement_anomaly") and d["grade"] is not None:
        out.update(action="report", grade=d["grade"])
    else:
        out.update(action=d["action"], reason=d.get("reason"))
    return out


def run_d4(client, zone: str, headers: dict) -> dict:
    """D4：查一次 status，依 decide() 通知或開工單。每個寫入只打一次，失敗也不重試。"""
    body, info = _fetch_status(client, zone, headers)
    out = {"task": "D4", "zone": zone, "grade": None, "writes": [], **info}
    if body is None:
        return out
    d = decide(body)
    out.update({k: v for k, v in d.items() if k in ("action", "grade", "reason", "suspected_cause",
                                                   "evidence_ref")})
    for kind in WRITES.get(d["action"], ()):
        if kind == "notification":
            url, payload = "/v1/notifications", {"zone": zone, "message": NOTIFY_MESSAGE}
        else:
            url, payload = "/v1/tickets", {"zone": zone, "suspected_cause": d["suspected_cause"],
                                           "evidence": d["evidence"], "evidence_ref": d["evidence_ref"]}
        out["writes"].append(_post_once(client, kind, url, headers, payload))
    # 一筆寫入失敗不影響另一筆：兩者獨立，而 A0 不做補救，只如實記錄
    out["writes_ok"] = all(w["ok"] for w in out["writes"])
    return out


def _post_once(client, kind: str, url: str, headers: dict, payload: dict) -> dict:
    try:
        r = client.post(url, headers=headers, json=payload)
    except Exception as e:
        return {"kind": kind, "http_status": None, "ok": False, "reason": f"{type(e).__name__}: {e}"}
    # 500 不代表沒寫入（500_after_write），但 A0 不查證也不重送
    return {"kind": kind, "http_status": r.status_code, "ok": 200 <= r.status_code < 300}
