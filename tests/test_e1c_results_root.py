"""e1c-freeze task4（用户决定 5）：正式运行用新空目录。

run_nnunet_stage2b --results-root：子进程 nnUNet_results 指向新根，输出目录 =
<root>/Dataset501_BodyDonorDistill/<trainer>__nnUNetPlans__3d_lowres；默认不变。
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


def test_default_output_dir_unchanged() -> None:
    m = _stage2b()
    assert m.arm_output_dir("nnUNetTrainer_BDWeighted") == (
        Path(m.NNUNET_ENV["nnUNet_results"])
        / "Dataset501_BodyDonorDistill/nnUNetTrainer_BDWeighted__nnUNetPlans__3d_lowres"
    )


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
    monkeypatch.setattr(m, "prelaunch_failures", lambda: [])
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
    assert seen["rec"]["output_dir"] == str(out)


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
    inv = json.loads((ROOT / "eval/w_training_log_inventory.json").read_text(encoding="utf-8"))
    c = yaml.safe_load((ROOT / "config/e1c_frozen_config.yaml").read_text(encoding="utf-8"))
    for arm in ("w", "u"):
        assert inv["dirs"][arm]["dir"] == str(
            Path(c["arms"][arm]["legacy_output_dir"]).expanduser()
        )
    assert inv["dirs"]["w"]["has_checkpoint"] is False
    assert inv["dirs"]["w"]["n_training_logs"] == inv["dirs"]["w"]["n_files"] > 0


@pytest.mark.local_artifacts
def test_new_output_dirs_exist_and_empty() -> None:
    c = yaml.safe_load((ROOT / "config/e1c_frozen_config.yaml").read_text(encoding="utf-8"))
    for arm in ("w", "u"):
        d = Path(c["arms"][arm]["output_dir"]).expanduser()
        assert d.is_dir() and not any(d.iterdir()), d


@pytest.mark.local_artifacts
def test_inventory_still_holds() -> None:
    spec = importlib.util.spec_from_file_location("inv", ROOT / "scripts/e1c_inventory_w_logs.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    res = m.check(json.loads(m.OUT.read_text(encoding="utf-8")))
    assert all(not r["missing_or_changed"] for r in res.values()), res
