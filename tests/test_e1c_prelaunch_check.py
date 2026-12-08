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
    res = _mod().checks(_cfg())
    assert [n for n, ok, _ in res if not ok] == []
    assert len(res) == 20


@pytest.mark.local_artifacts
def test_wrong_pin_or_unequal_seed_fails() -> None:
    c = copy.deepcopy(_cfg())
    c["arms"]["w"]["manifest_sha256"] = "0" * 64
    c["launch"][0] = c["launch"][0].replace("--seed 12345", "--seed 1")
    bad = {n for n, ok, _ in _mod().checks(c) if not ok}
    assert {"manifest.w_v2", "arms.same_seed_budget_init"} <= bad
