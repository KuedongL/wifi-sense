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

檔尾另有獨立 CLI（草稿，待組員確認），只是外層包裝，決策邏輯不變：
  # 離線：對一份 status 回應 JSON 跑 validate＋decide，不連網
  .venv/bin/python src/agent/rule_baseline.py --status status.json
  # 連伺服器：依任務檔（tasks/d1.json、tasks/d4.json）跑 run_d1／run_d4 各一次，只帶 Authorization
  .venv/bin/python src/agent/rule_baseline.py --task src/agent/tasks/d4.json --zone canteen \
      --base-url http://127.0.0.1:8000 [--format md] [--out a0.json]
  # opt-in（草稿）：stdout 改印一份精簡的機器可讀摘要（rule_baseline.summary/1）；結束代碼不變
  .venv/bin/python src/agent/rule_baseline.py --status status.json --json [--out a0_summary.json]
結束代碼：0 完成；3 壞輸入（檔案、任務檔、status 不合規格、--out 已存在）；4 用法錯誤；5 連不上伺服器。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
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


# ── 獨立 CLI（草稿）：只包裝上面的 validate／decide／run_d1／run_d4，不改決策 ──────

EXIT_OK, EXIT_BAD_INPUT, EXIT_USAGE, EXIT_UNREACHABLE = 0, 3, 4, 5
SUPPORTED_TASKS = ("D1", "D4")
CLI_WARNING = "草稿，待組員與老師確認；合成資料只驗證程式流通，任何合成數字都不可當研究結果"
DEFAULT_TOKEN = "agent-dev"   # 與 run_experiment.DEV_TOKEN、server.DEV_TOKEN 相同；測試檢查一致


class CliInputError(Exception):
    """CLI 輸入有問題：檔案讀不到、不是 JSON、任務檔不支援、status 不合規格。"""


def _read_json(path: Path, what: str):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CliInputError(f"找不到{what}：{path}")
    except (OSError, UnicodeDecodeError) as e:
        raise CliInputError(f"無法讀取{what} {path}：{e}")
    except ValueError as e:
        raise CliInputError(f"{what} {path} 不是合法的 JSON：{e}")


def load_task(path: Path) -> dict:
    task = _read_json(path, "任務檔")
    if not isinstance(task, dict) or task.get("id") not in SUPPORTED_TASKS:
        got = task.get("id") if isinstance(task, dict) else type(task).__name__
        raise CliInputError(f"任務檔 {path} 的 id 必須是 {'/'.join(SUPPORTED_TASKS)}（實際：{got!r}）；"
                            "D2/D3/D5/D6 尚無定義")
    return task


def decide_offline(status_path: Path) -> dict:
    """離線：validate 不過就是壞輸入（丟 CliInputError）；過了才 decide。"""
    status = _read_json(status_path, " status 檔")
    try:
        validate(status)
    except InvalidResponse as e:
        raise CliInputError(f"status 檔 {status_path} 不合草稿 4 規格：{e}")
    return decide(status)


def _unreachable(result: dict) -> bool:
    """連線層失敗（沒有任何 HTTP 回應）：status 或任何一筆寫入的 http_status 為 None 且有原因。"""
    if result.get("http_status") is None and result.get("action") == "error":
        return True
    return any(w.get("http_status") is None for w in result.get("writes", []))


def run_on_server(task_id: str, zone: str, base_url: str, token: str, timeout: float) -> dict:
    """沿用 run_experiment.run_a0（內部就是 run_d1／run_d4，另依既有規則加 claimed_success）。
    只帶 Authorization；不加 Idempotency-Key、不重試、不呼叫 admin。"""
    import httpx
    import run_experiment as rx
    headers = {"Authorization": f"Bearer {token}"}
    with httpx.Client(base_url=base_url, timeout=timeout, trust_env=False) as client:
        return rx.run_a0(client, task_id, zone, headers)


def render_md(doc: dict) -> str:
    r = doc["result"]
    rows = [("模式", doc["mode"]), ("任務", doc.get("task") or "—"), ("區域", r.get("zone", doc.get("zone")) or "—"),
            ("動作", r.get("action")), ("等級", r.get("grade")), ("原因", r.get("reason")),
            ("status HTTP", r.get("http_status")), ("as_of", r.get("as_of")),
            ("自認完成（claimed_success）", r.get("claimed_success"))]
    lines = ["# 固定規則對照組 A0 決策結果（草稿）", "", f"> ⚠️ **{doc['warning']}**", "",
             "| 項目 | 值 |", "|---|---|"]
    lines += [f"| {k} | {'—' if v is None else str(v).replace('|', chr(92) + '|')} |" for k, v in rows
              if not (doc["mode"] == "offline" and k in ("status HTTP", "自認完成（claimed_success）"))]
    if r.get("writes"):
        lines += ["", "| 寫入 | HTTP | 成功 |", "|---|---:|---|"]
        lines += [f"| {w['kind']} | {w.get('http_status') if w.get('http_status') is not None else '—'} | "
                  f"{'是' if w['ok'] else '否'} |" for w in r["writes"]]
    lines += ["", "A0 不重試、不帶 Idempotency-Key、不呼叫 admin；合成數字不可當研究結果。", ""]
    return "\n".join(lines)


JSON_SCHEMA = "rule_baseline.summary/1"
SYNTHETIC_NOTE = "合成數字不可當研究結果"


def _summary_doc(exit_code: int, *, error: str | None = None, doc: dict | None = None,
                 unreachable: bool = False) -> dict:
    """opt-in --json（草稿）：只摘錄既有結果（decide／run_a0 的輸出），不另判斷。
    刻意不附「可否重試」之類欄位（A0 不重試；錯誤不附可否重試）。"""
    r = doc["result"] if doc else {}
    ref = r.get("evidence_ref") if isinstance(r.get("evidence_ref"), dict) else {}
    out = {"schema": JSON_SCHEMA, "draft": True, "warning": CLI_WARNING, "synthetic_note": SYNTHETIC_NOTE,
           "exit_code": exit_code, "error": error,
           "mode": doc["mode"] if doc else None, "task": doc.get("task") if doc else None,
           "zone": (r.get("zone") or ref.get("zone") or doc.get("zone")) if doc else None,
           "source": (doc.get("base_url") if doc["mode"] == "server" else doc.get("status_file")) if doc else None,
           "decision": None, "writes": [], "unreachable": unreachable}
    if doc:
        out["decision"] = {**{k: r.get(k) for k in ("action", "grade", "suspected_cause", "reason")},
                           "as_of": r.get("as_of", ref.get("as_of")),
                           **{k: r.get(k) for k in ("http_status", "claimed_success", "writes_ok")}}
        out["writes"] = [{"kind": w.get("kind"), "http_status": w.get("http_status"), "ok": w.get("ok")}
                         for w in r.get("writes", [])]
    return out


def summary_json(exit_code: int, **kw) -> str:
    return json.dumps(_summary_doc(exit_code, **kw), ensure_ascii=False, indent=1, allow_nan=False) + "\n"


def _wants_json(argv: list[str]) -> bool:
    """argparse 允許縮寫（--js 等於 --json）；本 CLI 只有 --json 以 --j 開頭。"""
    return any(x.startswith("--j") and "--json".startswith(x.split("=", 1)[0]) for x in argv)


class _Parser(argparse.ArgumentParser):
    json_errors = False

    def error(self, message):
        if self.json_errors:                       # --json 時 stdout 另給一份錯誤 JSON；stderr 與結束代碼照舊
            print(summary_json(EXIT_USAGE, error=f"用法錯誤：{message}"), end="")
        self.print_usage(sys.stderr)
        print(f"用法錯誤：{message}", file=sys.stderr)
        sys.exit(EXIT_USAGE)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    ap = _Parser(description="固定規則對照組 A0 的獨立 CLI（草稿；不用語言模型）。"
                             "結束代碼 0 完成、3 壞輸入、4 用法錯誤、5 連不上伺服器")
    ap.add_argument("--status", type=Path, help="離線模式：一份 GET /v1/zones/{zone}/status 的回應 JSON，只跑 validate＋decide")
    ap.add_argument("--task", type=Path, help="連線模式：任務檔（例如 src/agent/tasks/d1.json、d4.json）")
    ap.add_argument("--zone", help="連線模式：區域代碼，例如 canteen")
    ap.add_argument("--base-url", help="連線模式：dt-api 伺服器位址，例如 http://127.0.0.1:8000")
    ap.add_argument("--token", default=DEFAULT_TOKEN, help="Authorization Bearer token（預設開發用 token）")
    ap.add_argument("--timeout", type=float, default=30.0, help="每個請求的逾時秒數")
    ap.add_argument("--format", choices=("json", "md"), help="輸出格式，預設 json（完整結果）")
    ap.add_argument("--out", type=Path, help="另把輸出寫到這個路徑（已存在就拒絕，不覆寫）")
    ap.add_argument("--json", action="store_true",
                    help="opt-in（草稿）：stdout 改印精簡的機器可讀摘要（取代 --format 的輸出；不可與 --format md 併用）；"
                         "--out 寫入同一份摘要；結束代碼不變")
    ap.json_errors = _wants_json(argv)
    a = ap.parse_args(argv)
    if a.json and a.format == "md":
        ap.error("--json 與 --format md 不能同時使用")
    fmt = a.format or "json"
    online = any(x is not None for x in (a.task, a.zone, a.base_url))
    if (a.status is not None) == online:
        ap.error("--status（離線）與 --task/--zone/--base-url（連線）要擇一使用")
    if online:
        missing = [f for f, v in (("--task", a.task), ("--zone", a.zone), ("--base-url", a.base_url)) if not v]
        if missing:
            ap.error(f"連線模式缺少 {' '.join(missing)}")
        if not a.base_url.startswith(("http://", "https://")):
            ap.error(f"--base-url 必須以 http:// 或 https:// 開頭：{a.base_url}")
        if a.timeout <= 0:
            ap.error("--timeout 必須大於 0")
    if a.out is not None and a.out.exists():   # 先檢查，避免已經對伺服器寫入才發現不能存檔
        print(f"壞輸入：{a.out} 已存在，不覆寫", file=sys.stderr)
        if a.json:
            print(summary_json(EXIT_BAD_INPUT, error=f"壞輸入：{a.out} 已存在，不覆寫"), end="")
        return EXIT_BAD_INPUT
    try:
        if online:
            task = load_task(a.task)
            result = run_on_server(task["id"], a.zone, a.base_url.rstrip("/"), a.token, a.timeout)
            doc = {"draft": True, "warning": CLI_WARNING, "mode": "server", "task": task["id"],
                   "task_file": str(a.task), "base_url": a.base_url, "zone": a.zone, "result": result}
        else:
            doc = {"draft": True, "warning": CLI_WARNING, "mode": "offline", "task": None,
                   "status_file": str(a.status), "result": decide_offline(a.status)}
    except CliInputError as e:
        print(f"壞輸入：{e}", file=sys.stderr)
        if a.json:
            print(summary_json(EXIT_BAD_INPUT, error=f"壞輸入：{e}"), end="")
        return EXIT_BAD_INPUT
    if a.json:
        return _emit_json(a, doc, online)
    text = render_md(doc) if fmt == "md" else json.dumps(doc, ensure_ascii=False, indent=1) + "\n"
    print(text, end="")
    if a.out is not None:
        try:
            a.out.parent.mkdir(parents=True, exist_ok=True)
            with open(a.out, "x", encoding="utf-8") as f:
                f.write(text)
        except FileExistsError:
            print(f"壞輸入：{a.out} 已存在，不覆寫", file=sys.stderr)
            return EXIT_BAD_INPUT
    if online and _unreachable(doc["result"]):
        print(f"連不上伺服器 {a.base_url}：{doc['result'].get('reason') or '寫入時連線失敗'}"
              f"（結果仍已輸出，A0 不重試）。⚠️ {CLI_WARNING}", file=sys.stderr)
        return EXIT_UNREACHABLE
    print(f"⚠️ {CLI_WARNING}", file=sys.stderr)
    return EXIT_OK


def _emit_json(a, doc: dict, online: bool) -> int:
    """--json：先寫 --out（若有）再印 stdout，確保 stdout 只有一份 JSON；結束代碼判定與文字模式相同。"""
    unreachable = online and _unreachable(doc["result"])
    code = EXIT_UNREACHABLE if unreachable else EXIT_OK
    text = summary_json(code, doc=doc, unreachable=unreachable)
    if a.out is not None:
        try:
            a.out.parent.mkdir(parents=True, exist_ok=True)
            with open(a.out, "x", encoding="utf-8") as f:
                f.write(text)
        except FileExistsError:
            msg = f"壞輸入：{a.out} 已存在，不覆寫"
            print(msg, file=sys.stderr)
            print(summary_json(EXIT_BAD_INPUT, error=msg, doc=doc, unreachable=unreachable), end="")
            return EXIT_BAD_INPUT
    print(text, end="")
    if unreachable:
        print(f"連不上伺服器 {a.base_url}：{doc['result'].get('reason') or '寫入時連線失敗'}"
              f"（結果仍已輸出，A0 不重試）。⚠️ {CLI_WARNING}", file=sys.stderr)
    else:
        print(f"⚠️ {CLI_WARNING}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
