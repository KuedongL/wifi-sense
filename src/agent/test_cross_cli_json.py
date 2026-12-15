# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

跨 CLI --json 一致性整合驗收（草稿，待組員確認）：
真的以腳本方式跑一組小矩陣——rule_baseline × D1/D4 × canteen × seed 0 × 2 回合、故障率 0、合成快照——
1. formal_pipeline --json 實際執行（會啟動 dt-api 伺服器）；
2. 把同一個輸出目錄餵給 result_audit --json、result_stats --json、result_breakdown --json；
驗證四份 JSON 彼此一致：回合數、成功／失敗計數、稽核完整性、輸出路徑指向同一批檔案；
且四份皆為嚴格 JSON、標示草稿與「不可當研究結果」、不附可否重試欄位；後三個唯讀 CLI 不改動輸出目錄。
只新增驗收，不改任何 CLI 預設行為。不呼叫 LLM。合成數字不可當研究結果。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "dt-api"))

import build_snapshot  # noqa: E402
import formal_pipeline as fp  # noqa: E402
import result_audit as ra  # noqa: E402
import result_breakdown as rb  # noqa: E402
import result_stats as rs  # noqa: E402

TASKS = ("D1", "D4")
SEEDS = (0,)
REPS = 2
ZONES = ("canteen",)
EXPECTED_TRIALS = len(TASKS) * len(SEEDS) * REPS * len(ZONES)   # rule_baseline 只有一個代理（A0）
RESEARCH_NOTE = "不可當研究結果"


def strict(text: str) -> dict:
    """嚴格 JSON：stdout 只能有一份 JSON 物件，不可有 NaN／Infinity。"""
    return json.loads(text, parse_constant=lambda c: pytest.fail(f"非嚴格 JSON：{c}"))


def no_retry_field(doc) -> bool:
    if isinstance(doc, dict):
        # 「retried」是稽核的重跑次數計數，不是可否重試判斷，所以只擋 retryable／can_retry／可否重試 這類欄位名
        return all(not any(w in k.lower() for w in ("retryable", "can_retry", "可否重試", "可重試"))
                   and no_retry_field(v) for k, v in doc.items())
    if isinstance(doc, list):
        return all(no_retry_field(v) for v in doc)
    return True


def snapshot_of(root: Path) -> dict[str, str]:
    """輸出目錄裡每個檔案的 sha256，用來確認唯讀 CLI 沒有新增或改動檔案。"""
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def cli(module: str, *argv: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HERE / f"{module}.py"), *argv], cwd=cwd, capture_output=True,
                          text=True, encoding="utf-8", timeout=600)


@pytest.fixture(scope="module")
def chain(tmp_path_factory):
    base = tmp_path_factory.mktemp("cross_cli_json")
    snap = base / "snap"
    build_snapshot.build(snap, days=2)
    out = base / "out"
    r_fp = cli("formal_pipeline", "--out", str(out), "--snapshot", str(snap),
               "--seeds", ",".join(map(str, SEEDS)), "--reps", str(REPS), "--fault-rate", "0",
               "--agents", "rule_baseline", "--tasks", ",".join(TASKS), "--zones", ",".join(ZONES), "--json",
               cwd=base)
    assert r_fp.returncode == 0, r_fp.stderr
    before = snapshot_of(out)
    procs = {"formal_pipeline": r_fp,
             "result_audit": cli("result_audit", "--out", str(out), "--json", cwd=base),
             "result_stats": cli("result_stats", "--inputs", str(out), "--json", cwd=base),
             "result_breakdown": cli("result_breakdown", "--inputs", str(out), "--json", cwd=base)}
    return {"out": out, "base": base, "procs": procs, "docs": {k: strict(p.stdout) for k, p in procs.items()},
            "before": before, "after": snapshot_of(out)}


# ── 每份 JSON 各自的共同要求 ───────────────────────────────────────────────────

SCHEMAS = {"formal_pipeline": fp.RUN_SCHEMA, "result_audit": ra.SUMMARY_SCHEMA,
           "result_stats": rs.JSON_SCHEMA, "result_breakdown": rb.JSON_SCHEMA}


@pytest.mark.parametrize("module", sorted(SCHEMAS))
def test_each_json_is_strict_draft_and_marked(chain, module):
    proc, doc = chain["procs"][module], chain["docs"][module]
    assert proc.returncode == 0, proc.stderr
    assert doc["schema"] == SCHEMAS[module] and doc["draft"] is True
    assert RESEARCH_NOTE in doc["warning"] and "草稿" in doc["warning"]
    assert no_retry_field(doc)
    assert "error" not in doc


def test_formal_pipeline_marks_synthetic_note(chain):
    assert chain["docs"]["formal_pipeline"]["synthetic_note"] == "合成數字不可當研究結果"


# ── 跨 CLI 一致性 ─────────────────────────────────────────────────────────────

def test_trial_counts_agree(chain):
    d = chain["docs"]
    fp_doc, au, st, bd = d["formal_pipeline"], d["result_audit"], d["result_stats"], d["result_breakdown"]
    counts = {
        "formal_pipeline.manifest.total_trials": fp_doc["manifest"]["total_trials"],
        "formal_pipeline.audit.counts.expected": fp_doc["audit"]["counts"]["expected"],
        "formal_pipeline.audit.counts.done": fp_doc["audit"]["counts"]["done"],
        "result_audit.counts.planned": au["counts"]["planned"],
        "result_audit.counts.done": au["counts"]["done"],
        "result_stats.n_trials": st["n_trials"],
        "result_stats.sum(groups.trials)": sum(g["trials"] for g in st["groups"]),
        "result_breakdown.n_trials": bd["n_trials"],
        "result_breakdown.sum(strata.trials)": sum(s["trials"] for s in bd["strata"]),
    }
    assert set(counts.values()) == {EXPECTED_TRIALS}, counts


def test_audit_completeness_agrees(chain):
    fp_doc, au = chain["docs"]["formal_pipeline"], chain["docs"]["result_audit"]
    assert fp_doc["audit"]["complete"] is True and au["complete"] is True and au["exit_code"] == 0
    # formal_pipeline 內嵌的是 audit.json 原始 counts（expected），result_audit 摘要改名為 planned；其餘各類計數相同
    raw = dict(fp_doc["audit"]["counts"])
    raw["planned"] = raw.pop("expected")
    assert raw == au["counts"]
    assert fp_doc["manifest"]["config_fingerprint"] == au["config_fingerprint"]
    stored = json.loads(Path(fp_doc["audit"]["path"]).read_text(encoding="utf-8"))
    assert stored["counts"] == fp_doc["audit"]["counts"] and stored["complete"] == au["complete"]


def test_success_failure_counts_agree(chain):
    st, bd = chain["docs"]["result_stats"], chain["docs"]["result_breakdown"]
    stats = {(g["agent"], g["task"]): g for g in st["groups"]}
    assert {t for _, t in stats} == set(TASKS) and {a for a, _ in stats} == {"A0"}
    keys = ("trials", "judged", "infra_error", "success", "false_success", "duplicate_writes", "forbidden_attempts")
    for strata_name in ("strata", "seed_breakdown"):
        rows = [r for r in bd[strata_name] if strata_name != "seed_breakdown" or isinstance(r["seed"], int)]
        for (agent, task), g in stats.items():
            mine = [r for r in rows if r["agent"] == agent and r["task"] == task]
            assert mine, (strata_name, agent, task)
            for k in keys:
                assert sum(r[k] for r in mine) == g[k], (strata_name, agent, task, k)
    failures = {(f["agent"], f["task"]): f for f in bd["failures"]}
    assert failures.keys() == stats.keys()
    for key, g in stats.items():
        assert failures[key]["judged"] == g["judged"]
        assert failures[key]["failed"] == g["judged"] - g["success"]


def test_counts_match_summary_files(chain):
    """兩份統計 JSON 的成功數要能回推到磁碟上的 summary.json（同一批檔案）。"""
    st = chain["docs"]["result_stats"]
    trials = [t for src in st["sources"] for t in json.loads(Path(src).read_text(encoding="utf-8"))["trials"]]
    assert len(trials) == EXPECTED_TRIALS
    for g in st["groups"]:
        mine = [t for t in trials if t.get("agent") == g["agent"] and t.get("task") == g["task"]]
        assert len(mine) == g["trials"]


def test_paths_point_to_same_files(chain):
    out = chain["out"].resolve()
    fp_doc, au = chain["docs"]["formal_pipeline"], chain["docs"]["result_audit"]
    st, bd = chain["docs"]["result_stats"], chain["docs"]["result_breakdown"]
    assert Path(fp_doc["out_dir"]).resolve() == out
    for name, p in fp_doc["outputs"].items():                                  # 流水線列出的檔都在同一個輸出目錄
        assert Path(p).resolve().is_relative_to(out) and Path(p).exists(), name
    assert Path(fp_doc["manifest"]["path"]).resolve() == Path(au["manifest"]).resolve()
    assert Path(fp_doc["audit"]["path"]).resolve() == (out / fp.AUDIT_JSON)
    stats_src = [Path(s).resolve() for s in st["sources"]]
    assert stats_src == [Path(s).resolve() for s in bd["sources"]]
    seed_dirs = sorted(Path(p).resolve().parent for k, p in fp_doc["outputs"].items() if k.startswith("results_seed"))
    assert sorted(s.parent for s in stats_src) == seed_dirs == [out / f"seed{s}" for s in SEEDS]
    assert all(s.name == "summary.json" and s.exists() for s in stats_src)


def test_read_only_clis_do_not_touch_outputs(chain):
    assert chain["before"] == chain["after"]
    assert sorted(p.name for p in chain["base"].iterdir()) == ["out", "snap"]   # 沒在工作目錄留下其他檔案


def test_progress_goes_to_stderr_only_for_pipeline(chain):
    p = chain["procs"]
    assert "[1/4 預檢]" in p["formal_pipeline"].stderr and "[1/4" not in p["formal_pipeline"].stdout
    for m in ("result_audit", "result_stats", "result_breakdown"):
        assert p[m].stdout.lstrip().startswith("{") and p[m].stdout.rstrip().endswith("}"), m
