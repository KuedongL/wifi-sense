# -*- coding: utf-8 -*-
"""執行：python -m pytest src/agent -q（在專案根目錄）。

驗收 experiment_preflight（草稿）：正常、未知／未定義任務、重複組合、故障率超界、
拒絕覆蓋、續跑允許（設定不同仍拒絕）、雜湊隨內容改變、manifest 含警語、CLI 結束代碼。
不執行任何回合、不呼叫 LLM。
⚠️ 合成資料只驗證程式流通，這裡的任何結果都不是研究結果。
"""

from __future__ import annotations

import dataclasses
import datetime as dt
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
import run_experiment as rx  # noqa: E402

NOW = dt.datetime(2026, 12, 14, 9, 0, tzinfo=dt.timezone.utc)


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    d = tmp_path_factory.mktemp("snap_preflight")
    build_snapshot.build(d, days=2)
    return d


def cfg(tmp_path, **kw) -> pf.PreflightConfig:
    base = dict(out_dir=tmp_path / "out", seeds=(0, 1, 2), reps=3, fault_rate=0.3)
    return pf.PreflightConfig(**{**base, **kw})


def errors_of(c) -> list[str]:
    return pf.validate(c)[0]


# ── 正常 ──────────────────────────────────────────────────────────────────────

def test_normal_config_builds_full_manifest(tmp_path, snap):
    c = cfg(tmp_path, snapshot=snap)
    assert errors_of(c) == []
    m = pf.build_manifest(c, now=NOW)
    assert m["draft"] is True and m["created_at"] == "2026-12-14T09:00:00+00:00"
    conf = m["config"]
    assert conf["agents"] == ["A0"] and conf["tasks"] == ["D1", "D4"]
    assert conf["seeds"] == [0, 1, 2] and conf["reps"] == 3 and conf["fault_rate"] == 0.3
    assert conf["zones"] == list(build_snapshot.SCENARIOS)                 # 依快照 oracle 補上
    assert set(conf["snapshot_sha256"]) == set(pf.SNAPSHOT_FILES)
    assert [r["dir"] for r in m["plan"]["runs"]] == [str(c.out_dir / f"seed{s}") for s in (0, 1, 2)]
    assert m["plan"]["total_trials"] == 3 * (1 * 2 * 4 * 3)
    assert m["git"]["commit"] and len(m["git"]["commit"]) == 40 and isinstance(m["git"]["dirty"], list)
    assert m["environment"]["python"] == sys.version.split()[0]
    assert m["environment"]["packages"]["fastapi"]
    assert m["files_sha256"]["src/agent/tasks/d1.json"] and m["files_sha256"]["src/dt-api/server.py"]
    json.dumps(m, ensure_ascii=False)                                     # 可序列化


def test_rule_baseline_and_a0_are_the_same_agent(tmp_path):
    assert errors_of(cfg(tmp_path, agents=("A0",))) == []
    assert any("代理重複" in e for e in errors_of(cfg(tmp_path, agents=("rule_baseline", "A0"))))


# ── 未知代理／任務 ────────────────────────────────────────────────────────────

def test_unknown_agent_is_rejected(tmp_path):
    errs = errors_of(cfg(tmp_path, agents=("A1",)))
    assert any("未知的代理" in e and "A1" in e for e in errs)


@pytest.mark.parametrize("task", ["D9", "d1", "x"])
def test_unknown_task_is_rejected(tmp_path, task):
    errs = errors_of(cfg(tmp_path, tasks=("D1", task)))
    assert any("未知的任務" in e and task in e for e in errs)


@pytest.mark.parametrize("task", ["D2", "D3", "D5", "D6"])
def test_undefined_tasks_are_rejected_not_invented(tmp_path, task):
    errs = errors_of(cfg(tmp_path, tasks=(task,)))
    assert len(errs) == 1 and "尚無定義" in errs[0] and task in errs[0]


# ── 重複組合 ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("field,value,word", [
    ("tasks", ("D1", "D4", "D1"), "任務重複"),
    ("seeds", (0, 1, 0), "seed 重複"),
    ("zones", ("canteen", "canteen"), "區域重複"),
    ("faults", ("5xx", "5xx"), "故障種類重複"),
])
def test_duplicate_combinations_are_rejected(tmp_path, field, value, word):
    assert any(word in e for e in errors_of(cfg(tmp_path, **{field: value})))


# ── 範圍 ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("rate", [-0.01, 1.01, float("nan"), float("inf"), True])
def test_fault_rate_out_of_range(tmp_path, rate):
    assert any("故障率" in e for e in errors_of(cfg(tmp_path, fault_rate=rate)))


@pytest.mark.parametrize("rate", [0.0, 0.5, 1.0])
def test_fault_rate_bounds_are_inclusive(tmp_path, rate):
    errs, warns = pf.validate(cfg(tmp_path, fault_rate=rate))
    assert errs == []
    assert any("故障率為 0" in w for w in warns) is (rate == 0.0)


@pytest.mark.parametrize("kw,word", [
    ({"reps": 0}, "reps"), ({"seeds": ()}, "seed"), ({"faults": ("boom",)}, "未知的故障種類"),
    ({"zones": ("dorm_a",)}, "沒有 oracle 情境真值"),
])
def test_other_invalid_settings(tmp_path, snap, kw, word):
    assert any(word in e for e in errors_of(cfg(tmp_path, snapshot=snap, **kw)))


def test_build_manifest_raises_with_all_errors(tmp_path):
    with pytest.raises(pf.PreflightError) as ei:
        pf.build_manifest(cfg(tmp_path, tasks=("D2",), fault_rate=2.0))
    assert len(ei.value.errors) == 2


# ── 覆蓋與續跑 ────────────────────────────────────────────────────────────────

def put_results(out: Path) -> None:
    rx.append_result(out / "seed0" / rx.RESULTS, {"trial_id": "A0.D1.canteen.r0", "status": "done"})


def test_existing_results_refuse_overwrite(tmp_path):
    c = cfg(tmp_path)
    put_results(c.out_dir)
    errs = errors_of(c)
    assert any("拒絕覆蓋" in e and "--resume" in e for e in errs)


def test_empty_results_file_or_empty_dir_is_fine(tmp_path):
    c = cfg(tmp_path)
    (c.out_dir / "seed0").mkdir(parents=True)
    (c.out_dir / "seed0" / rx.RESULTS).touch()
    assert errors_of(c) == []


def test_resume_is_allowed_and_warned(tmp_path):
    c = cfg(tmp_path, resume=True)
    put_results(c.out_dir)
    errs, warns = pf.validate(c)
    assert errs == [] and any("續跑模式" in w for w in warns)


def test_resume_with_same_config_keeps_old_manifest(tmp_path, snap):
    c = cfg(tmp_path, snapshot=snap)
    first = pf.write_manifest(pf.build_manifest(c, now=NOW), c.out_dir / pf.MANIFEST_NAME)
    before = first.read_bytes()
    assert any("拒絕覆蓋" in e for e in errors_of(c))                     # 有 manifest 就算已有結果
    c2 = dataclasses.replace(c, resume=True)
    second = pf.write_manifest(pf.build_manifest(c2, now=NOW), c.out_dir / pf.MANIFEST_NAME)
    assert second != first and second.name == "preflight_manifest.1.json"
    assert first.read_bytes() == before                                   # 舊 manifest 不被覆寫
    assert json.loads(second.read_text(encoding="utf-8"))["config_fingerprint"] == \
        json.loads(before)["config_fingerprint"]


def test_resume_with_different_config_is_refused(tmp_path):
    c = cfg(tmp_path)
    pf.write_manifest(pf.build_manifest(c, now=NOW), c.out_dir / pf.MANIFEST_NAME)
    changed = dataclasses.replace(c, fault_rate=0.5, resume=True)
    assert any("config_fingerprint 不符" in e for e in errors_of(changed))


def test_fingerprint_ignores_out_dir_and_resume_but_not_settings(tmp_path):
    a = cfg(tmp_path)
    assert pf.fingerprint(a) == pf.fingerprint(dataclasses.replace(a, out_dir=tmp_path / "x", resume=True))
    assert pf.fingerprint(a) == pf.fingerprint(dataclasses.replace(a, agents=("A0",)))   # 別名
    for change in ({"seeds": (0, 1)}, {"reps": 2}, {"fault_rate": 0.31}, {"tasks": ("D1",)},
                   {"faults": ("5xx",)}, {"zones": ("canteen",)}):
        assert pf.fingerprint(a) != pf.fingerprint(dataclasses.replace(a, **change)), change


# ── 雜湊 ──────────────────────────────────────────────────────────────────────

def test_hash_changes_with_content(tmp_path):
    (tmp_path / "src").mkdir()
    a, b = tmp_path / "src" / "a.json", tmp_path / "src" / "b.py"
    a.write_text('{"id": "D1"}', encoding="utf-8")
    b.write_text("x = 1\n", encoding="utf-8")
    h1 = pf.hash_files(tmp_path, ["src/a.json", "src/b.py", "src/missing.py"])
    assert h1["src/a.json"] == hashlib.sha256(b'{"id": "D1"}').hexdigest()
    assert h1["src/missing.py"] is None
    a.write_text('{"id": "D1", "version": "draft-2"}', encoding="utf-8")
    h2 = pf.hash_files(tmp_path, ["src/a.json", "src/b.py", "src/missing.py"])
    assert h2["src/a.json"] != h1["src/a.json"] and h2["src/b.py"] == h1["src/b.py"]


def test_manifest_hashes_match_real_task_files(tmp_path):
    m = pf.build_manifest(cfg(tmp_path), now=NOW)
    for t in ("d1", "d4"):
        want = hashlib.sha256((rx.TASKS_DIR / f"{t}.json").read_bytes()).hexdigest()
        assert m["files_sha256"][f"src/agent/tasks/{t}.json"] == want


def test_snapshot_hash_changes_fingerprint(tmp_path, snap):
    import shutil
    copy = tmp_path / "snap_copy"
    shutil.copytree(snap, copy)
    a = pf.fingerprint(cfg(tmp_path, snapshot=copy))
    with open(copy / "samples.csv", "a", encoding="utf-8") as f:
        f.write("\n")
    assert pf.fingerprint(cfg(tmp_path, snapshot=copy)) != a


def test_git_info_outside_repo_does_not_raise(tmp_path):
    g = pf.git_info(tmp_path)
    assert g["commit"] is None and g["error"]


# ── 警語 ──────────────────────────────────────────────────────────────────────

def test_manifest_carries_draft_and_synthetic_warning(tmp_path):
    m = pf.build_manifest(cfg(tmp_path), now=NOW)
    assert "草稿" in m["warning"] and "合成" in m["warning"] and "不可當研究結果" in m["warning"]
    assert "LLM" in m["llm"] and "不呼叫" in m["llm"]
    assert set(m["unsupported_tasks"]) == {"D2", "D3", "D5", "D6"}
    path = pf.write_manifest(m, tmp_path / "out" / pf.MANIFEST_NAME)
    assert "不可當研究結果" in path.read_text(encoding="utf-8")


# ── CLI ───────────────────────────────────────────────────────────────────────

def test_cli_success_writes_manifest(tmp_path, snap, capsys):
    out = tmp_path / "out"
    code = pf.main(["--out", str(out), "--seeds", "0,1", "--reps", "2", "--fault-rate", "0.3",
                    "--snapshot", str(snap)])
    printed = capsys.readouterr().out
    assert code == 0 and "預檢通過" in printed and "不可當研究結果" in printed
    m = json.loads((out / pf.MANIFEST_NAME).read_text(encoding="utf-8"))
    assert m["config"]["seeds"] == [0, 1] and m["plan"]["total_trials"] == 2 * (2 * 4 * 2)


@pytest.mark.parametrize("args,word", [
    (["--tasks", "D1,D3"], "尚無定義"),
    (["--fault-rate", "1.5"], "故障率"),
    (["--seeds", "0,0"], "seed 重複"),
    (["--seeds", "a,b"], "seed 必須是整數"),
    (["--agents", "llm_agent"], "未知的代理"),
])
def test_cli_failure_exits_nonzero_with_clear_message(tmp_path, capsys, args, word):
    base = {"--out": str(tmp_path / "out"), "--seeds": "0", "--reps": "1", "--fault-rate": "0.3"}
    for k, v in zip(args[::2], args[1::2]):
        base[k] = v
    argv = [x for kv in base.items() for x in kv]
    assert pf.main(argv) == 2
    err = capsys.readouterr().err
    assert err.startswith("預檢失敗") and word in err
    assert not (tmp_path / "out" / pf.MANIFEST_NAME).exists()             # 失敗時不寫 manifest


def test_cli_refuses_then_resumes(tmp_path, capsys):
    out = tmp_path / "out"
    put_results(out)
    common = ["--out", str(out), "--seeds", "0", "--reps", "1", "--fault-rate", "0.3"]
    assert pf.main(common) == 2 and "拒絕覆蓋" in capsys.readouterr().err
    assert pf.main(common + ["--resume"]) == 0 and "續跑模式" in capsys.readouterr().out


def test_script_entry_point_exit_code(tmp_path):
    """以 script 方式執行（與 run_experiment.py 一致），失敗時行程結束代碼非零。"""
    import subprocess
    r = subprocess.run([sys.executable, str(HERE / "experiment_preflight.py"), "--out", str(tmp_path / "o"),
                        "--seeds", "0", "--reps", "1", "--fault-rate", "3"],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 2 and "故障率" in r.stderr
