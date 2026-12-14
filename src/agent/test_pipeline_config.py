# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 formal_pipeline opt-in --config（草稿，待組員確認）：
- 不給 --config：解析結果與呼叫 pipeline 的參數和原本完全相同、dry-run 不多印設定來源。
- 設定檔欄位只對應既有 CLI 參數；等價的設定檔與 CLI 會讓 pipeline 收到完全相同的參數。
- 優先序 CLI > 設定檔 > 預設；--dry-run 印出最終生效設定與來源。
- 未知欄位、型別錯誤、壞 JSON、找不到檔：回 4、不呼叫 pipeline、不產生任何檔案。
⚠️ 合成資料只驗證程式流通，任何數字都不可當研究結果。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "dt-api"))

import build_snapshot  # noqa: E402
import formal_pipeline as fp  # noqa: E402

EXAMPLE = HERE / "configs" / "formal_example.json"


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_pipeline_config")
    build_snapshot.build(d, days=2)
    return d


def files(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*")) if root.exists() else []


def write_cfg(path: Path, data) -> Path:
    path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def calls(monkeypatch):
    """攔下 pipeline 呼叫，只記錄參數，不執行任何步驟。"""
    got = []

    def fake(cfg, **kw):
        got.append((cfg, kw))
        return fp.PipelineResult(fp.EXIT_OK, None, [], {})
    monkeypatch.setattr(fp, "pipeline", fake)
    return got


def cli_args(out: Path, snap: Path, *extra) -> list[str]:
    return ["--out", str(out), "--snapshot", str(snap), "--seeds", "0,1", "--reps", "2", "--fault-rate", "0.5",
            "--tasks", "D1", "--zones", "canteen", *extra]


def cfg_dict(out: Path, snap: Path, **over) -> dict:
    d = {"out": str(out), "snapshot": str(snap), "seeds": [0, 1], "reps": 2, "fault_rate": 0.5,
         "tasks": ["D1"], "zones": ["canteen"]}
    return {**d, **over}


# ── 欄位只對應既有參數、範例檔 ─────────────────────────────────────────────────

def test_fields_are_exactly_existing_cli_params():
    dests = {a.dest for a in fp._build_parser()._actions} - {"help", "dry_run", "config", "json"}   # json：同 dry_run，是執行方式
    assert set(fp.CONFIG_FIELDS) == dests


def test_example_file_is_valid_and_marked_draft():
    raw = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    assert set(raw) == set(fp.CONFIG_FIELDS) | {fp.COMMENT_KEY}
    comment = "".join(raw[fp.COMMENT_KEY])
    assert "草稿" in comment and "不可當研究結果" in comment
    loaded = fp.load_config_file(EXAMPLE)
    assert loaded["seeds"] == "0,1" and loaded["reps"] == 3 and loaded["zones"] is None


# ── 預設不變、等價 ─────────────────────────────────────────────────────────────

def test_without_config_unchanged(tmp_path, snap, calls, capsys):
    assert fp.main(cli_args(tmp_path / "o", snap, "--dry-run")) == fp.EXIT_OK
    cfg, kw = calls[0]
    assert cfg.seeds == (0, 1) and cfg.reps == 2 and cfg.agents == ("rule_baseline",)
    assert kw == {"dry_run": True, "breakdown": True, "target_half_width": None,
                  "assumed_rate": fp.DEFAULT_ASSUMED_RATE, "breakdown_csv": False, "holm": False}
    assert "最終生效設定" not in capsys.readouterr().out


def test_without_config_required_args_still_required(capsys):
    with pytest.raises(SystemExit) as e:
        fp.main(["--reps", "1"])
    assert e.value.code == fp.EXIT_USAGE and "the following arguments are required" in capsys.readouterr().err


def test_config_equivalent_to_cli(tmp_path, snap, calls):
    out = tmp_path / "o"
    extra = ("--holm", "--breakdown-csv", "--target-half-width", "0.2", "--assumed-rate", "0.7")
    assert fp.main(cli_args(out, snap, *extra)) == fp.EXIT_OK
    c = write_cfg(tmp_path / "c.json", cfg_dict(out, snap, holm=True, breakdown_csv=True,
                                                 target_half_width=0.2, assumed_rate=0.7))
    assert fp.main(["--config", str(c)]) == fp.EXIT_OK
    (cfg_cli, kw_cli), (cfg_file, kw_file) = calls
    src = kw_file.pop("config_source")                       # 用 --config 時多帶設定檔來源，其餘完全相同
    assert cfg_cli == cfg_file and kw_cli == kw_file and "config_source" not in kw_cli
    assert src["path"] == str(c) and len(src["sha256"]) == 64


# ── 優先序與 dry-run 來源 ─────────────────────────────────────────────────────

def test_cli_overrides_config(tmp_path, snap, calls, capsys):
    c = write_cfg(tmp_path / "c.json", cfg_dict(tmp_path / "o", snap, reps=9, tasks="D1,D4", holm=False))
    assert fp.main(["--config", str(c), "--reps", "3", "--tasks", "D4", "--holm", "--dry-run"]) == fp.EXIT_OK
    cfg, kw = calls[0]
    assert cfg.reps == 3 and cfg.tasks == ("D4",) and kw["holm"] is True
    assert cfg.seeds == (0, 1) and cfg.zones == ("canteen",)          # 沒在 CLI 給的取自設定檔
    out = capsys.readouterr().out
    assert "reps = 3（來源：CLI）" in out and "tasks = D4（來源：CLI）" in out and "holm = True（來源：CLI）" in out
    assert "seeds = 0,1（來源：設定檔）" in out
    assert "agents = rule_baseline（來源：預設）" in out and "assumed_rate = 0.5（來源：預設）" in out
    assert "不可當研究結果" in out


def test_config_conflict_holm_no_breakdown_is_usage_error(tmp_path, snap, calls, capsys):
    c = write_cfg(tmp_path / "c.json", cfg_dict(tmp_path / "o", snap, holm=True, no_breakdown=True))
    with pytest.raises(SystemExit) as e:
        fp.main(["--config", str(c)])
    assert e.value.code == fp.EXIT_USAGE and calls == []


def test_missing_required_in_both(tmp_path, calls, capsys):
    c = write_cfg(tmp_path / "c.json", {"reps": 1})
    with pytest.raises(SystemExit) as e:
        fp.main(["--config", str(c), "--fault-rate", "0.1"])
    err = capsys.readouterr().err
    assert e.value.code == fp.EXIT_USAGE and "--out, --snapshot, --seeds" in err and calls == []


def test_real_dry_run_with_config_writes_nothing(tmp_path, snap, capsys):
    out = tmp_path / "out"
    c = write_cfg(tmp_path / "c.json", cfg_dict(out, snap, reps=1))
    before = files(tmp_path)
    assert fp.main(["--config", str(c), "--dry-run"]) == fp.EXIT_OK
    printed = capsys.readouterr().out
    assert "最終生效設定" in printed and "共 2 回合" in printed and "沒有產生任何檔案" in printed
    assert not out.exists() and files(tmp_path) == before


# ── 壞輸入：回 4、無副作用 ─────────────────────────────────────────────────────

@pytest.mark.parametrize("content,needle", [
    ("{壞", "不是合法的 JSON"),
    ("[1, 2]", "最外層必須是 JSON 物件"),
    ({"reps": 1, "repz": 2}, "未知欄位：repz"),
    ({"dry_run": True}, "--dry-run 請在命令列給"),
    ({"fault-rate": 0.3}, "未知欄位：fault-rate"),
    ({"reps": "3"}, "欄位 reps 型別錯誤"),
    ({"reps": True}, "欄位 reps 型別錯誤"),
    ({"reps": 1.5}, "欄位 reps 型別錯誤"),
    ({"seeds": ["0"]}, "欄位 seeds 型別錯誤"),
    ({"seeds": []}, "欄位 seeds 型別錯誤"),
    ({"fault_rate": "0.3"}, "欄位 fault_rate 型別錯誤"),
    ({"holm": "yes"}, "欄位 holm 型別錯誤"),
    ({"out": ""}, "欄位 out 型別錯誤"),
    ({"out": None}, "欄位 out 型別錯誤"),
    ({"_comment": 3}, "_comment 必須是字串或字串陣列"),
])
def test_bad_config_exit_4_no_side_effects(tmp_path, calls, capsys, content, needle):
    c = write_cfg(tmp_path / "c.json", content)
    before = files(tmp_path)
    assert fp.main(["--config", str(c), "--dry-run"]) == fp.EXIT_USAGE
    err = capsys.readouterr().err
    assert needle in err and "未產生任何檔案" in err
    assert calls == [] and files(tmp_path) == before


def test_all_errors_listed_together(tmp_path, calls, capsys):
    c = write_cfg(tmp_path / "c.json", {"bogus": 1, "reps": "x", "holm": 1})
    assert fp.main(["--config", str(c)]) == fp.EXIT_USAGE
    err = capsys.readouterr().err
    assert "未知欄位：bogus" in err and "欄位 reps" in err and "欄位 holm" in err


def test_missing_config_file(tmp_path, calls, capsys):
    assert fp.main(["--config", str(tmp_path / "none.json")]) == fp.EXIT_USAGE
    assert "找不到設定檔" in capsys.readouterr().err and calls == []
