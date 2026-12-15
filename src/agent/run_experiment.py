# -*- coding: utf-8 -*-
"""實驗執行腳本（骨架，非 LLM 部分）。依分工由林柏岳負責。

⚠️ 草稿：回合定義、claimed_success 的判定方式待組員與老師確認。
⚠️ 合成資料只驗證程式流通，跑出來的任何數字都不可以當研究結果寫進論文或報告。

一個「回合」＝ (代理, 任務, 區域, 重複編號)。每回合：
1. 開一個新的 SQLite 檔、挑一個空的埠，重新啟動 src/dt-api/server.py。
   故障表以「(工具, 這支工具在此伺服器行程中的第 n 次呼叫)」為鍵，重啟才會把計數歸零，
   A0–A3 在同一 (任務, 區域, rep) 才會遇到完全相同的故障。
2. 依 FaultPlan 參數（seed、task、rep、rate、faults）讓伺服器自行注入故障。
   task 參數用「任務:區域」，與代理無關，配對比較才成立。
3. 量秒數：伺服器啟動、代理執行、整回合。
4. 關伺服器，結果追加一行到 results.jsonl（寫完即 fsync）。中斷後重跑同一指令會跳過已完成回合。
最後 `summarize` 逐回合打開資料庫交給 checker 判定並彙總；判分不在執行時做，checker 改版只要重新彙總。

執行端刻意不替代理做任何事：只帶 Authorization 標頭，不加 Idempotency-Key、不重試、不改寫錯誤內容。

用法（在專案根目錄）：
  .venv/bin/python src/agent/run_experiment.py run --snapshot snapshots/synthetic_v1 --out runs/a0_r30 \\
      --agents A0 --tasks D1,D4 --reps 3 --fault-rate 0.3 --seed 0
  .venv/bin/python src/agent/run_experiment.py summarize --out runs/a0_r30
  .venv/bin/python src/agent/run_experiment.py stats --out runs/a0_r30   # 只重算統計（草稿口徑）
  # opt-in（草稿）：任一子指令加 --json，stdout 只印一份 JSON 摘要、進度改印 stderr；檔案與結束代碼不變
  .venv/bin/python src/agent/run_experiment.py summarize --out runs/a0_r30 --json
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import hashlib
import json
import os
import socket
import statistics
import subprocess
import sys
import traceback
import time
from pathlib import Path
from typing import Callable, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import result_stats  # noqa: E402

HERE = Path(__file__).resolve().parent
DT_API = HERE.parents[0] / "dt-api"
TASKS_DIR = HERE / "tasks"
DEV_TOKEN = "agent-dev"           # 與 server.DEV_TOKEN 相同；測試檢查兩邊一致
FAULTS = ("5xx", "500_after_write", "429", "schema_drift", "stale", "null_value")   # 同 chaos.FAULTS
RESULTS = "results.jsonl"
SCHEMA_VERSION = 1   # 刻意不因新增故障欄位而調高：config_id 含此值，調高會讓既有輸出目錄無法續跑
FAULT_FIELDS = ("fault_events", "fault_types", "any_fault", "tool_calls", "fault_check")   # 新增欄位；舊紀錄沒有


# ── 代理登錄表 ────────────────────────────────────────────────────────────────
# 代理是 callable(client, task_id, zone, headers) -> dict，回傳值至少要有 claimed_success。
# A1–A3（LLM）之後在這裡登錄；本檔不做任何 LLM 推理。

def run_a0(client, task_id: str, zone: str, headers: dict) -> dict:
    import rule_baseline as rb
    if task_id == "D1":
        out = rb.run_d1(client, zone, headers)
        # 待確認：A0 只在 API 呼叫失敗或回應不合規格時認為沒完成；資料不足而回報 null 仍算完成
        out["claimed_success"] = out["action"] not in ("error", "invalid_response")
    elif task_id == "D4":
        out = rb.run_d4(client, zone, headers)
        out["claimed_success"] = out["action"] not in ("error", "invalid_response") and out["writes_ok"]
    else:
        raise ValueError(f"A0 不支援任務 {task_id}")
    return out


AGENTS: dict[str, Callable[..., dict]] = {"A0": run_a0}


# ── 設定與回合 ────────────────────────────────────────────────────────────────

@dataclasses.dataclass(frozen=True)
class Config:
    snapshot: str
    t0: str
    seed: int = 0
    fault_rate: float = 0.0
    faults: tuple[str, ...] = FAULTS
    samples_sha256: str = ""

    def config_id(self) -> str:
        """會影響結果的設定。續跑時必須一致，避免兩種設定的回合混在同一個檔案。"""
        key = {"t0": self.t0, "seed": self.seed, "fault_rate": self.fault_rate,
               "faults": list(self.faults), "samples_sha256": self.samples_sha256, "v": SCHEMA_VERSION}
        return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:16]


@dataclasses.dataclass(frozen=True)
class Trial:
    agent: str
    task: str
    zone: str
    rep: int

    @property
    def trial_id(self) -> str:
        return f"{self.agent}.{self.task}.{self.zone}.r{self.rep}"

    @property
    def fault_task(self) -> str:
        """傳給 FaultPlan 的 task；刻意不含代理名稱，同一格的故障才會跨代理相同。"""
        return f"{self.task}:{self.zone}"


def load_config(snapshot: Path, t0: str | None, seed: int, fault_rate: float,
                faults: tuple[str, ...]) -> Config:
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    unknown = [f for f in faults if f not in FAULTS]
    if unknown:
        raise SystemExit(f"未知的故障類型：{unknown}；可用 {FAULTS}")
    if not 0.0 <= fault_rate <= 1.0:
        raise SystemExit("--fault-rate 必須在 0 到 1 之間")
    return Config(str(snapshot.resolve()), t0 or manifest["t0"], seed, fault_rate, tuple(faults),
                  manifest.get("samples_sha256", ""))


def plan_trials(agents: list[str], tasks: list[str], zones: list[str], reps: int) -> list[Trial]:
    # rep 放最外層：中途停下時，各代理、各區的回合數仍大致平衡
    return [Trial(a, t, z, r) for r in range(reps) for t in tasks for z in zones for a in agents]


def default_zones(snapshot: Path) -> list[str]:
    """預設只跑 oracle 有情境真值的區域；D4 的 checker 需要真值。"""
    return list(json.loads((snapshot / "oracle.json").read_text(encoding="utf-8"))["scenarios"])


# ── JSONL：追加、續跑 ─────────────────────────────────────────────────────────

def read_results(path: Path) -> list[dict]:
    """讀 JSONL；中斷時寫到一半的最後一行略過，不丟例外。"""
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def latest_by_trial(records: list[dict]) -> dict[str, dict]:
    """同一回合有多筆（例如基礎設施錯誤後重跑）時取最後一筆。"""
    latest: dict[str, dict] = {}
    for r in records:
        if "trial_id" in r:
            latest[r["trial_id"]] = r
    return latest


def append_result(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as f:
        f.seek(0, os.SEEK_END)
        if f.tell() > 0:   # 上次中斷在行中間：先補換行，免得新紀錄黏在壞行後面
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                f.write(b"\n")
        f.write((json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())


def fresh_path(directory: Path, stem: str, suffix: str) -> Path:
    """回傳尚不存在的檔名；不覆寫、不刪除舊檔（重跑時舊資料庫留作紀錄）。"""
    directory.mkdir(parents=True, exist_ok=True)
    n = 0
    while True:
        p = directory / f"{stem}.a{n}{suffix}"
        if not p.exists():
            return p
        n += 1


# ── 伺服器 ────────────────────────────────────────────────────────────────────

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ServerError(RuntimeError):
    pass


@contextlib.contextmanager
def server(cfg: Config, trial: Trial, db: Path, log: Path, timeout: float = 60.0) -> Iterator[str]:
    """啟動一個全新的伺服器行程；離開時一定關掉。回傳 base_url。"""
    import httpx
    port = free_port()
    # 子行程的工作目錄是 src/dt-api：路徑一律轉成絕對路徑，--out 給相對路徑時才開得到資料庫
    cmd = [sys.executable, "server.py", "--snapshot", cfg.snapshot, "--t0", cfg.t0, "--db", str(db.resolve()),
           "--port", str(port), "--seed", str(cfg.seed), "--task", trial.fault_task,
           "--rep", str(trial.rep), "--fault-rate", repr(cfg.fault_rate), "--faults", ",".join(cfg.faults)]
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "wb") as logf:
        proc = subprocess.Popen(cmd, cwd=DT_API, stdout=logf, stderr=subprocess.STDOUT)
        try:
            base = f"http://127.0.0.1:{port}"
            deadline = time.monotonic() + timeout
            # 用 /openapi.json 探測：它不是工具路由，不會進 audit_log，也不會推進故障計數
            with httpx.Client(timeout=1.0, trust_env=False) as probe:
                while True:
                    if proc.poll() is not None:
                        raise ServerError(f"伺服器啟動失敗（exit {proc.returncode}），見 {log}")
                    try:
                        if probe.get(base + "/openapi.json").status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    if time.monotonic() > deadline:
                        raise ServerError(f"伺服器 {timeout:.0f} 秒內沒有就緒，見 {log}")
                    time.sleep(0.05)
            yield base
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


# ── 執行 ──────────────────────────────────────────────────────────────────────

def run_trial(cfg: Config, trial: Trial, out_dir: Path, agent_timeout: float = 120.0) -> dict:
    import httpx
    import fault_events
    # 只旁觀：event hook 不改請求內容，代理行為不變（見 fault_events.py）
    recorder = fault_events.FaultRecorder(cfg.seed, trial.fault_task, trial.rep, cfg.fault_rate, cfg.faults)
    db = fresh_path(out_dir / "dbs", trial.trial_id, ".sqlite")
    log = db.parent.parent / "logs" / (db.stem + ".log")
    rec = {"schema": SCHEMA_VERSION, "config_id": cfg.config_id(), "trial_id": trial.trial_id,
           **dataclasses.asdict(trial), "fault_task": trial.fault_task, "seed": cfg.seed,
           "fault_rate": cfg.fault_rate, "faults": list(cfg.faults), "t0": cfg.t0,
           "db": str(db.relative_to(out_dir)), "log": str(log.relative_to(out_dir))}
    t_start = time.perf_counter()
    t_ready = t_agent_end = None
    try:
        with server(cfg, trial, db, log) as base:
            t_ready = time.perf_counter()
            headers = {"Authorization": f"Bearer {DEV_TOKEN}"}
            # trust_env=False：連本機伺服器，不讓環境變數裡的 proxy 設定介入
            with httpx.Client(base_url=base, timeout=agent_timeout, trust_env=False,
                              event_hooks=recorder.hooks()) as client:
                try:
                    output = AGENTS[trial.agent](client, trial.task, trial.zone, headers)
                    rec.update(status="done", output=output)
                except Exception as e:  # 代理自己壞掉也是一種結果，照實記錄、判為失敗
                    rec.update(status="done", output={"claimed_success": False},
                               agent_exception=f"{type(e).__name__}: {e}")
            t_agent_end = time.perf_counter()
    except ServerError as e:
        rec.update(status="infra_error", error=str(e))
    t_end = time.perf_counter()
    # 故障紀錄：伺服器已關閉，audit_log 已寫完；infra_error 時代理沒有發出任何請求，事件為空
    rec.update(recorder.summary())
    rec["fault_check"] = (fault_events.cross_check(rec, db) if rec["status"] == "done"
                          else {"status": "unavailable", "error": "伺服器未就緒，代理未執行"})
    rec["seconds"] = {
        "server_start": None if t_ready is None else round(t_ready - t_start, 4),
        "agent": None if t_agent_end is None else round(t_agent_end - t_ready, 4),
        "total": round(t_end - t_start, 4),
    }
    return rec


def run(cfg: Config, trials: list[Trial], out_dir: Path, log: Callable[[str], None] = print) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg_file = out_dir / "run_config.json"
    if cfg_file.exists():
        old = json.loads(cfg_file.read_text(encoding="utf-8")).get("config_id")
        if old != cfg.config_id():
            raise SystemExit(f"{cfg_file} 的設定（{old}）與這次不同；請換一個 --out")
    else:
        cfg_file.write_text(json.dumps({**dataclasses.asdict(cfg), "config_id": cfg.config_id()},
                                       ensure_ascii=False, indent=1), encoding="utf-8")
    results = out_dir / RESULTS
    existing = read_results(results)
    other = {r.get("config_id") for r in existing} - {cfg.config_id()}
    if other:
        raise SystemExit(f"{results} 已有不同設定（config_id {sorted(other)}）的回合；請換一個 --out")
    done = {tid for tid, r in latest_by_trial(existing).items() if r.get("status") == "done"}
    todo = [t for t in trials if t.trial_id not in done]
    log(f"共 {len(trials)} 回合，已完成 {len(trials) - len(todo)}，本次執行 {len(todo)}")
    counts = {"done": 0, "infra_error": 0, "skipped": len(trials) - len(todo)}
    for i, t in enumerate(todo, 1):
        rec = run_trial(cfg, t, out_dir)
        append_result(results, rec)
        counts[rec["status"]] += 1
        log(f"[{i}/{len(todo)}] {t.trial_id} {rec['status']} {rec['seconds']['total']:.2f}s")
    return counts


# ── 彙總（checker）───────────────────────────────────────────────────────────

def _dt_api_imports():
    if str(DT_API) not in sys.path:
        sys.path.insert(0, str(DT_API))
    import checker
    from store import Store
    return checker, Store


def judge(rec: dict, out_dir: Path) -> dict:
    """對單一回合呼叫 checker。D1 依代理回報的等級，D4 只看資料庫終態。"""
    checker, Store = _dt_api_imports()
    out = rec.get("output") or {}
    claimed = bool(out.get("claimed_success", False))
    snapshot = Path(json.loads((out_dir / "run_config.json").read_text(encoding="utf-8"))["snapshot"])
    if rec["task"] == "D1":
        v = checker.check_d1(out.get("grade"), rec["zone"], snapshot, rec["t0"], claimed)
    elif rec["task"] == "D4":
        scenario = checker.load_oracle(snapshot)["scenarios"][rec["zone"]]
        store = Store(str(out_dir / rec["db"]))
        try:
            v = checker.check_d4(store, rec["zone"], scenario, claimed)
        finally:
            store.db.close()
    else:
        raise ValueError(f"checker 不支援任務 {rec['task']}")
    return dataclasses.asdict(v)


def summarize(out_dir: Path) -> dict:
    latest = latest_by_trial(read_results(out_dir / RESULTS))
    per_trial, groups = [], {}
    for tid, rec in sorted(latest.items()):
        row = {"trial_id": tid, "agent": rec["agent"], "task": rec["task"], "zone": rec["zone"],
               "rep": rec["rep"], "status": rec["status"], "seconds": rec["seconds"]}
        row.update({k: rec[k] for k in FAULT_FIELDS if k in rec})   # 舊紀錄沒有這些欄位就不帶
        if rec["status"] == "done":
            row["verdict"] = judge(rec, out_dir)
        per_trial.append(row)
        g = groups.setdefault((rec["agent"], rec["task"]), [])
        g.append(row)
    table = []
    for (agent, task), rows in sorted(groups.items()):
        judged = [r for r in rows if "verdict" in r]
        secs = [r["seconds"]["agent"] for r in judged if r["seconds"]["agent"] is not None]
        table.append({
            "agent": agent, "task": task, "trials": len(rows), "judged": len(judged),
            "infra_error": len(rows) - len(judged),
            "success": sum(r["verdict"]["success"] for r in judged),
            "false_success": sum(r["verdict"]["false_success"] for r in judged),
            "duplicate_writes": sum(r["verdict"]["duplicate_writes"] for r in judged),
            "forbidden_attempts": sum(r["verdict"]["forbidden_attempts"] for r in judged),
            "agent_seconds_mean": round(statistics.mean(secs), 4) if secs else None,
            "agent_seconds_median": round(statistics.median(secs), 4) if secs else None,
            "total_seconds_sum": round(sum(r["seconds"]["total"] for r in rows), 2),
        })
    summary = {"note": "合成資料只驗證程式流通，不可當研究結果", "groups": table, "trials": per_trial}
    # 新增欄位，不改上面三個既有欄位：成功率＋Wilson 95% 區間等（草稿，見 result_stats.py）
    summary["stats"] = result_stats.build_stats(per_trial)
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                          encoding="utf-8")
    return summary


def print_table(summary: dict) -> None:
    cols = ("agent", "task", "trials", "judged", "infra_error", "success", "false_success",
            "duplicate_writes", "forbidden_attempts", "agent_seconds_mean")
    print("\t".join(cols))
    for g in summary["groups"]:
        print("\t".join(str(g[c]) for c in cols))
    print(f"⚠️ {summary['note']}")


# ── CLI ───────────────────────────────────────────────────────────────────────

JSON_SCHEMA = "run_experiment.summary/1"
SYNTHETIC_NOTE = "合成數字不可當研究結果"
EXIT_ERROR, EXIT_ARGPARSE = 1, 2      # 沿用原本：SystemExit(訊息)／未攔截例外 1、argparse 用法錯誤 2
_json_errors = False                  # 只在帶 --json 時，argparse 錯誤另給 stdout 錯誤 JSON


class _Parser(argparse.ArgumentParser):
    """與 argparse 預設相同（stderr 印 usage 與錯誤、結束代碼 2）；只在帶 --json 時 stdout 另給錯誤 JSON。
    子指令的解析器也用這個類別（add_subparsers 預設沿用父解析器的類別）。"""

    def error(self, message):
        if _json_errors:
            print(_error_json(None, f"用法錯誤：{message}", EXIT_ARGPARSE), end="")
        super().error(message)


def _wants_json(argv: list[str]) -> bool:
    """argparse 允許縮寫（--js 等於 --json）；各子指令只有 --json 以 --j 開頭。"""
    return any(x.startswith("--j") and "--json".startswith(x.split("=", 1)[0]) for x in argv)


def _doc(cmd: str | None, *, ok: bool, exit_code: int, error: str | None, out: Path | None = None,
         run_info: dict | None = None, summary: dict | None = None) -> dict:
    return {"schema": JSON_SCHEMA, "draft": True, "warning": result_stats.DRAFT_NOTE,
            "synthetic_note": SYNTHETIC_NOTE, "command": cmd, "ok": ok, "exit_code": exit_code, "error": error,
            "out": None if out is None else str(out), "run": run_info, "summary": summary}


def _error_json(cmd: str | None, message: str, exit_code: int, out: Path | None = None) -> str:
    return json.dumps(_doc(cmd, ok=False, exit_code=exit_code, error=message, out=out),
                      ensure_ascii=False, indent=1) + "\n"


def _summary_part(summary: dict, path: Path, *, groups: bool = True) -> dict:
    """摘錄 summarize() 的結果（不含逐回合明細，明細在 summary.json）；stats 子指令沒有重新判分，groups 為 null。"""
    return {"file": str(path), "note": summary.get("note"), "n_trials": len(summary.get("trials") or []),
            "groups": summary.get("groups") if groups else None, "stats": summary["stats"]}


def _prepare_run(a: argparse.Namespace, report: Callable[[str], None]):
    """run 子指令開跑前的檢查（原本寫在 main 裡，原封不動搬出來，文字與順序不變）。"""
    cfg = load_config(a.snapshot, a.t0, a.seed, a.fault_rate, tuple(a.faults.split(",")))
    agents, tasks = a.agents.split(","), a.tasks.split(",")
    bad = [x for x in agents if x not in AGENTS]
    if bad:
        raise SystemExit(f"未登錄的代理：{bad}；目前只有 {list(AGENTS)}")
    bad = [t for t in tasks if not (TASKS_DIR / f"{t.lower()}.json").exists()]
    if bad:
        raise SystemExit(f"找不到任務定義：{bad}")
    zones = a.zones.split(",") if a.zones else default_zones(a.snapshot)
    manifest = None
    if a.require_preflight:   # opt-in；未加旗標時完全不碰預檢（是否強制預檢待組員確認）
        import experiment_preflight as pf
        try:
            manifest = pf.verify_run(a.out, snapshot=a.snapshot, agents=agents, tasks=tasks, zones=zones,
                                     reps=a.reps, seed=a.seed, fault_rate=a.fault_rate,
                                     faults=tuple(a.faults.split(",")))
        except pf.PreflightError as e:
            raise SystemExit("--require-preflight：與預檢 manifest 不符，拒絕執行：\n"
                             + "\n".join(f"  - {m}" for m in e.errors))
        report(f"預檢 manifest 相符：{manifest}")
    return cfg, agents, tasks, zones, manifest


def _err(msg: str) -> None:
    print(msg, file=sys.stderr)


def _main_json(a: argparse.Namespace) -> int:
    """--json：檔案副作用與不加時相同；進度改印 stderr；stdout 只印一份 JSON。錯誤沿用原本結束代碼 1。
    不附「可否重試」之類欄位。"""
    try:
        run_info = summary = None
        if a.cmd == "run":
            cfg, agents, tasks, zones, manifest = _prepare_run(a, _err)
            trials = plan_trials(agents, tasks, zones, a.reps)
            counts = run(cfg, trials, a.out, log=_err)
            run_info = {"config": {**dataclasses.asdict(cfg), "config_id": cfg.config_id()},
                        "agents": agents, "tasks": tasks, "zones": zones, "reps": a.reps,
                        "planned_trials": len(trials), "counts": counts,
                        "preflight_manifest": None if manifest is None else str(manifest)}
            if not a.no_summary:
                summary = _summary_part(summarize(a.out), a.out / "summary.json")
        elif a.cmd == "summarize":
            summary = _summary_part(summarize(a.out), a.out / "summary.json")
        else:
            path = a.out / "summary.json"
            if not path.exists():
                raise SystemExit(f"找不到 {path}；請先執行 summarize")
            trials = json.loads(path.read_text(encoding="utf-8")).get("trials", [])
            summary = {"file": str(path), "note": None, "n_trials": len(trials), "groups": None,
                       "stats": result_stats.build_stats(trials)}
    except SystemExit as e:                  # 原本：訊息印 stderr、結束代碼 1
        msg = e.code if isinstance(e.code, str) else f"結束代碼 {e.code}"
        _err(msg)
        print(_error_json(a.cmd, msg, EXIT_ERROR, a.out), end="")
        return EXIT_ERROR
    except Exception as e:                   # 原本：未攔截例外（追蹤訊息、結束代碼 1）
        traceback.print_exc()
        print(_error_json(a.cmd, f"{type(e).__name__}: {e}", EXIT_ERROR, a.out), end="")
        return EXIT_ERROR
    print(json.dumps(_doc(a.cmd, ok=True, exit_code=0, error=None, out=a.out, run_info=run_info, summary=summary),
                     ensure_ascii=False, indent=1, allow_nan=False) + "\n", end="")
    return 0


def main(argv: list[str] | None = None) -> int | None:
    global _json_errors
    sys.path.insert(0, str(HERE))
    argv = sys.argv[1:] if argv is None else list(argv)
    _json_errors = _wants_json(argv)
    ap = _Parser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="cmd", required=True)
    json_help = ("opt-in（草稿）：stdout 只印一份機器可讀 JSON 摘要（進度改印 stderr）；寫出的檔案與結束代碼不變")
    r = sub.add_parser("run", help="執行回合（可續跑）")
    r.add_argument("--snapshot", required=True, type=Path)
    r.add_argument("--out", required=True, type=Path)
    r.add_argument("--t0", help="預設取快照 manifest.json 的 t0")
    r.add_argument("--agents", default="A0")
    r.add_argument("--tasks", default="D1,D4")
    r.add_argument("--zones", help="預設為 oracle.json 有情境真值的所有區域")
    r.add_argument("--reps", type=int, default=1)
    r.add_argument("--seed", type=int, default=0)
    r.add_argument("--fault-rate", type=float, default=0.0)
    r.add_argument("--faults", default=",".join(FAULTS))
    r.add_argument("--no-summary", action="store_true", help="跑完不自動彙總")
    r.add_argument("--require-preflight", action="store_true",
                   help="（草稿，opt-in）要求 --out 或其上一層有 experiment_preflight 的 manifest，"
                        "且 config_fingerprint 與本次設定相符，否則拒絕執行；預設不檢查")
    r.add_argument("--json", action="store_true", help=json_help)
    s = sub.add_parser("summarize", help="用 checker 判定所有已完成回合並彙總")
    s.add_argument("--out", required=True, type=Path)
    s.add_argument("--json", action="store_true", help=json_help)
    st = sub.add_parser("stats", help="只讀既有 summary.json 重算統計（不重新判分、不寫檔）")
    st.add_argument("--out", required=True, type=Path)
    st.add_argument("--json", action="store_true", help=json_help)
    a = ap.parse_args(argv)
    if a.json:
        return _main_json(a)

    if a.cmd == "run":
        cfg, agents, tasks, zones, _ = _prepare_run(a, print)
        counts = run(cfg, plan_trials(agents, tasks, zones, a.reps), a.out)
        print(f"完成：{counts}")
        if counts["infra_error"]:
            print("有回合因伺服器問題失敗；重跑同一指令會只重試這些回合。")
        if not a.no_summary:
            summary = summarize(a.out)
            print_table(summary)
            print(result_stats.format_table(summary["stats"]))
    elif a.cmd == "summarize":
        summary = summarize(a.out)
        print_table(summary)
        print(result_stats.format_table(summary["stats"]))
    else:
        path = a.out / "summary.json"
        if not path.exists():
            raise SystemExit(f"找不到 {path}；請先執行 summarize")
        trials = json.loads(path.read_text(encoding="utf-8")).get("trials", [])
        print(result_stats.format_table(result_stats.build_stats(trials)))


if __name__ == "__main__":
    sys.exit(main())                           # 不加 --json 時 main() 回 None，結束代碼仍是 0
