# -*- coding: utf-8 -*-
"""正式實驗前檢查與可重現 manifest（草稿，待組員確認）。依分工由林柏岳負責。

⚠️ 草稿：檢查項目與 manifest 欄位待組員與老師確認。
⚠️ 合成資料只驗證程式流通，跑出來的任何數字都不可以當研究結果寫進論文或報告。

只做檢查與記錄，不執行任何回合，也不呼叫任何 LLM／Ollama。

檢查（任一失敗就拒絕，CLI 以非零代碼結束）：
- 代理：目前只支援 rule_baseline（＝run_experiment 的 A0）；其他一律視為未知。
- 任務：只支援 D1、D4。D2／D3／D5／D6 尚無定義（不在程式庫，見 src/dt-api/AUDIT-draft.md 第 3 節），明確拒絕，不自行發明。
- 重複組合：代理（含別名）、任務、seed、區域不可重複。
- 故障率在 [0, 1]；reps ≥ 1；至少一個 seed；故障種類必須是 chaos.FAULTS 之一。
- 輸出目錄已有結果（任何 results.jsonl 或先前的 manifest）時拒絕，以免混入或覆蓋；
  續跑模式（resume）允許，但設定指紋必須與先前的 manifest 相同。
- 有指定快照時：區域必須都有 oracle 情境真值（D4 判定需要）。

manifest 內容：草稿與「合成數字不可當研究結果」警語、建立時間（UTC）、設定本身與指紋、
每個 seed 的輸出子目錄與回合數、git commit／分支／未提交檔案清單、Python 與套件版本、
任務 JSON 與關鍵程式檔的 SHA256、快照檔案的 SHA256（有指定時）。

用法（在專案根目錄）：
  .venv/bin/python src/agent/experiment_preflight.py --out runs/formal_a0 --seeds 0,1,2 --reps 3 --fault-rate 0.3
  .venv/bin/python src/agent/experiment_preflight.py --out runs/formal_a0 --seeds 0,1,2 --reps 3 --fault-rate 0.3 --resume
  # opt-in（草稿）：stdout 改印一份機器可讀 JSON 摘要；manifest 寫入與結束代碼不變
  .venv/bin/python src/agent/experiment_preflight.py --out runs/formal_a0 --seeds 0,1,2 --reps 3 --fault-rate 0.3 --json
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import hashlib
import json
import math
import platform
import subprocess
import sys
from importlib import metadata
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))

import run_experiment as rx  # noqa: E402

MANIFEST_NAME = "preflight_manifest.json"
SCHEMA_VERSION = 1
WARNING = ("草稿，待組員與老師確認；合成資料只驗證程式流通，"
           "以本設定跑出的任何合成數字都不可當研究結果寫進論文或報告")

AGENT_ALIASES = {"rule_baseline": "A0", "A0": "A0"}       # 目前只支援固定規則對照組
SUPPORTED_TASKS = ("D1", "D4")
UNDEFINED_TASKS = ("D2", "D3", "D5", "D6")

KEY_FILES = (
    "src/agent/rule_baseline.py", "src/agent/run_experiment.py", "src/agent/result_stats.py",
    "src/agent/smoke_matrix.py", "src/agent/experiment_preflight.py",
    "src/dt-api/server.py", "src/dt-api/checker.py", "src/dt-api/chaos.py", "src/dt-api/engine.py",
    "src/dt-api/store.py", "src/dt-api/build_snapshot.py", "src/dt-api/openapi.yaml",
    "src/analysis/pipeline.py", "src/dt-api/requirements.txt",
)
PACKAGES = ("fastapi", "starlette", "pydantic", "uvicorn", "httpx", "pandas", "numpy", "PyYAML",
            "pytest", "jsonschema", "openapi-spec-validator")
SNAPSHOT_FILES = ("samples.csv", "zones.json", "oracle.json", "manifest.json")


class PreflightError(ValueError):
    """檢查失敗。errors 是給人看的訊息清單。"""

    def __init__(self, errors: list[str]):
        super().__init__("；".join(errors))
        self.errors = errors


@dataclasses.dataclass(frozen=True)
class PreflightConfig:
    out_dir: Path
    seeds: tuple[int, ...]
    reps: int
    fault_rate: float
    agents: tuple[str, ...] = ("rule_baseline",)
    tasks: tuple[str, ...] = SUPPORTED_TASKS
    faults: tuple[str, ...] = rx.FAULTS
    zones: tuple[str, ...] | None = None           # None＝依快照 oracle 的全部情境區域
    snapshot: Path | None = None
    resume: bool = False


# ── 檢查 ──────────────────────────────────────────────────────────────────────

def _dupes(items) -> list:
    seen, out = set(), []
    for x in items:
        if x in seen and x not in out:
            out.append(x)
        seen.add(x)
    return out


def _existing_results(out_dir: Path) -> list[Path]:
    if not out_dir.exists():
        return []
    found = [p for p in out_dir.rglob(rx.RESULTS) if p.is_file() and p.stat().st_size > 0]
    found += sorted(out_dir.glob("preflight_manifest*.json"))
    return sorted(set(found))


def _manifest_order(p: Path) -> int:
    """preflight_manifest.json → 0，preflight_manifest.<n>.json → n。"""
    parts = p.name.split(".")
    return int(parts[1]) if len(parts) == 3 and parts[1].isdigit() else 0


def latest_manifest(out_dir: Path) -> tuple[Path, dict] | None:
    """目錄裡最新的一份可解析 manifest（preflight_manifest.json、.1.json、.2.json… 取編號最大）。"""
    if not out_dir.is_dir():
        return None
    for p in sorted(out_dir.glob("preflight_manifest*.json"), key=_manifest_order, reverse=True):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            return p, data
    return None


def _previous_manifest(out_dir: Path) -> dict | None:
    found = latest_manifest(out_dir)
    return found[1] if found else None


def resolve(cfg: PreflightConfig) -> PreflightConfig:
    """未指定區域但有快照時，依快照 oracle 補上全部情境區域。檢查、指紋、manifest 都用這份。"""
    if cfg.zones is None and cfg.snapshot is not None and (cfg.snapshot / "oracle.json").exists():
        return dataclasses.replace(cfg, zones=tuple(rx.default_zones(cfg.snapshot)))
    return cfg


def validate(cfg: PreflightConfig) -> tuple[list[str], list[str]]:
    """回傳 (errors, warnings)。errors 非空代表不可開跑。"""
    cfg = resolve(cfg)
    errors: list[str] = []
    warnings: list[str] = []

    if not cfg.agents:
        errors.append("至少要指定一個代理")
    unknown = [a for a in cfg.agents if a not in AGENT_ALIASES]
    if unknown:
        errors.append(f"未知的代理：{unknown}；目前只支援 rule_baseline（A0）")
    dup = _dupes(AGENT_ALIASES.get(a, a) for a in cfg.agents)
    if dup:
        errors.append(f"代理重複（含別名 rule_baseline＝A0）：{dup}")

    if not cfg.tasks:
        errors.append("至少要指定一個任務")
    undefined = [t for t in cfg.tasks if t in UNDEFINED_TASKS]
    if undefined:
        errors.append(f"任務 {undefined} 尚無定義（不在程式庫，待林正洋／老師確認），不支援；目前只支援 {list(SUPPORTED_TASKS)}")
    unknown = [t for t in cfg.tasks if t not in SUPPORTED_TASKS and t not in UNDEFINED_TASKS]
    if unknown:
        errors.append(f"未知的任務：{unknown}；目前只支援 {list(SUPPORTED_TASKS)}")
    missing_json = [t for t in cfg.tasks if t in SUPPORTED_TASKS
                    and not (rx.TASKS_DIR / f"{t.lower()}.json").exists()]
    if missing_json:
        errors.append(f"找不到任務定義檔：{missing_json}")
    dup = _dupes(cfg.tasks)
    if dup:
        errors.append(f"任務重複：{dup}")

    if not cfg.seeds:
        errors.append("至少要指定一個 fault seed")
    if any(not isinstance(s, int) or isinstance(s, bool) for s in cfg.seeds):
        errors.append(f"seed 必須是整數：{list(cfg.seeds)}")
    dup = _dupes(cfg.seeds)
    if dup:
        errors.append(f"seed 重複：{dup}（同一 seed 跑兩次只是重複同一張故障表）")

    if not isinstance(cfg.reps, int) or isinstance(cfg.reps, bool) or cfg.reps < 1:
        errors.append(f"reps 必須是 ≥ 1 的整數：{cfg.reps!r}")
    rate = cfg.fault_rate
    if not isinstance(rate, (int, float)) or isinstance(rate, bool) or not math.isfinite(rate) \
            or not 0.0 <= rate <= 1.0:
        errors.append(f"故障率必須在 0 到 1 之間：{rate!r}")
    elif rate == 0.0:
        warnings.append("故障率為 0：不會注入任何故障")

    bad = [f for f in cfg.faults if f not in rx.FAULTS]
    if bad:
        errors.append(f"未知的故障種類：{bad}；可用 {list(rx.FAULTS)}")
    if not cfg.faults:
        errors.append("至少要指定一種故障種類")
    dup = _dupes(cfg.faults)
    if dup:
        errors.append(f"故障種類重複：{dup}")

    if cfg.zones is not None:
        if not cfg.zones:
            errors.append("區域清單是空的")
        dup = _dupes(cfg.zones)
        if dup:
            errors.append(f"區域重複：{dup}")
    if cfg.snapshot is not None:
        oracle = cfg.snapshot / "oracle.json"
        if not oracle.exists():
            errors.append(f"快照缺少 oracle.json：{cfg.snapshot}")
        elif cfg.zones:
            scenarios = json.loads(oracle.read_text(encoding="utf-8")).get("scenarios", {})
            no_truth = [z for z in cfg.zones if z not in scenarios]
            if no_truth:
                errors.append(f"這些區域沒有 oracle 情境真值，D4 無法判定：{no_truth}")
    elif cfg.zones is None:
        warnings.append("未指定快照與區域：區域將在執行時依快照 oracle 決定，manifest 不含快照雜湊")

    existing = _existing_results(cfg.out_dir)
    if existing and not cfg.resume:
        shown = ", ".join(str(p) for p in existing[:3]) + (" …" if len(existing) > 3 else "")
        errors.append(f"輸出目錄已有結果，拒絕覆蓋：{shown}。要接著跑請加 --resume，否則請換一個輸出目錄")
    elif existing and cfg.resume:
        prev = _previous_manifest(cfg.out_dir)
        if prev is not None and prev.get("config_fingerprint") != fingerprint(cfg):
            errors.append("續跑模式：設定與先前的 manifest 不同（config_fingerprint 不符），不能寫進同一個輸出目錄")
        else:
            warnings.append(f"續跑模式：輸出目錄已有 {len(existing)} 個結果／manifest 檔，已完成的回合會跳過")
    return errors, warnings


# ── manifest ──────────────────────────────────────────────────────────────────

def normalized(cfg: PreflightConfig) -> dict:
    """影響結果的設定（不含 out_dir 與 resume）。代理名稱統一成 run_experiment 的名稱。"""
    return {"agents": [AGENT_ALIASES.get(a, a) for a in cfg.agents], "tasks": list(cfg.tasks),
            "seeds": list(cfg.seeds), "reps": cfg.reps, "fault_rate": cfg.fault_rate,
            "faults": list(cfg.faults), "zones": None if cfg.zones is None else list(cfg.zones),
            "snapshot_sha256": snapshot_hashes(cfg.snapshot) if cfg.snapshot else None}


def fingerprint(cfg: PreflightConfig) -> str:
    key = json.dumps({**normalized(resolve(cfg)), "v": SCHEMA_VERSION}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def hash_files(root: Path, rels) -> dict[str, str | None]:
    """root 底下各檔的 SHA256；檔案不存在時為 None（不丟例外，由呼叫端決定是否警告）。"""
    return {rel: sha256_file(root / rel) for rel in rels}


def snapshot_hashes(snapshot: Path) -> dict[str, str | None]:
    return hash_files(snapshot, SNAPSHOT_FILES)


def git_info(repo: Path) -> dict:
    """commit、分支、未提交檔案。不是 git 目錄或沒有 git 時回傳 error，不丟例外。"""
    def git(*args):
        return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, timeout=20)
    try:
        head = git("rev-parse", "HEAD")
        if head.returncode != 0:
            return {"commit": None, "branch": None, "dirty": None, "error": head.stderr.strip()}
        branch = git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        status = git("status", "--porcelain", "--untracked-files=all").stdout.splitlines()
        return {"commit": head.stdout.strip(), "branch": branch,
                "dirty": [ln[3:] for ln in status if ln.strip()], "error": None}
    except (OSError, subprocess.SubprocessError) as e:
        return {"commit": None, "branch": None, "dirty": None, "error": f"{type(e).__name__}: {e}"}


def package_versions(names=PACKAGES) -> dict[str, str | None]:
    out = {}
    for n in names:
        try:
            out[n] = metadata.version(n)
        except metadata.PackageNotFoundError:
            out[n] = None
    return out


def plan(cfg: PreflightConfig) -> dict:
    per_seed = len(cfg.agents) * len(cfg.tasks) * cfg.reps * (len(cfg.zones) if cfg.zones else 0)
    runs = [{"seed": s, "dir": str(cfg.out_dir / f"seed{s}"),
             "trials": per_seed if cfg.zones else None} for s in cfg.seeds]
    return {"runs": runs, "total_trials": per_seed * len(cfg.seeds) if cfg.zones else None,
            "layout": "每個 seed 一個子目錄（run_experiment 規定同一個輸出目錄只能有一種設定）"}


def build_manifest(cfg: PreflightConfig, repo: Path = REPO, now: dt.datetime | None = None) -> dict:
    """先檢查；有錯就丟 PreflightError。通過則回傳 manifest dict（尚未寫檔）。"""
    errors, warnings = validate(cfg)
    if errors:
        raise PreflightError(errors)
    cfg = resolve(cfg)
    task_files = {f"src/agent/tasks/{t.lower()}.json" for t in SUPPORTED_TASKS}
    files = hash_files(repo, sorted(task_files) + list(KEY_FILES))
    missing = [k for k, v in files.items() if v is None]
    if missing:
        warnings.append(f"找不到這些檔案，未記錄雜湊：{missing}")
    git = git_info(repo)
    if git["error"]:
        warnings.append(f"無法取得 git 資訊：{git['error']}")
    elif git["dirty"]:
        warnings.append(f"工作目錄有 {len(git['dirty'])} 個未提交檔案；結果可能無法只靠 commit 重現")
    now = now or dt.datetime.now(dt.timezone.utc)
    return {
        "schema": SCHEMA_VERSION,
        "draft": True,
        "warning": WARNING,
        "llm": "本 manifest 只涵蓋非 LLM 部分；預檢不呼叫任何 LLM／Ollama",
        "unsupported_tasks": {t: "尚無定義，不支援" for t in UNDEFINED_TASKS},
        "created_at": now.astimezone(dt.timezone.utc).isoformat(),
        "config": {**normalized(cfg), "out_dir": str(cfg.out_dir), "resume": cfg.resume,
                   "snapshot": None if cfg.snapshot is None else str(cfg.snapshot)},
        "config_fingerprint": fingerprint(cfg),
        "plan": plan(cfg),
        "git": git,
        "environment": {"python": sys.version.split()[0], "implementation": platform.python_implementation(),
                        "platform": platform.platform(), "packages": package_versions()},
        "files_sha256": files,
        "warnings": warnings,
    }


def manifest_path(out_dir: Path, requested: Path | None = None) -> Path:
    """manifest 寫入位置；已存在就改用 .1.json、.2.json…，絕不覆寫舊檔。"""
    path = requested or out_dir / MANIFEST_NAME
    if not path.exists():
        return path
    n = 1
    while True:
        alt = path.with_name(f"{path.stem}.{n}{path.suffix}")
        if not alt.exists():
            return alt
        n += 1


def write_manifest(manifest: dict, path: Path) -> Path:
    path = manifest_path(path.parent, path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x", encoding="utf-8") as f:          # "x"：已存在就失敗，不覆寫
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    return path


# ── 給 run_experiment --require-preflight 用 ─────────────────────────────────

def verify_run(out_dir: Path, *, snapshot: Path, agents, tasks, zones, reps: int, seed: int,
               fault_rate: float, faults) -> Path:
    """確認這次 run_experiment 的設定與預檢 manifest 相符；相符回傳 manifest 路徑，不符丟 PreflightError。

    manifest 找法：先找 out_dir，再找上一層（預檢的規劃是 <out>/seed<k>/，manifest 在 <out>）。
    比對：seed 必須在 manifest 的 seeds 內；用 manifest 的 seeds 加上本次其他設定重算 config_fingerprint，
    必須與 manifest 相同（含快照四個檔案的雜湊）；manifest 在上一層時，out_dir 必須是 seed<k>。
    """
    out_dir = Path(out_dir)
    found = latest_manifest(out_dir) or latest_manifest(out_dir.parent)
    if found is None:
        raise PreflightError([f"--require-preflight：在 {out_dir} 與 {out_dir.parent} 都找不到預檢 manifest"
                              f"（{MANIFEST_NAME}）；請先執行 experiment_preflight.py"])
    path, manifest = found
    conf = manifest.get("config") or {}
    seeds = conf.get("seeds") or []
    errors = []
    if seed not in seeds:
        errors.append(f"seed {seed} 不在預檢規劃的 seeds {seeds} 內（{path}）")
    if path.parent != out_dir and out_dir.resolve() != (path.parent / f"seed{seed}").resolve():
        errors.append(f"輸出目錄應為 {path.parent / f'seed{seed}'}（預檢規劃每個 seed 一個子目錄），實際為 {out_dir}")
    run_cfg = PreflightConfig(out_dir=out_dir, seeds=tuple(seeds) or (seed,), reps=reps, fault_rate=fault_rate,
                              agents=tuple(agents), tasks=tuple(tasks), faults=tuple(faults),
                              zones=tuple(zones) if zones else None, snapshot=snapshot)
    mine = fingerprint(run_cfg)
    if mine != manifest.get("config_fingerprint"):
        now = normalized(resolve(run_cfg))
        diffs = [f"{k}：manifest={conf.get(k)!r}，本次={now[k]!r}" for k in now if conf.get(k) != now[k]]
        errors.append(f"config_fingerprint 不符（manifest {manifest.get('config_fingerprint')}，本次 {mine}）；"
                      f"不同的欄位：{'；'.join(diffs) or '（欄位相同但指紋版本不同）'}")
    if errors:
        raise PreflightError(errors)
    return path


# ── CLI ───────────────────────────────────────────────────────────────────────

def _csv(text: str | None) -> tuple[str, ...]:
    return tuple(x.strip() for x in text.split(",") if x.strip()) if text else ()


JSON_SCHEMA = "experiment_preflight.summary/1"
SYNTHETIC_NOTE = "合成數字不可當研究結果"
EXIT_FAIL = 2                                             # 既有慣例：預檢失敗與 argparse 用法錯誤都是 2


def summary_json(*, ok: bool, errors: list[str], manifest: dict | None = None,
                 manifest_path: Path | None = None) -> str:
    """opt-in --json（草稿）：只摘錄 build_manifest 已算好的結果，不另算、不改判定。"""
    doc = {"schema": JSON_SCHEMA, "draft": True, "warning": WARNING, "synthetic_note": SYNTHETIC_NOTE,
           "ok": ok, "exit_code": 0 if ok else EXIT_FAIL, "errors": list(errors),
           "warnings": list(manifest["warnings"]) if manifest else [],
           "manifest_path": None if manifest_path is None else str(manifest_path),
           "config_fingerprint": manifest["config_fingerprint"] if manifest else None,
           "total_trials": manifest["plan"]["total_trials"] if manifest else None,
           "runs": manifest["plan"]["runs"] if manifest else [],
           "config": manifest["config"] if manifest else None}
    return json.dumps(doc, ensure_ascii=False, indent=1, allow_nan=False) + "\n"


def _wants_json(argv: list[str]) -> bool:
    """argparse 允許縮寫（--js 等於 --json）；本 CLI 只有 --json 以 --j 開頭。"""
    return any(x.startswith("--j") and "--json".startswith(x.split("=", 1)[0]) for x in argv)


class _Parser(argparse.ArgumentParser):
    """與 argparse 預設相同（stderr 印 usage 與錯誤、結束代碼 2）；只在帶 --json 時 stdout 另給錯誤 JSON。"""
    json_errors = False

    def error(self, message):
        if self.json_errors:
            print(summary_json(ok=False, errors=[f"用法錯誤：{message}"]), end="")
        super().error(message)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    ap = _Parser(description="正式實驗前檢查與 manifest（草稿；不呼叫 LLM）")
    ap.json_errors = _wants_json(argv)
    ap.add_argument("--out", required=True, type=Path, help="實驗輸出目錄")
    ap.add_argument("--seeds", required=True, help="逗號分隔的 fault seed，例如 0,1,2")
    ap.add_argument("--reps", required=True, type=int)
    ap.add_argument("--fault-rate", required=True, type=float)
    ap.add_argument("--agents", default="rule_baseline")
    ap.add_argument("--tasks", default=",".join(SUPPORTED_TASKS))
    ap.add_argument("--faults", default=",".join(rx.FAULTS))
    ap.add_argument("--zones", help="預設依快照 oracle 的全部情境區域")
    ap.add_argument("--snapshot", type=Path)
    ap.add_argument("--resume", action="store_true", help="輸出目錄已有結果時允許續跑")
    ap.add_argument("--manifest", type=Path, help=f"manifest 路徑，預設 <out>/{MANIFEST_NAME}")
    ap.add_argument("--json", action="store_true",
                    help="opt-in（草稿）：stdout 改印一份 JSON 摘要（通過與否、錯誤、警告、manifest 路徑、指紋、總回合）；"
                         "manifest 寫入與結束代碼不變")
    a = ap.parse_args(argv)
    try:
        seeds = tuple(int(x) for x in _csv(a.seeds))
    except ValueError:
        print(f"預檢失敗：\n  - seed 必須是整數：{a.seeds}", file=sys.stderr)
        if a.json:
            print(summary_json(ok=False, errors=[f"seed 必須是整數：{a.seeds}"]), end="")
        return 2
    cfg = PreflightConfig(out_dir=a.out, seeds=seeds, reps=a.reps, fault_rate=a.fault_rate,
                          agents=_csv(a.agents), tasks=_csv(a.tasks), faults=_csv(a.faults),
                          zones=_csv(a.zones) if a.zones else None, snapshot=a.snapshot, resume=a.resume)
    try:
        manifest = build_manifest(cfg)
    except PreflightError as e:
        print("預檢失敗：", file=sys.stderr)
        for msg in e.errors:
            print(f"  - {msg}", file=sys.stderr)
        if a.json:
            print(summary_json(ok=False, errors=list(e.errors)), end="")
        return 2
    path = write_manifest(manifest, a.manifest or a.out / MANIFEST_NAME)
    if a.json:                                            # stdout 只有一份 JSON；文字不印
        print(summary_json(ok=True, errors=[], manifest=manifest, manifest_path=path), end="")
        return 0
    for w in manifest["warnings"]:
        print(f"注意：{w}")
    print(f"預檢通過；manifest：{path}")
    print(f"⚠️ {WARNING}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
