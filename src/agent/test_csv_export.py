# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 result_breakdown 的 CSV 匯出（草稿）：欄位、空資料、unknown/not_recorded、csv 模組讀回、
數字與 breakdown 一致、CLI 不覆寫。⚠️ 合成數字不可當研究結果。
"""

from __future__ import annotations

import csv
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import result_breakdown as rb  # noqa: E402


def row(agent="A0", success=True, status="done", zone="canteen", rep=0, **extra):
    r = {"agent": agent, "task": "D1", "zone": zone, "rep": rep, "status": status, **extra}
    if status == "done":
        r["verdict"] = {"success": success, "reasons": [] if success else ["wrong"], "false_success": False,
                        "duplicate_writes": 0, "forbidden_attempts": 0}
    return r


def write(path: Path, rows) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"trials": rows}, ensure_ascii=False), encoding="utf-8")
    return path


def read(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text)))


def test_columns_and_roundtrip(tmp_path):
    write(tmp_path / "seed0" / "summary.json",
          [row(fault_types=["429"]), row(success=False, rep=1, fault_types=[]), row(status="infra_error", rep=2)])
    rows = read(rb.to_csv(rb.breakdown([tmp_path])))
    assert tuple(rows[0]) == rb.CSV_COLUMNS
    assert {r["section"] for r in rows} == {"zone", "fault", "seed", "infra_sensitivity"}
    assert all("合成數字不可當研究結果" in r["note"] for r in rows)
    zone = next(r for r in rows if r["section"] == "zone")
    assert (zone["trials"], zone["n"], zone["success"], zone["rate"], zone["infra_error"]) == ("3", "2", "1", "0.5", "1")
    infra = {r["stratum"]: r for r in rows if r["section"] == "infra_sensitivity"}
    assert infra["exclude_infra_error（預設）"]["n"] == "2" and infra["infra_error_as_failure"]["n"] == "3"


def test_numbers_match_breakdown(tmp_path):
    write(tmp_path / "seed1" / "summary.json", [row(), row(rep=1), row(success=False, rep=2)])
    res = rb.breakdown([tmp_path])
    seed = next(r for r in read(rb.to_csv(res)) if r["section"] == "seed" and r["stratum"] == "1")
    m = res["seed_breakdown"][0]
    assert (float(seed["wilson_low"]), float(seed["wilson_high"])) == (m["success_ci_low"], m["success_ci_high"])


def test_unknown_and_not_recorded(tmp_path):
    p = write(tmp_path / "summary.json", [row()])            # 根目錄、沒有 fault_types 的舊紀錄
    rows = read(rb.to_csv(rb.breakdown([p])))
    assert {r["stratum"] for r in rows if r["section"] == "seed"} == {"unknown", rb.MERGED}
    assert [r["stratum"] for r in rows if r["section"] == "fault"] == ["not_recorded"]


def test_empty_data(tmp_path):
    p = write(tmp_path / "summary.json", [])
    text = rb.to_csv(rb.breakdown([p]))
    assert read(text) == [] and text.strip() == ",".join(rb.CSV_COLUMNS)


def test_none_values_become_empty_cells():
    rows = read(rb.to_csv({"seed_breakdown": rb.seed_breakdown([row(status="infra_error")])}))
    assert rows[0]["rate"] == "" and rows[0]["wilson_low"] == "" and rows[0]["n"] == "0"


def test_pair_rows(tmp_path):
    write(tmp_path / "summary.json", [row("A0", True), row("A1", False), row("A0", False, rep=1), row("A1", False, rep=1)])
    rows = [r for r in read(rb.to_csv(rb.breakdown([tmp_path], pair=("A0", "A1")))) if r["section"] == "pair"]
    overall = next(r for r in rows if r["task"] == "ALL")
    assert (overall["agent"], overall["n"], overall["a_only"], overall["b_only"]) == ("A0 vs A1", "2", "1", "0")
    assert float(overall["p_value"]) == 1.0 and any(r["task"] == "D1" for r in rows)


def test_cli_writes_csv_and_refuses_overwrite(tmp_path, capsys):
    write(tmp_path / "seed0" / "summary.json", [row()])
    out = tmp_path / "o" / "b.csv"
    assert rb.main(["--inputs", str(tmp_path), "--csv", str(out)]) == 0
    raw = out.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")                     # UTF-8 BOM，Excel 開中文不亂碼
    assert read(raw.decode("utf-8-sig"))[0]["section"] == "zone"
    assert rb.main(["--inputs", str(tmp_path), "--csv", str(out)]) == rb.EXIT_FILE_ERROR
    assert out.read_bytes() == raw


def test_markdown_unchanged_by_csv(tmp_path):
    write(tmp_path / "seed0" / "summary.json", [row()])
    res = rb.breakdown([tmp_path])
    before = rb.render_markdown(res)
    rb.to_csv(res)
    assert rb.render_markdown(res) == before and "csv" not in before.lower()
