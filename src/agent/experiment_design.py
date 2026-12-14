# -*- coding: utf-8 -*-
"""實驗設計估算（草稿，待組員確認）。依分工由林柏岳負責。

⚠️ 草稿：只是規劃用的估算，正式參數（seed、reps、區域、故障率）仍待組員與老師決定。
⚠️ 「預期成功率」是使用者輸入的假設，不是實驗結果；合成資料跑出的數字不可當研究結果，也不要拿來當這裡的輸入去下結論。
不執行任何回合、不呼叫 LLM。

估算三件事：
1. 給目標 Wilson 95% 信賴區間半寬與預期成功率 p，反推每組（代理×任務）需要多少已判定回合 n。
2. 給 seeds × reps × 區域 × 任務數 × 代理數，算總回合數；給每回合秒數，推估總時長。
3. CLI 印出不同 reps 下的每組 n、預期半寬、總回合數與時長對照表。

半寬定義為 (上界 − 下界) / 2，用與 result_stats.wilson 相同的 Wilson score 公式，把成功數當成 p·n（可為小數）；
p·n 為整數時與 result_stats.wilson 完全一致。

假設（都會印在 CLI 輸出）：
- 每回合視為獨立的伯努利試驗、成功率固定為 p。實際上不同區域情境不同、同一 (seed, 區域, rep) 的故障表固定，
  回合之間不完全獨立，所以真正的區間可能比估算寬。
- 每組 n＝seeds × reps × 區域數（目前報告是把所有 seed 合在一起算一個區間，見 README 待確認第 13 點）。
- infra_error 回合不算進 n；時長估算以輸入的每回合秒數（含伺服器啟動）乘上總回合數，不含重跑。

用法（在專案根目錄）：
  .venv/bin/python src/agent/experiment_design.py --target-half-width 0.1 --p 0.7 --seeds 3 --seconds-per-trial 1.5
  # opt-in（草稿）：stdout 改印機器可讀 JSON 摘要（取代文字）；結束代碼不變
  .venv/bin/python src/agent/experiment_design.py --target-half-width 0.1 --p 0.7 --json
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import result_stats  # noqa: E402

LEVEL = result_stats.LEVEL
MAX_N = 1_000_000
EXIT_OK, EXIT_USAGE = 0, 4
DEFAULT_REPS = (1, 2, 3, 5, 10, 20, 30)
DEFAULT_ZONES = 4      # 目前合成快照 oracle 有情境真值的區域數（library_2f、canteen、admin_1f、eng_3f）
WARNING = ("草稿，待組員與老師確認；這是規劃用估算，預期成功率是輸入的假設不是結果，"
           "正式參數仍待定；合成數字不可當研究結果")
ASSUMPTIONS = (
    "每回合視為獨立、成功率固定為 p 的伯努利試驗；實際上區域情境不同、故障表固定，真正的區間可能更寬",
    "每組（代理×任務）n＝seeds × reps × 區域數；所有 seed 合併算一個區間（與目前 report.md 相同）",
    "半寬＝(Wilson 上界 − 下界)/2，成功數以 p·n 代入；infra_error 不計入 n",
    "總時長＝總回合數 × 輸入的每回合秒數（含伺服器啟動），不含重跑與判分時間",
)


class DesignError(ValueError):
    """輸入不合理（成功率超界、半寬過小或過大、計數非正整數）。"""


def _check_p(p: float) -> None:
    if isinstance(p, bool) or not isinstance(p, (int, float)) or not math.isfinite(p) or not 0.0 <= p <= 1.0:
        raise DesignError(f"預期成功率必須在 [0, 1]：{p!r}")


def _check_count(name: str, v) -> None:
    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
        raise DesignError(f"{name} 必須是正整數：{v!r}")


def wilson_bounds(p: float, n: int, level: float = LEVEL) -> tuple[float, float]:
    """成功數＝p·n（可為小數）時的 Wilson 區間；p·n 為整數時與 result_stats.wilson 相同。"""
    _check_p(p)
    _check_count("n", n)
    z = result_stats.z_for(level)
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    lo = 0.0 if p == 0 else max(0.0, center - half)
    hi = 1.0 if p == 1 else min(1.0, center + half)
    return lo, hi


def half_width(p: float, n: int, level: float = LEVEL) -> float:
    lo, hi = wilson_bounds(p, n, level)
    return (hi - lo) / 2


def required_n(target: float, p: float, level: float = LEVEL, max_n: int = MAX_N) -> int:
    """半寬 ≤ target 的最小 n。半寬對 n 嚴格遞減（p 固定），所以用二分搜尋。"""
    _check_p(p)
    if isinstance(target, bool) or not isinstance(target, (int, float)) or not math.isfinite(target):
        raise DesignError(f"目標半寬必須是有限數字：{target!r}")
    if target <= 0:
        raise DesignError(f"目標半寬必須大於 0：{target}")
    if target >= 0.5:
        raise DesignError(f"目標半寬 {target} 過大：Wilson 半寬永遠小於 0.5，這個目標沒有意義")
    if half_width(p, max_n, level) > target:
        raise DesignError(f"目標半寬 {target} 過小：p={p} 時即使 n={max_n:,} 半寬仍為 "
                          f"{half_width(p, max_n, level):.6f}，請放寬目標")
    lo, hi = 1, max_n
    while lo < hi:
        mid = (lo + hi) // 2
        if half_width(p, mid, level) <= target:
            hi = mid
        else:
            lo = mid + 1
    return lo


def per_group_n(seeds: int, reps: int, zones: int) -> int:
    for name, v in (("seeds", seeds), ("reps", reps), ("zones", zones)):
        _check_count(name, v)
    return seeds * reps * zones


def total_trials(seeds: int, reps: int, zones: int, tasks: int, agents: int) -> int:
    for name, v in (("tasks", tasks), ("agents", agents)):
        _check_count(name, v)
    return per_group_n(seeds, reps, zones) * tasks * agents


def estimate_seconds(trials: int, seconds_per_trial: float) -> float:
    if isinstance(seconds_per_trial, bool) or not isinstance(seconds_per_trial, (int, float)) \
            or not math.isfinite(seconds_per_trial) or seconds_per_trial <= 0:
        raise DesignError(f"每回合秒數必須大於 0：{seconds_per_trial!r}")
    return trials * seconds_per_trial


def min_reps(target: float, p: float, seeds: int, zones: int, level: float = LEVEL) -> int:
    """達到目標半寬所需的最少 reps（每組 n＝seeds×reps×zones）。"""
    need = required_n(target, p, level)
    return max(1, math.ceil(need / per_group_n(seeds, 1, zones)))


def fmt_duration(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.0f} 秒"
    if seconds < 3600:
        return f"{seconds / 60:.1f} 分"
    return f"{seconds / 3600:.2f} 小時"


def design_table(p_values, seeds: int, zones: int, tasks: int, agents: int, reps_list=DEFAULT_REPS,
                 seconds_per_trial: float | None = None, level: float = LEVEL) -> list[dict]:
    rows = []
    for reps in reps_list:
        n = per_group_n(seeds, reps, zones)
        total = total_trials(seeds, reps, zones, tasks, agents)
        row = {"reps": reps, "n_per_group": n, "total_trials": total,
               "half_width": {p: half_width(p, n, level) for p in p_values}}
        if seconds_per_trial is not None:
            row["seconds"] = estimate_seconds(total, seconds_per_trial)
        rows.append(row)
    return rows


def render(rows: list[dict], p_values, seconds_given: bool) -> str:
    head = ["reps", "每組 n"] + [f"半寬 p={p:g}" for p in p_values] + ["總回合"] + (["推估時長"] if seconds_given else [])
    lines = ["| " + " | ".join(head) + " |", "|" + "---:|" * len(head)]
    for r in rows:
        cells = [str(r["reps"]), str(r["n_per_group"])] + [f"{r['half_width'][p]:.4f}" for p in p_values] \
            + [str(r["total_trials"])] + ([fmt_duration(r["seconds"])] if seconds_given else [])
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _floats(text: str) -> tuple[float, ...]:
    return tuple(float(x) for x in text.split(",") if x.strip())


def _ints(text: str) -> tuple[int, ...]:
    return tuple(int(x) for x in text.split(",") if x.strip())


JSON_SCHEMA = "experiment_design.summary/1"
SYNTHETIC_NOTE = "合成數字不可當研究結果"


def summary_json(inputs: dict, rows: list[dict], targets: list[dict], p_values) -> str:
    """opt-in --json（草稿）：與文字輸出同一份計算（design_table、required_n、min_reps），不另算。"""
    table = [{"reps": r["reps"], "n_per_group": r["n_per_group"], "total_trials": r["total_trials"],
              "half_width": [{"p": p, "half_width": r["half_width"][p]} for p in p_values],
              "seconds": r.get("seconds")} for r in rows]
    doc = {"schema": JSON_SCHEMA, "draft": True, "warning": WARNING, "synthetic_note": SYNTHETIC_NOTE,
           "confidence_level": LEVEL, "interval": "wilson", "inputs": inputs,
           "targets": targets, "table": table, "assumptions": list(ASSUMPTIONS)}
    return json.dumps(doc, ensure_ascii=False, indent=1, allow_nan=False) + "\n"


def error_json(message: str) -> str:
    return json.dumps({"schema": JSON_SCHEMA, "draft": True, "warning": WARNING, "synthetic_note": SYNTHETIC_NOTE,
                       "exit_code": EXIT_USAGE, "error": message}, ensure_ascii=False, indent=1)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        print(f"用法錯誤：{message}", file=sys.stderr)
        sys.exit(EXIT_USAGE)


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(description="實驗設計估算（草稿）：Wilson 95% 半寬與回合數、時長對照。不執行回合、不呼叫 LLM")
    ap.add_argument("--p", default="0.5", help="預期成功率（假設），可逗號分隔多個；0.5 最保守。預設 0.5")
    ap.add_argument("--target-half-width", type=float, help="目標 Wilson 95%% 半寬，例如 0.1；給了才反推所需 n 與 reps")   # %% ：argparse help 會做 %% 格式化
    ap.add_argument("--seeds", type=int, default=1, help="fault seed 數（正式值待定）")
    ap.add_argument("--zones", type=int, default=DEFAULT_ZONES, help=f"區域數，預設 {DEFAULT_ZONES}（目前合成快照的情境區域數）")
    ap.add_argument("--tasks", type=int, default=2, help="任務數，預設 2（只支援 D1、D4；D2/D3/D5/D6 尚無定義）")
    ap.add_argument("--agents", type=int, default=1, help="代理數，預設 1（目前只有 rule_baseline）")
    ap.add_argument("--reps", default=",".join(map(str, DEFAULT_REPS)), help="要列在對照表的 reps，逗號分隔")
    ap.add_argument("--seconds-per-trial", type=float, help="每回合秒數（含伺服器啟動），給了才推估總時長")
    ap.add_argument("--json", action="store_true",
                    help="opt-in（草稿）：stdout 改印機器可讀 JSON 摘要（輸入、估算回合數／總回合／時長、假設、警語），取代文字")
    a = ap.parse_args(argv)
    try:
        p_values = _floats(a.p)
        reps_list = _ints(a.reps)
        if not p_values or not reps_list:
            raise DesignError("--p 與 --reps 至少要有一個值")
        for p in p_values:
            _check_p(p)
        rows = design_table(p_values, a.seeds, a.zones, a.tasks, a.agents, reps_list, a.seconds_per_trial)
        targets, target_data = [], []
        if a.target_half_width is not None:
            for p in p_values:
                need = required_n(a.target_half_width, p)
                reps = min_reps(a.target_half_width, p, a.seeds, a.zones)
                total = total_trials(a.seeds, reps, a.zones, a.tasks, a.agents)
                target_data.append({"p": p, "required_n": need, "min_reps": reps,
                                    "n_per_group": per_group_n(a.seeds, reps, a.zones), "total_trials": total,
                                    "seconds": None if a.seconds_per_trial is None
                                    else estimate_seconds(total, a.seconds_per_trial)})
                line = (f"- p={p:g}：每組至少 n={need}；以 seeds={a.seeds}、區域={a.zones} 需 reps≥{reps}"
                        f"（每組 n={per_group_n(a.seeds, reps, a.zones)}、總回合 {total}")
                if a.seconds_per_trial is not None:
                    line += f"、約 {fmt_duration(estimate_seconds(total, a.seconds_per_trial))}"
                targets.append(line + "）")
    except (DesignError, ValueError) as e:
        print(f"用法錯誤：{e}", file=sys.stderr)
        if a.json:
            print(error_json(f"用法錯誤：{e}"))
        return EXIT_USAGE
    if a.json:                              # stdout 只有一份 JSON；文字輸出不印
        inputs = {"p": list(p_values), "target_half_width": a.target_half_width, "seeds": a.seeds,
                  "zones": a.zones, "tasks": a.tasks, "agents": a.agents, "reps": list(reps_list),
                  "seconds_per_trial": a.seconds_per_trial}
        try:
            print(summary_json(inputs, rows, target_data, p_values), end="")
        except ValueError as e:             # 例如 --seconds-per-trial inf 之類無法成為嚴格 JSON 的值
            print(f"用法錯誤：{e}", file=sys.stderr)
            print(error_json(f"用法錯誤：{e}"))
            return EXIT_USAGE
        return EXIT_OK
    print(f"⚠️ {WARNING}")
    print(f"設定：seeds={a.seeds}、區域={a.zones}、任務={a.tasks}、代理={a.agents}；信賴水準 {int(LEVEL * 100)}%（Wilson）")
    if targets:
        print(f"\n目標半寬 {a.target_half_width}：")
        print("\n".join(targets))
    print("\n不同 reps 的對照：")
    print(render(rows, p_values, a.seconds_per_trial is not None))
    if a.seconds_per_trial is None:
        print("（未給 --seconds-per-trial，不推估時長）")
    print("\n假設：")
    print("\n".join(f"- {x}" for x in ASSUMPTIONS))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
