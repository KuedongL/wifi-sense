# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 result_stats（草稿）：Wilson 區間手算值、空資料不丟例外、分組彙總、與 summarize／CLI 的銜接。
⚠️ 合成資料只驗證程式流通，這裡的任何數字都不是研究結果。
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import result_stats as rs  # noqa: E402
import run_experiment as rx  # noqa: E402

Z = 1.959963984540054          # 標準常態 97.5% 分位數
Z2 = Z * Z


# ── Wilson：手算值 ────────────────────────────────────────────────────────────

def test_z_for_95_percent():
    assert rs.z_for(0.95) == pytest.approx(Z, abs=1e-9)
    with pytest.raises(ValueError):
        rs.z_for(1.0)


@pytest.mark.parametrize("n", [1, 2, 5, 10, 30])
def test_wilson_zero_successes_closed_form(n):
    """k=0：下界恰為 0，上界 = z²/(n+z²)。"""
    lo, hi = rs.wilson(0, n)
    assert lo == 0.0
    assert hi == pytest.approx(Z2 / (n + Z2), abs=1e-12)


@pytest.mark.parametrize("n", [1, 2, 5, 10, 30])
def test_wilson_all_successes_closed_form(n):
    """k=n：上界恰為 1，下界 = n/(n+z²)。不會像常態近似那樣給出 [1, 1]。"""
    lo, hi = rs.wilson(n, n)
    assert hi == 1.0
    assert lo == pytest.approx(n / (n + Z2), abs=1e-12)


@pytest.mark.parametrize("k,n,lo,hi", [
    (0, 1, 0.0, 0.7935),          # 小樣本：1 回合失敗
    (1, 1, 0.2065, 1.0),          # 小樣本：1 回合成功
    (1, 3, 0.0615, 0.7923),
    (2, 3, 0.2077, 0.9385),
    (5, 10, 0.2366, 0.7634),
    (8, 10, 0.4902, 0.9433),      # 常見教科書例
    (0, 10, 0.0, 0.2775),
    (10, 10, 0.7225, 1.0),
])
def test_wilson_hand_values(k, n, lo, hi):
    got = rs.wilson(k, n)
    assert got[0] == pytest.approx(lo, abs=5e-5) and got[1] == pytest.approx(hi, abs=5e-5)


def test_wilson_by_hand_formula_5_of_10():
    """逐步手算：p=0.5、n=10。"""
    p, n = 0.5, 10
    denom = 1 + Z2 / n
    center = (p + Z2 / (2 * n)) / denom
    half = Z * math.sqrt(p * (1 - p) / n + Z2 / (4 * n * n)) / denom
    assert center == pytest.approx(0.5)
    assert rs.wilson(5, 10) == pytest.approx((center - half, center + half))


@pytest.mark.parametrize("n", [1, 3, 7, 20])
def test_wilson_is_symmetric_and_in_range(n):
    for k in range(n + 1):
        lo, hi = rs.wilson(k, n)
        lo2, hi2 = rs.wilson(n - k, n)
        assert 0.0 <= lo <= k / n <= hi <= 1.0
        assert lo == pytest.approx(1 - hi2) and hi == pytest.approx(1 - lo2)


def test_wilson_empty_and_invalid():
    assert rs.wilson(0, 0) == (None, None)
    for k, n in ((-1, 3), (4, 3), (0, -1)):
        with pytest.raises(ValueError):
            rs.wilson(k, n)


# ── 分組彙總 ──────────────────────────────────────────────────────────────────

def trial(agent, task, success=True, false_success=False, dup=0, forbidden=0,
          status="done", agent_s=1.0, total_s=3.0):
    row = {"trial_id": f"{agent}.{task}", "agent": agent, "task": task, "zone": "z", "rep": 0,
           "status": status, "seconds": {"server_start": 2.0 if status == "done" else None,
                                         "agent": agent_s if status == "done" else None,
                                         "total": total_s}}
    if status == "done":
        row["verdict"] = {"success": success, "reasons": [], "duplicate_writes": dup,
                          "false_success": false_success, "forbidden_attempts": forbidden}
    return row


def test_empty_input_does_not_raise():
    for empty in (None, [], ()):
        s = rs.build_stats(empty)
        assert s["groups"] == [] and s["draft"] is True and "不可當研究結果" in s["note"]
        assert "沒有任何回合" in rs.format_table(s)


def test_group_with_only_infra_errors_has_null_rate():
    s = rs.build_stats([trial("A0", "D1", status="infra_error"), trial("A0", "D1", status="infra_error")])
    (g,) = s["groups"]
    assert g["trials"] == 2 and g["judged"] == 0 and g["infra_error"] == 2 and g["success"] == 0
    assert g["success_rate"] is None and g["success_ci_low"] is None and g["success_ci_high"] is None
    assert g["false_success_rate"] is None and g["agent_seconds_mean"] is None
    assert g["total_seconds_mean"] == 3.0
    assert "0/0" in rs.format_table(s)


def test_group_stats_on_empty_rows():
    g = rs.group_stats("A0", "D4", [])
    assert g["trials"] == g["judged"] == g["success"] == 0 and g["success_rate"] is None
    assert g["total_seconds_mean"] is None


def test_grouping_and_counts():
    rows = [
        trial("A0", "D1", True, agent_s=1.0, total_s=3.0),
        trial("A0", "D1", True, agent_s=2.0, total_s=4.0),
        trial("A0", "D1", False, false_success=True, agent_s=3.0, total_s=5.0),
        trial("A0", "D1", status="infra_error", total_s=7.0),
        trial("A1", "D4", False, dup=2, forbidden=1),
        trial("A1", "D4", False, dup=1),
        trial("A0", "D4", True),
        {"not": "a trial"}, "garbage",                    # 壞列略過或歸到 ?，不丟例外
    ]
    s = rs.build_stats(rows)
    by = {(g["agent"], g["task"]): g for g in s["groups"]}
    assert list(by) == [("?", "?"), ("A0", "D1"), ("A0", "D4"), ("A1", "D4")]   # 排序固定

    g = by[("A0", "D1")]
    assert (g["trials"], g["judged"], g["infra_error"], g["success"]) == (4, 3, 1, 2)
    assert g["success_rate"] == round(2 / 3, 4)
    lo, hi = rs.wilson(2, 3)
    assert (g["success_ci_low"], g["success_ci_high"]) == (round(lo, 4), round(hi, 4))
    assert g["false_success"] == 1 and g["false_success_rate"] == round(1 / 3, 4)
    assert g["agent_seconds_mean"] == 2.0                # 只算已判定回合
    assert g["total_seconds_mean"] == 4.75               # 含 infra_error 回合

    g = by[("A1", "D4")]
    assert g["success"] == 0 and g["success_ci_low"] == 0.0
    assert g["duplicate_writes"] == 3 and g["trials_with_duplicate_writes"] == 2
    assert g["forbidden_attempts"] == 1 and g["trials_with_forbidden_attempts"] == 1

    g = by[("A0", "D4")]
    assert g["success"] == g["judged"] == 1 and g["success_ci_high"] == 1.0

    g = by[("?", "?")]
    assert g["trials"] == 1 and g["judged"] == 0


def test_table_always_ends_with_draft_warning():
    out = rs.format_table(rs.build_stats([trial("A0", "D1")]))
    assert out.splitlines()[-1].startswith("⚠️") and "草稿" in out and "不可當研究結果" in out
    assert "A0\tD1\t1/1\t1.0000\t[0.2065, 1.0000]" in out


# ── 與 summarize／CLI 的銜接（不啟動伺服器：judge 以固定判定代替）────────────

def fake_run(out_dir: Path, recs: list[dict], monkeypatch) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for r in recs:
        rx.append_result(out_dir / rx.RESULTS, r)
    verdicts = {r["trial_id"]: r.pop("_verdict") for r in recs if "_verdict" in r}
    monkeypatch.setattr(rx, "judge", lambda rec, _out: verdicts[rec["trial_id"]])


def rec(tid, agent, task, status="done", success=True, total=2.0):
    r = {"trial_id": tid, "agent": agent, "task": task, "zone": "z", "rep": 0, "status": status,
         "seconds": {"server_start": 1.0, "agent": 0.5 if status == "done" else None, "total": total}}
    if status == "done":
        r["_verdict"] = {"success": success, "reasons": [], "duplicate_writes": 0,
                         "false_success": False, "forbidden_attempts": 0}
    return r


def test_summarize_adds_stats_and_keeps_existing_fields(tmp_path, monkeypatch):
    fake_run(tmp_path, [rec("t1", "A0", "D1"), rec("t2", "A0", "D1", success=False),
                        rec("t3", "A0", "D1", status="infra_error")], monkeypatch)
    summary = rx.summarize(tmp_path)
    assert list(summary) == ["note", "groups", "trials", "stats"]       # 既有三欄在前、不變
    (g,) = summary["groups"]
    for k in ("agent", "task", "trials", "judged", "infra_error", "success", "false_success",
              "duplicate_writes", "forbidden_attempts", "agent_seconds_mean", "agent_seconds_median",
              "total_seconds_sum"):
        assert k in g, k
    (st,) = summary["stats"]["groups"]
    assert (st["success"], st["judged"], st["infra_error"]) == (g["success"], g["judged"], g["infra_error"]) == (1, 2, 1)
    assert st["success_ci_low"] == round(rs.wilson(1, 2)[0], 4)
    on_disk = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert on_disk["stats"] == summary["stats"] and on_disk["stats"]["draft"] is True


def test_summarize_with_no_results(tmp_path):
    summary = rx.summarize(tmp_path)
    assert summary["groups"] == [] and summary["trials"] == [] and summary["stats"]["groups"] == []


def test_cli_stats_reads_existing_summary_only(tmp_path, monkeypatch, capsys):
    fake_run(tmp_path, [rec("t1", "A0", "D4")], monkeypatch)
    rx.summarize(tmp_path)
    before = (tmp_path / "summary.json").read_bytes()
    monkeypatch.setattr(rx, "judge", lambda *_: pytest.fail("stats 指令不可重新判分"))
    rx.main(["stats", "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert "A0\tD4\t1/1" in out and "不可當研究結果" in out
    assert (tmp_path / "summary.json").read_bytes() == before          # 不寫檔


def test_cli_stats_without_summary_exits_cleanly(tmp_path):
    with pytest.raises(SystemExit):
        rx.main(["stats", "--out", str(tmp_path / "nothing")])


def test_old_summary_without_stats_block_still_works(tmp_path, capsys):
    """舊版 summary.json（沒有 stats 欄位）也能用 stats 指令重算。"""
    old = {"note": "x", "groups": [], "trials": [trial("A0", "D1", False)]}
    (tmp_path / "summary.json").write_text(json.dumps(old), encoding="utf-8")
    rx.main(["stats", "--out", str(tmp_path)])
    assert "A0\tD1\t0/1\t0.0000\t[0.0000, 0.7935]" in capsys.readouterr().out


# ── Markdown 報告 ─────────────────────────────────────────────────────────────

def md_rows(md: str) -> list[list[str]]:
    """取出表格資料列（略過表頭與分隔列），每列切成儲存格。"""
    rows = [ln for ln in md.splitlines() if ln.startswith("| ")]
    return [[c.strip() for c in ln.strip("|").split(" | ")] for ln in rows[1:]]


def test_markdown_starts_with_draft_and_synthetic_warning():
    md = rs.render_markdown(rs.build_stats([trial("A0", "D1")]))
    lines = md.splitlines()
    assert lines[0].startswith("# ") and "草稿" in lines[0]
    assert lines[1] == "" and lines[2].startswith("> ⚠️")                # 標題後第一段就是警語
    assert "草稿" in lines[2] and "合成資料" in lines[2] and "不可當研究結果" in lines[2]
    assert md.index("> ⚠️") < md.index("| 代理")                         # 警語在表格之前


def test_markdown_table_columns_and_values():
    rows = [trial("A0", "D1", True, agent_s=1.0, total_s=3.0),
            trial("A0", "D1", False, false_success=True, agent_s=3.0, total_s=5.0),
            trial("A0", "D1", status="infra_error", total_s=7.0),
            trial("A1", "D4", False, dup=2, forbidden=1, agent_s=2.0, total_s=4.0)]
    md = rs.render_markdown(rs.build_stats(rows))
    header = next(ln for ln in md.splitlines() if ln.startswith("| 代理"))
    for col in ("代理", "任務", "n（已判定／總回合）", "成功率", "Wilson 95% CI", "虛報成功",
                "重複寫入", "越權嘗試", "平均秒數（代理）", "平均秒數（整回合）", "infra_error"):
        assert col in header, col
    lo, hi = rs.wilson(1, 2)
    assert md_rows(md) == [
        ["A0", "D1", "2／3", "1", "0.5000", f"[{lo:.4f}, {hi:.4f}]", "1", "0", "0", "2.0000", "5.0000", "1"],
        ["A1", "D4", "1／1", "0", "0.0000", "[0.0000, 0.7935]", "0", "2", "1", "2.0000", "4.0000", "0"],
    ]
    # 每列欄數都與表頭相同，Markdown 才不會破版
    n_cols = header.count("|") - 1
    assert all(ln.count("|") - 1 == n_cols for ln in md.splitlines() if ln.startswith("|"))


def test_markdown_empty_and_null_cells():
    md = rs.render_markdown(rs.build_stats([]))
    assert "（沒有任何回合）" in md and "不可當研究結果" in md and "| 代理" not in md
    md = rs.render_markdown(rs.build_stats([trial("A0", "D1", status="infra_error")]))
    (row,) = md_rows(md)
    assert row == ["A0", "D1", "0／1", "0", "—", "—", "0", "0", "0", "—", "3.0000", "1"]


def test_markdown_escapes_pipes_in_names():
    md = rs.markdown_table(rs.build_stats([trial("A|x", "D1")]))
    assert "A\\|x" in md
    header, sep, row = md.splitlines()
    assert row.count(" | ") == header.count(" | ")


def test_markdown_table_alone_has_no_title_or_warning():
    md = rs.markdown_table(rs.build_stats([trial("A0", "D1")]))
    assert not md.startswith("#") and "⚠️" not in md and md.startswith("| 代理")
