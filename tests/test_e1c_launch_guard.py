"""e1c U1：训练入口强制冻结配置 + prelaunch check。

U1：run_nnunet_stage2b train 启动时核对 config/e1c_frozen_config.yaml（sha pin、
种子、split、预算、初始化、manifest），不符拒绝并点名期望/实际；再跑
e1c_prelaunch_check.checks，任一 FAIL 拒绝。trainer 侧 1000-epoch 须带包装设的
BD_E1C_FROZEN_CHECKED（防绕过包装直跑 nnUNetv2_train）。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
CFG = ROOT / "config/e1c_frozen_config.yaml"
OLD = str(Path.home() / "data/BodyDonor/nnUNet_results")


def _stage2b():
    spec = importlib.util.spec_from_file_location(
        "run_nnunet_stage2b_guard", ROOT / "scripts" / "run_nnunet_stage2b.py"
    )
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _cfg() -> dict:
    return yaml.safe_load(CFG.read_text(encoding="utf-8"))


def _args(arm: str = "w", **kw) -> argparse.Namespace:
    c = _cfg()
    root = Path(
        next(ln for ln in c["launch"] if f"--arm {arm}" in ln).split("--results-root ")[1]
    ).expanduser()
    base = dict(
        cmd="train",
        epochs=1000,
        arm=arm,
        seed=12345,
        weight_manifest=ROOT / c["arms"][arm]["manifest"],
        results_root=root,
    )
    base.update(kw)
    return argparse.Namespace(**base)


def _tampered(tmp_path: Path, edit) -> Path:
    c = _cfg()
    edit(c)
    p = tmp_path / "frozen_copy.yaml"
    p.write_text(yaml.safe_dump(c, allow_unicode=True), encoding="utf-8")
    return p


def _patch_launch(m, monkeypatch, seen: dict) -> None:
    monkeypatch.setattr(m, "require_lock", lambda: seen.setdefault("lock", True))
    monkeypatch.setattr(
        m,
        "subprocess_run",
        lambda cmd, p, env_extra=None: seen.update(cmd=cmd, env=env_extra) or {"exit_code": 0},
    )
    monkeypatch.setattr(m, "write_measure", lambda name, rec: seen.update(rec=rec))
    # run manifest 接线另有 tmp 根覆盖（test_e1c_results_root）；这里 args 指向真实
    # 输出目录，不得往生产目录写文件
    monkeypatch.setattr(m, "write_launch_run_manifest", lambda *a, **k: None)


# ---------------------------------------------------------------- U1 ----


def test_frozen_config_sha_pinned_in_code() -> None:
    from bodydonor.e1b_trainer import E1C_FROZEN_CONFIG_SHA256

    assert hashlib.sha256(CFG.read_bytes()).hexdigest() == E1C_FROZEN_CONFIG_SHA256


@pytest.mark.local_artifacts
@pytest.mark.parametrize("arm", ["w", "u"])
def test_correct_config_passes(arm: str) -> None:
    assert _stage2b().frozen_mismatches(_args(arm), CFG) == []


@pytest.mark.local_artifacts
@pytest.mark.parametrize(
    ("name", "edit", "item"),
    [
        ("seed", lambda c: c["initialization"].__setitem__("seed", 1), "seed"),
        ("init", lambda c: c["initialization"].__setitem__("mode", "pretrained"), "initialization"),
        ("budget", lambda c: c["budget"].__setitem__("epochs", 999), "budget.epochs"),
        (
            "train_split",
            lambda c: c["splits"]["train"].__setitem__("case_ids_hash", "0" * 16),
            "splits.train",
        ),
        ("calib_n", lambda c: c["splits"]["calib"].__setitem__("n", 24), "splits.calib"),
        (
            "gate_split",
            lambda c: c["splits"]["gate"].__setitem__("case_ids_hash", "f" * 16),
            "splits.gate",
        ),
        (
            "w_manifest",
            lambda c: c["arms"]["w"].__setitem__("manifest_sha256", "0" * 64),
            "arms.w.manifest_sha256",
        ),
        (
            "w_file",
            lambda c: c["arms"]["w"].__setitem__("file_sha256", "0" * 64),
            "arms.w.file_sha256",
        ),
    ],
)
def test_tampered_copy_rejected_naming_item(tmp_path: Path, name, edit, item) -> None:
    m = _stage2b()
    bad = m.frozen_mismatches(_args("w"), _tampered(tmp_path, edit))
    assert any(b.startswith("frozen_config_sha256") for b in bad), bad
    hit = [b for b in bad if b.startswith(item)]
    assert hit and "期望" in hit[0] and "实际" in hit[0], (name, bad)


@pytest.mark.local_artifacts
def test_u_manifest_tamper_rejected(tmp_path: Path) -> None:
    m = _stage2b()
    p = _tampered(tmp_path, lambda c: c["arms"]["u"].__setitem__("manifest_sha256", "1" * 64))
    assert any(b.startswith("arms.u.manifest_sha256") for b in m.frozen_mismatches(_args("u"), p))


@pytest.mark.local_artifacts
@pytest.mark.parametrize(
    ("kw", "item"),
    [
        ({"seed": 7}, "seed"),
        ({"seed": None}, "seed"),
        ({"weight_manifest": None}, "weight_manifest"),
        ({"weight_manifest": ROOT / "eval/e1c_u_weight_manifest.json"}, "arms.w.file_sha256"),
        ({"results_root": Path("/tmp/elsewhere")}, "arms.w.output_dir"),
    ],
)
def test_args_disagreeing_with_frozen_rejected(kw, item) -> None:
    bad = _stage2b().frozen_mismatches(_args("w", **kw), CFG)
    assert any(b.startswith(item) for b in bad), bad


def test_cmd_train_refuses_on_frozen_mismatch(monkeypatch) -> None:
    m = _stage2b()
    seen: dict = {}
    _patch_launch(m, monkeypatch, seen)
    monkeypatch.setattr(m, "frozen_mismatches", lambda a, p=None: ["seed: 期望 12345 实际 7"])
    monkeypatch.setattr(m, "prelaunch_failures", lambda arm=None, p=None, r=False: [])
    with pytest.raises(SystemExit, match="seed: 期望 12345 实际 7"):
        m.cmd_train(_args("w", seed=7))
    assert "lock" not in seen and "cmd" not in seen


def test_cmd_train_refuses_when_prelaunch_fails(monkeypatch) -> None:
    m = _stage2b()
    seen: dict = {}
    _patch_launch(m, monkeypatch, seen)
    monkeypatch.setattr(m, "frozen_mismatches", lambda a, p=None: [])
    monkeypatch.setattr(
        m, "prelaunch_failures", lambda arm=None, p=None, r=False: ["db.prod_only_s0_no_exp"]
    )
    with pytest.raises(SystemExit, match="prelaunch.*db.prod_only_s0_no_exp"):
        m.cmd_train(_args("w"))
    assert "lock" not in seen and "cmd" not in seen


def test_prelaunch_failures_reads_check_results(monkeypatch) -> None:
    m = _stage2b()
    pl = m._prelaunch_module()
    monkeypatch.setattr(
        pl,
        "checks",
        lambda c, arm=None, resume=False: [("a", True, ""), (f"b{arm or ''}", False, "x")],
    )
    monkeypatch.setattr(m, "_prelaunch_module", lambda: pl)
    assert m.prelaunch_failures() == ["b"]
    assert m.prelaunch_failures("u") == ["bu"]  # arm 透传到 checks


def test_cmd_train_passes_and_marks_env(monkeypatch) -> None:
    from bodydonor.e1b_trainer import E1C_FROZEN_CONFIG_SHA256

    m = _stage2b()
    seen: dict = {}
    _patch_launch(m, monkeypatch, seen)
    monkeypatch.setattr(m, "frozen_mismatches", lambda a, p=None: [])
    monkeypatch.setattr(
        m, "prelaunch_failures", lambda arm=None, p=None, r=False: seen.update(pl_arm=arm) or []
    )
    assert m.cmd_train(_args("w")) == 0
    assert seen["pl_arm"] == "w"  # cmd_train 把 --arm 透传给 prelaunch
    assert seen["env"]["BD_E1C_FROZEN_CHECKED"] == E1C_FROZEN_CONFIG_SHA256
    assert "-pretrained_weights" not in seen["cmd"]


@pytest.mark.local_artifacts
def test_cmd_train_real_checks_pass(monkeypatch) -> None:
    """真实冻结配置 + 真实 prelaunch（20 项）全过才进入启动（子进程已 mock）。

    U 臂已完成训练（2026-12-22 续跑结束），空目录前置条件不再成立：按续跑
    入口（--continue）跑真实检查——该臂空目录检查改为 checkpoint 在场检查。
    """
    m = _stage2b()
    seen: dict = {}
    _patch_launch(m, monkeypatch, seen)
    assert m.cmd_train(_args("u", resume=True)) == 0 and seen["lock"]
    assert "--c" in seen["cmd"]


def test_trainer_guard_requires_wrapper_mark() -> None:
    from bodydonor.e1b_trainer import E1C_FROZEN_CONFIG_SHA256, require_frozen_launch

    with pytest.raises(RuntimeError, match="BD_E1C_FROZEN_CHECKED"):
        require_frozen_launch(1000, {})
    with pytest.raises(RuntimeError, match="BD_E1C_FROZEN_CHECKED"):
        require_frozen_launch(1000, {"BD_E1C_FROZEN_CHECKED": "0" * 64})
    require_frozen_launch(1000, {"BD_E1C_FROZEN_CHECKED": E1C_FROZEN_CONFIG_SHA256})
    require_frozen_launch(5, {})  # 5 epoch 冒烟变体不受限
