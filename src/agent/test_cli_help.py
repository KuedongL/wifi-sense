# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

CLI 一致性檢查（草稿，待組員確認）：src/agent 每個 CLI 模組的 --help（與 -h）
- 以腳本方式執行（subprocess），結束代碼 0、stdout 含 usage、stderr 為空（不得有 traceback）；
- 在暫存目錄裡執行，前後比對暫存目錄與 src/、runs/ 的檔案清單，--help 不得產生或改動任何檔案。
只檢查說明輸出，不執行任何回合、不連伺服器、不呼叫 LLM。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent

CLI_MODULES = ("experiment_design", "experiment_preflight", "formal_pipeline", "result_audit", "result_breakdown",
               "result_stats", "rule_baseline", "run_experiment", "smoke_matrix")
SUBCOMMANDS = {"run_experiment": ("run", "summarize", "stats")}
CASES = [(m, ()) for m in CLI_MODULES] + [(m, (c,)) for m, cs in SUBCOMMANDS.items() for c in cs]


def snapshot(*dirs: Path) -> dict[str, tuple[int, int]]:
    """路徑 → (大小, mtime_ns)。略過 Python 自己的位元組碼快取與 pytest 快取。"""
    out = {}
    for d in dirs:
        if not d.exists():
            continue
        for p in d.rglob("*"):
            if any(part in ("__pycache__", ".pytest_cache") for part in p.parts):
                continue
            st = p.stat()
            out[str(p)] = (st.st_size, st.st_mtime_ns if p.is_file() else 0)
    return out


def run_help(module: str, extra: tuple[str, ...], flag: str, cwd: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, str(HERE / f"{module}.py"), *extra, flag], cwd=cwd, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=60)


def test_module_list_matches_files():
    for m in CLI_MODULES:
        src = (HERE / f"{m}.py").read_text(encoding="utf-8")
        assert 'if __name__ == "__main__":' in src, f"{m} 沒有 CLI 入口"


@pytest.mark.parametrize("module,extra", CASES, ids=[" ".join((m, *e)) for m, e in CASES])
def test_help_ok_and_no_side_effects(module, extra, tmp_path):
    watched = (tmp_path, ROOT / "src", ROOT / "runs")
    before = snapshot(*watched)
    for flag in ("--help", "-h"):
        r = run_help(module, extra, flag, tmp_path)
        assert r.returncode == 0, f"{module} {flag} 結束代碼 {r.returncode}：{r.stderr[-500:]}"
        assert "usage" in r.stdout.lower(), f"{module} {flag} 輸出沒有 usage"
        assert f"{module}.py" in r.stdout
        assert r.stderr == "", f"{module} {flag} 寫了 stderr：{r.stderr[-500:]}"
    assert snapshot(*watched) == before, f"{module} --help 產生或改動了檔案"
    assert list(tmp_path.iterdir()) == []


def test_experiment_design_help_shows_percent():
    """回歸：help 字串的 95% 曾讓 argparse 格式化失敗（ValueError），--help 直接崩潰。"""
    r = run_help("experiment_design", (), "--help", HERE)
    assert r.returncode == 0 and "Wilson 95% 半寬，例如 0.1" in r.stdout
