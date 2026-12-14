# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 experiment_preflight CLI 的 opt-in --json（草稿，待組員確認）：
- 不給 --json：文字輸出、manifest 寫入（不覆寫）、結束代碼 0/2 都不變。
- --json：stdout 只有一份嚴格 JSON（通過與否、errors、warnings、manifest 路徑、設定指紋、總回合、各 seed 計畫、設定、草稿警語）；
  manifest 照常寫入，檔案副作用與不加 --json 相同。
- 預檢失敗、seed 非整數、argparse 用法錯誤：結束代碼照舊 2，stderr 照舊；--json 時 stdout 另給一份錯誤 JSON，不寫 manifest。
⚠️ 合成資料只驗證程式流通，合成數字不可當研究結果。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import experiment_preflight as pf  # noqa: E402
from test_experiment_preflight import put_results, snap  # noqa: E402,F401  （共用 fixture）

KEYS = ["schema", "draft", "warning", "synthetic_note", "ok", "exit_code", "errors", "warnings",
        "manifest_path", "config_fingerprint", "total_trials", "runs", "config"]


def argv(out: Path, *extra) -> list[str]:
    return ["--out", str(out), "--seeds", "0,1", "--reps", "2", "--fault-rate", "0.3", *extra]


def strict(text: str) -> dict:
    return json.loads(text, parse_constant=lambda c: pytest.fail(f"非嚴格 JSON：{c}"))


def tree(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def test_json_success_content(tmp_path, snap, capsys):
    out = tmp_path / "out"
    assert pf.main(argv(out, "--snapshot", str(snap), "--json")) == 0
    captured = capsys.readouterr()
    doc = strict(captured.out)                                               # stdout 只有一份 JSON
    assert list(doc) == KEYS and captured.err == ""
    assert doc["schema"] == pf.JSON_SCHEMA and doc["draft"] is True and doc["ok"] is True and doc["exit_code"] == 0
    assert "不可當研究結果" in doc["warning"] and doc["synthetic_note"] == "合成數字不可當研究結果"
    assert doc["errors"] == []
    m = json.loads((out / pf.MANIFEST_NAME).read_text(encoding="utf-8"))   # 數字直接取自 manifest
    assert doc["manifest_path"] == str(out / pf.MANIFEST_NAME)
    assert doc["config_fingerprint"] == m["config_fingerprint"]
    assert doc["total_trials"] == m["plan"]["total_trials"] == 2 * (2 * 4 * 2)
    assert doc["runs"] == m["plan"]["runs"] and doc["config"] == m["config"] and doc["warnings"] == m["warnings"]


def test_json_same_side_effects_as_text(tmp_path, snap, capsys):
    a, b = tmp_path / "a", tmp_path / "b"
    assert pf.main(argv(a, "--snapshot", str(snap))) == 0
    assert pf.main(argv(b, "--snapshot", str(snap), "--json")) == 0
    capsys.readouterr()
    assert tree(a) == tree(b) == [pf.MANIFEST_NAME]
    ma, mb = (json.loads((d / pf.MANIFEST_NAME).read_text(encoding="utf-8")) for d in (a, b))
    for m in (ma, mb):
        m.pop("created_at"); m["config"].pop("out_dir")
        for r in m["plan"]["runs"]:
            r.pop("dir")
    assert ma == mb                                                          # --json 不改 manifest 內容


def test_default_text_unchanged(tmp_path, snap, capsys):
    assert pf.main(argv(tmp_path / "out", "--snapshot", str(snap))) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[-2] == f"預檢通過；manifest：{tmp_path / 'out' / pf.MANIFEST_NAME}"
    assert lines[-1] == f"⚠️ {pf.WARNING}" and all(x.startswith("注意：") for x in lines[:-2])
    assert not any(x.startswith("{") for x in lines)


def test_json_never_overwrites_manifest(tmp_path, capsys):
    out = tmp_path / "out"
    put_results(out)
    (out / pf.MANIFEST_NAME).write_text("舊的", encoding="utf-8")
    assert pf.main(argv(out, "--resume", "--json")) == 0
    doc = strict(capsys.readouterr().out)
    assert doc["manifest_path"] == str(out / "preflight_manifest.1.json")   # 改寫到 .1.json
    assert (out / pf.MANIFEST_NAME).read_text(encoding="utf-8") == "舊的"    # 舊檔不動


def test_json_resume_writes_numbered_manifest(tmp_path, capsys):
    out = tmp_path / "out"
    put_results(out)
    common = ["--out", str(out), "--seeds", "0", "--reps", "1", "--fault-rate", "0.3"]
    assert pf.main(common + ["--resume"]) == 0
    first = (out / pf.MANIFEST_NAME).read_bytes()
    capsys.readouterr()
    assert pf.main(common + ["--resume", "--json"]) == 0
    doc = strict(capsys.readouterr().out)
    assert doc["ok"] and doc["manifest_path"] == str(out / "preflight_manifest.1.json")   # 沿用不覆寫規則
    assert (out / pf.MANIFEST_NAME).read_bytes() == first
    assert any("續跑模式" in w for w in doc["warnings"])


@pytest.mark.parametrize("args,word", [
    (["--tasks", "D1,D3"], "尚無定義"),
    (["--fault-rate", "1.5"], "故障率"),
    (["--seeds", "0,0"], "seed 重複"),
    (["--seeds", "a,b"], "seed 必須是整數"),
    (["--agents", "llm_agent"], "未知的代理"),
])
def test_json_failure(tmp_path, capsys, args, word):
    base = {"--out": str(tmp_path / "out"), "--seeds": "0", "--reps": "1", "--fault-rate": "0.3"}
    base.update(zip(args[::2], args[1::2]))
    flat = [x for kv in base.items() for x in kv]
    assert pf.main(flat) == 2                                                # 不加 --json：照舊
    plain = capsys.readouterr()
    assert plain.out == "" and plain.err.startswith("預檢失敗") and word in plain.err
    assert pf.main(flat + ["--json"]) == 2
    captured = capsys.readouterr()
    assert captured.err == plain.err                                         # stderr 保留、內容相同
    doc = strict(captured.out)
    assert list(doc) == KEYS and doc["ok"] is False and doc["exit_code"] == 2
    assert any(word in e for e in doc["errors"]) and doc["manifest_path"] is None and doc["config"] is None
    assert not (tmp_path / "out").exists()                                   # 失敗時不寫任何檔


@pytest.mark.parametrize("args", [["--seeds", "0", "--json"], ["--seeds", "0", "--js"],
                                  ["--json", "--out", "x", "--seeds", "0", "--reps", "q", "--fault-rate", "0.3"]])
def test_json_argparse_error(tmp_path, capsys, args):
    with pytest.raises(SystemExit) as e:
        pf.main(args)
    captured = capsys.readouterr()
    assert e.value.code == 2 and "error:" in captured.err                   # argparse 預設行為不變
    doc = strict(captured.out)
    assert doc["ok"] is False and doc["exit_code"] == 2 and doc["errors"][0].startswith("用法錯誤")


def test_argparse_error_without_json_prints_nothing_to_stdout(capsys):
    with pytest.raises(SystemExit) as e:
        pf.main(["--seeds", "0"])
    captured = capsys.readouterr()
    assert e.value.code == 2 and captured.out == "" and "required" in captured.err


def test_wants_json_prefix_rules():
    assert pf._wants_json(["--json"]) and pf._wants_json(["--js"]) and pf._wants_json(["--j"])
    assert not pf._wants_json(["--jsonx"]) and not pf._wants_json(["--out", "json"]) and not pf._wants_json([])


def test_script_json(tmp_path):
    r = subprocess.run([sys.executable, str(HERE / "experiment_preflight.py"), *argv(tmp_path / "o"), "--json"],
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0 and strict(r.stdout)["ok"] is True and r.stderr == ""
    r = subprocess.run([sys.executable, str(HERE / "experiment_preflight.py"), "--out", str(tmp_path / "p"),
                        "--seeds", "0", "--reps", "1", "--fault-rate", "3", "--json"],
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 2 and "故障率" in r.stderr and strict(r.stdout)["exit_code"] == 2
