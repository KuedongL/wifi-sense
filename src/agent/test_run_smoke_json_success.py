# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

run_experiment run／summarize 與 smoke_matrix 的 --json 成功輸出驗收（草稿，待組員確認）：
補 test_cli_json_success_schema.py 沒涵蓋、要真的跑回合的三個入口。最小合成回合：合成快照、canteen、1 回合；
run 故障率 0（D1／D4 共 2 回合），smoke_matrix 照它固定的 4 組 FaultPlan（共 8 回合）。不呼叫 LLM。

- run、smoke_matrix：「預設 → --json → 預設」三次，各寫到自己的輸出目錄；
- summarize：在同一個輸出目錄上「預設 → --json → 預設」三次（只重新判分，不跑回合）；
驗證：
- 結束代碼都是 0；--json 的 stdout 只有一份嚴格 JSON，前三欄 schema（str）、draft（true）、warning（含「不可當研究結果」），
  exit_code／ok／synthetic_note／error 照現況存在且值一致，不附可否重試欄位；
- 兩種模式寫出的檔案相同：檔名逐一相同；JSON／JSONL／Markdown 內容比對時遮掉計時欄位（見下方），其餘逐字相同；
  dbs/*.sqlite 與 logs/*.log 只比檔名（日誌含伺服器 PID 與隨機連接埠，資料庫是二進位）；
  summarize 三次在同一目錄上，summary.json 等檔案逐位元相同；
- 預設輸出不因 --json 改變：遮掉計時與輸出目錄名後，兩次預設 stdout 相同，且不是 JSON。

計時欄位照現況處理：results.jsonl 的 seconds、summary／smoke_summary 的 *_seconds_*，report.md 與 stdout 表格的
「平均秒數」／*_s_mean／*_seconds_* 欄，以及進度行的「done 1.23s」都是牆鐘時間，每次執行都不同，比較前遮掉。
現況記錄（不改）：這三個入口成功 JSON 都有 exit_code（0）、ok（true）、synthetic_note、error（null），
與 test_cli_json_success_schema.py 裡的 formal_pipeline／experiment_preflight 一致。
合成數字不可當研究結果。
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "dt-api"))

import build_snapshot  # noqa: E402
import run_experiment as rx  # noqa: E402
import smoke_matrix as sm  # noqa: E402

SYNTHETIC_NOTE = "合成數字不可當研究結果"
TAGS = ("default1", "json", "default2")
TIMING_HEADER = re.compile(r"秒|seconds|_s_mean|_s_median")
NAME_ONLY = (".sqlite", ".log")
# 現況：成功 JSON 的選用共同欄位（名稱 → 期望值）
EXPECTED_OPTIONAL = {"exit_code": 0, "ok": True, "synthetic_note": SYNTHETIC_NOTE, "error": None}


def strict(text: str) -> dict:
    return json.loads(text, parse_constant=lambda c: pytest.fail(f"非嚴格 JSON：{c}"))


def no_retry_field(doc) -> bool:
    if isinstance(doc, dict):
        return all(not any(w in k.lower() for w in ("retryable", "can_retry", "可否重試", "可重試"))
                   and no_retry_field(v) for k, v in doc.items())
    if isinstance(doc, list):
        return all(no_retry_field(v) for v in doc)
    return True


def mask_json(doc):
    """拿掉計時欄位（鍵名含 seconds）；其餘原樣。"""
    if isinstance(doc, dict):
        return {k: mask_json(v) for k, v in doc.items() if "seconds" not in k}
    if isinstance(doc, list):
        return [mask_json(v) for v in doc]
    return doc


def mask_text(text: str, *dirs: str) -> str:
    """遮掉 Markdown（| 分隔）與 TSV 表格裡的計時欄、進度行的秒數，以及輸出目錄名。"""
    for d in dirs:
        text = text.replace(d, "<OUT>")
    text = re.sub(r"\b\d+\.\d+s\b", "<t>s", text)
    out, cols = [], None
    for line in text.splitlines():
        sep = "|" if line.startswith("|") else "\t" if "\t" in line else None
        cells = line.split(sep) if sep else None
        if cells and any(TIMING_HEADER.search(c) for c in cells):
            cols = (len(cells), {i for i, c in enumerate(cells) if TIMING_HEADER.search(c)})
        elif cells and cols and len(cells) == cols[0]:
            cells = ["<t>" if i in cols[1] and re.fullmatch(r"\s*-?\d+(\.\d+)?\s*", c) else c
                     for i, c in enumerate(cells)]
            line = sep.join(cells)
        elif not cells:
            cols = None
        out.append(line)
    return "\n".join(out)


def masked_files(root: Path) -> dict[str, object]:
    """輸出目錄 → {相對路徑: 遮掉計時後的內容}；資料庫與日誌只記檔名。"""
    res: dict[str, object] = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = str(p.relative_to(root))
        if p.suffix in NAME_ONLY:
            res[rel] = "<只比檔名>"
        elif p.suffix == ".json":
            res[rel] = mask_json(json.loads(p.read_text(encoding="utf-8")))
        elif p.suffix == ".jsonl":
            res[rel] = [mask_json(json.loads(l)) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
        else:
            res[rel] = mask_text(p.read_text(encoding="utf-8"), root.name)
    return res


def digest(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def cli(cwd: Path, script: str, *argv: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HERE / script), *argv], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", timeout=900)


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    base = tmp_path_factory.mktemp("run_smoke_json_success")
    build_snapshot.build(base / "snap", days=2)
    res: dict[str, dict] = {"run": {}, "summarize": {}, "smoke": {}, "base": base}
    for tag in TAGS:
        js = ["--json"] if tag == "json" else []
        res["run"][tag] = cli(base, "run_experiment.py", "run", "--snapshot", "snap", "--out", f"run_{tag}",
                              "--zones", "canteen", "--reps", "1", "--fault-rate", "0", *js)
        res["smoke"][tag] = cli(base, "smoke_matrix.py", "--out", f"smoke_{tag}", "--snapshot", "snap",
                                "--zones", "canteen", "--reps", "1", *js)
    target = base / "run_default1"                                           # summarize：同一目錄跑三次
    res["summarize_before"] = digest(target)
    for tag in TAGS:
        res["summarize"][tag] = cli(base, "run_experiment.py", "summarize", "--out", "run_default1",
                                    *(["--json"] if tag == "json" else []))
        res[f"summarize_files_{tag}"] = digest(target)
    return res


ENTRIES = {"run": rx.JSON_SCHEMA, "summarize": rx.JSON_SCHEMA, "smoke": sm.JSON_SCHEMA}


@pytest.mark.parametrize("entry", sorted(ENTRIES))
def test_exit_code_zero(runs, entry):
    for tag in TAGS:
        p = runs[entry][tag]
        assert p.returncode == 0, (entry, tag, p.stderr[-2000:])


@pytest.mark.parametrize("entry", sorted(ENTRIES))
def test_json_common_fields(runs, entry):
    doc = strict(runs[entry]["json"].stdout)                                # stdout 只有一份 JSON
    assert list(doc)[:3] == ["schema", "draft", "warning"]
    assert isinstance(doc["schema"], str) and doc["schema"] == ENTRIES[entry]
    assert doc["draft"] is True
    assert isinstance(doc["warning"], str) and "草稿" in doc["warning"] and "不可當研究結果" in doc["warning"]
    assert {k: doc.get(k, "<缺>") for k in EXPECTED_OPTIONAL} == EXPECTED_OPTIONAL   # 現況記錄
    assert type(doc["exit_code"]) is int
    if entry != "smoke":
        assert doc["command"] == entry
    assert no_retry_field(doc)


def test_json_counts_match_minimal_matrix(runs):
    run_doc, smoke_doc = strict(runs["run"]["json"].stdout), strict(runs["smoke"]["json"].stdout)
    assert run_doc["run"]["planned_trials"] == 2 and run_doc["run"]["counts"]["done"] == 2
    assert run_doc["summary"]["n_trials"] == 2
    assert [p["name"] for p in smoke_doc["plans"]] == [p.name for p in sm.DEFAULT_PLANS]
    assert all(p["last_invocation"]["done"] + p["last_invocation"]["infra_error"] == 2 for p in smoke_doc["plans"])
    summ = strict(runs["summarize"]["json"].stdout)
    assert summ["run"] is None and summ["summary"]["n_trials"] == 2


@pytest.mark.parametrize("entry,prefix", [("run", "run_"), ("smoke", "smoke_")])
def test_same_files_both_modes(runs, entry, prefix):
    base = runs["base"]
    a, b, c = (masked_files(base / f"{prefix}{t}") for t in TAGS)
    assert a.keys() == b.keys() == c.keys()                                  # 檔名逐一相同
    assert a == b == c                                                       # 遮掉計時後內容相同


def test_summarize_same_files_both_modes(runs):
    before = runs["summarize_before"]
    assert runs["summarize_files_default1"] == runs["summarize_files_json"] == runs["summarize_files_default2"]
    assert runs["summarize_files_json"].keys() == before.keys()             # 不多寫、不少寫檔
    assert runs["summarize_files_json"]["summary.json"] == before["summary.json"]   # 重新判分結果與 run 後相同


@pytest.mark.parametrize("entry,dirs", [
    ("run", ("run_default1", "run_default2")),
    ("summarize", ("run_default1",)),
    ("smoke", ("smoke_default1", "smoke_default2")),
])
def test_default_output_unaffected(runs, entry, dirs):
    first, second = runs[entry]["default1"], runs[entry]["default2"]
    assert mask_text(first.stdout, *dirs) == mask_text(second.stdout, *dirs)
    assert not first.stdout.lstrip().startswith("{")
    assert "不可當研究結果" in first.stdout
    if entry == "summarize":
        assert first.stdout == second.stdout                                 # 同一份資料，連計時都相同
