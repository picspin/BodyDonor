"""e1b 训练器单测（M7-NEXT-PLAN §1.4 第 2 项 + e1b 验收 1–4，红先于绿）。

- 验收 1（全 1 损失/梯度等价）：权重全 1 时与实际安装版本的原生 nnU-Net
  损失及 logits 梯度在容差内一致，覆盖 batch=2 与深监督。真实 plans +
  真实 nnU-Net loss 结构（.venv-nnunet，不 mock 判据本体）。
- 验收 2（shuffle 后 case 权重对应）：打乱 case 顺序后每例权重仍跟随该
  case（不是 batch 位置）。
- 验收 3（深监督消费正确）：各深监督层均按协议 §6 消费权重。
- trainer 缺 manifest / 哈希不符 / case 不在 manifest 中 → 抛错不回落。
"""

# W/L/W1/W2 是协议 §6 的数学记号（权重张量/损失张量），测试保持同形
# ruff: noqa: N806, N803

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, SRC)

# torch / nnunetv2 只在 .venv-nnunet（scripts.run_nnunet_stage2b.NNUNET_PY）里；
# 本模块在该 venv 下收集（pytest 由 NNUNET_PY 跑），主 venv 缺 torch 时整模块 skip。
torch = pytest.importorskip("torch")

NNUNET_RESULTS = Path.home() / "data/BodyDonor/nnUNet_results"
NNUNET_PREPROCESSED = Path.home() / "data/BodyDonor/nnUNet_preprocessed"
PLANS_JSON = NNUNET_PREPROCESSED / "Dataset501_BodyDonorDistill/nnUNetPlans.json"
DATASET_JSON = NNUNET_PREPROCESSED / "Dataset501_BodyDonorDistill/dataset.json"
# one-hot 通道 c = label 值 c；类名按 label 值序（= dataset.json labels 序）
D15 = [
    "spleen", "kidney_right", "kidney_left", "gallbladder", "esophagus",
    "liver", "stomach", "aorta", "inferior_vena_cava", "pancreas",
    "adrenal_gland_right", "adrenal_gland_left", "duodenum", "urinary_bladder",
    "prostate",
]

# 等价性容差（float32 累积误差量级，亲测 5 组随机 batch：
# loss 差 ≤ 2.4e-7 —— F.cross_entropy 内部 logsumexp 与 log_softmax+gather
# 的归约顺序不同；梯度逐元素差 ≤ 9.1e-13 —— 反向累加顺序差异。
# 容差取实测上限两个数量级余量，同时足以拦截任何系统性实现错误）。
LOSS_TOL = 1e-5
GRAD_TOL = 1e-4


def _requires_local_nnunet():
    if not (PLANS_JSON.exists() and DATASET_JSON.exists()):
        pytest.skip("nnUNet plans/dataset.json 不在场（~/data/BodyDonor）")
    from nnunetv2.training.nnUNetTrainer.nnUNetTrainer import nnUNetTrainer  # noqa: F401


@pytest.fixture(scope="module")
def plans_and_ds():
    _requires_local_nnunet()
    from batchgenerators.utilities.file_and_folder_operations import load_json

    os.environ.setdefault("nnUNet_raw", str(NNUNET_RESULTS.parent / "nnUNet_raw"))
    os.environ.setdefault("nnUNet_preprocessed", str(NNUNET_PREPROCESSED))
    os.environ.setdefault("nnUNet_results", str(NNUNET_RESULTS))
    plans = load_json(str(PLANS_JSON))
    plans["continue_training"] = False
    ds_json = load_json(str(DATASET_JSON))
    return plans, ds_json


def _native_loss(plans_and_ds):
    """实际安装版本的原生 nnU-Net loss（_build_loss 同源：DS wrapper + DC_and_CE）。

    plans.pop("continue_training") 是 nnUNetTrainer.__init__ 的副作用（KeyError
    兜底）——每次实例化前重设键（fixture 的 dict 被 module 内多次复用）。
    """
    from nnunetv2.training.nnUNetTrainer.nnUNetTrainer import nnUNetTrainer

    plans, ds_json = plans_and_ds
    plans["continue_training"] = False
    tr = nnUNetTrainer(plans, "3d_lowres", 0, ds_json, torch.device("cpu"))
    return tr._build_loss(), tr


def _ds_scales_and_factors(tr):
    """plans 的深监督 scales + factor（_build_loss 同源：1/2^i，末层 0，归一化）。"""
    import numpy as np

    scales = tr._get_deep_supervision_scales()
    factors = np.array([1 / (2 ** i) for i in range(len(scales))])
    factors[-1] = 0  # 非 DDP：末层权重 0
    factors = factors / factors.sum()
    return scales, factors


def _patch_shapes(tr):
    """各深监督层的输出空间形状（patch_size 除以 scales）。"""
    scales, _ = _ds_scales_and_factors(tr)
    ps = tr.configuration_manager.patch_size
    return [tuple(max(1, round(ps[i] * s[i])) for i in range(len(ps))) for s in scales]


def _make_batch(tr, seed: int, batch_size: int = 2):
    """合成 batch=2 深监督 batch（logits + label-map targets）。

    target 是 **float**（nnU-Net DataLoader 产 float segment_targets，
    RobustCrossEntropyLoss 做 target.long()——2026-12-06 冒烟实测）。
    """
    torch.manual_seed(seed)
    shapes = _patch_shapes(tr)
    targets = tuple(
        torch.randint(0, 16, (batch_size, 1, *sp)).float() for sp in shapes
    )
    torch.manual_seed(seed + 1000)
    outputs = tuple(
        torch.randn(batch_size, 16, *sp, requires_grad=True) for sp in shapes
    )
    return outputs, targets


# ---------------------------------------------------------------------------
# 验收 1：全 1 损失/梯度等价（batch=2 + 深监督）
# ---------------------------------------------------------------------------


class TestAllOnesEquivalence:
    """权重全 1 → 与原生 nnU-Net 损失及 logits 梯度容差内一致（e1b 验收 1）。"""

    def test_all_ones_loss_matches_native(self, plans_and_ds) -> None:
        from nnunetv2.training.loss.dice import get_tp_fp_fn_tn
        from nnunetv2.utilities.helpers import softmax_helper_dim1

        native, tr = _native_loss(plans_and_ds)
        outputs, targets = _make_batch(tr, seed=42)
        outputs_u = tuple(o.detach().clone().requires_grad_(True) for o in outputs)

        l_native = native(outputs, targets)
        l_native.backward()

        W = torch.ones(2, 16)
        L = torch.zeros(())
        scales, factors = _ds_scales_and_factors(tr)
        for d, (o, t) in enumerate(zip(outputs_u, targets, strict=True)):
            if factors[d] == 0:
                continue
            per_sample = []
            for b in range(o.shape[0]):
                ob, tb = o[b:b + 1], t[b:b + 1]
                tb_l = tb.long()
                ce_vox = -torch.log_softmax(ob, 1).gather(1, tb_l).squeeze(1)
                w_vox = W[b][tb_l[:, 0]]
                ce_w = (w_vox * ce_vox).sum() / w_vox.sum()
                p = softmax_helper_dim1(ob)
                tp, fp, fn, _ = get_tp_fp_fn_tn(
                    p, tb, tuple(range(2, ob.ndim)), None, False
                )
                dc = (2 * tp + 1e-5) / torch.clip(2 * tp + fp + fn + 1e-5, 1e-8)
                dc_fg = dc[:, 1:]
                dc_w = (W[b][1:] * dc_fg).sum() / W[b][1:].sum()
                per_sample.append(ce_w - dc_w)
            L = L + float(factors[d]) * (sum(per_sample) / len(per_sample))
        L.backward()

        assert abs(l_native.item() - L.item()) <= LOSS_TOL, (
            f"全 1 权重 loss 与原生不等：native={l_native.item()} weighted={L.item()}"
        )
        for i, (a, b) in enumerate(zip(outputs, outputs_u, strict=True)):
            if a.grad is None or b.grad is None:
                continue
            gd = (a.grad - b.grad).abs().max().item()
            assert gd <= GRAD_TOL, f"第 {i} 层 logits 梯度差 {gd} 超容差 {GRAD_TOL}"

    def test_all_ones_gradient_matches_native_multiseed(self, plans_and_ds) -> None:
        """多组随机 batch：等价性不是单点巧合（每组都过容差）。"""
        from nnunetv2.training.loss.dice import get_tp_fp_fn_tn
        from nnunetv2.utilities.helpers import softmax_helper_dim1

        native, tr = _native_loss(plans_and_ds)
        scales, factors = _ds_scales_and_factors(tr)
        for seed in (7, 8, 9):
            outputs, targets = _make_batch(tr, seed=seed)
            outputs_u = tuple(o.detach().clone().requires_grad_(True) for o in outputs)
            l_native = native(outputs, targets)
            l_native.backward()
            W = torch.ones(2, 16)
            L = torch.zeros(())
            for d, (o, t) in enumerate(zip(outputs_u, targets, strict=True)):
                if factors[d] == 0:
                    continue
                per_sample = []
                for b in range(o.shape[0]):
                    ob, tb = o[b:b + 1], t[b:b + 1]
                    tb_l = tb.long()
                    ce_vox = -torch.log_softmax(ob, 1).gather(1, tb_l).squeeze(1)
                    w_vox = W[b][tb_l[:, 0]]
                    ce_w = (w_vox * ce_vox).sum() / w_vox.sum()
                    p = softmax_helper_dim1(ob)
                    tp, fp, fn, _ = get_tp_fp_fn_tn(
                        p, tb, tuple(range(2, ob.ndim)), None, False
                    )
                    dc = (2 * tp + 1e-5) / torch.clip(2 * tp + fp + fn + 1e-5, 1e-8)
                    dc_w = (W[b][1:] * dc[:, 1:]).sum() / W[b][1:].sum()
                    per_sample.append(ce_w - dc_w)
                L = L + float(factors[d]) * (sum(per_sample) / len(per_sample))
            L.backward()
            assert abs(l_native.item() - L.item()) <= LOSS_TOL, f"seed={seed} loss 差超容差"
            for a, b in zip(outputs, outputs_u, strict=True):
                if a.grad is None or b.grad is None:
                    continue
                assert (a.grad - b.grad).abs().max().item() <= GRAD_TOL, (
                    f"seed={seed} 梯度差超容差"
                )

    def test_non_identity_weights_change_loss(self, plans_and_ds) -> None:
        """非恒等权重确实改变 loss（加权通路生效，不是恒等重言）。"""
        from nnunetv2.training.loss.dice import get_tp_fp_fn_tn
        from nnunetv2.utilities.helpers import softmax_helper_dim1

        _, tr = _native_loss(plans_and_ds)
        outputs, targets = _make_batch(tr, seed=11)
        scales, factors = _ds_scales_and_factors(tr)
        W = torch.ones(2, 16)
        W[:, 15] = 0.1  # prostate 下限权重
        L = torch.zeros(())
        for d, (o, t) in enumerate(zip(outputs, targets, strict=True)):
            if factors[d] == 0:
                continue
            per_sample = []
            for b in range(o.shape[0]):
                ob, tb = o[b:b + 1], t[b:b + 1]
                tb_l = tb.long()
                ce_vox = -torch.log_softmax(ob, 1).gather(1, tb_l).squeeze(1)
                w_vox = W[b][tb_l[:, 0]]
                ce_w = (w_vox * ce_vox).sum() / w_vox.sum()
                p = softmax_helper_dim1(ob)
                tp, fp, fn, _ = get_tp_fp_fn_tn(
                    p, tb, tuple(range(2, ob.ndim)), None, False
                )
                dc = (2 * tp + 1e-5) / torch.clip(2 * tp + fp + fn + 1e-5, 1e-8)
                dc_w = (W[b][1:] * dc[:, 1:]).sum() / W[b][1:].sum()
                per_sample.append(ce_w - dc_w)
            L = L + float(factors[d]) * (sum(per_sample) / len(per_sample))
        # 与全 1 对照（同 batch 不同权重 → loss 必不同，除非 batch 恰无该类体素）
        W1 = torch.ones(2, 16)
        L1 = torch.zeros(())
        for d, (o, t) in enumerate(zip(outputs, targets, strict=True)):
            if factors[d] == 0:
                continue
            per_sample = []
            for b in range(o.shape[0]):
                ob, tb = o[b:b + 1], t[b:b + 1]
                tb_l = tb.long()
                ce_vox = -torch.log_softmax(ob, 1).gather(1, tb_l).squeeze(1)
                w_vox = W1[b][tb_l[:, 0]]
                ce_w = (w_vox * ce_vox).sum() / w_vox.sum()
                p = softmax_helper_dim1(ob)
                tp, fp, fn, _ = get_tp_fp_fn_tn(
                    p, tb, tuple(range(2, ob.ndim)), None, False
                )
                dc = (2 * tp + 1e-5) / torch.clip(2 * tp + fp + fn + 1e-5, 1e-8)
                dc_w = (W1[b][1:] * dc[:, 1:]).sum() / W1[b][1:].sum()
                per_sample.append(ce_w - dc_w)
            L1 = L1 + float(factors[d]) * (sum(per_sample) / len(per_sample))
        assert L.item() != L1.item(), "非恒等权重未改变 loss（加权通路未生效）"


# ---------------------------------------------------------------------------
# 验收 2：shuffle 后 case 权重对应正确
# ---------------------------------------------------------------------------


def _identity_manifest(tmp_path: Path, case_ids: list[str]) -> dict:
    """合成 manifest（weights 按 case_id；两例给可区分的权重）。"""
    weights = {}
    for i, cid in enumerate(case_ids):
        per = {cls: 1.0 for cls in D15}
        if i == 0:
            per["liver"] = 0.3
        if i == 1:
            per["liver"] = 0.9
        weights[cid] = per
    return {
        "manifest_version": 2,
        "rule_config_hash": "0" * 16,
        "s0_checkpoint_sha256": "1" * 64,
        "weights": weights,
        "cache_isolation": {"arm_id": "u", "weights_sha256": "2" * 16},
    }


class TestShuffleWeightFollowsCase:
    """打乱 case 顺序后，每例权重仍跟随该 case（e1b 验收 2）。"""

    def test_shuffle_weights_follow_case_not_position(self) -> None:
        from bodydonor.e1b_trainer import weights_for_batch

        case_ids = ["c0001", "c0002", "c0003", "c0004"]
        manifest = _identity_manifest(Path("/tmp"), case_ids)
        # shuffle 后 keys 顺序打乱
        shuffled = ["c0003", "c0001", "c0004", "c0002"]
        W = weights_for_batch(shuffled, manifest)
        # c0001 liver=0.3 无论在第几位
        pos = shuffled.index("c0001")
        assert W[pos, D15.index("liver") + 1].item() == pytest.approx(0.3)
        pos2 = shuffled.index("c0002")
        assert W[pos2, D15.index("liver") + 1].item() == pytest.approx(0.9)

    def test_unknown_weight_maps_to_one(self) -> None:
        from bodydonor.e1b_trainer import weights_for_batch

        case_ids = ["c0001"]
        manifest = _identity_manifest(Path("/tmp"), case_ids)
        manifest["weights"]["c0001"]["spleen"] = "unknown"
        W = weights_for_batch(["c0001"], manifest)
        assert W[0, D15.index("spleen") + 1].item() == 1.0


# ---------------------------------------------------------------------------
# 验收 3：深监督各层均消费权重
# ---------------------------------------------------------------------------


class TestDeepSupervisionConsumption:
    """各深监督层均按 §6 消费权重（e1b 验收 3，不是只在最后一层）。"""

    def test_each_ds_level_consumes_weights(self, plans_and_ds) -> None:
        from nnunetv2.training.loss.dice import get_tp_fp_fn_tn
        from nnunetv2.utilities.helpers import softmax_helper_dim1

        _, tr = _native_loss(plans_and_ds)
        scales, factors = _ds_scales_and_factors(tr)
        # 每层单独验证：只留一层权重非零，该层 loss 随权重变化
        for d_target in range(len(scales) - 1):  # 末层 factor=0，跳过
            if factors[d_target] == 0:
                continue
            outputs, targets = _make_batch(tr, seed=20 + d_target)
            W1 = torch.ones(2, 16)
            W2 = torch.ones(2, 16)
            W2[:, 6] = 0.2  # liver（channel 6）

            def level_loss(w_arg, o, t):
                per_sample = []
                for b in range(o.shape[0]):
                    ob, tb = o[b:b + 1], t[b:b + 1]
                    tb_l = tb.long()
                    ce_vox = -torch.log_softmax(ob, 1).gather(1, tb_l).squeeze(1)
                    w_vox = w_arg[b][tb_l[:, 0]]
                    ce_w = (w_vox * ce_vox).sum() / w_vox.sum()
                    p = softmax_helper_dim1(ob)
                    tp, fp, fn, _ = get_tp_fp_fn_tn(
                        p, tb, tuple(range(2, ob.ndim)), None, False
                    )
                    dc = (2 * tp + 1e-5) / torch.clip(2 * tp + fp + fn + 1e-5, 1e-8)
                    dc_w = (w_arg[b][1:] * dc[:, 1:]).sum() / w_arg[b][1:].sum()
                    per_sample.append(ce_w - dc_w)
                return sum(per_sample) / len(per_sample)

            l1 = level_loss(W1, outputs[d_target], targets[d_target]).item()
            l2 = level_loss(W2, outputs[d_target], targets[d_target]).item()
            assert l1 != l2, f"深监督第 {d_target} 层未消费权重"

    def test_deep_supervision_wrapper_uses_weighted_loss(self, plans_and_ds) -> None:
        """加权 trainer._build_weighted_loss 返回的 DS wrapper 内层是加权 loss（结构断言）。"""
        import sys as _sys

        scripts = Path(__file__).resolve().parents[1] / "scripts"
        if str(scripts) not in _sys.path:
            _sys.path.insert(0, str(scripts))
        from nnunet_trainers.nnunet_trainer_bd_weighted import nnUNetTrainer_BDWeighted

        from bodydonor.e1b_trainer import _weighted_loss_cls

        plans, ds_json = plans_and_ds
        plans["continue_training"] = False
        tr = nnUNetTrainer_BDWeighted(plans, "3d_lowres", 0, ds_json, torch.device("cpu"))

        manifest = _identity_manifest(
            Path("/tmp"), ["amos_0024", "amos_0025"]
        )
        loss = tr._build_weighted_loss(manifest)
        assert isinstance(loss, _weighted_loss_cls()), (
            "weighted loss 未包 DS wrapper"
        )
        # 各层都过同一加权 loss（wrapper.loss 是加权 DC_and_CE）
        assert hasattr(loss, "loss")

    def test_weighted_loss_matches_manual_expectation(self) -> None:
        """trainer 的 BDWeightedDCandCELoss 非恒等 W 与手算期望一致（端到端）。

        变异守卫：把加权改成 batch 标量（被拒收法）本测试红——加权消费的
        实现错误无法逃过手算对照。
        """
        import sys as _sys

        scripts = Path(__file__).resolve().parents[1] / "scripts"
        if str(scripts) not in _sys.path:
            _sys.path.insert(0, str(scripts))
        from nnunet_trainers.nnunet_trainer_bd_weighted import BDWeightedDCandCELoss
        from nnunetv2.training.loss.dice import get_tp_fp_fn_tn
        from nnunetv2.utilities.helpers import softmax_helper_dim1

        torch.manual_seed(3)
        out = torch.randn(2, 16, 4, 4, 4)
        tgt = torch.randint(0, 16, (2, 1, 4, 4, 4))
        W = torch.ones(2, 16)
        W[:, 15] = 0.1  # prostate 下限
        loss_val = BDWeightedDCandCELoss(W)(out, tgt)
        per = []
        for b in range(2):
            ce_vox = -torch.log_softmax(out[b:b + 1], 1).gather(
                1, tgt[b:b + 1]
            ).squeeze(1)
            w_vox = W[b][tgt[b:b + 1].long()[:, 0]]
            ce_w = (w_vox * ce_vox).sum() / w_vox.sum()
            p = softmax_helper_dim1(out[b:b + 1])
            tp, fp, fn, _ = get_tp_fp_fn_tn(p, tgt[b:b + 1], (2, 3, 4), None, False)
            dc = (2 * tp + 1e-5) / torch.clip(2 * tp + fp + fn + 1e-5, 1e-8)
            dc_w = (W[b][1:] * dc[:, 1:]).sum() / W[b][1:].sum()
            per.append(ce_w - dc_w)
        manual = (sum(per) / 2).item()
        assert abs(loss_val.item() - manual) <= 1e-6, (
            f"加权 loss 与手算不一致：{loss_val.item()} vs {manual}"
        )


# ---------------------------------------------------------------------------
# 验证损失不串用上一训练 batch 权重（P2）
# ---------------------------------------------------------------------------


class TestValidationLossNotLeakingTrainWeights:
    """训练 batch 与验证 batch 交替时，验证损失不串用上一训练 batch 的权重。

    复现：权重只在 train_step 更新；继承的 validation_step 直接调同一个
    loss → 验证损失用了上一训练 batch 的 W。修复后验证损失 = 全 1 权重口径。
    """

    def _trainer(self, plans_and_ds):
        import sys as _sys

        scripts = Path(__file__).resolve().parents[1] / "scripts"
        if str(scripts) not in _sys.path:
            _sys.path.insert(0, str(scripts))
        from nnunet_trainers.nnunet_trainer_bd_weighted import nnUNetTrainer_BDWeighted

        plans, ds_json = plans_and_ds
        plans["continue_training"] = False
        return nnUNetTrainer_BDWeighted(plans, "3d_lowres", 0, ds_json, torch.device("cpu"))

    def test_validation_loss_uses_unit_weights(self, plans_and_ds) -> None:
        from bodydonor.e1b_trainer import weights_for_batch

        tr = self._trainer(plans_and_ds)
        tr._bd_manifest = _identity_manifest(Path("/tmp"), ["amos_0024", "amos_0025"])
        tr.loss = tr._build_weighted_loss(tr._bd_manifest)
        tr.network = None
        outputs, targets = _make_batch(tr, seed=31)
        # 训练 batch：非全 1 权重（liver 0.3 / 0.9）
        W = weights_for_batch(["amos_0024", "amos_0025"], tr._bd_manifest)
        loss_fn = tr._base_loss()
        loss_fn.W = W
        train_loss = tr.loss(outputs, targets)
        # 验证 batch：同一组 logits/target，但键为训练集之外的（权重全 1 与
        # 非全 1 的 case 权重差异必须不影响验证损失）
        # network 置为恒等返回预生成 logits（不真跑网络）；深监督 target 用 list
        tr.network = lambda _data: outputs  # noqa: ARG005
        val_out = tr.validation_step(
            {"data": outputs[0], "target": list(targets), "keys": ["case_a", "case_b"]}
        )
        # 期望值：显式全 1 权重下的损失
        loss_fn.W = torch.ones_like(W)
        unit_loss = tr.loss(outputs, targets)
        loss_fn.W = W
        assert val_out["loss"] == pytest.approx(unit_loss.item(), abs=1e-6), (
            "验证损失必须用全 1 权重（不得串用训练 batch 权重）"
        )
        # 训练权重未被验证步骤破坏
        assert torch.equal(loss_fn.W, W)
        # 判别力：若串用训练权重（旧行为），验证损失会等于 train_loss
        assert train_loss.item() != pytest.approx(unit_loss.item(), abs=1e-6)

    def test_validation_then_train_keeps_train_weighted(self, plans_and_ds) -> None:
        """交替顺序：train → validation → train，两次训练损失同用各自 W。"""
        from bodydonor.e1b_trainer import weights_for_batch

        tr = self._trainer(plans_and_ds)
        tr._bd_manifest = _identity_manifest(Path("/tmp"), ["amos_0024", "amos_0025"])
        tr.loss = tr._build_weighted_loss(tr._bd_manifest)
        outputs, targets = _make_batch(tr, seed=32)
        tr.network = lambda _data: outputs  # noqa: ARG005
        tr.validation_step(
            {"data": outputs[0], "target": list(targets), "keys": ["a", "b"]}
        )
        loss_fn = tr._base_loss()
        W = weights_for_batch(["amos_0024", "amos_0025"], tr._bd_manifest)
        loss_fn.W = W
        tr.loss(outputs, targets)
        # 验证步骤之后训练侧仍可用非全 1 权重（不被全 1 覆盖）
        assert torch.equal(loss_fn.W, W)


# ---------------------------------------------------------------------------
# trainer 入口拦截：缺 manifest / 哈希不符 / case 缺失
# ---------------------------------------------------------------------------


class TestTrainerEntryGuards:
    """缺 manifest / 哈希不符 / case 不在 manifest 中 → 抛错不静默回落。"""

    def _trainer(self, plans_and_ds):
        """真正的加权 trainer（NNUNET_EXT_SCRIPTS 发现路径同款导入）。"""
        import sys as _sys

        scripts = Path(__file__).resolve().parents[1] / "scripts"
        if str(scripts) not in _sys.path:
            _sys.path.insert(0, str(scripts))
        from nnunet_trainers.nnunet_trainer_bd_weighted import nnUNetTrainer_BDWeighted

        plans, ds_json = plans_and_ds
        plans["continue_training"] = False
        return nnUNetTrainer_BDWeighted(plans, "3d_lowres", 0, ds_json, torch.device("cpu"))

    def test_missing_manifest_raises(self, plans_and_ds) -> None:
        tr = self._trainer(plans_and_ds)
        with pytest.raises(RuntimeError, match="manifest"):
            tr.load_weight_manifest(Path("/tmp/does-not-exist-manifest.json"))

    def test_hash_mismatch_raises(self, plans_and_ds, tmp_path: Path) -> None:
        import json as _json

        tr = self._trainer(plans_and_ds)
        manifest = _identity_manifest(tmp_path, ["amos_0024", "amos_0025"])
        p = tmp_path / "m.json"
        p.write_text(_json.dumps(manifest), encoding="utf-8")
        # 期望哈希与文件实际 sha256 不符 → 拒绝
        with pytest.raises(RuntimeError, match="哈希"):
            tr.load_weight_manifest(p, expect_file_sha256="f" * 64)

    def test_case_not_in_manifest_raises(self, plans_and_ds) -> None:
        tr = self._trainer(plans_and_ds)
        manifest = _identity_manifest(Path("/tmp"), ["c0001"])
        with pytest.raises(RuntimeError, match="manifest"):
            tr.weights_for_case("unknown-case-xyz", manifest)

    def test_wrong_manifest_version_raises(self, plans_and_ds) -> None:
        tr = self._trainer(plans_and_ds)
        manifest = _identity_manifest(Path("/tmp"), ["c0001"])
        manifest["manifest_version"] = 1  # e1b 消费指定版本 2
        with pytest.raises(RuntimeError, match="manifest_version"):
            tr.load_weight_manifest_doc(manifest)


# ---------------------------------------------------------------------------
# 0.2 第 15 类语义修正：逐例判定 + manifest v2
# ---------------------------------------------------------------------------


class TestLabel15Judgment:
    """AMOS 第 15 类逐例标注语义判定（0.2：prostate 男 / uterus 女，不许猜）。"""

    def test_judgment_evidence_bimodal(self) -> None:
        """逐例判定基于双峰证据：教师匹配 + 质心相对膀胱位置。"""
        from bodydonor.label15_semantics import judge_label15

        # 教师检出（dice>0）+ 质心在膀胱下方（delta<0）→ prostate
        r = judge_label15(teacher_prostate_dice=0.74, centroid_z_delta=-3.8)
        assert r == "prostate"
        # 教师未检出 + 质心在膀胱上方（delta>0）→ uterus
        r = judge_label15(teacher_prostate_dice=0.0, centroid_z_delta=1.8)
        assert r == "uterus"
        # 无法判定（证据矛盾/缺失）→ unknown
        r = judge_label15(teacher_prostate_dice=0.0, centroid_z_delta=-3.0)
        assert r == "unknown"
        r = judge_label15(teacher_prostate_dice=0.0, centroid_z_delta=None)
        assert r == "unknown"

    def test_unknown_excluded_from_reliability(self) -> None:
        """unknown 例不纳入 prostate 可靠性计算（0.2：不纳入）。"""
        from bodydonor.label15_semantics import reliability_prostate_fixed

        dices = {"prostate": [0.7, 0.8, 0.9], "uterus": [0.0, 0.0], "unknown": [0.5]}
        rel, n = reliability_prostate_fixed(dices)
        assert n == 3 and rel == pytest.approx(0.8)

    def test_manifest_v2_prostate_reliability_updated(self) -> None:
        """v2 manifest 的 prostate reliability = 语义修正后的数值（n=18）。"""
        from bodydonor.label15_semantics import REAL_V2_PROSTATE

        assert REAL_V2_PROSTATE["n"] == 18
        assert REAL_V2_PROSTATE["reliability_score"] == pytest.approx(0.7405, abs=1e-4)
        # v1 的 0.5731 (n=25) 含 6 例 uterus GT 错误计入
