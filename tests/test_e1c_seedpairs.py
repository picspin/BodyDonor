"""e1c 种子对（12346/12347）：变体配置 allowlist、--config/--continue 接线、守卫不削弱。"""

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
FROZEN = ROOT / "config/e1c_frozen_config.yaml"
SEEDS = (12346, 12347)


def _var(seed: int) -> Path:
    return ROOT / f"config/e1c_seedpair_{seed}.yaml"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _stage2b():
    return _load("run_nnunet_stage2b_seedpairs", ROOT / "scripts/run_nnunet_stage2b.py")


def _args(cfg: Path, arm: str = "w", **kw) -> argparse.Namespace:
    c = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    line = next(ln for ln in c["launch"] if f"--arm {arm}" in ln)
    base = dict(
        cmd="train",
        epochs=1000,
        arm=arm,
        seed=c["initialization"]["seed"],
        weight_manifest=ROOT / c["arms"][arm]["manifest"],
        results_root=Path(line.split("--results-root ")[1].split()[0]).expanduser(),
        config=cfg,
        resume=False,
    )
    base.update(kw)
    return argparse.Namespace(**base)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_allowlist_is_frozen_plus_two_variants() -> None:
    from bodydonor.e1b_trainer import E1C_CONFIG_SHA256_ALLOWLIST, E1C_FROZEN_CONFIG_SHA256

    assert (
        _sha(FROZEN)
        == E1C_FROZEN_CONFIG_SHA256
        == ("0ae1c71109bda98f266c27e79abd9f963f2e747f56213a38542a86571ce36315")
    )
    assert {_sha(FROZEN), *(_sha(_var(s)) for s in SEEDS)} == E1C_CONFIG_SHA256_ALLOWLIST


@pytest.mark.parametrize("seed", SEEDS)
def test_variant_differs_only_in_allowed_fields(seed: int) -> None:
    orig = yaml.safe_load(FROZEN.read_text(encoding="utf-8"))
    var = yaml.safe_load(_var(seed).read_text(encoding="utf-8"))
    assert var["initialization"] == {"mode": "random_same_seed", "seed": seed}
    assert var["user_decisions"]["d1_initialization"].endswith(f"seed {seed}")
    for a in ("w", "u"):
        assert f"nnUNet_results_e1c_seedpairs/s{seed}/{a}/" in var["arms"][a]["output_dir"]
        assert var["arms"][a]["model_version_id"] == f"exp-e1c-{a}-seed{seed}"
    assert all(
        f"--seed {seed} " in ln and f"--config config/e1c_seedpair_{seed}.yaml" in ln
        for ln in var["launch"]
    )
    # 抹平允许差异后逐字段相同
    for c in (orig, var):
        for k in ("status", "proposed_at", "frozen_at", "branch", "launch"):
            c.pop(k)
        c["user_decisions"].pop("d1_initialization")
        c["initialization"].pop("seed")
        for a in ("w", "u"):
            c["arms"][a].pop("output_dir")
            c["arms"][a].pop("model_version_id")
    assert var == orig


@pytest.mark.parametrize("bad", ["", "0" * 64, "ab" * 32])
def test_trainer_guard_rejects_outside_allowlist(bad: str) -> None:
    from bodydonor.e1b_trainer import require_frozen_launch

    with pytest.raises(RuntimeError, match="allowlist"):
        require_frozen_launch(1000, {"BD_E1C_FROZEN_CHECKED": bad})


@pytest.mark.parametrize("seed", SEEDS)
def test_trainer_guard_accepts_variant(seed: int) -> None:
    from bodydonor.e1b_trainer import require_frozen_launch

    require_frozen_launch(1000, {"BD_E1C_FROZEN_CHECKED": _sha(_var(seed))})


@pytest.mark.local_artifacts
@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("arm", ["w", "u"])
def test_variant_correct_args_pass(seed: int, arm: str) -> None:
    assert _stage2b().frozen_mismatches(_args(_var(seed), arm), _var(seed)) == []


@pytest.mark.local_artifacts
@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize(
    ("kw", "item"),
    [
        ({"seed": 12345}, "seed"),  # 原种子配变体配置
        ({"seed": None}, "seed"),
        (
            {"results_root": Path.home() / "data/BodyDonor/nnUNet_results_e1c/w"},
            "arms.w.output_dir",
        ),
        ({"results_root": Path("/tmp/elsewhere")}, "arms.w.output_dir"),
    ],
)
def test_variant_wrong_args_rejected(seed: int, kw, item) -> None:
    bad = _stage2b().frozen_mismatches(_args(_var(seed), "w", **kw), _var(seed))
    assert any(b.startswith(item) for b in bad), bad


@pytest.mark.local_artifacts
def test_cross_seed_variant_rejected() -> None:
    """12347 的种子跑 12346 的配置：种子与输出目录都拒绝。"""
    bad = _stage2b().frozen_mismatches(_args(_var(12347), "w"), _var(12346))
    assert any(b.startswith("seed") for b in bad) and any(
        b.startswith("arms.w.output_dir") for b in bad
    ), bad


@pytest.mark.local_artifacts
def test_unlisted_copy_of_variant_rejected(tmp_path: Path) -> None:
    p = tmp_path / "v.yaml"
    p.write_bytes(_var(12346).read_bytes() + b"\n# x\n")
    bad = _stage2b().frozen_mismatches(_args(_var(12346), "w"), p)
    assert any(b.startswith("frozen_config_sha256") for b in bad), bad


def _patch(m, monkeypatch, seen: dict) -> None:
    monkeypatch.setattr(m, "require_lock", lambda: None)
    monkeypatch.setattr(m, "frozen_mismatches", lambda a, p=None: seen.update(fm_cfg=p) or [])
    monkeypatch.setattr(
        m, "prelaunch_failures", lambda arm=None, p=None, r=False: seen.update(pl=(arm, p, r)) or []
    )
    monkeypatch.setattr(
        m,
        "subprocess_run",
        lambda cmd, p, env_extra=None: seen.update(cmd=cmd, env=env_extra) or {"exit_code": 0},
    )
    monkeypatch.setattr(m, "write_measure", lambda name, rec: seen.update(name=name))
    # run manifest 接线另有 tmp 根覆盖（test_e1c_results_root）；这里 args 指向真实
    # 输出目录，普通测试不得往生产目录写文件
    monkeypatch.setattr(m, "write_launch_run_manifest", lambda *a, **k: None)


def test_cmd_train_variant_wiring(monkeypatch) -> None:
    m = _stage2b()
    seen: dict = {}
    _patch(m, monkeypatch, seen)
    cfg = _var(12346)
    assert m.cmd_train(_args(cfg, "u")) == 0
    assert seen["fm_cfg"] == cfg and seen["pl"] == ("u", cfg, False)
    assert seen["env"]["BD_E1C_FROZEN_CHECKED"] == _sha(cfg)
    assert seen["env"]["BD_SEED"] == "12346"
    assert "--c" not in seen["cmd"]
    assert seen["name"] == "stage2b-train-u-seed12346.json"


def test_cmd_train_default_config_unchanged(monkeypatch) -> None:
    from bodydonor.e1b_trainer import E1C_FROZEN_CONFIG_SHA256

    m = _stage2b()
    seen: dict = {}
    _patch(m, monkeypatch, seen)
    args = _args(FROZEN, "w")
    del args.config, args.resume  # 旧调用方 Namespace 无新字段
    assert m.cmd_train(args) == 0
    assert seen["fm_cfg"] == m.FROZEN_CFG and seen["pl"] == ("w", m.FROZEN_CFG, False)
    assert seen["env"]["BD_E1C_FROZEN_CHECKED"] == E1C_FROZEN_CONFIG_SHA256
    assert seen["name"] == "stage2b-train-w.json"


def test_cmd_train_continue_passes_c(monkeypatch, capsys) -> None:
    m = _stage2b()
    seen: dict = {}
    _patch(m, monkeypatch, seen)
    assert m.cmd_train(_args(_var(12347), "w", resume=True)) == 0
    assert seen["cmd"][-1] == "--c" and seen["pl"][2] is True
    assert "续跑声明" in capsys.readouterr().out


def test_cli_config_and_continue_parsed(monkeypatch) -> None:
    m = _stage2b()
    seen: dict = {}
    monkeypatch.setattr(m, "cmd_train", lambda a: seen.setdefault("a", a) and 0)
    monkeypatch.setattr(sys, "argv", ["x", "train", "--arm", "u", "--results-root", "/tmp/r"])
    m.main()
    assert seen["a"].config == m.FROZEN_CFG and seen["a"].resume is False
    seen.clear()
    monkeypatch.setattr(sys, "argv", ["x", "train", "--config", "c.yaml", "--continue"])
    m.main()
    assert seen["a"].config == Path("c.yaml") and seen["a"].resume is True


# ---- prelaunch resume：只放开续跑臂的空目录检查 ----


def _pl():
    return _load("e1c_prelaunch_seedpairs", ROOT / "scripts/e1c_prelaunch_check.py")


def _dirs_item(tmp_path: Path, arm, resume: bool, w_ckpt: bool, u_full: bool):
    c = yaml.safe_load(FROZEN.read_text(encoding="utf-8"))
    for a in ("w", "u"):
        d = tmp_path / a
        (d / "fold_0").mkdir(parents=True)
        c["arms"][a]["output_dir"] = str(d)
    if w_ckpt:
        (tmp_path / "w/fold_0/checkpoint_latest.pth").write_text("x")
    if u_full:
        (tmp_path / "u/fold_0/x").write_text("x")
    res = _pl().checks(c, arm=arm, resume=resume)
    return dict((n, ok) for n, ok, _ in res)["arms.new_dirs_exist_empty"], len(res)


@pytest.mark.parametrize(
    ("arm", "resume", "w_ckpt", "expect"),
    [
        ("w", True, True, True),  # 续跑臂有 checkpoint → 放行
        ("w", True, False, False),  # 续跑臂无 checkpoint → 拒绝（防 --c 静默从头训）
        ("w", False, True, False),  # 非续跑：非空即拒（原行为）
    ],
)
def test_resume_scoped_to_arm(tmp_path, arm, resume, w_ckpt, expect) -> None:
    ok, n = _dirs_item(tmp_path, arm, resume, w_ckpt, u_full=False)
    assert ok is expect and n == 20


def test_resume_requires_arm() -> None:
    with pytest.raises(ValueError, match="resume"):
        _pl().checks(yaml.safe_load(FROZEN.read_text(encoding="utf-8")), arm=None, resume=True)


def test_seedpairs_eval_judge_s4():
    """预注册 §4 三档机械判读边界。"""
    from eval.e1c_seedpairs_eval import judge_s4

    assert judge_s4([0.0016, 0.001, -0.0005]) == "support"
    assert judge_s4([0.0016, 0.0005, -0.0011]) == "not_support"  # 损害种子
    assert judge_s4([0.001, -0.0006, -0.0006]) == "not_support"  # 均值 ≤ 0
    assert judge_s4([0.003, -0.0005, -0.0005]) == "insufficient"  # 均值 >0 但仅 1/3 正
