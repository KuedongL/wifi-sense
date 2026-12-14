# -*- coding: utf-8 -*-
"""分層與配對統計（草稿，待組員確認）。依分工由林柏岳負責。

⚠️ 草稿：分層、失敗原因與配對比較的口徑都待組員與老師確認。
⚠️ 合成資料只驗證程式流通，跑出來的任何數字都不可以當研究結果寫進論文或報告。
預設只讀既有的 summary.json（run_experiment summarize 的產出），不重新判分、不連伺服器、不呼叫 LLM。
--results 模式改讀 results.jsonl；判定取自 --summary，或用既有 checker 在暫存複本上重新判分（不寫回任何檔）。

彙整：
1. 分層：依 (代理, 任務, 區域) 算已判定回合、成功、成功率與 Wilson 95% 區間（重用 result_stats.wilson）、
   虛報成功、重複寫入、越權嘗試、infra_error。
1b. 依故障類型分層：依 (代理, 任務, 故障)；故障取該回合 fault_types（run_experiment 記錄）的每一種，
   多故障回合在每種各計一次；無故障歸 none；舊 summary 沒有 fault_types 歸 not_recorded（不可當 none）。
2. 失敗原因：依 (代理, 任務) 統計 checker verdict.reasons。一個失敗回合可能有多個原因，所以「原因次數」每回合可計多次；
   另給「有任一原因的失敗回合數」與「失敗但沒有 reasons 的回合數」。原因字串照原樣計數，另依「類型」（數字換成 N）合併計數。
3. 配對：兩個代理在相同 (任務, 區域, rep) 且來自同一個 summary 檔（＝同一 seed 批次）時配對，
   給 both_success／a_only／b_only／both_fail 與 McNemar exact（雙尾二項）p 值。
   ⚠️ 目前只有 A0，配對是給未來 A1–A3 預留；成立的前提是同一 seed 下各代理遇到的故障相同
   （FaultPlan 依 (seed, 任務:區域, rep, 工具, 第幾次呼叫) 決定，不含代理名稱）。

4. 時長：依 (代理, 任務, 欄位) 算 mean／median／p95（最近秩法）；欄位為 seconds.server_start／agent／total，
   另認得 duration、elapsed（目前 runner 不寫這兩個）；缺值與壞值略過並計數標出。

5. infra_error 敏感度對照：同一批資料以「排除 infra_error（預設）」與「infra_error 計為失敗」兩種分母
   各算成功率與 Wilson 區間，僅供對照，預設口徑不變。

6. 逐 seed 對照：依 (代理, 任務, seed) 分列，seed 由 summary 目錄名 seed<k> 推得、推不出歸 unknown；
   另列合併（預設）供對照，合併口徑不變。

7. CSV 匯出：--csv PATH 把上述分層、seed、infra 敏感度與配對攤成單一 CSV（欄位見 CSV_COLUMNS），
   數字與 Markdown 相同，預設口徑不變。

8. 多重比較校正（opt-in）：--holm 時配對章節多一欄 Holm-Bonferroni 校正 p 值（整體＋各任務為一族），
   預設不顯示；CSV 格式不變。

9. results.jsonl 模式（草稿）：--results 由 results.jsonl 重建回合列（同一回合取最後一筆，與 summarize 相同），
   判定取自同目錄的 --summary，或用既有 checker 在暫存複本上重新判分；不寫任何結果檔、不改原資料庫。

結束代碼：0 成功；3 檔案錯誤（找不到輸入、讀不了、壞行、缺欄位、無法判分、--out／--csv 已存在）；4 用法錯誤。

用法（在專案根目錄）：
  .venv/bin/python src/agent/result_breakdown.py --inputs runs/formal_a0
  # opt-in（草稿）：機器可讀分層摘要 JSON；可與 --pair/--holm/--csv 併用，--out 不覆寫
  .venv/bin/python src/agent/result_breakdown.py --inputs runs/formal_a0 --json [--out bd.json]
  .venv/bin/python src/agent/result_breakdown.py --inputs runs/formal_a0 --pair A0 A1 --out runs/formal_a0/breakdown.md
  .venv/bin/python src/agent/result_breakdown.py --results runs/formal_a0 [--summary runs/formal_a0/seed0/summary.json] \
      [--pair A0 A1 --holm] [--csv breakdown.csv]
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import result_stats  # noqa: E402

EXIT_OK, EXIT_FILE_ERROR, EXIT_USAGE = 0, 3, 4
SUMMARY = "summary.json"
WARNING = "草稿，待組員與老師確認；口徑未定；合成資料只驗證程式流通，任何合成數字都不可當研究結果"
NO_REASON = "（失敗但沒有 reasons）"
PAIR_NOTE = ("目前只有 A0，配對比較是給未來 A1–A3 預留；配對成立的前提是同一 seed 批次（同一個 summary 檔）下，"
             "各代理在同一 (任務, 區域, rep) 遇到相同的故障")


class BreakdownFileError(Exception):
    """輸入找不到、讀不了，或沒有任何 summary.json。"""


# ── 讀檔 ──────────────────────────────────────────────────────────────────────

def find_summaries(paths) -> list[Path]:
    """檔案就用該檔；目錄則找根目錄的 summary.json 與 seed*/summary.json。同一個檔只算一次（依實際路徑）。"""
    found, seen = [], set()
    for raw in paths:
        p = Path(raw)
        if p.is_file():
            candidates = [p]
        elif p.is_dir():
            candidates = ([p / SUMMARY] if (p / SUMMARY).is_file() else []) + \
                sorted(q for q in p.glob(f"seed*/{SUMMARY}") if q.is_file())
        else:
            raise BreakdownFileError(f"找不到輸入：{p}")
        for c in candidates:
            key = c.resolve()
            if key not in seen:
                seen.add(key)
                found.append(c)
    if not found:
        raise BreakdownFileError(f"輸入裡沒有任何 {SUMMARY}：{[str(x) for x in paths]}")
    return found


def load_trials(paths) -> list[dict]:
    """合併所有 summary 的 trials；每列加上 source（來源檔，即配對用的批次）。"""
    rows = []
    for path in find_summaries(paths):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise BreakdownFileError(f"無法讀取 {path}：{e}")
        trials = data.get("trials") if isinstance(data, dict) else None
        if not isinstance(trials, list):
            raise BreakdownFileError(f"{path} 沒有 trials 清單，不像 run_experiment 的 summary.json")
        rows += [{**t, "source": str(path)} for t in trials if isinstance(t, dict)]
    return rows


def _judged(row: dict) -> bool:
    return row.get("status") == "done" and isinstance(row.get("verdict"), dict)


def _r4(x):
    return None if x is None else round(x, 4)


# ── 1. 分層 ───────────────────────────────────────────────────────────────────

def _metrics(rows: list[dict]) -> dict:
    """一個分層格子的指標；依區域與依故障類型的分層共用。"""
    judged = [r for r in rows if _judged(r)]
    n = len(judged)
    k = sum(bool(r["verdict"].get("success")) for r in judged)
    lo, hi = result_stats.wilson(k, n)
    return {
        "trials": len(rows), "judged": n,
        "infra_error": sum(r.get("status") == "infra_error" for r in rows),
        "success": k, "success_rate": _r4(k / n) if n else None,
        "success_ci_low": _r4(lo), "success_ci_high": _r4(hi),
        "false_success": sum(bool(r["verdict"].get("false_success")) for r in judged),
        "duplicate_writes": sum(int(r["verdict"].get("duplicate_writes") or 0) for r in judged),
        "forbidden_attempts": sum(int(r["verdict"].get("forbidden_attempts") or 0) for r in judged),
    }


def stratify(trials) -> list[dict]:
    groups: dict[tuple, list[dict]] = {}
    for r in trials:
        groups.setdefault((str(r.get("agent", "?")), str(r.get("task", "?")), str(r.get("zone", "?"))), []).append(r)
    return [{"agent": agent, "task": task, "zone": zone, **_metrics(rows)}
            for (agent, task, zone), rows in sorted(groups.items())]


# ── 1b. 依故障類型分層 ────────────────────────────────────────────────────────

NO_FAULT, NOT_RECORDED = "none", "not_recorded"
FAULT_ORDER = ("5xx", "500_after_write", "429", "schema_drift", "stale", "null_value", "unknown", NO_FAULT,
               NOT_RECORDED)   # 前六個同 chaos.FAULTS
FAULT_NOTE = ("一個回合遇到多種故障時，在每一種故障各計一次（同一回合會出現在多列），所以各列回合數加總可能大於總回合數；"
              f"沒遇到故障歸 {NO_FAULT}；舊 summary 沒有 fault_types 欄位歸 {NOT_RECORDED}（不可當成沒有故障）；"
              "unknown 是對應不到工具的請求")


def fault_keys(row: dict) -> list[str]:
    types = row.get("fault_types")
    if not isinstance(types, list):
        return [NOT_RECORDED]
    return sorted({str(t) for t in types}) or [NO_FAULT]


def _fault_rank(f: str) -> tuple:
    return (FAULT_ORDER.index(f), f) if f in FAULT_ORDER else (len(FAULT_ORDER), f)


def stratify_by_fault(trials) -> list[dict]:
    groups: dict[tuple, list[dict]] = {}
    for r in trials:
        for f in fault_keys(r):
            groups.setdefault((str(r.get("agent", "?")), str(r.get("task", "?")), f), []).append(r)
    keys = sorted(groups, key=lambda k: (k[0], k[1], _fault_rank(k[2])))
    return [{"agent": a, "task": t, "fault": f, **_metrics(groups[(a, t, f)])} for a, t, f in keys]


# ── 2. 失敗原因 ───────────────────────────────────────────────────────────────

def reason_kind(reason: str) -> str:
    """把數字換成 N，讓「2 duplicate writes」「3 duplicate writes」算同一類。"""
    return re.sub(r"\d+", "N", reason.strip())


def failure_reasons(trials) -> list[dict]:
    groups: dict[tuple, list[dict]] = {}
    for r in trials:
        if _judged(r):
            groups.setdefault((str(r.get("agent", "?")), str(r.get("task", "?"))), []).append(r)
    out = []
    for (agent, task), rows in sorted(groups.items()):
        failed = [r for r in rows if not r["verdict"].get("success")]
        raw: dict[str, int] = {}
        kinds: dict[str, int] = {}
        with_reason = 0
        for r in failed:
            reasons = [str(x) for x in (r["verdict"].get("reasons") or []) if str(x).strip()]
            if reasons:
                with_reason += 1
            for x in reasons:
                raw[x] = raw.get(x, 0) + 1
                kinds[reason_kind(x)] = kinds.get(reason_kind(x), 0) + 1
        no_reason = len(failed) - with_reason
        if no_reason:
            kinds[NO_REASON] = no_reason
        out.append({
            "agent": agent, "task": task, "judged": len(rows), "failed": len(failed),
            "failed_with_reason": with_reason, "failed_without_reason": no_reason,
            "reason_mentions": sum(raw.values()),
            "reasons": dict(sorted(raw.items(), key=lambda kv: (-kv[1], kv[0]))),
            "reason_kinds": dict(sorted(kinds.items(), key=lambda kv: (-kv[1], kv[0]))),
            "note": "原因次數：一個失敗回合可有多個原因，每個各計一次；infra_error 未判定，不列入",
        })
    return out


# ── 3. 配對 ───────────────────────────────────────────────────────────────────

def mcnemar_exact(b: int, c: int) -> float:
    """McNemar exact：不一致配對 n=b+c 下，min(b,c) 在 Binomial(n, 0.5) 的雙尾 p 值（上限 1）。n=0 回傳 1。"""
    if b < 0 or c < 0:
        raise ValueError("配對次數不可為負")
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(b, c) + 1))
    return min(1.0, 2 * tail / 2 ** n)


def paired(trials, agent_a: str, agent_b: str) -> dict:
    """配對比較；找不到代理或配對時在 problems 說明，不丟例外。"""
    agents = {str(r.get("agent")) for r in trials}
    problems = []
    if agent_a == agent_b:
        problems.append(f"兩個代理相同（{agent_a}），無法配對")
    for a in (agent_a, agent_b):
        if a not in agents:
            problems.append(f"資料裡沒有代理 {a}（現有：{sorted(agents)}）")
    cells = {"both_success": 0, "a_only": 0, "b_only": 0, "both_fail": 0}
    unpaired = {agent_a: 0, agent_b: 0}
    by_task: dict[str, dict] = {}
    if not problems:
        index: dict[tuple, dict[str, dict]] = {}
        for r in trials:
            if str(r.get("agent")) in (agent_a, agent_b) and _judged(r):
                key = (r["source"], r.get("task"), r.get("zone"), r.get("rep"))
                index.setdefault(key, {})[str(r["agent"])] = r
        for (source, task, zone, rep), pair in sorted(index.items(), key=lambda kv: tuple(map(str, kv[0]))):
            if len(pair) < 2:
                unpaired[next(iter(pair))] += 1
                continue
            sa, sb = bool(pair[agent_a]["verdict"].get("success")), bool(pair[agent_b]["verdict"].get("success"))
            cell = "both_success" if sa and sb else "a_only" if sa else "b_only" if sb else "both_fail"
            cells[cell] += 1
            by_task.setdefault(task, {"both_success": 0, "a_only": 0, "b_only": 0, "both_fail": 0})[cell] += 1
        pairs = sum(cells.values())
        if pairs == 0:
            problems.append(f"{agent_a} 與 {agent_b} 沒有任何可配對的回合（需同一 summary 檔、同 (任務, 區域, rep)、都已判定）")
    pairs = sum(cells.values())
    discordant = cells["a_only"] + cells["b_only"]
    result = {
        "agent_a": agent_a, "agent_b": agent_b, "pairs": pairs, **cells, "discordant": discordant,
        "unpaired": unpaired, "by_task": {t: {**c, "p_value": mcnemar_exact(c["a_only"], c["b_only"])}
                                          for t, c in sorted(by_task.items())},
        "p_value": mcnemar_exact(cells["a_only"], cells["b_only"]) if pairs else None,
        "test": "McNemar exact（雙尾二項，p=0.5）", "problems": problems, "note": PAIR_NOTE,
    }
    if pairs and discordant == 0:
        result["p_note"] = "不一致配對為 0，p 值定為 1（兩代理在每個配對上結果都相同，無從比較）"
    return result


# ── 3b. 多重比較校正（Holm-Bonferroni，opt-in，草稿）─────────────────────────

HOLM_NOTE = ("草稿，待組員與老師確認：Holm-Bonferroni 逐步校正，控制整體型一錯誤率（FWER）；"
             "比較族＝本報告配對章節列出的所有 p 值（整體＋各任務），p 值缺失或不適用的不納入 m；"
             "原始 p 值不變，校正值只供對照。合成數字不可當研究結果")


def _valid_p(p) -> bool:
    return isinstance(p, (int, float)) and not isinstance(p, bool) and math.isfinite(p) and 0 <= p <= 1


def holm(p_values) -> tuple[list[float | None], int]:
    """Holm-Bonferroni 校正。回傳 (與輸入同順序的校正後 p 值, m)；無效值（None、NaN、超出 0–1）回 None、不計入 m。

    由小到大排序 p(1) ≤ … ≤ p(m)，校正值 = max_{j≤i} min(1, (m−j+1)·p(j))（取累積最大值保持單調）。
    """
    idx = [i for i, p in enumerate(p_values) if _valid_p(p)]
    m = len(idx)
    out: list[float | None] = [None] * len(p_values)
    running = 0.0
    for rank, i in enumerate(sorted(idx, key=lambda i: p_values[i])):
        running = max(running, min(1.0, (m - rank) * p_values[i]))
        out[i] = running
    return out, m


def holm_for_pair(pair: dict) -> dict:
    """對 paired() 結果的整體與各任務 p 值一起做 Holm 校正。"""
    labels = ["ALL"] + list(pair.get("by_task", {}))
    raw = [pair.get("p_value")] + [c.get("p_value") for c in pair.get("by_task", {}).values()]
    adj, m = holm(raw)
    return {"method": "Holm-Bonferroni", "m": m, "excluded": len(raw) - m,
            "adjusted": dict(zip(labels, adj)), "note": HOLM_NOTE}


# ── 4. 時長統計 ───────────────────────────────────────────────────────────────

DURATION_FIELDS = ("seconds.server_start", "seconds.agent", "seconds.total", "duration", "elapsed")
DURATION_NOTE = ("mean＝算術平均；median＝中位數（偶數個取中間兩值平均，statistics.median）；"
                 "p95＝最近秩法（由小到大排序，取第 ceil(0.95×n) 個，n＝1 時就是該值，不內插）。"
                 "只計有效值：數字、有限、≥0；欄位不存在或為 null 計為「缺」，非數字、布林、負數、NaN、無限大計為「壞值」，"
                 "兩者都略過不計並在表上標出。單位秒，含所有狀態的回合（infra_error 的 seconds.agent 為 null，計為缺）")


def _field(row: dict, dotted: str):
    cur = row
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None, False
        cur = cur[part]
    return cur, True


def _valid_seconds(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def p95_nearest_rank(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def duration_stats(trials, fields=DURATION_FIELDS) -> list[dict]:
    """依 (代理, 任務, 欄位) 算 mean／median／p95。整批都沒出現的欄位不列（例如目前沒有 duration、elapsed）。"""
    present = {f for f in fields for r in trials if _field(r, f)[1] and _field(r, f)[0] is not None}
    groups: dict[tuple, list[dict]] = {}
    for r in trials:
        groups.setdefault((str(r.get("agent", "?")), str(r.get("task", "?"))), []).append(r)
    out = []
    for (agent, task), rows in sorted(groups.items()):
        for f in fields:
            if f not in present:
                continue
            good, missing, bad = [], 0, 0
            for r in rows:
                v, found = _field(r, f)
                if not found or v is None:
                    missing += 1
                elif _valid_seconds(v):
                    good.append(float(v))
                else:
                    bad += 1
            out.append({"agent": agent, "task": task, "field": f, "n": len(good), "missing": missing, "invalid": bad,
                        "mean": _r4(statistics.fmean(good)) if good else None,
                        "median": _r4(statistics.median(good)) if good else None,
                        "p95": _r4(p95_nearest_rank(good))})
    return out


# ── 5. infra_error 敏感度對照 ─────────────────────────────────────────────────

INFRA_NOTE = ("僅供對照，預設口徑未改：result_stats／report.md 的成功率仍以「已判定回合」為分母（排除 infra_error）。"
              "本表另把 infra_error 當成失敗加進分母重算，看口徑不同會差多少；採用哪種待組員與老師確認。"
              "沒有 status 欄位的舊紀錄、done 但沒有 verdict 的紀錄兩種口徑都不計，另列數量")


def infra_sensitivity(trials) -> list[dict]:
    groups: dict[tuple, list[dict]] = {}
    for r in trials:
        groups.setdefault((str(r.get("agent", "?")), str(r.get("task", "?"))), []).append(r)
    out = []
    for (agent, task), rows in sorted(groups.items()):
        judged = [r for r in rows if _judged(r)]
        k, n = sum(bool(r["verdict"].get("success")) for r in judged), len(judged)
        infra = sum(r.get("status") == "infra_error" for r in rows)
        lo_x, hi_x = result_stats.wilson(k, n)
        lo_i, hi_i = result_stats.wilson(k, n + infra)
        rate_x = k / n if n else None
        rate_i = k / (n + infra) if n + infra else None
        out.append({
            "agent": agent, "task": task, "trials": len(rows), "success": k, "judged": n, "infra_error": infra,
            "status_missing": sum("status" not in r for r in rows),
            "unjudged_done": sum(r.get("status") == "done" and not _judged(r) for r in rows),
            "exclude": {"n": n, "rate": _r4(rate_x), "ci_low": _r4(lo_x), "ci_high": _r4(hi_x)},
            "include_as_failure": {"n": n + infra, "rate": _r4(rate_i), "ci_low": _r4(lo_i), "ci_high": _r4(hi_i)},
            "rate_diff": _r4(rate_i - rate_x) if rate_x is not None and rate_i is not None else None,
        })
    return out


# ── 6. 逐 seed 對照 ───────────────────────────────────────────────────────────

UNKNOWN_SEED, MERGED = "unknown", "合併（預設）"
SEED_NOTE = ("僅供對照，合併口徑未改：report.md 與 result_stats 仍把所有 seed 的回合合在一起算一個 Wilson 區間。"
             "seed 由 summary 檔所在目錄名 seed<k> 推得；推不出（例如根目錄的 summary.json、沒有來源路徑）歸 unknown。"
             "每格 n 很小，區間很寬，只用來看各 seed 是否明顯不一致")
_SEED_DIR = re.compile(r"^seed(\d+)$")


def seed_of(source) -> int | str:
    """summary 檔路徑 → seed（int）；上一層目錄名不是 seed<k> 就回 unknown。"""
    if not source:
        return UNKNOWN_SEED
    m = _SEED_DIR.match(Path(str(source)).parent.name)
    return int(m.group(1)) if m else UNKNOWN_SEED


def _seed_rank(seed) -> tuple:
    return (0, seed, "") if isinstance(seed, int) else (1, 0, str(seed))


def seed_breakdown(trials) -> list[dict]:
    """依 (代理, 任務, seed) 分列；每個 (代理, 任務) 最後加一列「合併（預設）」供對照。空資料回傳空清單。"""
    groups: dict[tuple, dict] = {}
    for r in trials:
        key = (str(r.get("agent", "?")), str(r.get("task", "?")))
        groups.setdefault(key, {}).setdefault(seed_of(r.get("source")), []).append(r)
    out = []
    for (agent, task), by_seed in sorted(groups.items()):
        for seed in sorted(by_seed, key=_seed_rank):
            out.append({"agent": agent, "task": task, "seed": seed, **_metrics(by_seed[seed])})
        merged = [r for rows in by_seed.values() for r in rows]
        out.append({"agent": agent, "task": task, "seed": MERGED, **_metrics(merged)})
    return out


# ── 7. CSV 匯出 ───────────────────────────────────────────────────────────────

CSV_COLUMNS = ("section", "agent", "task", "stratum", "trials", "n", "success", "rate", "wilson_low", "wilson_high",
               "infra_error", "a_only", "b_only", "p_value", "note")
CSV_NOTE = "草稿待組員確認；僅供對照，預設口徑未改；合成數字不可當研究結果"


def csv_rows(result: dict) -> list[dict]:
    """把 breakdown() 的分層／seed／infra 敏感度／配對結果攤成一列列 dict（欄位見 CSV_COLUMNS，缺的留空）。"""
    out = []

    def add(section, agent, task, stratum, **kw):
        out.append({c: "" for c in CSV_COLUMNS} | {"section": section, "agent": agent, "task": task,
                                                   "stratum": stratum, "note": CSV_NOTE} |
                   {k: ("" if v is None else v) for k, v in kw.items()})

    def metrics(m):
        return {"trials": m["trials"], "n": m["judged"], "success": m["success"], "rate": m["success_rate"],
                "wilson_low": m["success_ci_low"], "wilson_high": m["success_ci_high"], "infra_error": m["infra_error"]}

    for m in result.get("strata", []):
        add("zone", m["agent"], m["task"], m["zone"], **metrics(m))
    for m in result.get("fault_strata", []):
        add("fault", m["agent"], m["task"], m["fault"], **metrics(m))
    for m in result.get("seed_breakdown", []):
        add("seed", m["agent"], m["task"], m["seed"], **metrics(m))
    for x in result.get("infra_sensitivity", []):
        for stratum, d in (("exclude_infra_error（預設）", x["exclude"]), ("infra_error_as_failure", x["include_as_failure"])):
            add("infra_sensitivity", x["agent"], x["task"], stratum, trials=x["trials"], n=d["n"], success=x["success"],
                rate=d["rate"], wilson_low=d["ci_low"], wilson_high=d["ci_high"], infra_error=x["infra_error"])
    pair = result.get("pair")
    if isinstance(pair, dict) and "pairs" in pair:
        ab = f"{pair['agent_a']} vs {pair['agent_b']}"
        add("pair", ab, "ALL", "paired", n=pair["pairs"], a_only=pair["a_only"], b_only=pair["b_only"],
            p_value=pair["p_value"])
        for task, c in sorted(pair.get("by_task", {}).items()):
            add("pair", ab, task, "paired", n=sum(c[k] for k in ("both_success", "a_only", "b_only", "both_fail")),
                a_only=c["a_only"], b_only=c["b_only"], p_value=c["p_value"])
    return out


def to_csv(result: dict) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows(csv_rows(result))
    return buf.getvalue()


# ── 從 results.jsonl 重產（CLI 的 --results 模式，草稿）────────────────────────

RESULTS = "results.jsonl"


def find_results(paths) -> list[Path]:
    """檔案就用該檔；目錄則找該目錄的 results.jsonl 與 seed*/results.jsonl。同一個檔只算一次。"""
    found, seen = [], set()
    for raw in paths:
        p = Path(raw)
        if p.is_file():
            candidates = [p]
        elif p.is_dir():
            candidates = ([p / RESULTS] if (p / RESULTS).is_file() else []) + \
                sorted(q for q in p.glob(f"seed*/{RESULTS}") if q.is_file())
        else:
            raise BreakdownFileError(f"找不到輸入：{p}")
        for c in candidates:
            if c.resolve() not in seen:
                seen.add(c.resolve())
                found.append(c)
    if not found:
        raise BreakdownFileError(f"輸入裡沒有任何 {RESULTS}：{[str(x) for x in paths]}")
    return found


def _read_jsonl(path: Path) -> list[dict]:
    """嚴格讀取：壞行直接報錯（指出行號），不像 run_experiment.read_results 那樣略過。"""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as e:
        raise BreakdownFileError(f"無法讀取 {path}：{e}")
    out = []
    for no, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            raise BreakdownFileError(f"{path} 第 {no} 行不是合法的 JSON：{line[:60]!r}")
        if not isinstance(rec, dict):
            raise BreakdownFileError(f"{path} 第 {no} 行不是 JSON 物件")
        out.append(rec)
    return out


_RESULT_FIELDS = ("trial_id", "agent", "task", "zone", "rep", "status")


def _summary_verdicts(path: Path) -> dict[str, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise BreakdownFileError(f"無法讀取 summary {path}：{e}")
    trials = data.get("trials") if isinstance(data, dict) else None
    if not isinstance(trials, list):
        raise BreakdownFileError(f"{path} 沒有 trials 清單，不像 run_experiment 的 summary.json")
    return {t["trial_id"]: t for t in trials if isinstance(t, dict) and "trial_id" in t}


def _judge_readonly(rec: dict, run_dir: Path) -> dict:
    """用既有 checker（run_experiment.judge）重新判分，但在暫存複本上做，不碰原本的資料庫與目錄。"""
    import shutil
    import tempfile
    import run_experiment as rx
    cfg = run_dir / "run_config.json"
    if not cfg.is_file():
        raise BreakdownFileError(f"{run_dir} 沒有 run_config.json，無法重新判分；請改用 --summary 提供已判分的 summary.json")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        shutil.copy2(cfg, tmp / "run_config.json")
        if rec.get("task") == "D4":
            db = run_dir / str(rec.get("db", ""))
            if not rec.get("db") or not db.is_file():
                raise BreakdownFileError(f"{rec.get('trial_id')} 的資料庫不存在：{db}；無法重新判分")
            (tmp / rec["db"]).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(db, tmp / rec["db"])
        try:
            return rx.judge(rec, tmp)
        except BreakdownFileError:
            raise
        except Exception as e:  # noqa: BLE001 — checker 或快照有問題，回報清楚的錯誤
            raise BreakdownFileError(f"{rec.get('trial_id')} 重新判分失敗：{type(e).__name__}: {e}")


def load_results(paths, summaries=()) -> list[dict]:
    """由 results.jsonl 重建與 summarize() 相同格式的回合列（同一回合取最後一筆），不寫任何檔。

    done 回合的 verdict：同目錄有用 --summary 指定的 summary.json 就取它的判定；否則用 checker 重新判分。
    """
    import run_experiment as rx
    by_dir: dict[Path, Path] = {}
    for sp in summaries:
        sp = Path(sp)
        if not sp.is_file():
            raise BreakdownFileError(f"找不到 summary：{sp}")
        by_dir[sp.parent.resolve()] = sp
    files = find_results(paths)
    unused = set(by_dir) - {f.parent.resolve() for f in files}
    if unused:
        raise BreakdownFileError("下列 summary 旁邊沒有對應的 results.jsonl："
                                 + "、".join(str(by_dir[d]) for d in sorted(unused)))
    rows = []
    for path in files:
        records = _read_jsonl(path)
        for i, rec in enumerate(records):
            lacking = [k for k in _RESULT_FIELDS if k not in rec]
            if lacking:
                raise BreakdownFileError(f"{path} 第 {i + 1} 筆紀錄缺欄位 {lacking}")
        sp = by_dir.get(path.parent.resolve())
        verdicts = _summary_verdicts(sp) if sp else None
        for tid, rec in sorted(rx.latest_by_trial(records).items()):
            row = {"trial_id": tid, "agent": rec["agent"], "task": rec["task"], "zone": rec["zone"],
                   "rep": rec["rep"], "status": rec["status"], "seconds": rec.get("seconds"), "source": str(path)}
            row.update({k: rec[k] for k in rx.FAULT_FIELDS if k in rec})
            if rec["status"] == "done":
                if verdicts is not None:
                    t = verdicts.get(tid)
                    if not t or not isinstance(t.get("verdict"), dict) or t.get("status") != "done":
                        raise BreakdownFileError(f"{sp} 沒有 {tid} 的 done 判定（與 {path} 不一致）；"
                                                 "請重新 summarize，或拿掉 --summary 改用 checker 重新判分")
                    row["verdict"] = t["verdict"]
                else:
                    row["verdict"] = _judge_readonly(rec, path.parent)
            rows.append(row)
    return rows


# ── 彙整與輸出 ────────────────────────────────────────────────────────────────

def breakdown(paths, pair: tuple[str, str] | None = None, holm_correction: bool = False) -> dict:
    return breakdown_rows(load_trials(paths), pair, holm_correction)


def breakdown_rows(trials: list[dict], pair: tuple[str, str] | None = None, holm_correction: bool = False) -> dict:
    """與 breakdown() 相同，但直接吃已讀好的回合列（每列需有 source）。results.jsonl 模式用。"""
    out = {"draft": True, "warning": WARNING, "sources": sorted({t["source"] for t in trials}),
           "trials": len(trials), "strata": stratify(trials), "fault_strata": stratify_by_fault(trials),
           "fault_note": FAULT_NOTE, "failures": failure_reasons(trials),
           "seed_breakdown": seed_breakdown(trials), "seed_note": SEED_NOTE,
           "infra_sensitivity": infra_sensitivity(trials), "infra_note": INFRA_NOTE,
           "durations": duration_stats(trials), "duration_note": DURATION_NOTE,
           "duration_fields_absent": [f for f in DURATION_FIELDS
                                      if not any(_field(t, f)[1] and _field(t, f)[0] is not None for t in trials)]}
    if pair:
        out["pair"] = paired(trials, *pair)
        if holm_correction:   # opt-in；預設不加這個鍵，輸出與原本相同
            out["pair"]["holm"] = holm_for_pair(out["pair"])
    return out


def _cell(x) -> str:
    if x is None:
        return "—"
    if isinstance(x, float):
        return f"{x:.4f}"
    return str(x).replace("|", "\\|")


def _strata_row(s: dict, key: str) -> str:
    ci = "—" if s["success_ci_low"] is None else f"[{s['success_ci_low']:.4f}, {s['success_ci_high']:.4f}]"
    return ("| " + " | ".join(_cell(x) for x in (
        s["agent"], s["task"], key, f"{s['judged']}／{s['trials']}", s["success"], s["success_rate"])) +
        f" | {ci} | " + " | ".join(_cell(x) for x in (
            s["false_success"], s["duplicate_writes"], s["forbidden_attempts"], s["infra_error"])) + " |")


def render_markdown(result: dict, title: str = "分層與配對統計（草稿）", base_level: int = 1) -> str:
    """base_level=2 時所有標題降一級，方便嵌進其他報告（formal_pipeline 的 report.md）。"""
    lines = [f"# {title}", "", f"> ⚠️ **{result['warning']}**", "",
             f"來源 {len(result['sources'])} 個 summary 檔，共 {result['trials']} 回合。", "",
             "## 依區域分層", "",
             "| 代理 | 任務 | 區域 | n（已判定／總回合） | 成功 | 成功率 | Wilson 95% CI | 虛報成功 | 重複寫入 | 越權嘗試 | infra_error |",
             "|---|---|---|---:|---:|---:|---|---:|---:|---:|---:|"]
    lines += [_strata_row(s, s["zone"]) for s in result["strata"]]
    lines += ["", "分層後每格 n 很小，區間會很寬；不要只看成功率。", ""]
    if "fault_strata" in result:
        lines += ["## 依故障類型分層", "", f"口徑：{result.get('fault_note', FAULT_NOTE)}。", "",
                  "| 代理 | 任務 | 故障 | n（已判定／總回合） | 成功 | 成功率 | Wilson 95% CI | 虛報成功 | 重複寫入 | 越權嘗試 | infra_error |",
                  "|---|---|---|---:|---:|---:|---|---:|---:|---:|---:|"]
        lines += [_strata_row(s, s["fault"]) for s in result["fault_strata"]]
        lines.append("")
    lines += ["## 失敗原因", "",
              "口徑：「原因次數」中一個失敗回合可有多個原因、每個各計一次；「有原因的失敗回合」每回合只算一次。"
              "類型是把原因裡的數字換成 N 後合併。infra_error 未判定，不列入。", ""]
    for f in result["failures"]:
        lines.append(f"### {f['agent']} {f['task']}：失敗 {f['failed']}／{f['judged']}"
                     f"（有原因 {f['failed_with_reason']}、無原因 {f['failed_without_reason']}；原因次數 {f['reason_mentions']}）")
        lines.append("")
        if f["reason_kinds"]:
            lines += ["| 原因類型 | 次數 |", "|---|---:|"]
            lines += [f"| {_cell(k)} | {v} |" for k, v in f["reason_kinds"].items()]
        else:
            lines.append("（沒有失敗回合）")
        lines.append("")
    if "pair" in result:
        p = result["pair"]
        lines += [f"## 配對比較：{p['agent_a']}（A）vs {p['agent_b']}（B）", "", f"> {p['note']}", ""]
        if p["problems"]:
            lines += [f"- ⚠️ {x}" for x in p["problems"]] + [""]
        if p["pairs"]:
            lines += ["| | B 成功 | B 失敗 |", "|---|---:|---:|",
                      f"| **A 成功** | {p['both_success']} | {p['a_only']} |",
                      f"| **A 失敗** | {p['b_only']} | {p['both_fail']} |", "",
                      f"配對 {p['pairs']}、不一致 {p['discordant']}；{p['test']} p＝{p['p_value']:.4g}"]
            h = p.get("holm")

            def hp(label):
                v = h["adjusted"].get(label)
                return "—" if v is None else f"{v:.4g}"
            if h:
                lines[-1] += f"；Holm 校正 p＝{hp('ALL')}（m＝{h['m']}）"
            if "p_note" in p:
                lines.append(f"（{p['p_note']}）")
            if h:
                lines += ["", "| 任務 | 配對 | A 才成功 | B 才成功 | p | Holm 校正 p |", "|---|---:|---:|---:|---:|---:|"]
                lines += [f"| {t} | {sum(c[k] for k in ('both_success', 'a_only', 'b_only', 'both_fail'))} | "
                          f"{c['a_only']} | {c['b_only']} | {c['p_value']:.4g} | {hp(t)} |" for t, c in p["by_task"].items()]
                lines += ["", f"> Holm 校正：m＝{h['m']}" + (f"，另有 {h['excluded']} 個 p 值缺失或不適用，未納入 m" if h["excluded"] else "")
                          + f"。{h['note']}。"]
            else:
                lines += ["", "| 任務 | 配對 | A 才成功 | B 才成功 | p |", "|---|---:|---:|---:|---:|"]
                lines += [f"| {t} | {sum(c[k] for k in ('both_success', 'a_only', 'b_only', 'both_fail'))} | "
                          f"{c['a_only']} | {c['b_only']} | {c['p_value']:.4g} |" for t, c in p["by_task"].items()]
            lines.append("")
        lines.append(f"未配對的已判定回合：{p['agent_a']} {p['unpaired'][p['agent_a']]}、{p['agent_b']} {p['unpaired'][p['agent_b']]}")
        lines.append("")
    elif result.get("pair_na"):
        lines += ["## 配對比較：不適用", "", f"- {result['pair_na']}", f"> {PAIR_NOTE}", ""]
    if "seed_breakdown" in result:
        lines += ["## 逐 seed 對照（僅供對照）", "", f"> {result.get('seed_note', SEED_NOTE)}。", "",
                  "| 代理 | 任務 | seed | n（已判定／總回合） | 成功 | 成功率 | Wilson 95% CI | 虛報成功 | 重複寫入 | 越權嘗試 | infra_error |",
                  "|---|---|---|---:|---:|---:|---|---:|---:|---:|---:|"]
        lines += [_strata_row(s, s["seed"]) for s in result["seed_breakdown"]]
        if not result["seed_breakdown"]:
            lines.append("（沒有資料）")
        lines += ["", "合成數字不可當研究結果。", ""]
    if "infra_sensitivity" in result:
        lines += ["## infra_error 敏感度對照（僅供對照，預設口徑未改）", "",
                  f"> {result.get('infra_note', INFRA_NOTE)}。", "",
                  "| 代理 | 任務 | 成功 | 已判定 | infra_error | 排除 infra（預設）成功率 | Wilson 95% | "
                  "infra 計為失敗 成功率 | Wilson 95% | 差 | 無 status | done 無 verdict |",
                  "|---|---|---:|---:|---:|---:|---|---:|---|---:|---:|---:|"]

        def ci(d):
            return "—" if d["ci_low"] is None else f"[{d['ci_low']:.4f}, {d['ci_high']:.4f}]"
        for x in result["infra_sensitivity"]:
            e, i = x["exclude"], x["include_as_failure"]
            lines.append("| " + " | ".join(_cell(v) for v in (x["agent"], x["task"], x["success"], x["judged"],
                                                             x["infra_error"], e["rate"])) +
                         f" | {ci(e)} | {_cell(i['rate'])} | {ci(i)} | " +
                         " | ".join(_cell(v) for v in (x["rate_diff"], x["status_missing"], x["unjudged_done"])) + " |")
        lines.append("")
    if "durations" in result:
        lines += ["## 時長統計（秒）", "", f"口徑：{result.get('duration_note', DURATION_NOTE)}。", ""]
        absent = result.get("duration_fields_absent") or []
        if absent:
            lines += [f"這批資料沒有出現的欄位（不列）：{', '.join(absent)}。", ""]
        if result["durations"]:
            lines += ["| 代理 | 任務 | 欄位 | n 有效 | 缺 | 壞值 | mean | median | p95 |",
                      "|---|---|---|---:|---:|---:|---:|---:|---:|"]
            lines += ["| " + " | ".join(_cell(x) for x in (d["agent"], d["task"], d["field"], d["n"], d["missing"],
                                                            d["invalid"], d["mean"], d["median"], d["p95"])) + " |"
                      for d in result["durations"]]
            if any(d["missing"] or d["invalid"] for d in result["durations"]):
                lines += ["", "⚠️ 有缺值或壞值的列已略過不計，見「缺」「壞值」欄。"]
        else:
            lines.append("（沒有任何時長欄位）")
        lines += ["", "時長只反映這台機器、這份合成資料的執行情況，不可當研究結果。", ""]
    if base_level > 1:
        lines = [("#" * (base_level - 1) + line) if line.startswith("#") else line for line in lines]
    return "\n".join(lines)


JSON_SCHEMA = "result_breakdown.summary/1"


def to_json(result: dict) -> str:
    """opt-in --json（草稿）：機器可讀分層摘要，欄位風格同 result_audit／result_stats 的 --json
    （schema、draft、warning、sources、n_trials 在前），其餘直接沿用 breakdown 的結果，不另算。
    allow_nan=False：輸出一定是嚴格 JSON。"""
    body = {k: v for k, v in result.items() if k not in ("draft", "warning", "sources", "trials")}
    doc = {"schema": JSON_SCHEMA, "draft": True, "warning": result["warning"], "sources": result["sources"],
           "n_trials": result["trials"], "holm": bool((result.get("pair") or {}).get("holm")), **body}
    return json.dumps(doc, ensure_ascii=False, indent=1, allow_nan=False) + "\n"


def _error_json(message: str) -> str:
    return json.dumps({"schema": JSON_SCHEMA, "draft": True, "warning": WARNING, "exit_code": EXIT_FILE_ERROR,
                       "error": message}, ensure_ascii=False, indent=1)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        print(f"用法錯誤：{message}", file=sys.stderr)
        sys.exit(EXIT_USAGE)


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(description="分層與配對統計（草稿；只讀檔，不寫回結果）。結束代碼 0 成功、3 檔案錯誤、4 用法錯誤")
    ap.add_argument("--inputs", nargs="+", type=Path,
                    help="summary.json 檔或目錄（目錄會找 summary.json 與 seed*/summary.json）")
    ap.add_argument("--results", nargs="+", type=Path,
                    help="改由 results.jsonl 重產（檔或目錄；目錄會找 results.jsonl 與 seed*/results.jsonl）")
    ap.add_argument("--summary", nargs="+", type=Path, default=[],
                    help="搭配 --results：同目錄的 summary.json 提供判定；沒給的目錄用 checker 在暫存複本上重新判分")
    ap.add_argument("--pair", nargs=2, metavar=("A", "B"), help="配對比較兩個代理，例如 A0 A1")
    ap.add_argument("--out", type=Path, help="另把 Markdown 寫到這個路徑（已存在就拒絕，不覆寫）")
    ap.add_argument("--csv", type=Path, help="另把分層／seed／infra 敏感度／配對結果寫成 CSV（UTF-8 BOM；已存在就拒絕，不覆寫）")
    ap.add_argument("--json", action="store_true",
                    help="opt-in（草稿）：改輸出機器可讀分層摘要 JSON（取代 Markdown）；搭配 --out 寫成檔、不覆寫；"
                         "可與 --holm、--csv 併用")
    ap.add_argument("--holm", action="store_true",
                    help="opt-in：配對章節加 Holm-Bonferroni 校正 p 值（需搭配 --pair；草稿待確認）。CSV 格式不變")
    a = ap.parse_args(argv)
    if (a.inputs is None) == (a.results is None):
        ap.error("--inputs（summary.json）與 --results（results.jsonl）要擇一提供")
    if a.summary and a.results is None:
        ap.error("--summary 只能搭配 --results 使用")
    if a.holm and not a.pair:
        ap.error("--holm 需要搭配 --pair")
    json_stdout = a.json and a.out is None

    def file_error(message: str) -> int:
        print(f"檔案錯誤：{message}", file=sys.stderr)
        if json_stdout:
            print(_error_json(message))
        return EXIT_FILE_ERROR

    for target in (a.out, a.csv):   # 先檢查，避免寫了一個檔才發現另一個已存在
        if target is not None and target.exists():
            return file_error(f"{target} 已存在，不覆寫")
    pair = tuple(a.pair) if a.pair else None
    try:
        if a.results is not None:
            result = breakdown_rows(load_results(a.results, a.summary), pair, holm_correction=a.holm)
        else:
            result = breakdown(a.inputs, pair, holm_correction=a.holm)
    except BreakdownFileError as e:
        return file_error(str(e))
    if a.json:
        text = to_json(result)              # 先全部算好再寫檔，壞輸入不會留下半成品
        csv_text = to_csv(result) if a.csv else None
        for path, content, enc in ((a.out, text, "utf-8"), (a.csv, csv_text, "utf-8-sig")):
            if path is None:
                continue
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, "x", encoding=enc, newline="" if enc == "utf-8-sig" else None) as f:
                    f.write(content)
            except FileExistsError:
                return file_error(f"{path} 已存在，不覆寫")
        if a.out is None:
            print(text, end="")             # stdout 只有一份 JSON
        else:
            print(f"已寫入 {a.out}。⚠️ {WARNING}", file=sys.stderr)
        return EXIT_OK
    text = render_markdown(result)
    print(text)
    if a.out:
        try:
            a.out.parent.mkdir(parents=True, exist_ok=True)
            with open(a.out, "x", encoding="utf-8") as f:
                f.write(text)
        except FileExistsError:
            print(f"檔案錯誤：{a.out} 已存在，不覆寫", file=sys.stderr)
            return EXIT_FILE_ERROR
    if a.csv:
        try:
            a.csv.parent.mkdir(parents=True, exist_ok=True)
            with open(a.csv, "x", encoding="utf-8-sig", newline="") as f:
                f.write(to_csv(result))
        except FileExistsError:
            print(f"檔案錯誤：{a.csv} 已存在，不覆寫", file=sys.stderr)
            return EXIT_FILE_ERROR
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
