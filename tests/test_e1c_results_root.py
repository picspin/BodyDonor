"""e1c-freeze task4（用户决定 5）：正式运行用新空目录。

run_nnunet_stage2b --results-root：子进程 nnUNet_results 指向新根，输出目录 =
<root>/Dataset501_BodyDonorDistill/<trainer>__nnUNetPlans__3d_lowres。
e1c U2：--results-root 必传，缺即拒绝（点名参数与旧目录），不再静默回落旧目录。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))


def _stage2b():
    spec = importlib.util.spec_from_file_location(
        "run_nnunet_stage2b_rr", ROOT / "scripts" / "run_nnunet_stage2b.py"
    )
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


OLD = str(Path.home() / "data/BodyDonor/nnUNet_results")


def _patch_launch(m, monkeypatch, seen: dict) -> None:
    monkeypatch.setattr(m, "require_lock", lambda: seen.setdefault("lock", True))
    monkeypatch.setattr(
        m,
        "subprocess_run",
        lambda cmd, p, env_extra=None: seen.update(cmd=cmd, env=env_extra) or {"exit_code": 0},
    )
    monkeypatch.setattr(m, "write_measure", lambda name, rec: seen.update(rec=rec))


@pytest.mark.parametrize("sub", ["train", "short-train"])
def test_missing_results_root_rejected(monkeypatch, capsys, sub: str) -> None:
    m = _stage2b()
    seen: dict = {}
    _patch_launch(m, monkeypatch, seen)
    monkeypatch.setattr(sys, "argv", ["x", sub, "--arm", "u", "--seed", "12345"])
    with pytest.raises(SystemExit) as ei:
        m.main()
    msg = str(ei.value.code)
    assert "--results-root" in msg and OLD in msg
    assert "lock" not in seen and "cmd" not in seen


def test_arm_output_dir_no_silent_fallback() -> None:
    m = _stage2b()
    with pytest.raises(ValueError, match="--results-root") as ei:
        m.arm_output_dir("nnUNetTrainer_BDWeighted")
    assert OLD in str(ei.value)


def test_short_train_with_results_root_passes(tmp_path: Path, monkeypatch) -> None:
    m = _stage2b()
    seen: dict = {}
    _patch_launch(m, monkeypatch, seen)
    args = argparse.Namespace(
        weight_manifest=ROOT / "eval/e1c_u_weight_manifest.json",
        arm="u",
        seed=12345,
        results_root=tmp_path,
    )
    assert m.cmd_short_train(args) == 0
    assert seen["env"]["nnUNet_results"] == str(tmp_path)
    assert seen["rec"]["output_dir"].startswith(str(tmp_path))
    # 全训修复：期望根走专用通道，trainer 侧据此断言（不靠可被导入副作用改写的 nnUNet_results）
    assert seen["env"]["BD_E1C_EXPECTED_RESULTS_ROOT"] == str(tmp_path)


def test_results_root_overrides_output_dir_and_env(tmp_path: Path, monkeypatch) -> None:
    m = _stage2b()
    w = ROOT / "eval/e1b_weight_manifest_v2.json"
    out = m.arm_output_dir("nnUNetTrainer_BDWeighted", results_root=tmp_path)
    assert out == tmp_path / "Dataset501_BodyDonorDistill" / (
        "nnUNetTrainer_BDWeighted__nnUNetPlans__3d_lowres"
    )
    seen: dict = {}
    monkeypatch.setattr(m, "require_lock", lambda: None)
    # tmp 根 ≠ 冻结 output_dir：冻结核对另有 test_e1c_launch_guard 覆盖，此处只测覆盖接线
    monkeypatch.setattr(m, "frozen_mismatches", lambda a, p=None: [])
    monkeypatch.setattr(m, "prelaunch_failures", lambda arm=None, p=None, r=False: [])
    monkeypatch.setattr(
        m,
        "subprocess_run",
        lambda cmd, p, env_extra=None: seen.update(env_extra) or {"exit_code": 0},
    )
    monkeypatch.setattr(m, "write_measure", lambda name, rec: seen.update(rec=rec))
    args = argparse.Namespace(
        epochs=1000, weight_manifest=w, arm="w", seed=12345, results_root=tmp_path
    )
    assert m.cmd_train(args) == 0
    assert seen["nnUNet_results"] == str(tmp_path) and seen["BD_SEED"] == "12345"
    assert seen["BD_E1C_EXPECTED_RESULTS_ROOT"] == str(tmp_path)
    assert seen["rec"]["output_dir"] == str(out)


def test_train_entry_writes_run_manifest(tmp_path: Path, monkeypatch) -> None:
    """真实训练入口（cmd_train）启动前落 run manifest（批次级证据接线）。

    断言：manifest 在 <output_dir>/run_manifest.json、内容身份与本次启动一致
    （arm_id/trainer/weight manifest 路径与 sha256）、且子进程确实启动。
    """
    import hashlib

    m = _stage2b()
    seen: dict = {}
    monkeypatch.setattr(m, "require_lock", lambda: None)
    monkeypatch.setattr(m, "frozen_mismatches", lambda a, p=None: [])
    monkeypatch.setattr(m, "prelaunch_failures", lambda arm=None, p=None, r=False: [])
    monkeypatch.setattr(
        m,
        "subprocess_run",
        lambda cmd, p, env_extra=None: seen.update(env_extra, cmd=cmd) or {"exit_code": 0},
    )
    monkeypatch.setattr(m, "write_measure", lambda name, rec: None)
    w = ROOT / "eval/e1b_weight_manifest_v2.json"
    out = m.arm_output_dir("nnUNetTrainer_BDWeighted", results_root=tmp_path)
    args = argparse.Namespace(
        epochs=1000, weight_manifest=w, arm="w", seed=12345, results_root=tmp_path
    )
    assert m.cmd_train(args) == 0
    manifest = json.loads((out / "run_manifest.json").read_text(encoding="utf-8"))
    assert manifest["arm_id"] == "w"
    assert manifest["trainer"] == "nnUNetTrainer_BDWeighted"
    assert manifest["run_id"].startswith("e1c-w-seed12345-")
    assert manifest["weight_manifest_path"] == str(w)
    assert manifest["weight_manifest_sha256"] == hashlib.sha256(w.read_bytes()).hexdigest()
    assert seen["nnUNet_results"] == str(tmp_path)  # 子进程真启动了


def test_train_entry_run_manifest_is_immutable(tmp_path: Path, monkeypatch) -> None:
    """同一 output_dir 再次新启动不覆盖既有 run manifest（不可变即拒绝）。"""
    m = _stage2b()
    monkeypatch.setattr(m, "require_lock", lambda: None)
    monkeypatch.setattr(m, "frozen_mismatches", lambda a, p=None: [])
    monkeypatch.setattr(m, "prelaunch_failures", lambda arm=None, p=None, r=False: [])
    monkeypatch.setattr(m, "subprocess_run", lambda cmd, p, env_extra=None: {"exit_code": 0})
    monkeypatch.setattr(m, "write_measure", lambda name, rec: None)
    args = argparse.Namespace(
        epochs=1000,
        weight_manifest=ROOT / "eval/e1b_weight_manifest_v2.json",
        arm="w",
        seed=12345,
        results_root=tmp_path,
    )
    assert m.cmd_train(args) == 0
    out = m.arm_output_dir("nnUNetTrainer_BDWeighted", results_root=tmp_path)
    first = json.loads(m.run_manifest_path(out).read_text(encoding="utf-8"))
    with pytest.raises(RuntimeError, match="已存在"):
        m.cmd_train(args)
    assert json.loads(m.run_manifest_path(out).read_text(encoding="utf-8")) == first


def test_resume_without_manifest_does_not_backfill(tmp_path: Path, monkeypatch) -> None:
    """续跑：无 manifest 不回填（历史 run 不伪造身份）；有 manifest 身份不符即拒绝。"""
    m = _stage2b()
    monkeypatch.setattr(m, "require_lock", lambda: None)
    monkeypatch.setattr(m, "frozen_mismatches", lambda a, p=None: [])
    monkeypatch.setattr(m, "prelaunch_failures", lambda arm=None, p=None, r=False: [])
    monkeypatch.setattr(m, "subprocess_run", lambda cmd, p, env_extra=None: {"exit_code": 0})
    monkeypatch.setattr(m, "write_measure", lambda name, rec: None)
    args = argparse.Namespace(
        epochs=1000,
        weight_manifest=ROOT / "eval/e1b_weight_manifest_v2.json",
        arm="w",
        seed=12345,
        results_root=tmp_path,
        resume=True,
    )
    out = m.arm_output_dir("nnUNetTrainer_BDWeighted", results_root=tmp_path)
    assert m.cmd_train(args) == 0
    assert not (out / "run_manifest.json").exists(), "续跑无 manifest 不得回填"
    # 有 manifest 但身份不符（换 manifest）→ 拒绝启动（不原地改写）
    out.mkdir(parents=True, exist_ok=True)
    (out / "run_manifest.json").write_text(
        json.dumps({"arm_id": "w", "weight_manifest_sha256": "0" * 64}),
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="身份不符"):
        m.cmd_train(args)


def test_results_root_cli_flag_parsed(monkeypatch) -> None:
    m = _stage2b()
    seen = {}
    monkeypatch.setattr(m, "cmd_train", lambda a: seen.setdefault("a", a) and 0)
    monkeypatch.setattr(sys, "argv", ["x", "train", "--arm", "u", "--results-root", "/tmp/rr"])
    m.main()
    assert seen["a"].results_root == Path("/tmp/rr")


def test_frozen_config_output_dirs_follow_results_root() -> None:
    """冻结配置的 output_dir 与 launch --results-root 推导一致（两臂、新旧分离）。"""
    m = _stage2b()
    c = yaml.safe_load((ROOT / "config/e1c_frozen_config.yaml").read_text(encoding="utf-8"))
    for line in c["launch"]:
        arm = line.split("--arm ")[1].split()[0]
        root = Path(line.split("--results-root ")[1].split()[0]).expanduser()
        a = c["arms"][arm]
        assert (
            m.arm_output_dir(a["trainer"], results_root=root) == Path(a["output_dir"]).expanduser()
        )
        assert a["output_dir"] != a["legacy_output_dir"]


def test_inventory_records_legacy_dirs() -> None:
    """盘点归档（历史快照，不删）指向各臂 legacy 目录：按 home 相对路径比较。

    归档 JSON 里是生成时的绝对路径（含作者机器 home）；直接与 expanduser 后
    的字符串比较会把作者 home 当断言，CI runner 的 home 不同即失败。比较
    home 之后的相对段，快照证据原样保留。
    """
    inv = json.loads((ROOT / "eval/w_training_log_inventory.json").read_text(encoding="utf-8"))
    c = yaml.safe_load((ROOT / "config/e1c_frozen_config.yaml").read_text(encoding="utf-8"))
    home = Path.home()
    for arm in ("w", "u"):
        rel = Path(c["arms"][arm]["legacy_output_dir"]).expanduser().relative_to(home)
        archived = Path(inv["dirs"][arm]["dir"])
        assert archived.parts[-len(rel.parts) :] == rel.parts, (arm, archived, rel)
    assert inv["dirs"]["w"].get("has_checkpoint") is False
    assert inv["dirs"]["w"]["n_training_logs"] == inv["dirs"]["w"]["n_files"] > 0


def test_inventory_check_is_home_independent(tmp_path: Path) -> None:
    """换 home（CI runner 场景）盘点核对仍成立：普通测试不得绑定作者 home。"""
    import os
    import subprocess

    code = "import tests.test_e1c_results_root as t; t.test_inventory_records_legacy_dirs()"
    env = dict(os.environ, HOME=str(tmp_path / "runner-home"))
    proc = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.local_artifacts
def test_new_output_dirs_separated_and_nonempty() -> None:
    # 依赖当前训练状态：W/U 两臂都已训练 → 各自非空（U 启动前的"U 空目录"
    # 断言已过时，2026-12-22 起 U 续跑完成）。
    c = yaml.safe_load((ROOT / "config/e1c_frozen_config.yaml").read_text(encoding="utf-8"))
    w, u = (Path(c["arms"][a]["output_dir"]).expanduser() for a in ("w", "u"))
    assert w.is_dir() and any(w.iterdir()), w
    assert u.is_dir() and any(u.iterdir()), u
    assert w != u


@pytest.mark.local_artifacts
def test_inventory_still_holds() -> None:
    spec = importlib.util.spec_from_file_location("inv", ROOT / "scripts/e1c_inventory_w_logs.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    res = m.check(json.loads(m.OUT.read_text(encoding="utf-8")))
    assert all(not r["missing_or_changed"] for r in res.values()), res
