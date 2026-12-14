# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 formal_pipeline --config 來源記入 manifest（草稿，待組員確認），真的啟動伺服器跑 1 回合的小矩陣：
- 用 --config：manifest 多一個頂層 config_source（路徑與內容 SHA-256），config_fingerprint 與等價 CLI 相同。
- 不用 --config：manifest 沒有 config_source，欄位與原本相同。
- 續跑＋--config：設定檔內容與先前 manifest 不符就在預檢拒絕（10），不寫新 manifest、不動既有結果；相同則照常續跑。
- 舊 manifest（沒有 config_source）：續跑不失敗，只提醒；result_audit 照常判定完整。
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
import experiment_preflight as pf  # noqa: E402
import formal_pipeline as fp  # noqa: E402
import result_audit as ra  # noqa: E402


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_cfg_manifest")
    build_snapshot.build(d, days=2)
    return d


def params(out: Path, snap: Path) -> dict:
    return {"_comment": "草稿；合成數字不可當研究結果", "out": str(out), "snapshot": str(snap), "seeds": [0],
            "reps": 1, "fault_rate": 0.5, "tasks": ["D1"], "zones": ["canteen"], "no_breakdown": True}


def cli(out: Path, snap: Path, *extra) -> list[str]:
    return ["--out", str(out), "--snapshot", str(snap), "--seeds", "0", "--reps", "1", "--fault-rate", "0.5",
            "--tasks", "D1", "--zones", "canteen", "--no-breakdown", *extra]


def write_cfg(path: Path, data: dict) -> Path:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def manifests(out: Path) -> list[dict]:
    paths = sorted(out.glob("preflight_manifest*.json"), key=pf._manifest_order)
    return [json.loads(p.read_text(encoding="utf-8")) for p in paths]


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_config_hash_recorded_fingerprint_unchanged_audit_ok(tmp_path, snap, capsys):
    out_cfg, out_cli = tmp_path / "with_cfg", tmp_path / "with_cli"
    c = write_cfg(tmp_path / "c.json", params(out_cfg, snap))
    assert fp.main(["--config", str(c)]) == fp.EXIT_OK
    assert fp.main(cli(out_cli, snap)) == fp.EXIT_OK
    (m_cfg,), (m_cli,) = manifests(out_cfg), manifests(out_cli)
    src = m_cfg[fp.CONFIG_SOURCE_KEY]
    assert src == {"path": str(c), "resolved": str(c.resolve()), "sha256": hashlib.sha256(c.read_bytes()).hexdigest()}
    assert m_cfg["config_fingerprint"] == m_cli["config_fingerprint"]           # 指紋不受影響
    assert set(m_cfg) - set(m_cli) == {fp.CONFIG_SOURCE_KEY}
    capsys.readouterr()
    assert ra.main(["--out", str(out_cfg)]) == ra.EXIT_COMPLETE                 # 稽核不因新欄位誤判


def test_without_config_manifest_has_no_new_field(tmp_path, snap):
    out = tmp_path / "o"
    assert fp.main(cli(out, snap)) == fp.EXIT_OK
    (m,) = manifests(out)
    assert fp.CONFIG_SOURCE_KEY not in m
    cfg = pf.PreflightConfig(out_dir=tmp_path / "fresh", seeds=(0,), reps=1, fault_rate=0.5, agents=("rule_baseline",),
                             tasks=("D1",), faults=tuple(pf.rx.FAULTS), zones=("canteen",), snapshot=snap)
    assert set(m) == set(pf.build_manifest(cfg))                              # 欄位與預檢原本產出的相同


def test_resume_same_config_ok(tmp_path, snap):
    out = tmp_path / "o"
    c = write_cfg(tmp_path / "c.json", params(out, snap))
    assert fp.main(["--config", str(c)]) == fp.EXIT_OK
    assert fp.main(["--config", str(c), "--resume"]) == fp.EXIT_OK
    m0, m1 = manifests(out)
    assert m0[fp.CONFIG_SOURCE_KEY]["sha256"] == m1[fp.CONFIG_SOURCE_KEY]["sha256"]


@pytest.mark.parametrize("dry", [False, True])
def test_resume_config_hash_mismatch_rejected(tmp_path, snap, capsys, dry):
    out = tmp_path / "o"
    c = write_cfg(tmp_path / "c.json", params(out, snap))
    assert fp.main(["--config", str(c)]) == fp.EXIT_OK
    before = tree(out)
    old = hashlib.sha256(c.read_bytes()).hexdigest()
    # 參數完全相同、只改說明：config_fingerprint 仍相同，但設定檔內容不同，照樣拒絕
    write_cfg(c, {**params(out, snap), "_comment": "改過的說明"})
    capsys.readouterr()
    args = ["--config", str(c), "--resume"] + (["--dry-run"] if dry else [])
    assert fp.main(args) == fp.EXIT_PREFLIGHT
    err = capsys.readouterr().err
    assert "設定檔內容與先前 manifest 不符" in err and old in err and "停在「預檢」" in err
    assert tree(out) == before                                                # 沒寫新 manifest、沒動結果


def test_resume_with_config_on_old_manifest_is_compatible(tmp_path, snap, capsys):
    out = tmp_path / "o"
    assert fp.main(cli(out, snap)) == fp.EXIT_OK                              # 舊式：manifest 沒有 config_source
    c = write_cfg(tmp_path / "c.json", params(out, snap))
    capsys.readouterr()
    assert fp.main(["--config", str(c), "--resume"]) == fp.EXIT_OK
    assert "沒有記錄設定檔，無法比對設定檔雜湊" in capsys.readouterr().out
    m0, m1 = manifests(out)
    assert fp.CONFIG_SOURCE_KEY not in m0 and m1[fp.CONFIG_SOURCE_KEY]["path"] == str(c)
    assert ra.main(["--out", str(out)]) == ra.EXIT_COMPLETE


def test_resume_without_config_after_config_run_unchanged(tmp_path, snap):
    out = tmp_path / "o"
    c = write_cfg(tmp_path / "c.json", params(out, snap))
    assert fp.main(["--config", str(c)]) == fp.EXIT_OK
    assert fp.main(cli(out, snap, "--resume")) == fp.EXIT_OK                  # 沒用 --config：照原本規則續跑
    m0, m1 = manifests(out)
    assert fp.CONFIG_SOURCE_KEY in m0 and fp.CONFIG_SOURCE_KEY not in m1


def test_check_config_source_handles_odd_old_values(tmp_path):
    src = {"path": "c.json", "resolved": "/x/c.json", "sha256": "a" * 64}
    assert fp.check_config_source(tmp_path / "none", src) == ([], None)       # 沒有先前 manifest
    for old in ({}, {fp.CONFIG_SOURCE_KEY: None}, {fp.CONFIG_SOURCE_KEY: "x"}, {fp.CONFIG_SOURCE_KEY: {}}):
        d = tmp_path / f"d{len(list(tmp_path.iterdir()))}"
        d.mkdir()
        (d / pf.MANIFEST_NAME).write_text(json.dumps(old), encoding="utf-8")
        errs, note = fp.check_config_source(d, src)
        assert errs == [] and "無法比對" in note
