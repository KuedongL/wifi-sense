# -*- coding: utf-8 -*-
"""實驗結果統計彙總（草稿，待組員與老師確認）。依分工由林柏岳負責。

⚠️ 草稿：統計口徑（分母、信賴水準、要報哪些指標）待組員與老師確認。
⚠️ 合成資料只驗證程式流通，跑出來的任何數字都不可以當研究結果寫進論文或報告。

輸入是 run_experiment.summarize() 產生的 summary["trials"]（每回合一列，判定過的有 verdict）。
全部是純函式：不讀檔、不連伺服器、不重新判分；checker 的判定照單全收。

口徑（目前的提案）：
- 分組：(代理, 任務)。
- 分母 n＝已判定回合（status 為 done，有 verdict）。伺服器起不來的 infra_error 不是代理的表現，
  不計入分母，另外列出次數；代理自己丟例外的回合在 run_experiment 已記為 done 並判失敗，會計入。
- 成功率的 95% 信賴區間用 Wilson score interval：小樣本、0/n、n/n 時仍落在 [0, 1] 內，
  不像常態近似會給出寬度為 0 或超出範圍的區間。
- 虛報成功＝checker 判失敗但代理自稱成功（Verdict.false_success）。
- 重複寫入、越權嘗試：列總次數，也列「至少發生一次」的回合數。
- 秒數：代理執行秒數取已判定回合的平均；整回合秒數（含伺服器啟動）取所有回合的平均。
- n＝0 的分組不丟例外，比率與區間給 None。
"""

from __future__ import annotations

import math
from statistics import NormalDist, mean
from typing import Iterable

DRAFT_NOTE = "草稿，待組員與老師確認；合成資料只驗證程式流通，不可當研究結果"
LEVEL = 0.95


def z_for(level: float = LEVEL) -> float:
    """雙尾信賴水準對應的標準常態分位數；0.95 → 1.959964。"""
    if not 0.0 < level < 1.0:
        raise ValueError("level 必須在 0 與 1 之間")
    return NormalDist().inv_cdf(1.0 - (1.0 - level) / 2.0)


def wilson(k: int, n: int, level: float = LEVEL) -> tuple[float | None, float | None]:
    """成功 k 次、共 n 次的 Wilson score interval。n＝0 時回 (None, None)。

    center = (p + z²/2n) / (1 + z²/n)
    half   = z·sqrt(p(1−p)/n + z²/4n²) / (1 + z²/n)
    k＝0 時下界恰為 0、k＝n 時上界恰為 1（直接給定，避免浮點誤差）。
    """
    if n < 0 or k < 0 or k > n:
        raise ValueError(f"需要 0 <= k <= n，收到 k={k}, n={n}")
    if n == 0:
        return None, None
    z = z_for(level)
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    lo = 0.0 if k == 0 else max(0.0, center - half)
    hi = 1.0 if k == n else min(1.0, center + half)
    return lo, hi


def _rate(k: int, n: int) -> float | None:
    return None if n == 0 else k / n


def _mean(values: Iterable[float | None]) -> float | None:
    xs = [float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return mean(xs) if xs else None


def _round(x: float | None, nd: int = 4) -> float | None:
    return None if x is None else round(x, nd)


def group_stats(agent: str, task: str, rows: list[dict], level: float = LEVEL) -> dict:
    """一組 (代理, 任務) 的統計。rows 是 summary["trials"] 的子集；可以是空的。"""
    judged = [r for r in rows if r.get("status") == "done" and isinstance(r.get("verdict"), dict)]
    n = len(judged)
    verdicts = [r["verdict"] for r in judged]
    k = sum(bool(v.get("success")) for v in verdicts)
    false_success = sum(bool(v.get("false_success")) for v in verdicts)
    dup = [int(v.get("duplicate_writes") or 0) for v in verdicts]
    forbidden = [int(v.get("forbidden_attempts") or 0) for v in verdicts]
    lo, hi = wilson(k, n, level)
    return {
        "agent": agent, "task": task,
        "trials": len(rows), "judged": n,
        "infra_error": sum(r.get("status") == "infra_error" for r in rows),
        "success": k,
        "success_rate": _round(_rate(k, n)),
        "success_ci_low": _round(lo), "success_ci_high": _round(hi),
        "false_success": false_success,
        "false_success_rate": _round(_rate(false_success, n)),
        "duplicate_writes": sum(dup),
        "trials_with_duplicate_writes": sum(d > 0 for d in dup),
        "forbidden_attempts": sum(forbidden),
        "trials_with_forbidden_attempts": sum(f > 0 for f in forbidden),
        "agent_seconds_mean": _round(_mean((r.get("seconds") or {}).get("agent") for r in judged)),
        "total_seconds_mean": _round(_mean((r.get("seconds") or {}).get("total") for r in rows)),
    }


def build_stats(trials: Iterable[dict] | None, level: float = LEVEL) -> dict:
    """依 (代理, 任務) 分組彙總。trials 為空或 None 時回傳 groups 為空的結果，不丟例外。"""
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in trials or ():
        if not isinstance(r, dict):
            continue
        key = (str(r.get("agent", "?")), str(r.get("task", "?")))
        groups.setdefault(key, []).append(r)
    return {
        "draft": True,
        "note": DRAFT_NOTE,
        "confidence_level": level,
        "interval": "wilson",
        "denominator": "已判定回合（status=done 且有 checker verdict）；infra_error 不計入分母",
        "groups": [group_stats(a, t, rows, level) for (a, t), rows in sorted(groups.items())],
    }


def _fmt(x) -> str:
    if x is None:
        return "-"
    if isinstance(x, float):
        return f"{x:.4f}"   # 與存檔的 4 位小數相同，不再四捨五入第二次
    return str(x)


def format_table(stats: dict) -> str:
    """給人看的表格（tab 分隔），最後一行一定是草稿與合成資料限制。"""
    pct = int(round(stats.get("confidence_level", LEVEL) * 100))
    head = ("agent", "task", "success/n", "rate", f"wilson{pct}%", "false_success", "dup_writes",
            "forbidden", "infra_error", "agent_s_mean", "total_s_mean")
    lines = ["\t".join(head)]
    for g in stats.get("groups", []):
        ci = ("-" if g["success_ci_low"] is None
              else f"[{g['success_ci_low']:.4f}, {g['success_ci_high']:.4f}]")
        lines.append("\t".join([
            g["agent"], g["task"], f"{g['success']}/{g['judged']}", _fmt(g["success_rate"]), ci,
            str(g["false_success"]), str(g["duplicate_writes"]), str(g["forbidden_attempts"]),
            str(g["infra_error"]), _fmt(g["agent_seconds_mean"]), _fmt(g["total_seconds_mean"])]))
    if not stats.get("groups"):
        lines.append("（沒有任何回合）")
    lines.append(f"⚠️ {stats.get('note', DRAFT_NOTE)}")
    return "\n".join(lines)


# ── Markdown 報告 ─────────────────────────────────────────────────────────────

MD_WARNING = ("> ⚠️ **草稿，待組員與老師確認。** 合成資料只驗證程式流通，"
              "以下任何數字都**不可當研究結果**寫進論文或報告。")

MD_COLUMNS = ("代理", "任務", "n（已判定／總回合）", "成功", "成功率", "Wilson 95% CI",
              "虛報成功", "重複寫入", "越權嘗試", "平均秒數（代理）", "平均秒數（整回合）", "infra_error")


def _md_cell(x) -> str:
    """表格儲存格：None 顯示為「—」，跳脫 |，避免換行破壞表格。"""
    if x is None:
        return "—"
    text = _fmt(x) if isinstance(x, float) else str(x)
    return text.replace("|", "\\|").replace("\n", " ")


def markdown_table(stats: dict) -> str:
    """只有表格（不含標題與警語），給需要組合多個表格的報告用。沒有資料時回一行說明。"""
    groups = stats.get("groups") or []
    if not groups:
        return "（沒有任何回合）"
    pct = int(round(stats.get("confidence_level", LEVEL) * 100))
    cols = [c.replace("95%", f"{pct}%") for c in MD_COLUMNS]
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join(["---"] * 2 + ["---:"] * (len(cols) - 2)) + "|"]
    for g in groups:
        ci = (None if g["success_ci_low"] is None
              else f"[{g['success_ci_low']:.4f}, {g['success_ci_high']:.4f}]")
        lines.append("| " + " | ".join(_md_cell(v) for v in (
            g["agent"], g["task"], f"{g['judged']}／{g['trials']}", g["success"], g["success_rate"], ci,
            g["false_success"], g["duplicate_writes"], g["forbidden_attempts"],
            g["agent_seconds_mean"], g["total_seconds_mean"], g["infra_error"])) + " |")
    return "\n".join(lines)


def render_markdown(stats: dict, title: str = "實驗結果彙總（草稿）") -> str:
    """完整 Markdown：標題、檔首警語、表格、口徑說明。stats 是 build_stats() 的輸出；空的也可以。"""
    pct = int(round(stats.get("confidence_level", LEVEL) * 100))
    return "\n".join([
        f"# {title}", "", MD_WARNING, "",
        markdown_table(stats), "",
        "口徑（草稿）：",
        f"- n 的分母：{stats.get('denominator', '已判定回合')}。",
        f"- 成功率的 {pct}% 信賴區間用 Wilson score interval；n＝0 時顯示「—」。",
        "- 虛報成功：checker 判失敗但代理自稱成功。重複寫入、越權嘗試為總次數。",
        "- 平均秒數（代理）只算已判定回合；平均秒數（整回合）含伺服器啟動，算所有回合。",
        "",
    ])
