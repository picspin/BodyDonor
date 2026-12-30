"""e1c 前置任务 1：W/U 双臂训练隔离（trainer 类名 → 输出目录分离，臂与 manifest 绑定）。

主 venv 可跑部分：run_nnunet_stage2b 的臂→trainer/输出目录映射 + check_arm_manifest。
trainer 类部分需 .venv-nnunet（torch/nnunetv2），缺即 skip。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))


def _stage2b():
    spec = importlib.util.spec_from_file_location(
        "run_nnunet_stage2b_e1c", ROOT / "scripts" / "run_nnunet_stage2b.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _manifest(weight: float, arm_id: str) -> dict:
    return {
        "manifest_version": 2,
        "weights": {"c1": {"liver": weight, "spleen": 1.0}},
        "cache_isolation": {"arm_id": arm_id},
    }


class TestArmTrainerMapping:
    @pytest.mark.parametrize("mode", ["short-train", "train"])
    def test_two_arms_distinct_trainer_and_output_dir(self, mode: str, tmp_path: Path) -> None:
        m = _stage2b()
        tw, tu = m.arm_trainer("w", mode), m.arm_trainer("u", mode)
        assert tw != tu
        dw = m.arm_output_dir(tw, results_root=tmp_path)
        du = m.arm_output_dir(tu, results_root=tmp_path)
        assert dw != du
        # 任一臂目录不是另一臂的前缀/子目录（checkpoint 路径不重叠）
        assert du not in dw.parents and dw not in du.parents
        assert dw.name.startswith(tw + "__") and du.name.startswith(tu + "__")

    def test_w_arm_keeps_e1b_trainer_names(self) -> None:
        m = _stage2b()
        assert m.arm_trainer("w", "train") == "nnUNetTrainer_BDWeighted"
        assert m.arm_trainer("w", "short-train") == "nnUNetTrainer_BDWeighted5epochs"

    def test_unknown_arm_raises(self) -> None:
        with pytest.raises(KeyError):
            _stage2b().arm_trainer("x", "train")

    def test_arm_record_has_arm_trainer_hash(self, tmp_path: Path) -> None:
        m = _stage2b()
        p = tmp_path / "m.json"
        p.write_text(json.dumps({"manifest_sha256": "ab" * 32}), encoding="utf-8")
        rec = m._arm_record(
            {"exit_code": 0}, p, "u", m.arm_trainer("u", "train"), 7, results_root=tmp_path
        )
        assert rec["arm"] == "u" and rec["trainer"] == "nnUNetTrainer_BDIdentity"
        assert rec["weight_manifest_sha256"] == "ab" * 32 and rec["seed"] == 7
        assert rec["output_dir"].endswith("nnUNetTrainer_BDIdentity__nnUNetPlans__3d_lowres")


class TestCheckArmManifest:
    def test_u_accepts_identity_u(self) -> None:
        from bodydonor.e1b_trainer import check_arm_manifest

        check_arm_manifest(_manifest(1.0, "u"), "u")

    def test_u_rejects_weighted(self) -> None:
        from bodydonor.e1b_trainer import check_arm_manifest

        with pytest.raises(RuntimeError, match="全 1"):
            check_arm_manifest(_manifest(0.5, "u"), "u")

    def test_u_rejects_wrong_arm_id(self) -> None:
        from bodydonor.e1b_trainer import check_arm_manifest

        with pytest.raises(RuntimeError, match="arm_id"):
            check_arm_manifest(_manifest(1.0, "w"), "u")

    def test_w_rejects_identity(self) -> None:
        from bodydonor.e1b_trainer import check_arm_manifest

        with pytest.raises(RuntimeError, match="全 1"):
            check_arm_manifest(_manifest(1.0, "u"), "w")

    def test_w_accepts_real_v2(self) -> None:
        from bodydonor.e1b_trainer import check_arm_manifest, load_manifest_checked

        check_arm_manifest(load_manifest_checked(ROOT / "eval/e1b_weight_manifest_v2.json"), "w")

    def test_unknown_arm_raises(self) -> None:
        from bodydonor.e1b_trainer import check_arm_manifest

        with pytest.raises(RuntimeError, match="未知臂"):
            check_arm_manifest(_manifest(1.0, "u"), "z")


class TestTrainerClasses:
    """需 .venv-nnunet：U trainer 是 W 子类（同损失），类名/BD_ARM 不同。"""

    def test_identity_trainer_shares_loss_but_distinct_name(self) -> None:
        pytest.importorskip("torch")
        pytest.importorskip("nnunetv2")
        if str(ROOT / "scripts") not in sys.path:
            sys.path.insert(0, str(ROOT / "scripts"))
        from nnunet_trainers import nnunet_trainer_bd_weighted as t

        assert issubclass(t.nnUNetTrainer_BDIdentity, t.nnUNetTrainer_BDWeighted)
        assert t.nnUNetTrainer_BDIdentity._build_loss is t.nnUNetTrainer_BDWeighted._build_loss
        assert t.nnUNetTrainer_BDIdentity.train_step is t.nnUNetTrainer_BDWeighted.train_step
        assert t.nnUNetTrainer_BDWeighted.BD_ARM == "w"
        assert t.nnUNetTrainer_BDIdentity.BD_ARM == "u"
        assert t.nnUNetTrainer_BDIdentity5epochs.BD_ARM == "u"
        m = _stage2b()
        for arm in ("w", "u"):
            for mode in ("train", "short-train"):
                assert hasattr(t, m.arm_trainer(arm, mode))
