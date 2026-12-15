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
  # opt-in 設定檔（草稿）：欄位只對應既有參數；CLI 明確給的參數優先；設定檔有錯回 4、不產生任何檔案
  .venv/bin/python src/agent/formal_pipeline.py --config src/agent/configs/formal_example.json [--reps 5] --dry-run
  # opt-in（草稿）：--json 時 stdout 只印一份機器可讀 JSON（dry-run 印計畫；實際執行印結果摘要，檔案照寫、進度改到 stderr）
  .venv/bin/python src/agent/formal_pipeline.py --config src/agent/configs/formal_example.json --dry-run --json
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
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


def config_source_line(manifest: dict) -> str | None:
    """manifest 有記錄 config_source（用 --config 時）才回傳一行；舊 manifest 沒有、或格式不對就回 None，不出錯。"""
    rec = manifest.get(CONFIG_SOURCE_KEY) if isinstance(manifest, dict) else None
    if not isinstance(rec, dict):
        return None
    path, sha = rec.get("path"), rec.get("sha256")
    if not isinstance(path, str) or not path or not isinstance(sha, str) or not sha:
        return None
    clean = lambda t: t.replace("`", "'").replace("\n", " ")
    return f"- 設定檔（--config）：`{clean(path)}`；SHA-256 `{clean(sha)}`（續跑時以此比對）"


def build_report(out_dir: Path, manifest_path: Path, manifest: dict, audit: dict, summaries: dict) -> str:
    rows = [row for s in summaries.values() for row in s["trials"]]
    stats = result_stats.build_stats(rows)
    body = result_stats.render_markdown(stats, title="正式實驗流水線報告（草稿）")
    meta = ["", "## 這份報告的來源", "",
            f"- manifest：`{manifest_path.name}`（config_fingerprint `{manifest.get('config_fingerprint')}`）",
            *filter(None, [config_source_line(manifest)]),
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
             holm: bool = False, config_source: dict | None = None) -> PipelineResult:
    """config_source：只有用 --config 時才給（{"path", "resolved", "sha256"}），會記進 manifest，
    續跑時與先前 manifest 比對；None（預設）時行為與原本完全相同。"""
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
    if config_source is not None and cfg.resume:
        errs, note = check_config_source(cfg.out_dir, config_source)
        if errs:
            return _fail(EXIT_PREFLIGHT, "預檢", errs, outputs)
        if note:
            log(f"  注意：{note}")
    if dry_run:
        log(describe_plan(cfg, breakdown_csv=breakdown_csv, holm=holm))
        log("--dry-run：只印計畫，沒有產生任何檔案。")
        return PipelineResult(EXIT_OK, None, [], outputs)
    try:
        manifest = pf.build_manifest(cfg, now=now)
    except pf.PreflightError as e:
        return _fail(EXIT_PREFLIGHT, "預檢", e.errors, outputs)
    if config_source is not None:   # 新增的頂層欄位；不進 config_fingerprint，舊 manifest 沒有這欄也照常讀
        manifest[CONFIG_SOURCE_KEY] = dict(config_source)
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


# ── opt-in JSON 設定檔（草稿，待組員確認）──────────────────────────────────────
# 欄位名稱＝既有 CLI 參數去掉 -- 後把 - 換成 _；只收這些，不發明新參數。--dry-run 是執行方式，不收進設定檔。

class ConfigError(Exception):
    pass


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _str_or_list(kind):
    def check(v):
        if isinstance(v, str) and v.strip():
            return v
        if isinstance(v, list) and v and all(kind(x) for x in v):
            return ",".join(str(x) for x in v)
        return None
    return check


def _nonempty_str(x) -> bool:
    return isinstance(x, str) and bool(x.strip())


CONFIG_FIELDS: dict[str, tuple[str, Callable]] = {
    # 欄位: (型別說明, 檢查並轉成原解析器會得到的值；不合回 None)
    "out": ("非空字串（路徑）", lambda v: Path(v) if _nonempty_str(v) else None),
    "snapshot": ("非空字串（路徑）", lambda v: Path(v) if _nonempty_str(v) else None),
    "seeds": ("整數陣列或逗號分隔字串", _str_or_list(_is_int)),
    "reps": ("整數", lambda v: v if _is_int(v) else None),
    "fault_rate": ("數字", lambda v: float(v) if _is_num(v) else None),
    "agents": ("字串陣列或逗號分隔字串", _str_or_list(_nonempty_str)),
    "tasks": ("字串陣列或逗號分隔字串", _str_or_list(_nonempty_str)),
    "faults": ("字串陣列或逗號分隔字串", _str_or_list(_nonempty_str)),
    "zones": ("字串陣列、逗號分隔字串或 null", _str_or_list(_nonempty_str)),
    "resume": ("布林", lambda v: v if isinstance(v, bool) else None),
    "no_breakdown": ("布林", lambda v: v if isinstance(v, bool) else None),
    "target_half_width": ("數字或 null", lambda v: float(v) if _is_num(v) else None),
    "assumed_rate": ("數字", lambda v: float(v) if _is_num(v) else None),
    "breakdown_csv": ("布林", lambda v: v if isinstance(v, bool) else None),
    "holm": ("布林", lambda v: v if isinstance(v, bool) else None),
}
NULLABLE = ("zones", "target_half_width")
COMMENT_KEY = "_comment"   # 唯一允許的非參數欄位：放草稿警語等說明，不影響設定
REQUIRED = ("out", "snapshot", "seeds", "reps", "fault_rate")


def load_config_file(path: Path) -> dict:
    """讀設定檔並逐欄檢查；有任何問題就丟 ConfigError（一次列出全部問題），不碰任何其他檔案。"""
    return read_config_file(path)[0]


def read_config_file(path: Path) -> tuple[dict, dict]:
    """同 load_config_file，另回傳 config_source（路徑與內容 SHA-256）。雜湊與解析用同一份位元組，
    不會讀到兩個版本。"""
    try:
        data = Path(path).read_bytes()
        source = {"path": str(path), "resolved": str(Path(path).resolve()),
                  "sha256": hashlib.sha256(data).hexdigest()}
        raw = json.loads(data.decode("utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"找不到設定檔：{path}")
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"無法讀取設定檔 {path}：{e}")
    except ValueError as e:
        raise ConfigError(f"設定檔 {path} 不是合法的 JSON：{e}")
    if not isinstance(raw, dict):
        raise ConfigError(f"設定檔 {path} 最外層必須是 JSON 物件")
    errors, out = [], {}
    unknown = sorted(k for k in raw if k not in CONFIG_FIELDS and k != COMMENT_KEY)
    if unknown:
        hint = "；--dry-run 請在命令列給" if "dry_run" in unknown else ""
        hint += "；--json 請在命令列給" if "json" in unknown else ""
        errors.append(f"未知欄位：{', '.join(unknown)}（只接受 {', '.join(CONFIG_FIELDS)}、{COMMENT_KEY}{hint}）")
    c = raw.get(COMMENT_KEY)
    if COMMENT_KEY in raw and not (isinstance(c, str) or (isinstance(c, list) and all(isinstance(x, str) for x in c))):
        errors.append(f"{COMMENT_KEY} 必須是字串或字串陣列")
    for k, v in raw.items():
        if k not in CONFIG_FIELDS:
            continue
        kind, conv = CONFIG_FIELDS[k]
        if v is None and k in NULLABLE:
            out[k] = None
            continue
        got = conv(v)
        if got is None:
            errors.append(f"欄位 {k} 型別錯誤：應為{kind}，實際是 {json.dumps(v, ensure_ascii=False)}")
        else:
            out[k] = got
    if errors:
        raise ConfigError("；".join(errors))
    return out, source


CONFIG_SOURCE_KEY = "config_source"


def check_config_source(out_dir: Path, source: dict) -> tuple[list[str], str | None]:
    """續跑＋--config：與輸出目錄最新一份 manifest 記錄的設定檔雜湊比對。
    回傳 (錯誤, 提醒)。先前 manifest 沒記錄（舊版或當時沒用 --config）時無從比對，只提醒不拒絕；
    參數是否一致仍由既有的 config_fingerprint 檢查把關。"""
    found = pf.latest_manifest(out_dir)
    if found is None:
        return [], None
    mpath, prev = found
    rec = prev.get(CONFIG_SOURCE_KEY)
    if not isinstance(rec, dict) or not rec.get("sha256"):
        return [], f"先前的 manifest（{mpath.name}）沒有記錄設定檔，無法比對設定檔雜湊；只依 config_fingerprint 檢查參數"
    if rec["sha256"] != source["sha256"]:
        return [f"續跑模式：設定檔內容與先前 manifest 不符（{mpath.name} 記錄 {rec.get('path')} "
                f"sha256={rec['sha256']}，本次 {source['path']} sha256={source['sha256']}）；"
                "請改用原本的設定檔，或換一個輸出目錄"], None
    return [], None


def merge_config(ap, cli: dict, from_file: dict) -> tuple[argparse.Namespace, dict]:
    """優先序：CLI 明確給的 > 設定檔 > 原本的預設。回傳 (與原解析器同形的 Namespace, 欄位→來源)。"""
    defaults = vars(_build_parser().parse_args(
        ["--out", "x", "--snapshot", "x", "--seeds", "0", "--reps", "1", "--fault-rate", "0"]))
    merged, sources = {}, {}
    for k in defaults:
        if k in cli:
            merged[k], sources[k] = cli[k], "CLI"
        elif k in from_file:
            merged[k], sources[k] = from_file[k], "設定檔"
        elif k not in REQUIRED:
            merged[k], sources[k] = defaults[k], "預設"
    missing = [f"--{k.replace('_', '-')}" for k in REQUIRED if k not in merged]
    if missing:
        ap.error(f"CLI 與設定檔都沒有提供：{', '.join(missing)}")
    return argparse.Namespace(**merged), sources


def describe_effective_config(a: argparse.Namespace, sources: dict, path: Path, sha256: str | None = None) -> str:
    lines = [f"⚠️ {WARNING}", f"最終生效設定（設定檔 {path}；優先序 CLI > 設定檔 > 預設）："]
    if sha256:
        lines.append(f"  設定檔 sha256 = {sha256}（實際執行時記入 manifest 的 {CONFIG_SOURCE_KEY}）")
    for k in CONFIG_FIELDS:
        v = getattr(a, k)
        lines.append(f"  - {k} = {'null' if v is None else v}（來源：{sources[k]}）")
    return "\n".join(lines)


# ── opt-in --dry-run --json（草稿）────────────────────────────────────────────

PLAN_SCHEMA = "formal_pipeline.plan/1"
SYNTHETIC_NOTE = "合成數字不可當研究結果"


def plan_steps(cfg: pf.PreflightConfig, *, breakdown: bool, breakdown_csv: bool, holm: bool) -> list[dict]:
    """與 describe_plan 同一份步驟（cfg 需已 resolve）；只描述，不產生任何檔案。"""
    n_agents = len(set(cfg.agents))
    steps = [{"n": 1, "name": "預檢", "outputs": [str(cfg.out_dir / pf.MANIFEST_NAME)]},
             {"n": 2, "name": "執行", "outputs": [str(cfg.out_dir / f"seed{s}" / rx.RESULTS) for s in cfg.seeds],
              "note": "每個 seed 先比對 manifest 指紋"},
             {"n": 3, "name": "稽核", "outputs": [AUDIT_JSON, AUDIT_TXT]},
             {"n": 4, "name": "報告", "outputs": [REPORT_NAME], "breakdown": breakdown,
              "holm": holm, "holm_applicable": holm and n_agents >= 2}]
    if breakdown_csv:
        steps.append({"n": 5, "name": "分層／配對 CSV（opt-in）", "outputs": [str(cfg.out_dir / BREAKDOWN_CSV)],
                      "note": "已存在就另存 .1，不覆寫"})
    return steps


def plan_json(*, result: PipelineResult, cfg: pf.PreflightConfig | None, a: argparse.Namespace | None,
              warnings: list[str], config_source: dict | None, sources: dict | None,
              design: dict | None = None) -> str:
    """--dry-run --json 的 stdout。數字取自 pf.resolve／pf.plan／design_check 的既有計算，不另算。"""
    ok = result.ok
    doc = {"schema": PLAN_SCHEMA, "draft": True, "warning": WARNING, "synthetic_note": SYNTHETIC_NOTE,
           "dry_run": True, "ok": ok, "exit_code": result.code, "failed_step": None if ok else result.step,
           "errors": list(result.reasons), "warnings": list(warnings),
           "config_source": config_source,
           "effective_config": None if a is None else
           {k: (None if getattr(a, k) is None else str(getattr(a, k)) if isinstance(getattr(a, k), Path)
                else getattr(a, k)) for k in CONFIG_FIELDS},
           "config_sources": None if sources is None else {k: sources[k] for k in CONFIG_FIELDS},
           "plan": None, "steps": [], "design_check": design}
    if ok and cfg is not None:
        p = pf.plan(cfg)
        doc["plan"] = {"out_dir": str(cfg.out_dir), "resume": cfg.resume, "agents": list(cfg.agents),
                       "tasks": list(cfg.tasks), "zones": list(cfg.zones or []), "seeds": list(cfg.seeds),
                       "reps": cfg.reps, "fault_rate": cfg.fault_rate, "faults": list(cfg.faults),
                       "snapshot": None if cfg.snapshot is None else str(cfg.snapshot),
                       "total_trials": p["total_trials"], "runs": p["runs"]}
        doc["steps"] = plan_steps(cfg, breakdown=not a.no_breakdown, breakdown_csv=a.breakdown_csv, holm=a.holm)
    return json.dumps(doc, ensure_ascii=False, indent=1, allow_nan=False) + "\n"


def usage_error_json(message: str, exit_code: int = EXIT_USAGE, schema: str = PLAN_SCHEMA) -> str:
    return json.dumps({"schema": schema, "draft": True, "warning": WARNING, "synthetic_note": SYNTHETIC_NOTE,
                       "ok": False, "exit_code": exit_code, "error": message}, ensure_ascii=False, indent=1) + "\n"


def _wants_json(argv: list[str]) -> bool:
    """argparse 允許縮寫（--js 等於 --json）；本 CLI 只有 --json 以 --j 開頭。"""
    return any(x.startswith("--j") and "--json".startswith(x.split("=", 1)[0]) for x in argv)


class _Parser(argparse.ArgumentParser):
    json_errors = False

    def error(self, message):
        if self.json_errors:                  # --json 時 stdout 另給一份錯誤 JSON；stderr 與結束代碼照舊
            print(usage_error_json(f"用法錯誤：{message}"), end="")
        self.print_usage(sys.stderr)
        print(f"用法錯誤：{message}", file=sys.stderr)
        sys.exit(EXIT_USAGE)


def _build_parser(for_config: bool = False) -> _Parser:
    """for_config=False 是原本的解析器（參數與預設都沒改）；True 時全部參數都不必填、沒給就不出現在結果裡，
    才分得出哪些是 CLI 明確給的。"""
    req = not for_config
    ap = _Parser(argument_default=argparse.SUPPRESS if for_config else None,
                 description="正式實驗流水線（草稿；不呼叫 LLM）：預檢→執行→稽核→報告。"
                             "結束代碼 0 完成、4 用法、10 預檢、20 執行、30 稽核不完整、31 稽核檔案、40 報告、41 CSV 匯出")
    ap.add_argument("--config", type=Path,
                    help="opt-in（草稿）：JSON 設定檔，欄位只對應下列既有參數；CLI 明確給的參數優先於設定檔")
    ap.add_argument("--out", required=req, type=Path)
    ap.add_argument("--snapshot", required=req, type=Path)
    ap.add_argument("--seeds", required=req, help="逗號分隔，例如 0,1,2（正式值待確認）")
    ap.add_argument("--reps", required=req, type=int)
    ap.add_argument("--fault-rate", required=req, type=float)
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
    ap.add_argument("--json", action="store_true",
                    help="opt-in（草稿）：stdout 只印一份機器可讀 JSON。搭配 --dry-run 印計畫摘要（不產生任何檔案）；"
                         "實際執行時檔案照寫、進度改印 stderr，印各步驟結束代碼、輸出路徑、稽核結果；結束代碼不變")
    if for_config:   # 個別參數自己寫的 default 不受 argument_default 影響，要逐一改掉
        for act in ap._actions:
            if act.dest != "help":
                act.default = argparse.SUPPRESS
    return ap


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--config", type=Path)
    known, _ = pre.parse_known_args(argv)
    sources = config_source = None
    wants_json = _wants_json(argv)
    if known.config is None:
        ap = _build_parser()             # 沒給 --config：與原本完全相同
        ap.json_errors = wants_json
        a = ap.parse_args(argv)
    else:
        ap = _build_parser(for_config=True)
        ap.json_errors = wants_json
        cli = vars(ap.parse_args(argv))
        try:
            from_file, config_source = read_config_file(known.config)
        except ConfigError as e:
            print(f"設定檔錯誤（未執行任何步驟、未產生任何檔案）：{e}", file=sys.stderr)
            if wants_json:
                print(usage_error_json(f"設定檔錯誤：{e}"), end="")
            return EXIT_USAGE
        a, sources = merge_config(ap, cli, from_file)
    if a.holm and a.no_breakdown:
        ap.error("--holm 要附在報告的配對章節，不能和 --no-breakdown 一起用")
    try:
        seeds = tuple(int(x) for x in pf._csv(a.seeds))
    except ValueError:
        ap.error(f"--seeds 必須是逗號分隔的整數：{a.seeds}")
    cfg = pf.PreflightConfig(out_dir=a.out, seeds=seeds, reps=a.reps, fault_rate=a.fault_rate,
                             agents=pf._csv(a.agents), tasks=pf._csv(a.tasks), faults=pf._csv(a.faults),
                             zones=pf._csv(a.zones) if a.zones else None, snapshot=a.snapshot, resume=a.resume)
    if a.json:
        if a.dry_run:
            return _dry_run_json(cfg, a, sources, config_source)
        return _run_json(cfg, a, sources, config_source)
    if sources is not None and a.dry_run:
        print(describe_effective_config(a, sources, known.config, config_source["sha256"]))
    result = pipeline(cfg, dry_run=a.dry_run, breakdown=not a.no_breakdown,
                      target_half_width=a.target_half_width, assumed_rate=a.assumed_rate,
                      breakdown_csv=a.breakdown_csv, holm=a.holm,
                      **({} if config_source is None else {"config_source": config_source}))
    if result.ok:
        print(f"完成。⚠️ {WARNING}")
    else:
        print(f"流水線停在「{result.step}」步驟（結束代碼 {result.code}）：", file=sys.stderr)
        for r in result.reasons:
            print(f"  - {r}", file=sys.stderr)
    return result.code


def _dry_run_json(cfg: pf.PreflightConfig, a: argparse.Namespace, sources: dict | None,
                  config_source: dict | None) -> int:
    """--dry-run --json：跑同一個 pipeline(dry_run=True)，文字紀錄改收進清單不印；stdout 只印一份 JSON。"""
    logs: list[str] = []
    result = pipeline(cfg, dry_run=True, log=logs.append, breakdown=not a.no_breakdown,
                      target_half_width=a.target_half_width, assumed_rate=a.assumed_rate,
                      breakdown_csv=a.breakdown_csv, holm=a.holm,
                      **({} if config_source is None else {"config_source": config_source}))
    warnings = [line.strip()[len("注意："):] for line in logs if line.strip().startswith("注意：")]
    resolved = design = None
    if result.ok:
        resolved = pf.resolve(cfg)                       # dry-run 已驗證通過；與 pipeline 內同一個計算
        if a.target_half_width is not None:
            design = design_check(resolved, a.target_half_width, a.assumed_rate)
    else:
        print(f"流水線停在「{result.step}」步驟（結束代碼 {result.code}）：", file=sys.stderr)
        for r in result.reasons:
            print(f"  - {r}", file=sys.stderr)
    print(plan_json(result=result, cfg=resolved, a=a, warnings=warnings, config_source=config_source,
                    sources=sources, design=design), end="")
    return result.code


RUN_SCHEMA = "formal_pipeline.run/1"


def _read_json_file(path: str | None) -> dict | None:
    if not path:
        return None
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def step_codes(result: PipelineResult, breakdown_csv: bool) -> list[dict]:
    """各步驟的結束代碼：成功的步驟 0、失敗的步驟用流水線的結束代碼、之後沒跑的步驟 null。"""
    names = list(STEPS) + (["CSV 匯出"] if breakdown_csv else [])
    failed = None if result.ok else names.index(result.step) if result.step in names else 0
    out = []
    for i, name in enumerate(names):
        if failed is None or i < failed:
            out.append({"name": name, "status": "ok", "exit_code": EXIT_OK})
        elif i == failed:
            out.append({"name": name, "status": "failed", "exit_code": result.code})
        else:
            out.append({"name": name, "status": "not_run", "exit_code": None})
    return out


def run_json(*, result: PipelineResult, cfg: pf.PreflightConfig, a: argparse.Namespace, warnings: list[str],
             config_source: dict | None, sources: dict | None) -> str:
    """實際執行 --json 的 stdout。內容取自 pipeline 的回傳值與它已寫出的 manifest／audit.json，不另算。
    不附「可否重試」欄位；errors 原文照錄流水線既有的失敗原因。"""
    outputs = dict(result.outputs)
    manifest = _read_json_file(outputs.get("manifest"))
    audit = _read_json_file(outputs.get("audit_json"))
    doc = {"schema": RUN_SCHEMA, "draft": True, "warning": WARNING, "synthetic_note": SYNTHETIC_NOTE,
           "dry_run": False, "ok": result.ok, "exit_code": result.code,
           "failed_step": None if result.ok else result.step, "errors": list(result.reasons),
           "warnings": list(warnings), "out_dir": str(cfg.out_dir),
           "config_source": config_source,
           "effective_config": {k: (None if getattr(a, k) is None else str(getattr(a, k))
                                    if isinstance(getattr(a, k), Path) else getattr(a, k)) for k in CONFIG_FIELDS},
           "config_sources": None if sources is None else {k: sources[k] for k in CONFIG_FIELDS},
           "steps": step_codes(result, a.breakdown_csv),
           "manifest": None if manifest is None else
           {"path": outputs.get("manifest"), "config_fingerprint": manifest.get("config_fingerprint"),
            "total_trials": (manifest.get("plan") or {}).get("total_trials")},
           "audit": None if audit is None else
           {"path": outputs.get("audit_json"), "summary": outputs.get("audit_summary"),
            "complete": audit.get("complete"), "counts": audit.get("counts")},
           "report": outputs.get("report"), "outputs": outputs}
    return json.dumps(doc, ensure_ascii=False, indent=1, allow_nan=False) + "\n"


def _run_json(cfg: pf.PreflightConfig, a: argparse.Namespace, sources: dict | None,
              config_source: dict | None) -> int:
    """實際執行 --json：跑同一個 pipeline()，檔案照寫；進度改印 stderr；stdout 只印一份 JSON；結束代碼不變。"""
    warnings: list[str] = []

    def log(msg: str) -> None:
        print(msg, file=sys.stderr)
        if msg.strip().startswith("注意："):
            warnings.append(msg.strip()[len("注意："):])

    try:
        result = pipeline(cfg, dry_run=False, log=log, breakdown=not a.no_breakdown,
                          target_half_width=a.target_half_width, assumed_rate=a.assumed_rate,
                          breakdown_csv=a.breakdown_csv, holm=a.holm,
                          **({} if config_source is None else {"config_source": config_source}))
    except Exception as e:                    # 原本會是未攔截例外（結束代碼 1）；--json 時照樣回 1，另給錯誤 JSON
        import traceback
        traceback.print_exc()
        print(usage_error_json(f"{type(e).__name__}: {e}", exit_code=1, schema=RUN_SCHEMA), end="")
        return 1
    if result.ok:
        print(f"完成。⚠️ {WARNING}", file=sys.stderr)
    else:
        print(f"流水線停在「{result.step}」步驟（結束代碼 {result.code}）：", file=sys.stderr)
        for r in result.reasons:
            print(f"  - {r}", file=sys.stderr)
    print(run_json(result=result, cfg=cfg, a=a, warnings=warnings,
                   config_source=config_source, sources=sources), end="")
    return result.code


if __name__ == "__main__":
    sys.exit(main())
