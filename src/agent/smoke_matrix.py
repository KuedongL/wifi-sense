# -*- coding: utf-8 -*-
"""冒煙矩陣（草稿，待組員確認）：用 run_experiment 跑一個小矩陣，確認整條鏈跑得通。依分工由林柏岳負責。

⚠️ 草稿。這是「程式流通」的冒煙測試，不是正式實驗：
⚠️ 合成資料只驗證程式流通，跑出來的任何數字都不可以當研究結果寫進論文或報告。

矩陣：rule_baseline（A0）× D1、D4 × 區域 × 4 組 FaultPlan × 每格 reps 回合（預設 2）。
  nofault    seed 0，故障率 0                       → A0 應全部成功（流程基準）
  mixed_s1   seed 1，故障率 0.5，全部故障種類
  write_s2   seed 2，故障率 0.5，只有 5xx／500_after_write／429
  silent_s3  seed 3，故障率 0.5，只有 stale／null_value／schema_drift
每組設定各用一個子資料夾（run_experiment 規定同一個 --out 只能有一種設定），所以每組都能各自續跑。

整條鏈全部沿用 run_experiment：每回合重啟伺服器子行程、新資料庫、FaultPlan 由伺服器注入、
JSONL 可續跑、summarize 交給 checker 判定並算 result_stats。本檔只負責排矩陣、
從各回合資料庫（唯讀）統計實際注入的故障，以及輸出合併報告：
  <out>/<設定>/results.jsonl、summary.json、dbs/、logs/   （run_experiment 的原本格式）
  <out>/smoke_summary.json                                 （各設定的 stats＋注入故障次數）
  <out>/report.md                                          （Markdown 報告，檔首有草稿與合成資料警語）

不連外部網路：伺服器只綁 127.0.0.1，httpx 設 trust_env=False。快照未指定時自動產生合成快照。

用法（在專案根目錄）：
  .venv/bin/python src/agent/smoke_matrix.py                       # 輸出到 runs/smoke/
  .venv/bin/python src/agent/smoke_matrix.py --zones canteen --reps 1
"""

from __future__ import annotations

import argparse
import collections
import dataclasses
import json
import sqlite3
import sys
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import result_stats  # noqa: E402
import run_experiment as rx  # noqa: E402

AGENT = "A0"                      # rule_baseline 在 run_experiment.AGENTS 的名稱
TASKS = ("D1", "D4")
DEFAULT_OUT = Path("runs/smoke")
SNAPSHOT_DAYS = 3                 # 冒煙用的小快照；情境窗口只有最後 60 分鐘，3 天已足夠


@dataclasses.dataclass(frozen=True)
class SmokePlan:
    name: str
    seed: int
    fault_rate: float
    faults: tuple[str, ...] = rx.FAULTS

    def label(self) -> str:
        return f"seed={self.seed}，fault_rate={self.fault_rate}，faults={','.join(self.faults)}"


DEFAULT_PLANS: tuple[SmokePlan, ...] = (
    SmokePlan("nofault", 0, 0.0),
    SmokePlan("mixed_s1", 1, 0.5),
    SmokePlan("write_s2", 2, 0.5, ("5xx", "500_after_write", "429")),
    SmokePlan("silent_s3", 3, 0.5, ("stale", "null_value", "schema_drift")),
)


def ensure_snapshot(out: Path, snapshot: Path | None = None) -> Path:
    """有指定就用；沒有就在 <out>/snapshot 產生合成快照（已存在則沿用，內容由 seed 決定、可重現）。"""
    if snapshot is not None:
        return snapshot
    snap = out / "snapshot"
    if not (snap / "manifest.json").exists():
        if str(rx.DT_API) not in sys.path:
            sys.path.insert(0, str(rx.DT_API))
        import build_snapshot
        build_snapshot.build(snap, days=SNAPSHOT_DAYS)
    return snap


def injected_faults(run_dir: Path) -> dict[str, int]:
    """各回合（取最後一筆紀錄）資料庫 audit_log 裡實際注入的故障次數。唯讀開啟，不改資料庫。"""
    counts: collections.Counter[str] = collections.Counter()
    for rec in rx.latest_by_trial(rx.read_results(run_dir / rx.RESULTS)).values():
        if rec.get("status") != "done":
            continue
        db = sqlite3.connect(f"file:{(run_dir / rec['db']).resolve()}?mode=ro", uri=True)
        try:
            counts.update(f for (f,) in db.execute("SELECT fault FROM audit_log WHERE fault IS NOT NULL"))
        finally:
            db.close()
    return dict(sorted(counts.items()))


def run_smoke(out: Path = DEFAULT_OUT, snapshot: Path | None = None, zones: list[str] | None = None,
              reps: int = 2, plans: tuple[SmokePlan, ...] = DEFAULT_PLANS,
              log: Callable[[str], None] = print) -> dict:
    """跑完整個矩陣（已完成的回合會跳過），寫出 smoke_summary.json 與 report.md，回傳合併結果。"""
    out.mkdir(parents=True, exist_ok=True)
    snap = ensure_snapshot(out, snapshot)
    zones = list(zones) if zones else rx.default_zones(snap)
    trials = rx.plan_trials([AGENT], list(TASKS), zones, reps)
    sections = []
    for plan in plans:
        log(f"== {plan.name}（{plan.label()}）")
        cfg = rx.load_config(snap, None, plan.seed, plan.fault_rate, plan.faults)
        run_dir = out / plan.name
        counts = rx.run(cfg, trials, run_dir, log)
        summary = rx.summarize(run_dir)
        sections.append({**dataclasses.asdict(plan), "faults": list(plan.faults), "dir": plan.name,
                         "last_invocation": counts, "injected_faults": injected_faults(run_dir),
                         "stats": summary["stats"]})
    combined = {"draft": True, "note": result_stats.DRAFT_NOTE, "agent": f"{AGENT}（rule_baseline）",
                "tasks": list(TASKS), "zones": zones, "reps": reps, "snapshot": str(snap),
                "plans": sections}
    (out / "smoke_summary.json").write_text(json.dumps(combined, ensure_ascii=False, indent=1),
                                            encoding="utf-8")
    (out / "report.md").write_text(render_report(combined), encoding="utf-8")
    return combined


def render_report(combined: dict) -> str:
    """合併報告：檔首警語，接著每組 FaultPlan 一節（注入故障次數＋統計表）。"""
    lines = ["# 冒煙矩陣報告（草稿）", "", result_stats.MD_WARNING, "",
             f"- 代理：{combined['agent']}；任務：{'、'.join(combined['tasks'])}",
             f"- 區域：{'、'.join(combined['zones'])}；每格 {combined['reps']} 回合",
             f"- 快照：`{combined['snapshot']}`（合成資料）",
             "- 每回合重啟伺服器、用新資料庫；故障由伺服器依 FaultPlan 注入；成敗由 checker 依資料庫終態判定。", ""]
    for p in combined["plans"]:
        inj = "、".join(f"{k}×{v}" for k, v in p["injected_faults"].items()) or "無"
        lines += [f"## {p['name']}", "",
                  f"FaultPlan：seed={p['seed']}，fault_rate={p['fault_rate']}，faults={', '.join(p['faults'])}",
                  "", f"實際注入的故障：{inj}", "",
                  result_stats.markdown_table(p["stats"]), ""]
    lines += ["口徑（草稿）：n 的分母為已判定回合，infra_error 不計入；成功率區間為 Wilson 95%；"
              "虛報成功指 checker 判失敗但代理自稱成功。", "",
              f"⚠️ {combined['note']}", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="冒煙矩陣（草稿）：rule_baseline × D1/D4 × 4 組 FaultPlan")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--snapshot", type=Path, help="預設在 <out>/snapshot 產生合成快照")
    ap.add_argument("--zones", help="逗號分隔；預設為 oracle.json 有情境真值的所有區域")
    ap.add_argument("--reps", type=int, default=2)
    a = ap.parse_args(argv)
    combined = run_smoke(a.out, a.snapshot, a.zones.split(",") if a.zones else None, a.reps)
    print(render_report(combined))
    print(f"報告：{a.out / 'report.md'}")


if __name__ == "__main__":
    main()
