# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 formal_pipeline 的 opt-in --breakdown-csv（草稿）：預設不產、啟用時產出（沿用 result_breakdown.to_csv、
含合成數字警語）、dry-run 顯示、CSV 失敗停步回非零結束代碼、續跑不覆寫。
⚠️ 合成資料只驗證程式流通，任何數字都不可當研究結果。
"""

from __future__ import annotations

import csv
import io
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "dt-api"))

import build_snapshot  # noqa: E402
import formal_pipeline as fp  # noqa: E402
import result_breakdown as rb  # noqa: E402


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_pipeline_csv")
    build_snapshot.build(d, days=2)
    return d


def argv(out: Path, snap: Path, *extra) -> list[str]:
    return ["--out", str(out), "--snapshot", str(snap), "--seeds", "0,1", "--reps", "1",
            "--fault-rate", "0.5", "--tasks", "D1", "--zones", "canteen", *extra]


def test_default_does_not_write_csv(tmp_path, snap, capsys):
    out = tmp_path / "plain"
    assert fp.main(argv(out, snap)) == fp.EXIT_OK
    assert not (out / fp.BREAKDOWN_CSV).exists() and not list(out.glob("*.csv"))
    assert "CSV" not in capsys.readouterr().out


def test_enabled_writes_csv_with_warning_and_same_numbers(tmp_path, snap, capsys):
    out = tmp_path / "csv"
    assert fp.main(argv(out, snap, "--breakdown-csv")) == fp.EXIT_OK
    assert "分層／配對 CSV" in capsys.readouterr().out
    raw = (out / fp.BREAKDOWN_CSV).read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text)))
    assert tuple(rows[0]) == rb.CSV_COLUMNS and rows
    assert all("合成數字不可當研究結果" in r["note"] and "草稿" in r["note"] for r in rows)
    # 沿用既有函式：內容與直接呼叫 result_breakdown 相同（不重寫口徑）
    direct = rb.to_csv(rb.breakdown([out / "seed0" / "summary.json", out / "seed1" / "summary.json"]))
    assert text == direct
    seed_rows = {r["stratum"] for r in rows if r["section"] == "seed"}
    assert {"0", "1", rb.MERGED} <= seed_rows
    # report.md 內容不受影響（仍照預設附分層章節，沒有 CSV 字樣）
    assert "breakdown.csv" not in (out / "report.md").read_text(encoding="utf-8")

    # 續跑：舊 CSV 不覆寫，新檔另存 .1
    assert fp.main(argv(out, snap, "--resume", "--breakdown-csv")) == fp.EXIT_OK
    assert (out / fp.BREAKDOWN_CSV).read_bytes() == raw and (out / "breakdown.1.csv").exists()


def test_dry_run_shows_csv_and_writes_nothing(tmp_path, snap, capsys):
    out = tmp_path / "dry"
    assert fp.main(argv(out, snap, "--dry-run", "--breakdown-csv")) == fp.EXIT_OK
    printed = capsys.readouterr().out
    assert "5. 分層／配對 CSV（opt-in）" in printed and fp.BREAKDOWN_CSV in printed
    assert "沒有產生任何檔案" in printed and not out.exists()
    assert fp.main(argv(out, snap, "--dry-run")) == fp.EXIT_OK
    assert "CSV" not in capsys.readouterr().out


def test_csv_failure_stops_with_nonzero_code(tmp_path, snap, monkeypatch, capsys):
    def boom(*a, **k):
        raise OSError("磁碟已滿（測試注入）")
    monkeypatch.setattr(fp, "breakdown_csv_text", boom)
    out = tmp_path / "fail"
    assert fp.main(argv(out, snap, "--breakdown-csv")) == fp.EXIT_CSV != 0
    err = capsys.readouterr().err
    assert "停在「CSV 匯出」" in err and "磁碟已滿" in err
    assert (out / "report.md").exists() and not (out / fp.BREAKDOWN_CSV).exists()


def test_csv_failure_does_not_affect_default_run(tmp_path, snap, monkeypatch):
    monkeypatch.setattr(fp, "breakdown_csv_text", lambda *a, **k: 1 / 0)
    assert fp.main(argv(tmp_path / "ok", snap)) == fp.EXIT_OK   # 沒開 --breakdown-csv 就不會呼叫
