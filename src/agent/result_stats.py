# -*- coding: utf-8 -*-
"""實驗結果統計彙總（草稿，待組員與老師確認）。依分工由林柏岳負責。

⚠️ 草稿：統計口徑（分母、信賴水準、要報哪些指標）待組員與老師確認。
⚠️ 合成資料只驗證程式流通，跑出來的任何數字都不可以當研究結果寫進論文或報告。

輸入是 run_experiment.summarize() 產生的 summary["trials"]（每回合一列，判定過的有 verdict）。
統計函式全部是純函式：不讀檔、不連伺服器、不重新判分；checker 的判定照單全收。
檔尾另有獨立 CLI 層（main）：只負責讀 summary.json、檢查欄位、呼叫 build_stats／render_markdown，
不改口徑也不改函式簽名。用法：
  .venv/bin/python src/agent/result_stats.py --inputs runs/formal_a0 [--out runs/formal_a0/stats.md]
  # opt-in（草稿）：結構化 JSON 摘要；可搭配 --out（不覆寫）
  .venv/bin/python src/agent/result_stats.py --inputs runs/formal_a0 --json [--out runs/formal_a0/stats.json]
結束代碼：0 成功；3 檔案或欄位錯誤；4 用法錯誤。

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

import argparse
import json
import math
import sys
from pathlib import Path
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


# ── CLI 層（草稿）：只讀檔與檢查，統計一律交給上面的純函式 ───────────────────

EXIT_OK, EXIT_FILE_ERROR, EXIT_USAGE = 0, 3, 4
SUMMARY = "summary.json"
REQUIRED_FIELDS = ("agent", "task", "status")
MAX_PROBLEMS = 20


class StatsInputError(Exception):
    """輸入檔不存在、不是 JSON、沒有 trials，或回合缺必要欄位。"""


def find_summaries(paths) -> list[Path]:
    """檔案就用該檔；目錄則找該目錄的 summary.json 與 seed*/summary.json（與 result_breakdown 相同）。
    同一個檔只算一次（依實際路徑）。"""
    found, seen = [], set()
    for raw in paths:
        p = Path(raw)
        if p.is_file():
            candidates = [p]
        elif p.is_dir():
            candidates = ([p / SUMMARY] if (p / SUMMARY).is_file() else []) + \
                sorted(q for q in p.glob(f"seed*/{SUMMARY}") if q.is_file())
            if not candidates:
                raise StatsInputError(f"目錄 {p} 裡沒有 {SUMMARY} 或 seed*/{SUMMARY}")
        else:
            raise StatsInputError(f"找不到輸入：{p}")
        for c in candidates:
            if c.resolve() not in seen:
                seen.add(c.resolve())
                found.append(c)
    return found


def check_trial(t, where: str) -> list[str]:
    if not isinstance(t, dict):
        return [f"{where} 不是物件（{type(t).__name__}）"]
    problems = [f"{where} 缺欄位 {k}" for k in REQUIRED_FIELDS if k not in t]
    if t.get("status") == "done" and not isinstance(t.get("verdict"), dict):
        problems.append(f"{where} status 為 done 但沒有 verdict（checker 判定）")
    return problems


def load_trials(paths) -> tuple[list[dict], list[Path]]:
    """讀取並檢查所有 summary 的 trials；有任何問題就丟 StatsInputError（列出前幾項）。"""
    files, rows, problems = find_summaries(paths), [], []
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as e:
            raise StatsInputError(f"無法讀取 {path}：{e}")
        except ValueError as e:
            raise StatsInputError(f"{path} 不是合法的 JSON：{e}")
        trials = data.get("trials") if isinstance(data, dict) else None
        if not isinstance(trials, list):
            raise StatsInputError(f"{path} 沒有 trials 清單，不像 run_experiment 的 {SUMMARY}")
        for i, t in enumerate(trials):
            problems += check_trial(t, f"{path} trials[{i}]")
        rows += [t for t in trials if isinstance(t, dict)]
    if problems:
        more = f"\n…另有 {len(problems) - MAX_PROBLEMS} 項" if len(problems) > MAX_PROBLEMS else ""
        raise StatsInputError(f"{len(problems)} 項欄位問題：\n" + "\n".join(problems[:MAX_PROBLEMS]) + more)
    return rows, files


def render_cli_report(rows: list[dict], files: list[Path], title: str = "實驗結果彙總（草稿）") -> str:
    text = render_markdown(build_stats(rows), title=title)
    return text + "\n".join(["來源（由 result_stats CLI 重新產生）：", *[f"- `{f}`" for f in files],
                             f"- 共 {len(rows)} 回合；合成數字不可當研究結果。", ""])


JSON_SCHEMA = "result_stats.summary/1"


def render_cli_json(rows: list[dict], files: list[Path]) -> str:
    """opt-in --json（草稿）：結構化統計摘要。數字全取自 build_stats（與 Markdown 同一份），不另算。"""
    stats = build_stats(rows)
    doc = {"schema": JSON_SCHEMA, "draft": True, "warning": DRAFT_NOTE,
           "confidence_level": stats["confidence_level"], "interval": stats["interval"],
           "denominator": stats["denominator"], "sources": [str(f) for f in files], "n_trials": len(rows),
           "groups": stats["groups"]}
    return json.dumps(doc, ensure_ascii=False, indent=1) + "\n"


def _error_json(message: str) -> str:
    """--json 且印到 stdout 時，錯誤也給一份 JSON（只有原因）。"""
    return json.dumps({"schema": JSON_SCHEMA, "draft": True, "warning": DRAFT_NOTE, "exit_code": EXIT_FILE_ERROR,
                       "error": message}, ensure_ascii=False, indent=1)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        print(f"用法錯誤：{message}", file=sys.stderr)
        sys.exit(EXIT_USAGE)


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(description="由既有 summary.json 重新產生 Markdown 統計報告（草稿；只讀檔，不重新判分）。"
                             "結束代碼 0 成功、3 檔案或欄位錯誤、4 用法錯誤")
    ap.add_argument("--inputs", nargs="+", required=True, type=Path,
                    help=f"{SUMMARY} 檔或目錄（目錄會找 {SUMMARY} 與 seed*/{SUMMARY}），可給多個")
    ap.add_argument("--out", type=Path, help="另把 Markdown 寫到這個路徑（已存在就拒絕，不覆寫）；不給則只印到 stdout")
    ap.add_argument("--title", default="實驗結果彙總（草稿）")
    ap.add_argument("--json", action="store_true",
                    help="opt-in（草稿）：改輸出結構化 JSON 統計摘要（代理×任務成功數／判定數／成功率／Wilson 95%% 區間）；"
                         "搭配 --out 時寫成檔，同樣不覆寫")
    a = ap.parse_args(argv)
    try:
        rows, files = load_trials(a.inputs)
    except StatsInputError as e:
        print(f"輸入錯誤：{e}", file=sys.stderr)
        if a.json and not a.out:
            print(_error_json(f"輸入錯誤：{e}"))
        return EXIT_FILE_ERROR
    text = render_cli_json(rows, files) if a.json else render_cli_report(rows, files, a.title)
    if a.out:
        try:
            a.out.parent.mkdir(parents=True, exist_ok=True)
            with open(a.out, "x", encoding="utf-8") as f:
                f.write(text)
        except FileExistsError:
            print(f"檔案錯誤：{a.out} 已存在，不覆寫", file=sys.stderr)
            return EXIT_FILE_ERROR
        except OSError as e:
            print(f"檔案錯誤：無法寫入 {a.out}：{e}", file=sys.stderr)
            return EXIT_FILE_ERROR
        print(f"已寫入 {a.out}。⚠️ {DRAFT_NOTE}", file=sys.stderr)
    elif a.json:
        print(text, end="")                 # stdout 只有一份 JSON
    else:
        print(text)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
