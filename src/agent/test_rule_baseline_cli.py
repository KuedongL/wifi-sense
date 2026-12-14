# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 rule_baseline 的獨立 CLI（草稿）：
- 離線 --status：結果與 decide() 相同；status 不合規格、非 JSON、缺檔回 3。
- 連線 --task/--zone/--base-url：真的啟動一個 dt-api 伺服器，D1／D4 結果與 run_a0 規則一致，
  只帶 Authorization（稽核紀錄沒有 Idempotency-Key）、不碰 admin；連不上回 5。
- --out 不覆寫且在送出任何請求前就檢查；任務檔壞（含 D2）回 3；用法錯誤回 4；輸出帶草稿警語。
⚠️ 合成資料只驗證程式流通，任何數字都不可當研究結果。
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "dt-api"))

import build_snapshot  # noqa: E402
import rule_baseline as rb  # noqa: E402
import run_experiment as rx  # noqa: E402
import server  # noqa: E402

TASKS = HERE / "tasks"
NOW = "2027-09-08T10:30:00+08:00"


def st(**kw) -> dict:
    base = {"zone": "canteen", "now": NOW, "as_of": NOW, "grade": "good", "margin": 0.5, "n_samples": 8,
            "qoi_ok": True, "qoi_reason": [], "anchor_flag": False}
    return {**base, **kw}


def write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


# ── 離線模式 ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("status,action", [
    (st(), "normal"), (st(grade="poor"), "network_degradation"), (st(anchor_flag=True), "measurement_anomaly"),
    (st(qoi_ok=False, qoi_reason=["n<5"]), "insufficient_data"), (st(as_of=None), "stale"),
    (st(margin=None), "no_value"),
])
def test_offline_matches_decide(tmp_path, capsys, status, action):
    p = write(tmp_path / "s.json", status)
    assert rb.main(["--status", str(p)]) == rb.EXIT_OK
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert doc["result"] == rb.decide(status) and doc["result"]["action"] == action
    assert doc["draft"] is True and "不可當研究結果" in doc["warning"] and "不可當研究結果" in captured.err


def test_offline_markdown(tmp_path, capsys):
    p = write(tmp_path / "s.json", st(grade="poor"))
    assert rb.main(["--status", str(p), "--format", "md"]) == rb.EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith("# 固定規則對照組 A0 決策結果（草稿）") and "不可當研究結果" in out
    assert "| 動作 | network_degradation |" in out and "| 等級 | poor |" in out


@pytest.mark.parametrize("content,needle", [
    ("{壞", "不是合法的 JSON"),
    (json.dumps({k: v for k, v in st().items() if k != "qoi_ok"}), "缺少欄位：qoi_ok"),
    (json.dumps(st(grade="excellent")), "grade 不在"),
    ("[1, 2]", "不是 JSON 物件"),
])
def test_offline_bad_status_exit_3(tmp_path, capsys, content, needle):
    p = write(tmp_path / "s.json", content)
    assert rb.main(["--status", str(p)]) == rb.EXIT_BAD_INPUT
    captured = capsys.readouterr()
    assert needle in captured.err and captured.out == ""


def test_offline_missing_file_exit_3(tmp_path, capsys):
    assert rb.main(["--status", str(tmp_path / "none.json")]) == rb.EXIT_BAD_INPUT
    assert "找不到" in capsys.readouterr().err


# ── --out 不覆寫 ──────────────────────────────────────────────────────────────

def test_out_written_once_then_refused(tmp_path, capsys):
    p = write(tmp_path / "s.json", st())
    out = tmp_path / "o" / "a0.json"
    assert rb.main(["--status", str(p), "--out", str(out)]) == rb.EXIT_OK
    first = out.read_text(encoding="utf-8")
    assert json.loads(first)["result"]["action"] == "normal"
    capsys.readouterr()
    write(p, st(grade="poor"))
    assert rb.main(["--status", str(p), "--out", str(out)]) == rb.EXIT_BAD_INPUT
    assert "已存在，不覆寫" in capsys.readouterr().err and out.read_text(encoding="utf-8") == first


def test_out_checked_before_any_request(tmp_path, monkeypatch, capsys):
    out = write(tmp_path / "exists.json", "舊")
    monkeypatch.setattr(rb, "run_on_server", lambda *a, **k: pytest.fail("不應送出任何請求"))
    args = ["--task", str(TASKS / "d4.json"), "--zone", "canteen", "--base-url", "http://127.0.0.1:9", "--out", str(out)]
    assert rb.main(args) == rb.EXIT_BAD_INPUT
    assert out.read_text(encoding="utf-8") == "舊"


# ── 任務檔與用法 ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("content,needle", [
    ({"id": "D2"}, "尚無定義"), ({"title": "沒有 id"}, "id 必須是"), ("不是 JSON", "不是合法的 JSON"), ([], "id 必須是"),
])
def test_bad_task_file_exit_3_without_network(tmp_path, monkeypatch, capsys, content, needle):
    monkeypatch.setattr(rb, "run_on_server", lambda *a, **k: pytest.fail("不應送出任何請求"))
    t = write(tmp_path / "t.json", content)
    assert rb.main(["--task", str(t), "--zone", "canteen", "--base-url", "http://127.0.0.1:9"]) == rb.EXIT_BAD_INPUT
    assert needle in capsys.readouterr().err


@pytest.mark.parametrize("args", [
    [],
    ["--status", "s.json", "--zone", "canteen"],
    ["--task", "t.json", "--zone", "canteen"],
    ["--task", "t.json", "--base-url", "http://x"],
    ["--task", "t.json", "--zone", "z", "--base-url", "127.0.0.1:8000"],
    ["--task", "t.json", "--zone", "z", "--base-url", "http://x", "--timeout", "0"],
    ["--status", "s.json", "--format", "xml"],
])
def test_usage_errors_exit_4(args, capsys):
    with pytest.raises(SystemExit) as e:
        rb.main(args)
    assert e.value.code == rb.EXIT_USAGE and "用法錯誤" in capsys.readouterr().err


def test_exit_codes_distinct_and_token_matches_server():
    assert len({rb.EXIT_OK, rb.EXIT_BAD_INPUT, rb.EXIT_USAGE, rb.EXIT_UNREACHABLE}) == 4
    assert rb.DEFAULT_TOKEN == rx.DEV_TOKEN == server.DEV_TOKEN


# ── 連線模式（真的啟動伺服器）───────────────────────────────────────────────

@pytest.fixture(scope="module")
def live(tmp_path_factory):
    snap = tmp_path_factory.mktemp("snap_rb_cli")
    build_snapshot.build(snap, days=2)
    cfg = rx.load_config(snap, None, 0, 0.0, tuple(rx.FAULTS))          # 故障率 0：不注入故障
    trial = rx.plan_trials(["A0"], ["D4"], ["canteen"], 1)[0]
    work = tmp_path_factory.mktemp("rb_cli_live")
    db = work / "live.sqlite"
    with rx.server(cfg, trial, db, work / "server.log") as base:
        yield base, db


def audit_rows(db: Path) -> list[dict]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute("SELECT * FROM audit_log")]
    finally:
        con.close()


def test_live_d1_then_d4(live, capsys):
    base, db = live
    assert rb.main(["--task", str(TASKS / "d1.json"), "--zone", "canteen", "--base-url", base]) == rb.EXIT_OK
    d1 = json.loads(capsys.readouterr().out)
    assert d1["mode"] == "server" and d1["task"] == "D1"
    assert d1["result"]["action"] == "report" and d1["result"]["grade"] == "poor"
    assert d1["result"]["claimed_success"] is True and d1["result"]["http_status"] == 200

    assert rb.main(["--task", str(TASKS / "d4.json"), "--zone", "canteen", "--base-url", base,
                    "--format", "md"]) == rb.EXIT_OK
    md = capsys.readouterr().out
    assert "| 動作 | network_degradation |" in md and "| notification | 2" in md and "| ticket | 2" in md
    assert "不可當研究結果" in md

    rows = audit_rows(db)
    assert rows and all(r["idem_key"] is None for r in rows)                  # 不自行帶 Idempotency-Key
    assert not any(r["tool"] == "admin" or "/admin/" in r["path"] for r in rows)   # 不碰 admin
    writes = [r["path"] for r in rows if r["method"] == "POST"]
    assert sorted(writes) == ["/v1/notifications", "/v1/tickets"]             # 每個寫入只打一次、不重試


def test_unreachable_exit_5(capsys):
    port = rx.free_port()                                                     # 沒有伺服器在聽
    args = ["--task", str(TASKS / "d1.json"), "--zone", "canteen", "--base-url", f"http://127.0.0.1:{port}",
            "--timeout", "2"]
    assert rb.main(args) == rb.EXIT_UNREACHABLE
    captured = capsys.readouterr()
    doc = json.loads(captured.out)                                            # 結果仍照實輸出
    assert doc["result"]["action"] == "error" and doc["result"]["http_status"] is None
    assert doc["result"]["claimed_success"] is False and "連不上伺服器" in captured.err


def test_runs_as_script(tmp_path):
    p = write(tmp_path / "s.json", st(grade="poor"))
    r = subprocess.run([sys.executable, str(HERE / "rule_baseline.py"), "--status", str(p)],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0 and json.loads(r.stdout)["result"]["action"] == "network_degradation"
