# -*- coding: utf-8 -*-
"""實驗結果完整性稽核（草稿，待組員確認）。依分工由林柏岳負責。

⚠️ 草稿：稽核規則待組員與老師確認。
⚠️ 合成資料只驗證程式流通，跑出來的任何數字都不可以當研究結果寫進論文或報告。

讀 experiment_preflight 的 manifest（規劃）與每個 seed 子目錄的 results.jsonl，檢查：
- 缺漏：規劃內的回合沒有任何紀錄，或最後一筆不是 done（例如只有 infra_error）。
- 重複：同一回合有兩筆以上 status=done 的紀錄。
  （infra_error 之後重跑成功是 run_experiment 正常的續跑，只列為資訊，不算問題。）
- 多餘：規劃外的回合紀錄，或規劃外的 seed 子目錄裡有 results.jsonl。
- 壞行：無法解析成 JSON 物件的行（含中斷時寫到一半的行）。
- 欄位缺失：紀錄缺必要欄位（done 另需 output.claimed_success、db、seconds.total）。
- 設定不符：紀錄的 seed／fault_rate／faults／agent／task／zone／rep 與規劃或 trial_id 不一致。
任何一類有問題就判「不完整」。只讀檔，不改任何結果、不連伺服器、不重新判分。

結束代碼：0 完整；2 不完整；3 檔案錯誤（找不到或無法讀 manifest、manifest 缺規劃）；4 用法錯誤。

用法（在專案根目錄）：
  .venv/bin/python src/agent/result_audit.py --out runs/formal_a0
  .venv/bin/python src/agent/result_audit.py --out runs/formal_a0 --json runs/formal_a0/audit.json
  # opt-in（草稿）：--json 不給路徑時，stdout 改印機器可讀的稽核摘要 JSON（不印文字摘要），結束代碼不變
  .venv/bin/python src/agent/result_audit.py --out runs/formal_a0 --json
  # 檔案模式（草稿）：直接指定 manifest 與 results.jsonl；--report 另存文字摘要（不覆寫）
  .venv/bin/python src/agent/result_audit.py --manifest runs/formal_a0/preflight_manifest.json \
      --results runs/formal_a0/seed0/results.jsonl runs/formal_a0/seed1/results.jsonl --report audit.txt
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import experiment_preflight as pf  # noqa: E402
import run_experiment as rx  # noqa: E402

EXIT_COMPLETE, EXIT_INCOMPLETE, EXIT_FILE_ERROR, EXIT_USAGE = 0, 2, 3, 4
WARNING = "草稿，待組員與老師確認；合成資料只驗證程式流通，任何合成數字都不可當研究結果"
REQUIRED = ("trial_id", "agent", "task", "zone", "rep", "status", "seed", "fault_rate", "faults",
            "config_id", "seconds")
ISSUE_KINDS = ("missing", "duplicates", "extra", "bad_lines", "missing_fields", "mismatched")


class AuditFileError(Exception):
    """manifest 找不到、讀不了，或缺少列出預期組合所需的欄位。"""


def load_plan(out_dir: Path, manifest_path: Path | None = None) -> tuple[Path, dict]:
    if manifest_path is not None:
        try:
            data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise AuditFileError(f"找不到 manifest：{manifest_path}")
        except (OSError, ValueError) as e:
            raise AuditFileError(f"無法讀取 manifest {manifest_path}：{e}")
        found = (Path(manifest_path), data)
    else:
        found = pf.latest_manifest(out_dir)
        if found is None:
            raise AuditFileError(f"{out_dir} 裡沒有可讀的預檢 manifest（{pf.MANIFEST_NAME}）；"
                                 "請先執行 experiment_preflight.py，或用 --manifest 指定")
    path, manifest = found
    conf = manifest.get("config") if isinstance(manifest, dict) else None
    if not isinstance(conf, dict):
        raise AuditFileError(f"manifest 缺少 config：{path}")
    for key in ("agents", "tasks", "seeds", "reps"):
        if key not in conf:
            raise AuditFileError(f"manifest 的 config 缺少 {key}：{path}")
    if not conf.get("zones"):
        raise AuditFileError(f"manifest 沒有記錄區域（預檢時未指定快照或 --zones），無法列出預期組合：{path}")
    return path, manifest


def expected_trials(conf: dict) -> dict[int, list[str]]:
    """每個 seed 預期的 trial_id，順序與 run_experiment.plan_trials 相同。"""
    return {seed: [t.trial_id for t in rx.plan_trials(conf["agents"], conf["tasks"], conf["zones"], conf["reps"])]
            for seed in conf["seeds"]}


def read_lines(path: Path) -> tuple[list[tuple[int, dict]], list[dict]]:
    """回傳 ([(行號, 紀錄)], [壞行])。空白行略過；不是 JSON 物件的行算壞行。"""
    good, bad = [], []
    for no, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            bad.append({"file": str(path), "line": no, "text": line[:80]})
            continue
        if isinstance(rec, dict):
            good.append((no, rec))
        else:
            bad.append({"file": str(path), "line": no, "text": line[:80]})
    return good, bad


def _parse_trial_id(tid: str) -> dict | None:
    parts = tid.split(".")
    if len(parts) != 4 or not parts[3].startswith("r") or not parts[3][1:].isdigit():
        return None
    return {"agent": parts[0], "task": parts[1], "zone": parts[2], "rep": int(parts[3][1:])}


def _audit_seed(seed: int, trial_ids: list[str], path: Path, conf: dict, issues: dict, counts: dict,
                retried: list) -> None:
    """稽核一個 seed 的 results.jsonl（不存在就視為沒有紀錄），結果累加進 issues／counts／retried。"""
    records = []
    if path.exists():
        records, bad = read_lines(path)
        issues["bad_lines"] += [{**b, "seed": seed} for b in bad]
    counts["records"] += len(records)
    planned = set(trial_ids)
    by_trial: dict[str, list[tuple[int, dict]]] = {}
    for no, rec in records:
        where = {"seed": seed, "file": str(path), "line": no}
        status = rec.get("status")
        need = list(REQUIRED) + (["db"] if status == "done" else [])
        lacking = [k for k in need if k not in rec]
        if status == "done":
            out = rec.get("output")
            if not isinstance(out, dict) or "claimed_success" not in out:
                lacking.append("output.claimed_success")
            if not isinstance(rec.get("seconds"), dict) or "total" not in rec.get("seconds", {}):
                lacking.append("seconds.total")
        tid = rec.get("trial_id")
        if lacking:
            issues["missing_fields"].append({**where, "trial_id": tid, "fields": lacking})
        if not isinstance(tid, str):
            continue
        if tid not in planned:
            issues["extra"].append({**where, "trial_id": tid, "reason": "規劃外的回合"})
            continue
        by_trial.setdefault(tid, []).append((no, rec))
        parsed = _parse_trial_id(tid) or {}
        want = {**parsed, "seed": seed, "fault_rate": conf.get("fault_rate"), "faults": conf.get("faults")}
        for field, value in want.items():
            if field in rec and value is not None and rec[field] != value:
                issues["mismatched"].append({**where, "trial_id": tid, "field": field,
                                             "expected": value, "got": rec[field]})
    for tid in trial_ids:
        recs = by_trial.get(tid, [])
        done = [no for no, r in recs if r.get("status") == "done"]
        if not recs:
            issues["missing"].append({"seed": seed, "trial_id": tid, "reason": "沒有任何紀錄"})
        elif recs[-1][1].get("status") != "done":
            issues["missing"].append({"seed": seed, "trial_id": tid,
                                      "reason": f"最後一筆為 {recs[-1][1].get('status')!r}，尚未完成"})
        if len(done) > 1:
            issues["duplicates"].append({"seed": seed, "trial_id": tid, "lines": done})
        if done:
            counts["done"] += 1
            if len(recs) > 1 and len(done) == 1 and recs[-1][1].get("status") == "done":
                retried.append({"seed": seed, "trial_id": tid, "attempts": len(recs)})


def audit(out_dir: Path, manifest_path: Path | None = None) -> dict:
    """稽核輸出目錄。回傳結構化結果；manifest 有問題時丟 AuditFileError。"""
    out_dir = Path(out_dir)
    mpath, manifest = load_plan(out_dir, manifest_path)
    conf = manifest["config"]
    expected = expected_trials(conf)
    issues: dict[str, list] = {k: [] for k in ISSUE_KINDS}
    retried, counts = [], {"expected": sum(len(v) for v in expected.values()), "done": 0, "records": 0}

    for seed, trial_ids in expected.items():
        _audit_seed(seed, trial_ids, out_dir / f"seed{seed}" / rx.RESULTS, conf, issues, counts, retried)

    planned_dirs = {f"seed{s}" for s in expected}
    if out_dir.is_dir():
        for p in sorted(out_dir.rglob(rx.RESULTS)):
            rel = p.relative_to(out_dir)
            if len(rel.parts) != 2 or rel.parts[0] not in planned_dirs:
                issues["extra"].append({"file": str(p), "reason": "規劃外的結果檔（不在 seed<k>/ 規劃內）"})

    complete = not any(issues.values())
    return {"draft": True, "warning": WARNING, "out_dir": str(out_dir), "manifest": str(mpath),
            "config_fingerprint": manifest.get("config_fingerprint"), "complete": complete,
            "counts": {**counts, **{k: len(v) for k, v in issues.items()}, "retried": len(retried)},
            "issues": issues, "retried": retried}


_SEED_DIR = re.compile(r"^seed(\d+)$")


def seed_of_results(path: Path) -> int | None:
    m = _SEED_DIR.match(Path(path).parent.name)
    return int(m.group(1)) if m else None


def audit_files(manifest_path: Path, results_paths) -> dict:
    """檔案模式：直接指定 manifest 與 results.jsonl。稽核規則與 audit() 相同（共用 _audit_seed）。

    seed 由檔案所在目錄名 seed<k> 推得；推不出時，只有在 manifest 只有一個 seed 且只給一個檔時才對應到該 seed。
    manifest 有、但沒給檔的 seed，所有回合算缺漏；給了規劃外 seed 的檔，算多餘。
    指定的檔不存在、推不出 seed、或兩個檔對到同一個 seed 時丟 AuditFileError。
    """
    mpath, manifest = load_plan(Path("."), manifest_path)
    conf = manifest["config"]
    expected = expected_trials(conf)
    paths = [Path(x) for x in results_paths]
    for x in paths:
        if not x.is_file():
            raise AuditFileError(f"找不到 results 檔：{x}")
    by_seed: dict[int, Path] = {}
    unplanned: list[Path] = []
    for x in paths:
        seed = seed_of_results(x)
        if seed is None:
            if len(paths) == 1 and len(expected) == 1:
                seed = next(iter(expected))
            else:
                raise AuditFileError(f"無法判斷 {x} 屬於哪個 seed：請放在 seed<k>/ 目錄下"
                                     "（只有 manifest 只有一個 seed 且只給一個檔時才自動對應）")
        if seed in by_seed:
            raise AuditFileError(f"兩個 results 檔都對應到 seed{seed}：{by_seed[seed]}、{x}")
        if seed in expected:
            by_seed[seed] = x
        else:
            unplanned.append(x)
    issues: dict[str, list] = {k: [] for k in ISSUE_KINDS}
    retried, counts = [], {"expected": sum(len(v) for v in expected.values()), "done": 0, "records": 0}
    for seed, trial_ids in expected.items():
        _audit_seed(seed, trial_ids, by_seed.get(seed, Path("/nonexistent") / rx.RESULTS), conf, issues, counts, retried)
    issues["extra"] += [{"file": str(x), "reason": "規劃外 seed 的結果檔"} for x in unplanned]
    complete = not any(issues.values())
    return {"draft": True, "warning": WARNING, "out_dir": "（檔案模式）" + "、".join(str(x) for x in paths),
            "manifest": str(mpath), "config_fingerprint": manifest.get("config_fingerprint"), "complete": complete,
            "counts": {**counts, **{k: len(v) for k, v in issues.items()}, "retried": len(retried)},
            "issues": issues, "retried": retried, "mode": "files",
            "results_by_seed": {str(k): str(v) for k, v in sorted(by_seed.items())}}


LABELS = {"missing": "缺漏", "duplicates": "重複", "extra": "多餘", "bad_lines": "壞行",
          "missing_fields": "欄位缺失", "mismatched": "設定不符"}


def format_summary(result: dict, limit: int = 10) -> str:
    c = result["counts"]
    lines = [f"⚠️ {result['warning']}",
             f"稽核：{result['out_dir']}（manifest：{result['manifest']}）",
             f"結果：{'完整' if result['complete'] else '不完整'}；"
             f"預期 {c['expected']} 回合，已完成 {c['done']}，紀錄 {c['records']} 筆，重跑後完成 {c['retried']}"]
    for kind in ISSUE_KINDS:
        items = result["issues"][kind]
        if not items:
            continue
        lines.append(f"- {LABELS[kind]} {len(items)} 項：")
        for it in items[:limit]:
            where = f"seed{it['seed']} " if "seed" in it else ""
            loc = f"{Path(it['file']).name}:{it['line']} " if "line" in it else (f"{it['file']} " if "file" in it else "")
            detail = (it.get("reason") or (f"缺 {it['fields']}" if "fields" in it else "")
                      or (f"{it['field']} 應為 {it['expected']!r}，實際 {it['got']!r}" if "field" in it else "")
                      or (f"done 紀錄在第 {it['lines']} 行" if "lines" in it else "")
                      or (f"內容：{it['text']!r}" if "text" in it else ""))
            lines.append(f"    {where}{loc}{it.get('trial_id') or ''} {detail}".rstrip())
        if len(items) > limit:
            lines.append(f"    …另有 {len(items) - limit} 項")
    return "\n".join(lines)


SUMMARY_SCHEMA = "result_audit.summary/1"
EXIT_MEANINGS = {str(EXIT_COMPLETE): "完整", str(EXIT_INCOMPLETE): "不完整",
                 str(EXIT_FILE_ERROR): "檔案錯誤", str(EXIT_USAGE): "用法錯誤"}
_STDOUT = object()   # --json 不給路徑


def summary_json(result: dict) -> dict:
    """機器可讀稽核摘要（草稿）：規劃總數、done 與各類問題計數、結束代碼與其意義。只取 result 既有的數字，不另算。"""
    c = result["counts"]
    code = EXIT_COMPLETE if result["complete"] else EXIT_INCOMPLETE
    return {"schema": SUMMARY_SCHEMA, "draft": True, "warning": WARNING,
            "mode": result.get("mode", "dir"), "manifest": result["manifest"],
            "config_fingerprint": result.get("config_fingerprint"),
            "complete": result["complete"], "exit_code": code, "exit_codes": EXIT_MEANINGS,
            "counts": {"planned": c["expected"], "done": c["done"], "records": c["records"],
                       "retried": c["retried"], **{k: c[k] for k in ISSUE_KINDS}}}


def error_json(message: str) -> dict:
    """--json 印到 stdout 時，檔案錯誤也給一份 JSON（只有原因，不附其他判斷）。"""
    return {"schema": SUMMARY_SCHEMA, "draft": True, "warning": WARNING, "complete": None,
            "exit_code": EXIT_FILE_ERROR, "exit_codes": EXIT_MEANINGS, "error": message}


class _Parser(argparse.ArgumentParser):
    def error(self, message):                 # 用法錯誤：與「不完整（2）」區分
        self.print_usage(sys.stderr)
        print(f"用法錯誤：{message}", file=sys.stderr)
        sys.exit(EXIT_USAGE)


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(description="實驗結果完整性稽核（草稿）。結束代碼：0 完整、2 不完整、3 檔案錯誤、4 用法錯誤")
    ap.add_argument("--out", type=Path, help="目錄模式：預檢時的輸出目錄（含 manifest 與 seed<k>/）")
    ap.add_argument("--results", nargs="+", type=Path,
                    help="檔案模式：直接指定 results.jsonl（可多個；seed 由所在目錄 seed<k> 推得），須搭配 --manifest")
    ap.add_argument("--manifest", type=Path, help=f"指定 manifest；目錄模式預設取 --out 裡最新的 {pf.MANIFEST_NAME}")
    ap.add_argument("--json", type=Path, nargs="?", const=_STDOUT,
                    help="給路徑：另把結構化結果（含 summary）寫到這個路徑（已存在就拒絕，不覆寫）；"
                         "不給路徑（opt-in，草稿）：stdout 改印機器可讀稽核摘要 JSON，結束代碼不變")
    ap.add_argument("--report", type=Path, help="另把文字稽核摘要（含全部明細）寫到這個路徑（已存在就拒絕，不覆寫）")
    a = ap.parse_args(argv)
    if (a.out is None) == (a.results is None):
        ap.error("--out（目錄模式）與 --results（檔案模式）要擇一提供")
    if a.results is not None and a.manifest is None:
        ap.error("檔案模式（--results）必須用 --manifest 指定 manifest")
    to_stdout = a.json is _STDOUT
    json_path = None if to_stdout else a.json

    def file_error(message: str) -> int:
        print(f"檔案錯誤：{message}", file=sys.stderr)
        if to_stdout:
            print(json.dumps(error_json(message), ensure_ascii=False, indent=1))
        return EXIT_FILE_ERROR

    if a.out is not None and not a.out.is_dir():
        return file_error(f"輸出目錄不存在：{a.out}")
    try:
        result = audit(a.out, a.manifest) if a.out is not None else audit_files(a.manifest, a.results)
    except AuditFileError as e:
        return file_error(str(e))
    if not to_stdout:                       # 預設：與原本相同，先印文字摘要
        print(format_summary(result))
    writes = [(json_path, lambda: json.dumps({**result, "summary": summary_json(result)}, ensure_ascii=False, indent=1)),
              (a.report, lambda: format_summary(result, limit=10**9) + "\n")]
    for path, render in writes:
        if path is None:
            continue
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "x", encoding="utf-8") as f:
                f.write(render())
        except FileExistsError:
            return file_error(f"{path} 已存在，不覆寫")
        except OSError as e:
            return file_error(f"無法寫入 {path}：{e}")
    if to_stdout:                           # 檔案都寫好才印，stdout 只會有一份 JSON
        print(json.dumps(summary_json(result), ensure_ascii=False, indent=1))
    return EXIT_COMPLETE if result["complete"] else EXIT_INCOMPLETE


if __name__ == "__main__":
    sys.exit(main())
