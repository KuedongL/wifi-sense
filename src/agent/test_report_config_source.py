# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 report.md 顯示 config_source（草稿，待組員確認）：
- manifest 有 config_source（用 --config）：「這份報告的來源」多一行，列設定檔路徑與 SHA-256。
- 舊 manifest／沒用 --config／格式不對：不顯示、不出錯，報告與原本逐字相同。
- 真的跑一次小矩陣（啟動伺服器）確認 report.md 內容。
⚠️ 合成資料只驗證程式流通，任何數字都不可當研究結果。
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "dt-api"))

import build_snapshot  # noqa: E402
import formal_pipeline as fp  # noqa: E402

AUDIT = {"complete": True, "counts": {"expected": 1, "done": 1, "retried": 0}}
SUMMARIES = {0: {"trials": []}}
BASE = {"config_fingerprint": "f" * 16, "git": {"commit": "c" * 40, "dirty": []}}
SRC = {"path": "src/agent/configs/formal_example.json", "resolved": "/abs/formal_example.json", "sha256": "ab" * 32}
LINE = f"- 設定檔（--config）：`{SRC['path']}`；SHA-256 `{SRC['sha256']}`（續跑時以此比對）"


def report(manifest: dict) -> str:
    return fp.build_report(Path("out"), Path("out/preflight_manifest.json"), manifest, AUDIT, SUMMARIES)


def test_line_shown_right_after_manifest_line():
    text = report({**BASE, fp.CONFIG_SOURCE_KEY: SRC})
    lines = text.splitlines()
    i = next(k for k, ln in enumerate(lines) if ln.startswith("- manifest："))
    assert lines[i + 1] == LINE
    assert text.replace(LINE + "\n", "") == report(BASE)                   # 只多這一行，其餘不變


@pytest.mark.parametrize("bad", [None, "x", 3, [], {}, {"path": "c.json"}, {"sha256": "ab"},
                                 {"path": "", "sha256": "ab"}, {"path": "c.json", "sha256": None},
                                 {"path": 1, "sha256": "ab"}])
def test_old_or_malformed_manifest_not_shown_no_error(bad):
    assert report({**BASE, fp.CONFIG_SOURCE_KEY: bad}) == report(BASE)
    assert fp.config_source_line({fp.CONFIG_SOURCE_KEY: bad}) is None


def test_old_manifest_without_field():
    text = report(BASE)
    assert "--config" not in text and "設定檔" not in text
    assert fp.config_source_line({}) is None and fp.config_source_line(None) is None


def test_markdown_unsafe_chars_neutralised():
    line = fp.config_source_line({fp.CONFIG_SOURCE_KEY: {"path": "a`b\nc.json", "sha256": "ab"}})
    assert line == "- 設定檔（--config）：`a'b c.json`；SHA-256 `ab`（續跑時以此比對）"


# ── 真的跑：有 --config 顯示、沒有則不顯示 ──────────────────────────────────

@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_report_cfg")
    build_snapshot.build(d, days=2)
    return d


def cli(out: Path, snap: Path) -> list[str]:
    return ["--out", str(out), "--snapshot", str(snap), "--seeds", "0", "--reps", "1", "--fault-rate", "0.5",
            "--tasks", "D1", "--zones", "canteen", "--no-breakdown"]


def test_real_run_report_shows_config_source(tmp_path, snap):
    out = tmp_path / "with_cfg"
    c = tmp_path / "c.json"
    c.write_text(json.dumps({"_comment": "草稿；合成數字不可當研究結果", "out": str(out), "snapshot": str(snap),
                             "seeds": [0], "reps": 1, "fault_rate": 0.5, "tasks": ["D1"], "zones": ["canteen"],
                             "no_breakdown": True}, ensure_ascii=False), encoding="utf-8")
    assert fp.main(["--config", str(c)]) == fp.EXIT_OK
    text = (out / fp.REPORT_NAME).read_text(encoding="utf-8")
    sha = hashlib.sha256(c.read_bytes()).hexdigest()
    assert f"- 設定檔（--config）：`{c}`；SHA-256 `{sha}`（續跑時以此比對）" in text
    assert "不可當研究結果" in text


def test_real_run_without_config_report_unchanged(tmp_path, snap):
    out = tmp_path / "with_cli"
    assert fp.main(cli(out, snap)) == fp.EXIT_OK
    text = (out / fp.REPORT_NAME).read_text(encoding="utf-8")
    assert "設定檔（--config）" not in text and "## 這份報告的來源" in text
