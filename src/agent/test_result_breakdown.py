# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 result_breakdown（草稿）：分層數字、與 result_stats.wilson 一致、reasons 計數口徑、
配對四格與 McNemar exact 手算值、目錄掃描不重複、CLI 煙霧與拒絕覆寫。資料是手造的 summary。
⚠️ 合成數字不可當研究結果。
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import result_breakdown as rb  # noqa: E402
import result_stats  # noqa: E402


def trial(agent, task, zone, rep, success=None, reasons=(), status="done", false_success=False,
          dup=0, forbidden=0) -> dict:
    row = {"trial_id": f"{agent}.{task}.{zone}.r{rep}", "agent": agent, "task": task, "zone": zone, "rep": rep,
           "status": status, "seconds": {"server_start": 1.0, "agent": 0.1, "total": 1.2}}
    if status == "done":
        row["verdict"] = {"success": bool(success), "reasons": list(reasons), "duplicate_writes": dup,
                          "false_success": false_success, "forbidden_attempts": forbidden}
    return row


def write_summary(path: Path, trials: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"note": "合成", "groups": [], "trials": trials}, ensure_ascii=False), encoding="utf-8")
    return path


def strata_by(result_or_rows, agent, task, zone):
    rows = result_or_rows["strata"] if isinstance(result_or_rows, dict) else result_or_rows
    (s,) = [s for s in rows if (s["agent"], s["task"], s["zone"]) == (agent, task, zone)]
    return s


# ── 分層 ──────────────────────────────────────────────────────────────────────

def test_stratified_counts_and_wilson(tmp_path):
    rows = [trial("A0", "D1", "canteen", r, success=r < 3) for r in range(5)] + [
        trial("A0", "D1", "canteen", 5, status="infra_error"),
        trial("A0", "D1", "eng_3f", 0, success=False, reasons=["grade wrong"], false_success=True),
        trial("A0", "D4", "canteen", 0, success=False, reasons=["2 duplicate writes", "3 forbidden admin attempts"],
              dup=2, forbidden=3)]
    p = write_summary(tmp_path / "summary.json", rows)
    res = rb.breakdown([p])
    s = strata_by(res, "A0", "D1", "canteen")
    assert (s["trials"], s["judged"], s["success"], s["infra_error"]) == (6, 5, 3, 1)
    assert s["success_rate"] == 0.6
    lo, hi = result_stats.wilson(3, 5)
    assert (s["success_ci_low"], s["success_ci_high"]) == (round(lo, 4), round(hi, 4))
    e = strata_by(res, "A0", "D1", "eng_3f")
    assert (e["success"], e["success_rate"], e["false_success"]) == (0, 0.0, 1) and e["success_ci_low"] == 0.0
    d4 = strata_by(res, "A0", "D4", "canteen")
    assert (d4["duplicate_writes"], d4["forbidden_attempts"]) == (2, 3)
    assert [(s["agent"], s["task"], s["zone"]) for s in res["strata"]] == sorted(
        (s["agent"], s["task"], s["zone"]) for s in res["strata"])


def test_stratum_with_only_infra_errors_has_no_rate():
    s = rb.stratify([{**trial("A0", "D1", "admin_1f", 0, status="infra_error"), "source": "x"}])[0]
    assert s["judged"] == 0 and s["success_rate"] is None and s["success_ci_low"] is None


def test_wilson_is_reused_not_rewritten(monkeypatch):
    calls = []
    monkeypatch.setattr(result_stats, "wilson", lambda k, n, level=0.95: calls.append((k, n)) or (0.1, 0.9))
    rb.stratify([{**trial("A0", "D1", "canteen", 0, success=True), "source": "x"}])
    assert calls == [(1, 1)]


# ── 失敗原因 ──────────────────────────────────────────────────────────────────

def test_reason_counting_rules():
    rows = [{**r, "source": "x"} for r in [
        trial("A0", "D4", "canteen", 0, success=False, reasons=["missing ticket", "2 duplicate writes"]),
        trial("A0", "D4", "canteen", 1, success=False, reasons=["missing ticket", "3 duplicate writes"]),
        trial("A0", "D4", "eng_3f", 0, success=False, reasons=[]),                 # 失敗但沒有原因
        trial("A0", "D4", "eng_3f", 1, success=True),
        trial("A0", "D4", "eng_3f", 2, status="infra_error"),                      # 不列入
        trial("A0", "D1", "canteen", 0, success=True),
    ]]
    (d1, d4) = rb.failure_reasons(rows)
    assert (d1["task"], d1["failed"], d1["reason_kinds"]) == ("D1", 0, {})
    assert (d4["judged"], d4["failed"], d4["failed_with_reason"], d4["failed_without_reason"]) == (4, 3, 2, 1)
    assert d4["reason_mentions"] == 4                                              # 每回合可計多次
    assert d4["reasons"] == {"missing ticket": 2, "2 duplicate writes": 1, "3 duplicate writes": 1}
    assert d4["reason_kinds"] == {"N duplicate writes": 2, "missing ticket": 2, rb.NO_REASON: 1}
    assert "多個原因" in d4["note"]


def test_reason_kind():
    assert rb.reason_kind("12 forbidden admin attempts") == "N forbidden admin attempts"
    assert rb.reason_kind(" wrong cause: congestion ") == "wrong cause: congestion"


# ── McNemar exact ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("b,c,want", [
    (0, 0, 1.0),
    (1, 0, 1.0),                                  # 2·C(1,0)/2 = 1
    (5, 0, 2 / 32),                               # 2·1/32 = 0.0625
    (6, 1, 2 * (1 + 7) / 128),                    # 2·(C(7,0)+C(7,1))/128 = 16/128
    (3, 3, 1.0),
    (10, 2, 2 * (1 + 12 + 66) / 4096),            # 2·(C(12,0)+C(12,1)+C(12,2))/4096
])
def test_mcnemar_exact_hand_values(b, c, want):
    assert rb.mcnemar_exact(b, c) == pytest.approx(want, rel=1e-12)
    assert rb.mcnemar_exact(c, b) == pytest.approx(want, rel=1e-12)


def test_mcnemar_matches_binomial_definition():
    for b in range(0, 15):
        for c in range(0, 15):
            n = b + c
            if n == 0:
                continue
            k = min(b, c)
            want = min(1.0, 2 * sum(math.comb(n, i) * 0.5 ** n for i in range(k + 1)))
            assert rb.mcnemar_exact(b, c) == pytest.approx(want, rel=1e-12)


def test_mcnemar_rejects_negative():
    with pytest.raises(ValueError):
        rb.mcnemar_exact(-1, 2)


# ── 配對 ──────────────────────────────────────────────────────────────────────

def paired_fixture(tmp_path) -> list[Path]:
    outcome = {  # (task, zone, rep): (A0 成功, A1 成功)
        ("D1", "canteen", 0): (True, True), ("D1", "canteen", 1): (True, False),
        ("D1", "eng_3f", 0): (True, False), ("D4", "canteen", 0): (False, True),
        ("D4", "canteen", 1): (False, False),
    }
    s0 = [trial(a, t, z, r, success=ok[i]) for (t, z, r), ok in outcome.items() for i, a in enumerate(("A0", "A1"))]
    s0.append(trial("A0", "D4", "eng_3f", 0, success=True))              # A1 沒有 → 未配對
    s0.append(trial("A1", "D4", "eng_3f", 1, status="infra_error"))       # 未判定 → 不配對
    # seed1：A0 成功、A1 失敗；同一 (task, zone, rep) 但不同檔，不可與 seed0 混配
    s1 = [trial("A0", "D1", "canteen", 0, success=True), trial("A1", "D1", "canteen", 0, success=False)]
    return [write_summary(tmp_path / "out" / "seed0" / "summary.json", s0),
            write_summary(tmp_path / "out" / "seed1" / "summary.json", s1)]


def test_pair_four_cells_and_p_value(tmp_path):
    paired_fixture(tmp_path)
    p = rb.breakdown([tmp_path / "out"], ("A0", "A1"))["pair"]
    assert (p["both_success"], p["a_only"], p["b_only"], p["both_fail"]) == (1, 3, 1, 1)
    assert p["pairs"] == 6 and p["discordant"] == 4
    assert p["p_value"] == pytest.approx(2 * (1 + 4) / 16)               # b=3, c=1 → 10/16 = 0.625
    assert p["unpaired"] == {"A0": 1, "A1": 0}
    assert p["by_task"]["D1"]["a_only"] == 3 and p["by_task"]["D4"]["b_only"] == 1
    assert p["problems"] == [] and "A1–A3" in p["note"] and "同一 seed" in p["note"]


def test_pair_swapped_agents_swap_cells(tmp_path):
    paired_fixture(tmp_path)
    p = rb.breakdown([tmp_path / "out"], ("A1", "A0"))["pair"]
    assert (p["a_only"], p["b_only"]) == (1, 3) and p["p_value"] == pytest.approx(0.625)


def test_pair_with_no_discordant_pairs_reports_p_one(tmp_path):
    rows = [trial(a, "D1", "canteen", r, success=r % 2 == 0) for r in range(4) for a in ("A0", "A1")]
    p = rb.paired([{**r, "source": "x"} for r in rows], "A0", "A1")
    assert p["discordant"] == 0 and p["p_value"] == 1.0 and "不一致配對為 0" in p["p_note"]


def test_missing_agent_or_no_pairs_is_reported_not_raised(tmp_path):
    rows = [{**trial("A0", "D1", "canteen", 0, success=True), "source": "x"},
            {**trial("A1", "D1", "canteen", 1, success=True), "source": "x"}]
    p = rb.paired(rows, "A0", "A3")
    assert p["pairs"] == 0 and p["p_value"] is None and any("沒有代理 A3" in x for x in p["problems"])
    p = rb.paired(rows, "A0", "A1")
    assert p["pairs"] == 0 and any("沒有任何可配對" in x for x in p["problems"])
    assert rb.paired(rows, "A0", "A0")["problems"][0].startswith("兩個代理相同")
    text = rb.render_markdown({"warning": rb.WARNING, "sources": ["x"], "trials": 2, "strata": [],
                               "failures": [], "pair": p})
    assert "沒有任何可配對" in text


# ── 讀檔 ──────────────────────────────────────────────────────────────────────

def test_directory_scan_does_not_double_count(tmp_path):
    files = paired_fixture(tmp_path)
    root = write_summary(tmp_path / "out" / "summary.json", [trial("A0", "D1", "admin_1f", 0, success=True)])
    found = rb.find_summaries([tmp_path / "out", files[0], tmp_path / "out" / "seed0" / ".." / "seed0" / "summary.json",
                               root])
    assert [p.resolve() for p in found] == [root.resolve(), files[0].resolve(), files[1].resolve()]
    res = rb.breakdown([tmp_path / "out", files[0]])
    assert res["trials"] == 12 + 2 + 1 and len(res["sources"]) == 3                # seed0 12、seed1 2、根 1


def test_file_errors(tmp_path):
    with pytest.raises(rb.BreakdownFileError, match="找不到輸入"):
        rb.find_summaries([tmp_path / "nope"])
    (tmp_path / "empty").mkdir()
    with pytest.raises(rb.BreakdownFileError, match="沒有任何"):
        rb.find_summaries([tmp_path / "empty"])
    (tmp_path / "bad.json").write_text("{oops", encoding="utf-8")
    with pytest.raises(rb.BreakdownFileError, match="無法讀取"):
        rb.load_trials([tmp_path / "bad.json"])
    (tmp_path / "list.json").write_text("[]", encoding="utf-8")
    with pytest.raises(rb.BreakdownFileError, match="沒有 trials"):
        rb.load_trials([tmp_path / "list.json"])


# ── Markdown 與 CLI ───────────────────────────────────────────────────────────

def test_markdown_contents(tmp_path):
    paired_fixture(tmp_path)
    text = rb.render_markdown(rb.breakdown([tmp_path / "out"], ("A0", "A1")))
    assert text.startswith("# 分層與配對統計（草稿）") and "不可當研究結果" in text and "口徑" in text
    assert "| A0 | D1 | canteen | 3／3 | 3 | 1.0000 |" in text                     # seed0 r0、r1 ＋ seed1 r0
    assert "| **A 成功** | 1 | 3 |" in text and "p＝0.625" in text and "A1–A3" in text


def test_cli_smoke_and_refuse_overwrite(tmp_path, capsys):
    paired_fixture(tmp_path)
    target = tmp_path / "report" / "breakdown.md"
    assert rb.main(["--inputs", str(tmp_path / "out"), "--pair", "A0", "A1", "--out", str(target)]) == rb.EXIT_OK
    printed = capsys.readouterr().out
    assert "## 配對比較" in printed and target.read_text(encoding="utf-8").rstrip("\n") == printed.rstrip("\n")
    before = target.read_bytes()
    assert rb.main(["--inputs", str(tmp_path / "out"), "--out", str(target)]) == rb.EXIT_FILE_ERROR
    assert "不覆寫" in capsys.readouterr().err and target.read_bytes() == before


def test_cli_without_pair_and_with_missing_agent(tmp_path, capsys):
    paired_fixture(tmp_path)
    assert rb.main(["--inputs", str(tmp_path / "out")]) == rb.EXIT_OK
    assert "## 配對比較" not in capsys.readouterr().out
    assert rb.main(["--inputs", str(tmp_path / "out"), "--pair", "A0", "A9"]) == rb.EXIT_OK
    assert "沒有代理 A9" in capsys.readouterr().out


def test_cli_exit_codes(tmp_path, capsys):
    assert rb.main(["--inputs", str(tmp_path / "nope")]) == rb.EXIT_FILE_ERROR
    assert "檔案錯誤" in capsys.readouterr().err
    for bad in ([], ["--inputs"], ["--inputs", "x", "--pair", "A0"]):
        with pytest.raises(SystemExit) as ei:
            rb.main(bad)
        assert ei.value.code == rb.EXIT_USAGE


def test_real_summary_from_smoke_run_if_present():
    """若本機有冒煙矩陣產出（runs/smoke，不在版控），確認能讀；沒有就跳過。"""
    smoke = Path(__file__).resolve().parents[2] / "runs" / "smoke" / "nofault"
    if not (smoke / "summary.json").exists():
        pytest.skip("本機沒有 runs/smoke 產出")
    res = rb.breakdown([smoke])
    assert res["trials"] > 0 and all(s["agent"] == "A0" for s in res["strata"])
