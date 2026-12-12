"""e1c 全训修复：nnU-Net 外部 trainer 发现机制会 import scripts/ 下全部模块，
任何模块顶层副作用都会进入训练进程（2026-12-10 事故：e1c_determinism_check 顶层
改写 nnUNet_results/nnUNet_n_proc_DA，W 臂写进 /tmp）。

- 真实发现路径（recursive_find_trainer_class_by_name）跑完后 environ / sys.path 不变，
  且类来自 nnunet_trainers 子包（不被某个脚本的再导出截胡）。
- trainer 输出目录断言：BD_E1C_EXPECTED_RESULTS_ROOT 设了而 output_folder 不在其下即拒绝。
需 .venv-nnunet（nnunetv2），缺即 skip。
"""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

pytest.importorskip("nnunetv2")

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"

_PROBE = r"""
import contextlib, io, json, os, sys
env0, path0 = dict(os.environ), list(sys.path)
from nnunetv2.utilities.find_objects import recursive_find_trainer_class_by_name
out = io.StringIO()
with contextlib.redirect_stdout(out):
    cls = recursive_find_trainer_class_by_name(sys.argv[1])
print(json.dumps({
    "env_changed": sorted(k for k in set(env0) | set(os.environ)
                          if env0.get(k) != os.environ.get(k) and k.startswith(("nnUNet", "BD_"))),
    "path_added": [p for p in sys.path if p not in path0],
    "module": cls.__module__,
    "inspected": [l.split(":", 1)[1].strip() for l in out.getvalue().splitlines()
                  if "Inspecting module" in l],
}))
"""


@pytest.mark.parametrize("trainer", ["nnUNetTrainer_BDWeighted", "nnUNetTrainer_BDIdentity"])
def test_trainer_discovery_has_no_import_side_effects(tmp_path: Path, trainer: str) -> None:
    import json

    sentinel = str(tmp_path / "results")
    env = {
        **os.environ,
        "nnUNet_results": sentinel,
        "nnUNet_n_proc_DA": "7",
        "nnUNet_extTrainer": str(SCRIPTS),
        "PYTHONPATH": str(ROOT / "src"),
    }
    env.pop("nnUNet_raw", None)
    env.pop("nnUNet_preprocessed", None)
    r = subprocess.run(
        [sys.executable, "-c", _PROBE, trainer],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert r.returncode == 0, r.stderr[-3000:]
    rec = json.loads(r.stdout.strip().splitlines()[-1])
    assert rec["env_changed"] == [], rec
    assert rec["module"] == "nnunet_trainers.nnunet_trainer_bd_weighted", rec
    # 新增路径只允许本仓内（src/、仓库根）与第三方自带（site-packages、torch 的 mkdtemp）；
    # 别的 worktree 的 src 抢在前面会让 bodydonor 解析错版本（rerun_chaos_gate_f2 旧顶层）
    tmp = tempfile.gettempdir()
    foreign = [
        p
        for p in rec["path_added"]
        if not (Path(p).is_relative_to(ROOT) or "site-packages" in p or Path(p).is_relative_to(tmp))
    ]
    assert foreign == [], rec
    # 所有顶层脚本都被导入过（不再被 e1c_determinism_check 截胡）
    top = sorted(p.stem for p in SCRIPTS.glob("*.py"))
    assert set(top) <= set(rec["inspected"]), set(top) - set(rec["inspected"])


def test_determinism_check_import_is_side_effect_free(monkeypatch) -> None:
    import importlib.util

    monkeypatch.setenv("nnUNet_results", "/sentinel/results")
    monkeypatch.setenv("nnUNet_n_proc_DA", "7")
    env0, path0 = dict(os.environ), list(sys.path)
    spec = importlib.util.spec_from_file_location(
        "e1c_det_probe", SCRIPTS / "e1c_determinism_check.py"
    )
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert dict(os.environ) == env0
    assert sys.path == path0
    assert not hasattr(m, "nnUNetTrainer_BDWeighted")


# -- trainer 输出目录断言 -------------------------------------------------------


def _trainer_mod():
    sys.path.insert(0, str(SCRIPTS))
    try:
        from nnunet_trainers import nnunet_trainer_bd_weighted as t
    finally:
        sys.path.remove(str(SCRIPTS))
    return t


def test_require_results_root_helper(tmp_path: Path) -> None:
    sys.path.insert(0, str(ROOT / "src"))
    from bodydonor.e1b_trainer import require_expected_results_root

    want = tmp_path / "e1c" / "w"
    good = want / "Dataset501_BodyDonorDistill" / "X__nnUNetPlans__3d_lowres" / "fold_0"
    require_expected_results_root(str(good), {"BD_E1C_EXPECTED_RESULTS_ROOT": str(want)})
    for bad in (str(tmp_path / "e1c-det-xyz" / "fold_0"), str(tmp_path / "e1c" / "w2" / "f"), None):
        with pytest.raises(RuntimeError, match="BD_E1C_EXPECTED_RESULTS_ROOT"):
            require_expected_results_root(bad, {"BD_E1C_EXPECTED_RESULTS_ROOT": str(want)})
    # 1000-epoch 必须带期望根（包装设）；未设即拒绝
    with pytest.raises(RuntimeError, match="BD_E1C_EXPECTED_RESULTS_ROOT"):
        require_expected_results_root(str(good), {}, num_epochs=1000)
    # 冒烟（<1000）未设期望根：放行（单元测试/确定性检查直接实例化不走包装）
    require_expected_results_root(str(good), {}, num_epochs=5)


@pytest.mark.parametrize("ok", [True, False])
def test_trainer_init_refuses_wrong_output_folder(tmp_path: Path, monkeypatch, ok: bool) -> None:
    """真实 trainer __init__：nnUNet_results 被改写到别处（事故通道）→ 拒绝；一致 → 放行。"""
    pre = Path.home() / "data/BodyDonor/nnUNet_preprocessed/Dataset501_BodyDonorDistill"
    if not (pre / "nnUNetPlans.json").exists():
        pytest.skip("nnUNet plans 不在场")
    import torch
    from batchgenerators.utilities.file_and_folder_operations import load_json

    want = tmp_path / "want"
    monkeypatch.setenv("BD_E1C_EXPECTED_RESULTS_ROOT", str(want))
    monkeypatch.setenv("nnUNet_preprocessed", str(pre.parent))
    monkeypatch.setenv("nnUNet_results", str(want if ok else tmp_path / "e1c-det-hijack"))
    import nnunetv2.paths  # noqa: F401 — _EnvPath 每次读 environ，monkeypatch 生效

    t = _trainer_mod()
    plans = load_json(str(pre / "nnUNetPlans.json"))
    plans["continue_training"] = False
    ctx = (
        contextlib.nullcontext()
        if ok
        else pytest.raises(RuntimeError, match="BD_E1C_EXPECTED_RESULTS_ROOT")
    )
    with ctx, contextlib.redirect_stdout(io.StringIO()):
        t.nnUNetTrainer_BDWeighted5epochs(
            plans, "3d_lowres", 0, load_json(str(pre / "dataset.json")), torch.device("cpu")
        )
    # 拒绝发生在 super().__init__ 建目录/写日志之前
    assert (tmp_path / "e1c-det-hijack").exists() is False
