# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

--json 一致性與索引檢查（草稿，待組員確認）：
- 9 個支援 opt-in --json 的 CLI（formal_pipeline 的 dry-run 與實際執行各有一種 schema；run_experiment 的 --json 在每個子指令上），--help（以腳本執行）都列出 --json 選項，說明標明 opt-in 與草稿；
- 其餘 CLI 的 --help 不出現 --json（避免索引與實作不一致）；
- src/agent/README.md「CLI 索引」表中這 9 個模組的列都有提到 --json；
- README「--json 一覽」表的 schema 名稱與各模組程式常數相同。
只讀 --help 與 README，不改任何 CLI 行為、不執行回合、不呼叫 LLM。合成數字不可當研究結果。
"""

from __future__ import annotations

import importlib
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "dt-api"))

README = HERE / "README.md"
JSON_CLIS = {                      # 模組 → 程式裡的 schema 常數名稱
    "result_audit": "SUMMARY_SCHEMA", "result_stats": "JSON_SCHEMA", "result_breakdown": "JSON_SCHEMA",
    "experiment_design": "JSON_SCHEMA", "experiment_preflight": "JSON_SCHEMA", "rule_baseline": "JSON_SCHEMA",
    "formal_pipeline": "PLAN_SCHEMA", "smoke_matrix": "JSON_SCHEMA", "run_experiment": "JSON_SCHEMA",
}
NON_JSON_CLIS: tuple[str, ...] = ()   # 目前全部 CLI 都有 --json；之後新增沒有 --json 的 CLI 請登記在這裡
SUBCOMMANDS = {"run_experiment": ("run", "summarize", "stats")}   # --json 掛在子指令上的模組


def help_text(module: str, tmp_path: Path, *sub: str) -> str:
    env = {**os.environ, "COLUMNS": "200"}                                    # 固定寬度，避免說明被折行切開
    r = subprocess.run([sys.executable, str(HERE / f"{module}.py"), *sub, "--help"], cwd=tmp_path, env=env,
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0 and r.stderr == "", r.stderr
    return r.stdout


def section(title_prefix: str) -> list[str]:
    lines = README.read_text(encoding="utf-8").splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith(title_prefix))
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return lines[start:end]


def index_row(module: str) -> str:
    rows = [l for l in section("## CLI 索引") if l.startswith(f"| `{module}.py` |")]
    assert rows, f"README CLI 索引缺少 {module}.py"
    return rows[0]                                                            # 第一張表是 CLI 索引表


HELP_CASES = [(m, (c,)) for m in sorted(JSON_CLIS) for c in SUBCOMMANDS.get(m, ())] + \
             [(m, ()) for m in sorted(JSON_CLIS) if m not in SUBCOMMANDS]


@pytest.mark.parametrize("module,sub", HELP_CASES)
def test_help_mentions_json_as_opt_in_draft(module, sub, tmp_path):
    text = help_text(module, tmp_path, *sub)
    m = re.search(r"^\s+--json\b(.*?)(?=^\s+-|\Z)", text, re.M | re.S)       # --json 選項那一段說明
    assert m, f"{module} --help 沒有列出 --json 選項"
    desc = m.group(1)
    assert "opt-in" in desc and "草稿" in desc, desc
    assert list(tmp_path.iterdir()) == []                                     # --help 不產生檔案


@pytest.mark.parametrize("module", NON_JSON_CLIS)
def test_help_of_other_clis_has_no_json(module, tmp_path):
    assert "--json" not in help_text(module, tmp_path)


@pytest.mark.parametrize("module", sorted(JSON_CLIS))
def test_readme_index_row_mentions_json(module):
    assert "`--json`" in index_row(module)


@pytest.mark.parametrize("module", sorted(NON_JSON_CLIS))
def test_readme_index_row_of_other_clis_has_no_json(module):
    assert "--json" not in index_row(module)


def test_readme_json_overview_matches_code():
    lines = section("## CLI 索引")
    start = next(i for i, l in enumerate(lines) if l.startswith("**`--json` 一覽"))
    assert "草稿" in lines[start] and "不可當研究結果" in lines[start]
    rows = {}
    for l in lines[start + 1:]:
        m = re.match(r"\| `(\w+)\.py` \| `([^`]+)` \|", l)
        if m:
            rows[m.group(1)] = m.group(2)
    assert rows.keys() == JSON_CLIS.keys()
    for module, const in JSON_CLIS.items():
        assert rows[module] == getattr(importlib.import_module(module), const), module


def test_formal_pipeline_run_schema_listed():
    """formal_pipeline 有兩種 JSON：dry-run 的 plan/1（表格第二欄）與實際執行的 run/1（寫在備註）。"""
    import formal_pipeline
    row = next(l for l in section("## CLI 索引") if l.startswith("| `formal_pipeline.py` | `formal_pipeline.plan/1`"))
    assert f"`{formal_pipeline.RUN_SCHEMA}`" in row


def test_json_clis_are_known_to_help_check():
    import test_cli_help
    assert set(JSON_CLIS) | set(NON_JSON_CLIS) == set(test_cli_help.CLI_MODULES)   # 新 CLI 要兩邊都登記
