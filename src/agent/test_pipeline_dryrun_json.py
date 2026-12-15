# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 formal_pipeline 的 opt-in --dry-run --json（草稿，待組員確認）：
- --json 不加 --dry-run 時改走實際執行（formal_pipeline.run/1，見 test_pipeline_run_json.py）；本檔只確認它不再是用法錯誤、且呼叫的是 dry_run=False。
- --dry-run --json：stdout 只有一份嚴格 JSON 計畫摘要（plan/1：schema/draft/warning 開頭、config_source、步驟與參數），
  不產生任何檔案；數字取自 pf.plan／design_check。
- 不加 --json：dry-run 文字輸出與結束代碼不變。
- 壞輸入：預檢失敗回 10、壞設定檔與壞 seed 回 4，--json 時 stdout 仍是可解析的 JSON。
不執行回合、不啟動伺服器、不呼叫 LLM。合成數字不可當研究結果。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "dt-api"))

import build_snapshot  # noqa: E402
import experiment_preflight as pf  # noqa: E402
import formal_pipeline as fp  # noqa: E402

KEYS = ["schema", "draft", "warning", "synthetic_note", "dry_run", "ok", "exit_code", "failed_step", "errors",
        "warnings", "config_source", "effective_config", "config_sources", "plan", "steps", "design_check"]


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_dryrun_json")
    build_snapshot.build(d, days=2)
    return d


def strict(text: str) -> dict:
    return json.loads(text, parse_constant=lambda c: pytest.fail(f"非嚴格 JSON：{c}"))


def tree(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def args(out: Path, snap: Path, *extra) -> list[str]:
    return ["--out", str(out), "--snapshot", str(snap), "--seeds", "0,1", "--reps", "2", "--fault-rate", "0.3", *extra]


def run(capsys, argv) -> tuple[int, dict, str]:
    code = fp.main(argv)
    captured = capsys.readouterr()
    return code, strict(captured.out), captured.err


# ── 內容 ──────────────────────────────────────────────────────────────────────

def test_dry_run_json_content(tmp_path, snap, capsys):
    out = tmp_path / "out"
    code, doc, err = run(capsys, args(out, snap, "--dry-run", "--json"))
    assert code == fp.EXIT_OK and err == "" and list(doc) == KEYS
    assert doc["schema"] == fp.PLAN_SCHEMA and doc["draft"] is True and doc["dry_run"] is True
    assert "不可當研究結果" in doc["warning"] and doc["synthetic_note"] == "合成數字不可當研究結果"
    assert doc["ok"] is True and doc["exit_code"] == 0 and doc["failed_step"] is None and doc["errors"] == []
    assert doc["config_source"] is None and doc["config_sources"] is None and doc["design_check"] is None
    assert doc["effective_config"]["reps"] == 2 and doc["effective_config"]["seeds"] == "0,1"
    assert set(doc["effective_config"]) == set(fp.CONFIG_FIELDS)
    c = pf.resolve(pf.PreflightConfig(out_dir=out, seeds=(0, 1), reps=2, fault_rate=0.3, snapshot=snap))
    want = pf.plan(c)
    plan = doc["plan"]
    assert plan["total_trials"] == want["total_trials"] == 2 * 2 * 1 * 2 * len(c.zones)
    assert plan["runs"] == want["runs"] and plan["zones"] == list(c.zones) and plan["seeds"] == [0, 1]
    assert [s["name"] for s in doc["steps"]] == ["預檢", "執行", "稽核", "報告"]
    assert doc["steps"][0]["outputs"] == [str(out / pf.MANIFEST_NAME)]
    assert doc["steps"][3]["breakdown"] is True and doc["steps"][3]["holm"] is False


def test_dry_run_json_options(tmp_path, snap, capsys):
    out = tmp_path / "out"
    code, doc, _ = run(capsys, args(out, snap, "--dry-run", "--json", "--target-half-width", "0.2", "--holm",
                                    "--breakdown-csv"))
    assert code == 0
    assert doc["steps"][3]["holm"] is True and doc["steps"][3]["holm_applicable"] is False   # 只有一個代理
    assert doc["steps"][4]["outputs"] == [str(out / fp.BREAKDOWN_CSV)]
    c = pf.resolve(pf.PreflightConfig(out_dir=out, seeds=(0, 1), reps=2, fault_rate=0.3, snapshot=snap))
    assert doc["design_check"] == fp.design_check(c, 0.2, fp.DEFAULT_ASSUMED_RATE)


def test_dry_run_json_with_config(tmp_path, snap, capsys):
    cfg = tmp_path / "c.json"
    cfg.write_text(json.dumps({"out": str(tmp_path / "out"), "snapshot": str(snap), "seeds": [0], "reps": 1,
                               "fault_rate": 0.2}), encoding="utf-8")
    code, doc, _ = run(capsys, ["--config", str(cfg), "--reps", "3", "--dry-run", "--json"])
    assert code == 0
    assert doc["config_source"]["sha256"] == hashlib.sha256(cfg.read_bytes()).hexdigest()
    assert doc["config_source"]["path"] == str(cfg)
    assert doc["config_sources"]["reps"] == "CLI" and doc["config_sources"]["fault_rate"] == "設定檔"
    assert doc["config_sources"]["agents"] == "預設" and doc["effective_config"]["reps"] == 3
    assert doc["plan"]["reps"] == 3 and doc["plan"]["seeds"] == [0]


# ── 無副作用 ──────────────────────────────────────────────────────────────────

def test_dry_run_json_writes_nothing(tmp_path, snap, capsys):
    work = tmp_path / "work"
    work.mkdir()
    before_snap = tree(snap)
    code, _, _ = run(capsys, args(work / "out", snap, "--dry-run", "--json", "--breakdown-csv"))
    assert code == 0 and tree(work) == [] and tree(snap) == before_snap


def test_script_dry_run_json_cwd_untouched(tmp_path, snap):
    r = subprocess.run([sys.executable, str(HERE / "formal_pipeline.py"), *args(tmp_path / "out", snap),
                        "--dry-run", "--json"], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8",
                       timeout=120)
    assert r.returncode == 0 and strict(r.stdout)["ok"] is True and r.stderr == ""
    assert tree(tmp_path) == []


# ── --json 沒有 --dry-run：改走實際執行（2026-12-15 起；原本是用法錯誤）──────────────

def _fake_pipeline(calls):
    def fake(cfg, **kw):
        calls.append(kw)
        return fp.PipelineResult(fp.EXIT_OK, None, [], {})
    return fake


@pytest.mark.parametrize("extra", [["--json"], ["--js"]])
def test_json_without_dry_run_runs_pipeline(tmp_path, snap, capsys, monkeypatch, extra):
    calls = []
    monkeypatch.setattr(fp, "pipeline", _fake_pipeline(calls))
    assert fp.main(args(tmp_path / "out", snap, *extra)) == fp.EXIT_OK
    doc = strict(capsys.readouterr().out)
    assert calls and calls[0]["dry_run"] is False
    assert doc["schema"] == fp.RUN_SCHEMA and doc["dry_run"] is False


def test_json_without_dry_run_via_config(tmp_path, snap, capsys, monkeypatch):
    calls = []
    monkeypatch.setattr(fp, "pipeline", _fake_pipeline(calls))
    cfg = tmp_path / "c.json"
    cfg.write_text(json.dumps({"out": str(tmp_path / "out"), "snapshot": str(snap), "seeds": [0], "reps": 1,
                               "fault_rate": 0.2}), encoding="utf-8")
    assert fp.main(["--config", str(cfg), "--json"]) == 0
    doc = strict(capsys.readouterr().out)
    assert calls[0]["dry_run"] is False and doc["config_source"]["path"] == str(cfg)


def test_json_in_config_file_is_unknown_field(tmp_path, snap, capsys):
    cfg = tmp_path / "c.json"
    cfg.write_text(json.dumps({"out": "o", "snapshot": str(snap), "seeds": [0], "reps": 1, "fault_rate": 0.2,
                               "json": True}), encoding="utf-8")
    assert fp.main(["--config", str(cfg), "--dry-run"]) == fp.EXIT_USAGE
    assert "--json 請在命令列給" in capsys.readouterr().err


# ── 預設不變 ──────────────────────────────────────────────────────────────────

def test_default_dry_run_text_unchanged(tmp_path, snap, capsys):
    assert fp.main(args(tmp_path / "out", snap, "--dry-run")) == fp.EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith("[1/4 預檢]") and "--dry-run：只印計畫，沒有產生任何檔案。" in out
    assert out.rstrip().endswith(f"完成。⚠️ {fp.WARNING}") and "{" not in out
    assert not (tmp_path / "out").exists()


# ── 壞輸入 ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("extra,needle", [
    (["--fault-rate", "3"], "故障率"),
    (["--agents", "llm"], "預留給 LLM"),
    (["--agents", "llm_agent"], "未知的代理"),
    (["--tasks", "D1,D3"], "尚無定義"),
])
def test_preflight_failure_exit_10(tmp_path, snap, capsys, extra, needle):
    argv = args(tmp_path / "out", snap, "--dry-run") + extra
    assert fp.main(argv) == fp.EXIT_PREFLIGHT
    plain = capsys.readouterr()
    code, doc, err = run(capsys, argv + ["--json"])
    assert code == fp.EXIT_PREFLIGHT and err == plain.err                    # stderr 與不加 --json 相同
    assert doc["ok"] is False and doc["exit_code"] == 10 and doc["failed_step"] == "預檢"
    assert any(needle in e for e in doc["errors"]) and doc["plan"] is None and doc["steps"] == []
    assert not (tmp_path / "out").exists()


def test_missing_snapshot_exit_10(tmp_path, capsys):
    code, doc, _ = run(capsys, args(tmp_path / "out", tmp_path / "nosnap", "--dry-run", "--json"))
    assert code == 10 and any("快照目錄不完整" in e for e in doc["errors"])


@pytest.mark.parametrize("content", ["{壞", json.dumps({"bogus": 1}), json.dumps([1])])
def test_bad_config_exit_4_with_json(tmp_path, capsys, content):
    cfg = tmp_path / "c.json"
    cfg.write_text(content, encoding="utf-8")
    code, doc, err = run(capsys, ["--config", str(cfg), "--dry-run", "--json"])
    assert code == fp.EXIT_USAGE and doc["exit_code"] == 4 and doc["error"].startswith("設定檔錯誤")
    assert "設定檔錯誤" in err and tree(tmp_path) == ["c.json"]


def test_bad_seeds_exit_4_with_json(tmp_path, snap, capsys):
    argv = ["--out", str(tmp_path / "o"), "--snapshot", str(snap), "--seeds", "x", "--reps", "1",
            "--fault-rate", "0.3", "--dry-run", "--json"]
    with pytest.raises(SystemExit) as e:
        fp.main(argv)
    doc = strict(capsys.readouterr().out)
    assert e.value.code == 4 and "--seeds" in doc["error"]
