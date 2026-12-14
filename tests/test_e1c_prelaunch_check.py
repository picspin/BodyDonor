"""e1c-freeze task5：启动前检查脚本——真实环境全 PASS；配置被改即 FAIL。"""

from __future__ import annotations

import copy
import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def _mod():
    spec = importlib.util.spec_from_file_location(
        "e1c_prelaunch", ROOT / "scripts/e1c_prelaunch_check.py"
    )
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _cfg() -> dict:
    return yaml.safe_load((ROOT / "config/e1c_frozen_config.yaml").read_text(encoding="utf-8"))


@pytest.mark.local_artifacts
def test_all_checks_pass_on_real_environment() -> None:
    # 依赖当前训练状态：W 已完成（目录非空）、U 待启动（目录空）→ 按 arm="u" 校验；
    # U 完成后此测试需再更新（届时两臂均非空）。
    res = _mod().checks(_cfg(), arm="u")
    assert [n for n, ok, _ in res if not ok] == []
    assert len(res) == 20


@pytest.mark.local_artifacts
def test_wrong_pin_or_unequal_seed_fails() -> None:
    c = copy.deepcopy(_cfg())
    c["arms"]["w"]["manifest_sha256"] = "0" * 64
    c["launch"][0] = c["launch"][0].replace("--seed 12345", "--seed 1")
    bad = {n for n, ok, _ in _mod().checks(c) if not ok}
    assert {"manifest.w_v2", "arms.same_seed_budget_init"} <= bad


def _new_dirs_ok(tmp_path, w_full: bool, u_full: bool, arm):
    c = copy.deepcopy(_cfg())
    for a, full in (("w", w_full), ("u", u_full)):
        d = tmp_path / a
        d.mkdir()
        if full:
            (d / "checkpoint_final.pth").write_text("x")
        c["arms"][a]["output_dir"] = str(d)
    # checks 跑全部 20 项（多项读真实环境），只看目标项
    return dict((n, ok) for n, ok, _ in _mod().checks(c, arm=arm))["arms.new_dirs_exist_empty"]


@pytest.mark.parametrize(
    ("w_full", "u_full", "arm", "expect"),
    [
        (True, False, "u", True),  # 顺序执行：W 完成后启动 U
        (False, True, "u", False),  # 目标臂非空仍拒绝
        (True, False, None, False),  # 无 arm 保留原语义：两臂都须空
        (False, True, "w", True),  # 对称
        (False, False, None, True),
    ],
)
def test_new_dirs_guard_scoped_to_arm(tmp_path, w_full, u_full, arm, expect) -> None:
    assert _new_dirs_ok(tmp_path, w_full, u_full, arm) is expect


def test_invalid_arm_rejected() -> None:
    with pytest.raises(ValueError):
        _mod().checks(_cfg(), arm="x")
