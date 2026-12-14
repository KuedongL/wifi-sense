# -*- coding: utf-8 -*-
"""正式實驗流水線（草稿，待組員確認）。依分工由林柏岳負責。

⚠️ 草稿：流程與正式參數（seed、reps、故障率）都待組員與老師確認。
⚠️ 合成資料只驗證程式流通，跑出來的任何數字都不可以當研究結果寫進論文或報告。
⚠️ 不做 LLM：只支援固定規則對照組 rule_baseline（＝A0）；LLM 代理只預留介面，不實作、不呼叫 Ollama。

一個指令依序做完四步，全部寫進同一個輸出目錄 <out>：
  1. 預檢   experiment_preflight → <out>/preflight_manifest.json（續跑時另存 .1.json…，不覆寫）
  2. 執行   每個 seed 先做與 --require-preflight 相同的比對，再 run_experiment.run → <out>/seed<k>/results.jsonl
  3. 稽核   result_audit → <out>/audit.json、<out>/audit_summary.txt
  4. 報告   run_experiment.summarize（checker 判分）每個 seed → result_stats → <out>/report.md
           預設再附上 result_breakdown（區域／故障分層、失敗原因、配對比較、時長）；--no-breakdown 可關掉
任一步失敗就停在該步，印出步驟與原因，後面的步驟不做。輸出檔一律不覆寫（已存在就改名為 .1、.2…），不刪檔。

結束代碼：0 全部完成；4 用法錯誤；10 預檢失敗；20 執行失敗；30 稽核不完整；31 稽核檔案錯誤；40 報告失敗。

用法（在專案根目錄）：
  .venv/bin/python src/agent/formal_pipeline.py --out runs/formal_a0 --snapshot snapshots/synthetic_v1 \\
      --seeds 0,1 --reps 3 --fault-rate 0.3 [--dry-run] [--resume]
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path
from typing import Callable, Protocol

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import experiment_design as ed  # noqa: E402
import experiment_preflight as pf  # noqa: E402
import result_audit as ra  # noqa: E402
import result_breakdown as rb  # noqa: E402
import result_stats  # noqa: E402
import run_experiment as rx  # noqa: E402

EXIT_OK, EXIT_USAGE = 0, 4
EXIT_PREFLIGHT, EXIT_RUN, EXIT_AUDIT_INCOMPLETE, EXIT_AUDIT_FILE, EXIT_REPORT = 10, 20, 30, 31, 40
EXIT_CSV = 41   # opt-in --breakdown-csv 匯出失敗（report.md 已寫好）
STEPS = ("預檢", "執行", "稽核", "報告")
WARNING = pf.WARNING
REPORT_NAME, AUDIT_JSON, AUDIT_TXT = "report.md", "audit.json", "audit_summary.txt"
DESIGN_JSON = "design_check.json"
BREAKDOWN_CSV = "breakdown.csv"
DEFAULT_ASSUMED_RATE = 0.5   # 同 experiment_design --p 的預設（p=0.5 半寬最大，最保守）


# ── LLM 代理：只預留介面，不實作 ──────────────────────────────────────────────

class AgentFn(Protocol):
    """代理介面，與 run_experiment.run_a0 相同：回傳 {"claimed_success": bool, ...}。"""
    def __call__(self, client, task_id: str, zone: str, headers: dict) -> dict: ...


RESERVED_AGENTS = ("llm",)   # 預留名稱；目前一律拒絕


def llm_agent(client, task_id: str, zone: str, headers: dict) -> dict:
    """LLM 代理的預留位置。依專案規則目前不做 LLM 推理、提示詞、Ollama，所以不實作、也不登錄到 AGENTS。"""
    raise NotImplementedError("LLM 代理尚未實作（目前規定先不做 LLM 相關部分）")


# ── 結果 ──────────────────────────────────────────────────────────────────────

@dataclasses.dataclass
class PipelineResult:
    code: int
    step: str | None          # 失敗的步驟；成功為 None
    reasons: list[str]
    outputs: dict[str, str]   # 這次產生的檔案

    @property
    def ok(self) -> bool:
        return self.code == EXIT_OK


def _fail(code: int, step: str, reasons: list[str], outputs: dict) -> PipelineResult:
    return PipelineResult(code, step, reasons, outputs)


def write_new(path: Path, text: str) -> Path:
    """寫新檔；已存在就改名為 <stem>.1<suffix>、.2…，絕不覆寫。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    candidate, n = path, 0
    while True:
        try:
            with open(candidate, "x", encoding="utf-8") as f:
                f.write(text)
            return candidate
        except FileExistsError:
            n += 1
            candidate = path.with_name(f"{path.stem}.{n}{path.suffix}")


def _agents_for_runner(agents) -> list[str]:
    return [pf.AGENT_ALIASES[a] for a in agents]


def check_reserved(cfg: pf.PreflightConfig) -> list[str]:
    bad = [a for a in cfg.agents if a in RESERVED_AGENTS]
    return [f"代理 {bad} 是預留給 LLM 的介面，尚未實作（目前規定先不做 LLM）；請用 rule_baseline"] if bad else []


def describe_plan(cfg: pf.PreflightConfig, breakdown_csv: bool = False, holm: bool = False) -> str:
    c = pf.resolve(cfg)
    p = pf.plan(c)
    lines = [f"⚠️ {WARNING}",
             f"輸出目錄：{c.out_dir}（{'續跑' if c.resume else '新實驗'}）",
             f"代理 {list(c.agents)}、任務 {list(c.tasks)}、區域 {list(c.zones or [])}",
             f"seeds {list(c.seeds)}、reps {c.reps}、故障率 {c.fault_rate}、故障種類 {list(c.faults)}",
             f"共 {p['total_trials']} 回合："]
    lines += [f"  seed{r['seed']}：{r['trials']} 回合 → {r['dir']}" for r in p["runs"]]
    lines += ["步驟：", f"  1. 預檢 → {c.out_dir / pf.MANIFEST_NAME}",
              "  2. 執行（每個 seed 先比對 manifest 指紋）→ seed<k>/results.jsonl",
              f"  3. 稽核 → {AUDIT_JSON}、{AUDIT_TXT}", f"  4. 報告 → {REPORT_NAME}（預設附分層與時長，--no-breakdown 可關）"]
    if holm:
        n_agents = len(set(c.agents))
        lines.append("  　 報告的配對比較附 Holm-Bonferroni 校正 p（opt-in，草稿）" +
                     ("" if n_agents >= 2 else f"；本次只有 {n_agents} 個代理，配對不適用，報告會標明 Holm 校正不適用"))
    if breakdown_csv:
        lines.append(f"  5. 分層／配對 CSV（opt-in）→ {c.out_dir / BREAKDOWN_CSV}（已存在就另存 .1，不覆寫）")
    return "\n".join(lines)


# ── 設計檢查（opt-in，草稿）──────────────────────────────────────────────────

def design_check(cfg: pf.PreflightConfig, target: float, assumed_rate: float = DEFAULT_ASSUMED_RATE) -> dict:
    """用 experiment_design 反推達到目標 Wilson 半寬所需的 reps，與本次 plan 的 reps 比較。只估算，不阻擋。

    cfg 需已 resolve（zones 已展開）。輸入不合理時丟 experiment_design.DesignError。
    """
    seeds, zones = len(cfg.seeds), len(cfg.zones or [])
    need_n = ed.required_n(target, assumed_rate)
    need_reps = ed.min_reps(target, assumed_rate, seeds, zones)
    n = ed.per_group_n(seeds, cfg.reps, zones)
    achieved = ed.half_width(assumed_rate, n)
    meets = n >= need_n
    res = {"draft": True, "target_half_width": target, "assumed_rate": assumed_rate, "level": ed.LEVEL,
           "seeds": seeds, "zones": zones, "per_group_n": n, "required_n": need_n,
           "required_reps": need_reps, "actual_reps": cfg.reps, "achieved_half_width": round(achieved, 4),
           "meets_target": meets, "assumptions": list(ed.ASSUMPTIONS), "warning": ed.WARNING}
    if not meets:
        res["shortfall"] = (f"reps {cfg.reps} 不足：每組 n＝{n}，假設成功率 {assumed_rate} 時半寬約 {achieved:.4f}，"
                            f"超過目標 {target}；至少需要 reps {need_reps}（每組 n≥{need_n}）。只警告，不阻擋執行")
    return res


def describe_design_check(dc: dict) -> str:
    lines = [f"設計檢查（opt-in，草稿）：目標半寬 {dc['target_half_width']}、假設成功率 {dc['assumed_rate']}"
             f"（是假設，不是結果）、信賴水準 {dc['level']:.0%}",
             f"  每組 n＝seeds {dc['seeds']} × reps {dc['actual_reps']} × 區域 {dc['zones']}＝{dc['per_group_n']}；"
             f"所需 n {dc['required_n']}、所需 reps {dc['required_reps']}、預估半寬 {dc['achieved_half_width']:.4f}",
             "  結果：" + ("達標" if dc["meets_target"] else f"⚠️ 警告：{dc['shortfall']}")]
    return "\n".join(lines)


def design_section(dc: dict) -> str:
    rows = [("目標半寬", dc["target_half_width"]), ("假設成功率（輸入的假設，不是結果）", dc["assumed_rate"]),
            ("信賴水準", f"{dc['level']:.0%}"), ("seeds × 區域", f"{dc['seeds']} × {dc['zones']}"),
            ("實際 reps", dc["actual_reps"]), ("每組 n（代理×任務）", dc["per_group_n"]),
            ("所需 n", dc["required_n"]), ("所需 reps", dc["required_reps"]),
            ("預估半寬", f"{dc['achieved_half_width']:.4f}"), ("是否達標", "是" if dc["meets_target"] else "否（只警告）")]
    lines = ["## 設計檢查（opt-in，草稿）", "", f"> ⚠️ {dc['warning']}。", "",
             "| 項目 | 值 |", "|---|---|"] + [f"| {k} | {v} |" for k, v in rows] + [""]
    if not dc["meets_target"]:
        lines += [f"> ⚠️ {dc['shortfall']}。", ""]
    lines += ["假設："] + [f"- {a}" for a in dc["assumptions"]] + [
        "- 每組 n 以計畫回合數計；infra_error 不計入分母，實際 n 可能更小", ""]
    return "\n".join(lines)


def _breakdown_result(out_dir: Path, seeds, agents, holm: bool = False) -> dict:
    paths = [out_dir / f"seed{s}" / "summary.json" for s in seeds]
    pair = tuple(agents[:2]) if len(set(agents)) >= 2 else None
    if holm and pair:   # opt-in；沿用 result_breakdown 的 Holm 實作
        return rb.breakdown(paths, pair, holm_correction=True)
    return rb.breakdown(paths, pair)


def breakdown_csv_text(out_dir: Path, seeds, agents) -> str:
    """沿用 result_breakdown.to_csv（同一份分層／seed／infra 敏感度／配對結果），加 UTF-8 BOM 方便 Excel 開。"""
    return "\ufeff" + rb.to_csv(_breakdown_result(out_dir, seeds, agents))


def breakdown_section(out_dir: Path, seeds, agents, holm: bool = False) -> str:
    """把 result_breakdown 的結果接在報告後面（標題降一級）。單一代理時配對標「不適用」。

    holm=True（opt-in）時配對章節附 Holm-Bonferroni 校正 p；單一代理時另註明校正也不適用。
    """
    res = _breakdown_result(out_dir, seeds, agents, holm=holm)
    if len(set(agents)) < 2:
        res["pair_na"] = (f"本次只有 {len(set(agents))} 個代理（{', '.join(sorted(set(agents)))}），沒有可配對的對象；"
                          "配對比較要等 A1–A3 加入後才適用")
        if holm:
            res["pair_na"] += "。已開啟 --holm，但沒有配對 p 值，Holm-Bonferroni 校正同樣不適用（m＝0）"
    return rb.render_markdown(res, title="分層、失敗原因、配對與時長（草稿）", base_level=2)


def build_report(out_dir: Path, manifest_path: Path, manifest: dict, audit: dict, summaries: dict) -> str:
    rows = [row for s in summaries.values() for row in s["trials"]]
    stats = result_stats.build_stats(rows)
    body = result_stats.render_markdown(stats, title="正式實驗流水線報告（草稿）")
    meta = ["", "## 這份報告的來源", "",
            f"- manifest：`{manifest_path.name}`（config_fingerprint `{manifest.get('config_fingerprint')}`）",
            f"- git commit：`{(manifest.get('git') or {}).get('commit')}`；"
            f"未提交檔案 {len((manifest.get('git') or {}).get('dirty') or [])} 個",
            f"- 稽核：{'完整' if audit['complete'] else '不完整'}；預期 {audit['counts']['expected']} 回合，"
            f"完成 {audit['counts']['done']}，重跑後完成 {audit['counts']['retried']}",
            "- 各 seed：" + "、".join(f"seed{s} {len(v['trials'])} 回合" for s, v in summaries.items()),
            "- 各 seed 的判分明細在 `seed<k>/summary.json`。", ""]
    return body + "\n".join(meta)


def pipeline(cfg: pf.PreflightConfig, *, dry_run: bool = False, log: Callable[[str], None] = print,
             now=None, breakdown: bool = True, target_half_width: float | None = None,
             assumed_rate: float = DEFAULT_ASSUMED_RATE, breakdown_csv: bool = False,
             holm: bool = False) -> PipelineResult:
    outputs: dict[str, str] = {}
    errors = check_reserved(cfg)
    if holm and not breakdown:
        errors.append("--holm 要附在報告的配對章節，不能和 --no-breakdown 一起用")
    if cfg.snapshot is None or not (cfg.snapshot / "manifest.json").exists() \
            or not (cfg.snapshot / "oracle.json").exists():
        errors.append(f"快照目錄不完整或不存在：{cfg.snapshot}（需要 manifest.json 與 oracle.json）")
    if errors:
        return _fail(EXIT_PREFLIGHT, "預檢", errors, outputs)

    # 1. 預檢
    log("[1/4 預檢]")
    errs, warns = pf.validate(cfg)
    if errs:
        return _fail(EXIT_PREFLIGHT, "預檢", errs, outputs)
    for w in warns:
        log(f"  注意：{w}")
    cfg = pf.resolve(cfg)
    dc = None
    if target_half_width is not None:
        try:
            dc = design_check(cfg, target_half_width, assumed_rate)
        except ed.DesignError as e:
            return _fail(EXIT_PREFLIGHT, "預檢", [f"設計檢查參數不合理：{e}"], outputs)
        log("  " + describe_design_check(dc).replace("\n", "\n  "))
    if dry_run:
        log(describe_plan(cfg, breakdown_csv=breakdown_csv, holm=holm))
        log("--dry-run：只印計畫，沒有產生任何檔案。")
        return PipelineResult(EXIT_OK, None, [], outputs)
    try:
        manifest = pf.build_manifest(cfg, now=now)
    except pf.PreflightError as e:
        return _fail(EXIT_PREFLIGHT, "預檢", e.errors, outputs)
    mpath = pf.write_manifest(manifest, cfg.out_dir / pf.MANIFEST_NAME)
    outputs["manifest"] = str(mpath)
    log(f"  manifest：{mpath}")
    if dc is not None:   # 另存，不寫進 manifest（不改 config_fingerprint）
        outputs["design_check"] = str(write_new(cfg.out_dir / DESIGN_JSON, json.dumps(dc, ensure_ascii=False, indent=1)))

    # 2. 執行
    log("[2/4 執行]")
    agents = _agents_for_runner(cfg.agents)
    trials = rx.plan_trials(agents, list(cfg.tasks), list(cfg.zones), cfg.reps)
    for seed in cfg.seeds:
        run_dir = cfg.out_dir / f"seed{seed}"
        try:
            pf.verify_run(run_dir, snapshot=cfg.snapshot, agents=agents, tasks=cfg.tasks, zones=cfg.zones,
                          reps=cfg.reps, seed=seed, fault_rate=cfg.fault_rate, faults=cfg.faults)
        except pf.PreflightError as e:
            return _fail(EXIT_RUN, "執行", [f"seed{seed} 與預檢 manifest 不符，拒絕執行："] + e.errors, outputs)
        try:
            rc = rx.load_config(cfg.snapshot, None, seed, cfg.fault_rate, tuple(cfg.faults))
            counts = rx.run(rc, trials, run_dir, log=lambda m, s=seed: log(f"  seed{s} {m}"))
        except SystemExit as e:
            return _fail(EXIT_RUN, "執行", [f"seed{seed}：{e.code}"], outputs)
        except Exception as e:  # noqa: BLE001 — 任何例外都要停在這一步並回報
            return _fail(EXIT_RUN, "執行", [f"seed{seed}：{type(e).__name__}: {e}"], outputs)
        outputs[f"results_seed{seed}"] = str(run_dir / rx.RESULTS)
        log(f"  seed{seed} 完成：{counts}")

    # 3. 稽核
    log("[3/4 稽核]")
    try:
        audit = ra.audit(cfg.out_dir, mpath)
    except ra.AuditFileError as e:
        return _fail(EXIT_AUDIT_FILE, "稽核", [str(e)], outputs)
    summary_text = ra.format_summary(audit)
    outputs["audit_json"] = str(write_new(cfg.out_dir / AUDIT_JSON, json.dumps(audit, ensure_ascii=False, indent=1)))
    outputs["audit_summary"] = str(write_new(cfg.out_dir / AUDIT_TXT, summary_text + "\n"))
    log("  " + summary_text.replace("\n", "\n  "))
    if not audit["complete"]:
        bad = [f"{ra.LABELS[k]} {n} 項" for k, n in audit["counts"].items() if k in ra.ISSUE_KINDS and n]
        return _fail(EXIT_AUDIT_INCOMPLETE, "稽核",
                     [f"結果不完整：{'、'.join(bad)}；明細見 {outputs['audit_summary']}。"
                      "infra_error 可加 --resume 重跑同一指令只補缺的回合"], outputs)

    # 4. 報告
    log("[4/4 報告]")
    try:
        summaries = {seed: rx.summarize(cfg.out_dir / f"seed{seed}") for seed in cfg.seeds}
        text = build_report(cfg.out_dir, mpath, manifest, audit, summaries)
        if dc is not None:
            text += "\n" + design_section(dc)
        if breakdown:
            text += "\n" + breakdown_section(cfg.out_dir, cfg.seeds, _agents_for_runner(cfg.agents), holm=holm)
        outputs["report"] = str(write_new(cfg.out_dir / REPORT_NAME, text))
    except Exception as e:  # noqa: BLE001
        return _fail(EXIT_REPORT, "報告", [f"{type(e).__name__}: {e}"], outputs)
    log(f"  報告：{outputs['report']}")
    if breakdown_csv:   # opt-in；失敗就停在這一步，report.md 保留
        try:
            text = breakdown_csv_text(cfg.out_dir, cfg.seeds, _agents_for_runner(cfg.agents))
            outputs["breakdown_csv"] = str(write_new(cfg.out_dir / BREAKDOWN_CSV, text))
        except Exception as e:  # noqa: BLE001
            return _fail(EXIT_CSV, "CSV 匯出", [f"{type(e).__name__}: {e}"], outputs)
        log(f"  分層／配對 CSV：{outputs['breakdown_csv']}")
    return PipelineResult(EXIT_OK, None, [], outputs)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        print(f"用法錯誤：{message}", file=sys.stderr)
        sys.exit(EXIT_USAGE)


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(description="正式實驗流水線（草稿；不呼叫 LLM）：預檢→執行→稽核→報告。"
                             "結束代碼 0 完成、4 用法、10 預檢、20 執行、30 稽核不完整、31 稽核檔案、40 報告、41 CSV 匯出")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--snapshot", required=True, type=Path)
    ap.add_argument("--seeds", required=True, help="逗號分隔，例如 0,1,2（正式值待確認）")
    ap.add_argument("--reps", required=True, type=int)
    ap.add_argument("--fault-rate", required=True, type=float)
    ap.add_argument("--agents", default="rule_baseline", help="目前只支援 rule_baseline；LLM 只預留")
    ap.add_argument("--tasks", default=",".join(pf.SUPPORTED_TASKS), help="只支援 D1、D4")
    ap.add_argument("--faults", default=",".join(rx.FAULTS))
    ap.add_argument("--zones", help="預設依快照 oracle 的全部情境區域")
    ap.add_argument("--resume", action="store_true", help="輸出目錄已有結果時續跑（設定必須與先前 manifest 相同）")
    ap.add_argument("--dry-run", action="store_true", help="只檢查並印出計畫，不產生任何檔案")
    ap.add_argument("--no-breakdown", action="store_true",
                    help="報告不附 result_breakdown 的分層、失敗原因、配對與時長章節（預設會附）")
    ap.add_argument("--target-half-width", type=float, default=None,
                    help="opt-in 設計檢查：目標 Wilson 95%% 半寬（例如 0.1）；預設不檢查。不足只警告，不阻擋")
    ap.add_argument("--assumed-rate", type=float, default=DEFAULT_ASSUMED_RATE,
                    help=f"設計檢查用的假設成功率（不是結果），預設 {DEFAULT_ASSUMED_RATE}（最保守）")
    ap.add_argument("--breakdown-csv", action="store_true",
                    help=f"opt-in：另在輸出目錄產出 {BREAKDOWN_CSV}（result_breakdown 的分層／配對 CSV）；預設不產")
    ap.add_argument("--holm", action="store_true",
                    help="opt-in：報告配對比較附 Holm-Bonferroni 校正 p（沿用 result_breakdown；草稿）。不能和 --no-breakdown 併用")
    a = ap.parse_args(argv)
    if a.holm and a.no_breakdown:
        ap.error("--holm 要附在報告的配對章節，不能和 --no-breakdown 一起用")
    try:
        seeds = tuple(int(x) for x in pf._csv(a.seeds))
    except ValueError:
        ap.error(f"--seeds 必須是逗號分隔的整數：{a.seeds}")
    cfg = pf.PreflightConfig(out_dir=a.out, seeds=seeds, reps=a.reps, fault_rate=a.fault_rate,
                             agents=pf._csv(a.agents), tasks=pf._csv(a.tasks), faults=pf._csv(a.faults),
                             zones=pf._csv(a.zones) if a.zones else None, snapshot=a.snapshot, resume=a.resume)
    result = pipeline(cfg, dry_run=a.dry_run, breakdown=not a.no_breakdown,
                      target_half_width=a.target_half_width, assumed_rate=a.assumed_rate,
                      breakdown_csv=a.breakdown_csv, holm=a.holm)
    if result.ok:
        print(f"完成。⚠️ {WARNING}")
    else:
        print(f"流水線停在「{result.step}」步驟（結束代碼 {result.code}）：", file=sys.stderr)
        for r in result.reasons:
            print(f"  - {r}", file=sys.stderr)
    return result.code


if __name__ == "__main__":
    sys.exit(main())
