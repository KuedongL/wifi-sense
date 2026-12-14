# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 rule_baseline 獨立 CLI 的 opt-in --json（草稿，待組員確認）：
- 不給 --json：--format json／md 輸出、--out 與結束代碼 0/3/4/5 都不變。
- --json：stdout 只有一份嚴格 JSON 摘要（rule_baseline.summary/1），數字直接取自既有結果；
  --out 寫入同一份摘要、仍不覆寫；--json 與 --format md 併用是用法錯誤（4）。
- 壞輸入回 3、用法錯誤回 4、連不上回 5，--json 時 stdout 都另給可解析的 JSON（含 error），stderr 照舊。
- 摘要刻意不附「可否重試」欄位；連線模式只帶 Authorization、不帶 Idempotency-Key。
⚠️ 合成資料只驗證程式流通，任何數字都不可當研究結果。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import rule_baseline as rb  # noqa: E402
import run_experiment as rx  # noqa: E402
from test_rule_baseline_cli import TASKS, audit_rows, live, st, write  # noqa: E402,F401  （共用 fixture）

KEYS = ["schema", "draft", "warning", "synthetic_note", "exit_code", "error", "mode", "task", "zone",
        "source", "decision", "writes", "unreachable"]


def strict(text: str) -> dict:
    return json.loads(text, parse_constant=lambda c: pytest.fail(f"非嚴格 JSON：{c}"))


def run(capsys, argv) -> tuple[int, dict, str]:
    code = rb.main(argv)
    captured = capsys.readouterr()
    return code, strict(captured.out), captured.err


# ── 離線 ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("status", [st(), st(grade="poor"), st(anchor_flag=True),
                                    st(qoi_ok=False, qoi_reason=["n<5"]), st(as_of=None), st(margin=None)])
def test_offline_summary_matches_decide(tmp_path, capsys, status):
    p = write(tmp_path / "s.json", status)
    code, doc, err = run(capsys, ["--status", str(p), "--json"])
    want = rb.decide(status)
    assert code == rb.EXIT_OK and list(doc) == KEYS and doc["schema"] == rb.JSON_SCHEMA
    assert doc["draft"] is True and "不可當研究結果" in doc["warning"] and doc["synthetic_note"] == "合成數字不可當研究結果"
    assert doc["exit_code"] == 0 and doc["error"] is None and doc["mode"] == "offline" and doc["source"] == str(p)
    d = doc["decision"]
    assert (d["action"], d["grade"], d["reason"], d["suspected_cause"]) == \
        (want["action"], want["grade"], want.get("reason"), want.get("suspected_cause"))
    ref = want.get("evidence_ref") or {}
    assert d["as_of"] == ref.get("as_of") and doc["zone"] == ref.get("zone")
    assert doc["writes"] == [] and doc["unreachable"] is False
    assert "retry" not in json.dumps(doc) and "不可當研究結果" in err                # 不附可否重試；stderr 警語照舊


def test_default_outputs_unchanged(tmp_path, capsys):
    p = write(tmp_path / "s.json", st(grade="poor"))
    assert rb.main(["--status", str(p)]) == rb.EXIT_OK
    full = strict(capsys.readouterr().out)
    assert "schema" not in full and full["result"] == rb.decide(st(grade="poor"))      # 預設仍是完整結果
    assert rb.main(["--status", str(p), "--format", "json"]) == rb.EXIT_OK
    assert strict(capsys.readouterr().out) == full
    assert rb.main(["--status", str(p), "--format", "md"]) == rb.EXIT_OK
    assert capsys.readouterr().out.startswith("# 固定規則對照組 A0 決策結果（草稿）")


def test_json_with_format_json_is_summary(tmp_path, capsys):
    p = write(tmp_path / "s.json", st())
    code, doc, _ = run(capsys, ["--status", str(p), "--json", "--format", "json"])
    assert code == 0 and doc["schema"] == rb.JSON_SCHEMA


def test_json_with_format_md_is_usage_error(tmp_path, capsys):
    p = write(tmp_path / "s.json", st())
    with pytest.raises(SystemExit) as e:
        rb.main(["--status", str(p), "--json", "--format", "md"])
    captured = capsys.readouterr()
    doc = strict(captured.out)
    assert e.value.code == rb.EXIT_USAGE and doc["exit_code"] == 4 and "--format md" in doc["error"]
    assert "用法錯誤" in captured.err


# ── --out ─────────────────────────────────────────────────────────────────────

def test_json_out_writes_same_summary_then_refuses(tmp_path, capsys):
    p = write(tmp_path / "s.json", st(grade="poor"))
    out = tmp_path / "sub" / "a0.json"
    code, doc, _ = run(capsys, ["--status", str(p), "--json", "--out", str(out)])
    assert code == 0 and strict(out.read_text(encoding="utf-8")) == doc           # 與 stdout 同一份
    first = out.read_bytes()
    code, doc, err = run(capsys, ["--status", str(p), "--json", "--out", str(out)])
    assert code == rb.EXIT_BAD_INPUT and doc["exit_code"] == 3 and "不覆寫" in doc["error"]
    assert doc["decision"] is None and "已存在，不覆寫" in err and out.read_bytes() == first


def test_json_out_checked_before_any_request(tmp_path, monkeypatch, capsys):
    out = write(tmp_path / "exists.json", "舊")
    monkeypatch.setattr(rb, "run_on_server", lambda *a, **k: pytest.fail("不應送出任何請求"))
    code, doc, _ = run(capsys, ["--task", str(TASKS / "d4.json"), "--zone", "canteen",
                                "--base-url", "http://127.0.0.1:9", "--out", str(out), "--json"])
    assert code == rb.EXIT_BAD_INPUT and doc["exit_code"] == 3 and out.read_text(encoding="utf-8") == "舊"


# ── 壞輸入、用法錯誤 ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("content,needle", [
    ("{壞", "不是合法的 JSON"), (json.dumps(st(grade="excellent")), "grade 不在"), ("[1, 2]", "不是 JSON 物件"),
    (None, "找不到"),
])
def test_bad_status_exit_3_with_error_json(tmp_path, capsys, content, needle):
    p = tmp_path / "s.json" if content is None else write(tmp_path / "s.json", content)
    assert rb.main(["--status", str(p)]) == rb.EXIT_BAD_INPUT
    plain = capsys.readouterr()
    code, doc, err = run(capsys, ["--status", str(p), "--json", "--out", str(tmp_path / "o.json")])
    assert code == rb.EXIT_BAD_INPUT and plain.out == "" and err == plain.err       # stderr 與不加 --json 相同
    assert list(doc) == KEYS and doc["exit_code"] == 3 and needle in doc["error"] and doc["decision"] is None
    assert not (tmp_path / "o.json").exists()                                     # 不產出半成品檔


@pytest.mark.parametrize("content", [{"id": "D2"}, "不是 JSON"])
def test_bad_task_exit_3_without_network(tmp_path, monkeypatch, capsys, content):
    monkeypatch.setattr(rb, "run_on_server", lambda *a, **k: pytest.fail("不應送出任何請求"))
    t = write(tmp_path / "t.json", content)
    code, doc, _ = run(capsys, ["--task", str(t), "--zone", "canteen", "--base-url", "http://127.0.0.1:9", "--json"])
    assert code == rb.EXIT_BAD_INPUT and doc["exit_code"] == 3 and doc["error"].startswith("壞輸入")


@pytest.mark.parametrize("args", [
    ["--json"], ["--js"], ["--status", "s.json", "--zone", "canteen", "--json"],
    ["--task", "t.json", "--zone", "z", "--base-url", "127.0.0.1:8000", "--json"],
    ["--status", "s.json", "--format", "xml", "--json"],
])
def test_usage_errors_exit_4_with_error_json(args, capsys):
    with pytest.raises(SystemExit) as e:
        rb.main(args)
    captured = capsys.readouterr()
    doc = strict(captured.out)
    assert e.value.code == rb.EXIT_USAGE and doc["exit_code"] == 4 and doc["error"].startswith("用法錯誤")
    assert "用法錯誤" in captured.err


def test_usage_error_without_json_has_empty_stdout(capsys):
    with pytest.raises(SystemExit):
        rb.main(["--status", "s.json", "--zone", "z"])
    assert capsys.readouterr().out == ""


# ── 連線模式 ──────────────────────────────────────────────────────────────────

def test_live_d1_d4_summary(live, capsys):
    base, db = live
    before = len(audit_rows(db))
    code, d1, _ = run(capsys, ["--task", str(TASKS / "d1.json"), "--zone", "canteen", "--base-url", base, "--json"])
    assert code == 0 and d1["mode"] == "server" and d1["task"] == "D1" and d1["source"] == base
    assert d1["zone"] == "canteen" and d1["decision"]["http_status"] == 200 and d1["decision"]["claimed_success"] is True
    code, d4, _ = run(capsys, ["--task", str(TASKS / "d4.json"), "--zone", "canteen", "--base-url", base, "--json"])
    assert code == 0 and d4["task"] == "D4" and d4["decision"]["action"] == "network_degradation"
    assert sorted(w["kind"] for w in d4["writes"]) == ["notification", "ticket"]
    assert all(set(w) == {"kind", "http_status", "ok"} for w in d4["writes"])
    rows = audit_rows(db)[before:]
    assert rows and all(r["idem_key"] is None for r in rows)                      # 不自動帶 Idempotency-Key


def test_unreachable_exit_5_summary(tmp_path, capsys):
    out = tmp_path / "u.json"
    args = ["--task", str(TASKS / "d1.json"), "--zone", "canteen", "--base-url", f"http://127.0.0.1:{rx.free_port()}",
            "--timeout", "2", "--json", "--out", str(out)]
    code, doc, err = run(capsys, args)
    assert code == rb.EXIT_UNREACHABLE and doc["exit_code"] == 5 and doc["unreachable"] is True
    assert doc["decision"]["action"] == "error" and doc["decision"]["http_status"] is None
    assert "連不上伺服器" in err and "retry" not in json.dumps(doc)
    assert strict(out.read_text(encoding="utf-8")) == doc                         # --out 也是同一份


def test_runs_as_script(tmp_path):
    p = write(tmp_path / "s.json", st(grade="poor"))
    r = subprocess.run([sys.executable, str(HERE / "rule_baseline.py"), "--status", str(p), "--json"],
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0 and strict(r.stdout)["decision"]["action"] == "network_degradation"
