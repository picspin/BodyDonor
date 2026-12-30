#!/usr/bin/env python3
"""nnUNetTrainer_BDWeighted — e1b 加权 trainer 子类（M7-NEXT-PLAN §1.4 第 2 项）。

- 读取 weight manifest（--weight-manifest 传入路径，环境变量
  BD_WEIGHT_MANIFEST 传给 nnU-Net 子进程），在 loss 里按 batch 中每个
  样本 × 每个类施加权重（协议 §6）。
- 5 epoch 冒烟变体 nnUNetTrainer_BDWeighted5epochs（同构 nnUNetTrainer_5epochs，
  D1 验收：冒烟必须运行真正的加权 trainer）。
- 本模块放在 scripts/ 下，由 nnUNet_extTrainer 环境变量发现（nnU-Net v2.8.1
  recursive_find_trainer_class_by_name 的外部 trainer 路径机制）。

用法（run_nnunet_stage2b.py 接线后自动设）：
    nnUNet_extTrainer=<repo>/scripts BD_WEIGHT_MANIFEST=<path> \
    nnUNetv2_train Dataset501_BodyDonorDistill 3d_lowres 0 -tr nnUNetTrainer_BDWeighted
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import torch
from nnunetv2.training.loss.dice import get_tp_fp_fn_tn
from nnunetv2.training.nnUNetTrainer.nnUNetTrainer import nnUNetTrainer
from nnunetv2.utilities.helpers import dummy_context, softmax_helper_dim1
from torch import autocast, nn

# bodydonor.e1b_trainer（worktree src）加入 sys.path——本文件在
# scripts/nnunet_trainers/ 子包（nnU-Net 外部 trainer 发现机制递归子包），
# 仓库根在 parents[2]；独立目录避免 nnU-Net 逐个 import scripts/ 全部
# 模块（bench_*/websocket 缺包即崩，2026-12-06 冒烟实测）
_REPO = Path(__file__).resolve().parents[2]
if str(_REPO / "src") not in sys.path:
    sys.path.insert(0, str(_REPO / "src"))

from bodydonor.e1b_trainer import (  # noqa: E402
    BD_MANIFEST_VERSION,
    check_arm_manifest,
    load_manifest_checked,
    require_expected_results_root,
    require_frozen_launch,
    seed_everything,
    weights_for_batch,
)

# nnU-Net venv 默认 device（B008：不在参数默认里做函数调用）
DEFAULT_DEVICE = torch.device("cuda")


class BDWeightedDCandCELoss(nn.Module):
    """协议 §6 的 sample×class 加权 DC_and_CE（逐样本逐类，batch_dice=False）。

    W[s,c]（torch (B, C) 权重张量，背景恒 1，"unknown"→1）：
    - CE 逐体素加权：体素权重 = 该体素 GT 类的权重，逐样本内归一化加权均值。
    - Dice 按类加权取负：DiceScore 为正分数，loss 中 ``-weight_dice·DiceScore``。
    - 复合：``weight_ce·CE − weight_dice·DiceScore``（nnU-Net 默认 1/1）。
    **先得 batch 标量 loss 再乘平均权重不接受**（D2）。
    """

    def __init__(self, w_template: torch.Tensor, weight_ce: float = 1,
                 weight_dice: float = 1, smooth: float = 1e-5):
        super().__init__()
        self.register_buffer("W", w_template)
        self.weight_ce = weight_ce
        self.weight_dice = weight_dice
        self.smooth = smooth

    def forward(self, net_output: torch.Tensor, target: torch.Tensor) -> torch.Tensor:
        batch = net_output.shape[0]
        per_sample = []
        for b in range(batch):
            ob, tb = net_output[b:b + 1], target[b:b + 1]
            # nnU-Net 的 target 是 float（RobustCrossEntropyLoss 同款 target.long()，
            # 2026-12-06 冒烟实测 gather 需 int64 索引）；Dice 走原生
            # get_tp_fp_fn_tn 的 gt.long() 同款转换
            tb_long = tb.long() if tb.dtype != torch.int64 else tb
            w_row = self.W[b]
            # CE 逐体素加权（逐样本内归一化加权均值）
            ce_vox = -torch.log_softmax(ob, 1).gather(1, tb_long).squeeze(1)
            w_vox = w_row[tb_long[:, 0]]
            ce_w = (w_vox * ce_vox).sum() / w_vox.sum()
            # Dice 按类加权取负（SoftDiceLoss 的 get_tp_fp_fn_tn 逐类，batch_dice=False）
            p = softmax_helper_dim1(ob)
            tp, fp, fn, _ = get_tp_fp_fn_tn(p, tb_long, tuple(range(2, ob.ndim)), None, False)
            dc = (2 * tp + self.smooth) / torch.clip(2 * tp + fp + fn + self.smooth, 1e-8)
            dc_fg = dc[:, 1:]  # do_bg=False
            dc_score = (w_row[1:] * dc_fg).sum() / w_row[1:].sum()
            per_sample.append(
                self.weight_ce * ce_w - self.weight_dice * dc_score
            )
        return sum(per_sample) / batch


class BDWeightedDeepSupervisionWrapper(nn.Module):
    """深监督 wrapper：L = Σd factor_d · loss_d（factor 沿用 plans）。"""

    def __init__(self, loss: nn.Module, weight_factors: tuple):
        super().__init__()
        assert any(x != 0 for x in weight_factors), "至少一个 factor 非 0"
        self.weight_factors = tuple(float(x) for x in weight_factors)
        self.loss = loss

    def forward(self, *args):
        return sum(
            self.weight_factors[i] * self.loss(*inputs)
            for i, inputs in enumerate(zip(*args, strict=True))
            if self.weight_factors[i] != 0.0
        )


class nnUNetTrainer_BDWeighted(nnUNetTrainer):  # noqa: N801 — nnU-Net trainer 命名约定
    """加权 trainer（e1c W 臂）：__init__ 读 manifest，loss 按 batch 样本 × 类加权。

    BD_ARM="w"：manifest 必须是非全 1 的加权 manifest（e1b v2）；拿到全 1
    manifest 即拒绝（防两臂 manifest 互换）。
    """

    BD_ARM = "w"

    def __init__(self, plans: dict, configuration: str, fold: int, dataset_json: dict,
                 device: torch.device = DEFAULT_DEVICE):
        # 输出根核对须在 super().__init__ 建目录/写日志之前（错位置不留任何产物）
        require_expected_results_root(os.environ.get("nnUNet_results"), os.environ)  # noqa: SIM112
        super().__init__(plans, configuration, fold, dataset_json, device)
        self._bd_manifest = None
        self._bd_manifest_path = None

    # -- manifest 接线 ------------------------------------------------------

    def load_weight_manifest(
        self,
        path: Path,
        *,
        expect_file_sha256: str | None = None,
        expect_arm_id: str | None = None,
    ) -> dict:
        """读 manifest（缺文件/哈希不符/版本不符 → RuntimeError，不回落）。"""
        self._bd_manifest = load_manifest_checked(
            Path(path),
            expect_manifest_version=BD_MANIFEST_VERSION,
            expect_file_sha256=expect_file_sha256,
            expect_arm_id=expect_arm_id,
        )
        self._bd_manifest_path = Path(path)
        check_arm_manifest(self._bd_manifest, self.BD_ARM)
        return self._bd_manifest

    def initialize(self):
        """BD_SEED 设了即在建网络（权重初始化）前固定种子（e1c W/U 同种子）。
        全预算（1000 epoch）须带包装核对标记（e1c U1，防绕过冻结配置）。"""
        require_frozen_launch(self.num_epochs, os.environ)
        require_expected_results_root(self.output_folder, os.environ, self.num_epochs)
        raw = os.environ.get("BD_SEED", "")
        if raw:
            seed_everything(int(raw))
        super().initialize()

    def load_weight_manifest_doc(self, manifest: dict) -> None:
        """manifest 文档级校验（版本/arm_id）。"""
        from bodydonor.e1b_trainer import load_manifest_checked_doc

        load_manifest_checked_doc(
            manifest,
            expect_manifest_version=BD_MANIFEST_VERSION,
        )

    def weights_for_case(self, case_id: str, manifest: dict) -> dict:
        from bodydonor.e1b_trainer import weights_for_case as _wfc

        return _wfc(case_id, manifest)

    def _weight_manifest_path_from_env(self) -> Path | None:
        raw = os.environ.get("BD_WEIGHT_MANIFEST", "")
        return Path(raw) if raw else None

    # -- loss 接线 ----------------------------------------------------------

    def _build_weighted_loss(self, manifest: dict) -> nn.Module:
        """DS wrapper 包加权 loss（与原生 _build_loss 同构：factor 沿用 plans）。"""

        # 原生 kwargs（_build_loss 同源）
        soft_dice_kwargs = {
            "batch_dice": self.configuration_manager.batch_dice,
            "smooth": 1e-5,
            "do_bg": False,
            "ddp": self.is_ddp,
        }
        # batch_dice=False（plans 3d_lowres 实测）：逐样本口径，加权 loss 直接消费
        if soft_dice_kwargs["batch_dice"]:
            raise RuntimeError(
                "BDWeighted trainer 按协议 §6 只实现 batch_dice=False 的逐样本口径"
                f"（plans 实测 batch_dice={soft_dice_kwargs['batch_dice']}）"
            )
        w_template = torch.ones(1, 16)  # 形状模板；实际权重按 batch 传入
        base = BDWeightedDCandCELoss(
            w_template, weight_ce=1, weight_dice=1,
            smooth=soft_dice_kwargs["smooth"],
        )
        if self.enable_deep_supervision:
            deep_supervision_scales = self._get_deep_supervision_scales()
            weights = np.array([1 / (2 ** i) for i in range(len(deep_supervision_scales))])
            if self.is_ddp and not self._do_i_compile():
                weights[-1] = 1e-6
            else:
                weights[-1] = 0
            weights = weights / weights.sum()
            return BDWeightedDeepSupervisionWrapper(base, tuple(weights))
        return base

    def _build_loss(self):
        """nnU-Net trainer 钩子：返回加权 loss（manifest 从环境变量读）。"""
        path = self._weight_manifest_path_from_env()
        if path is None:
            raise RuntimeError(
                "BD_WEIGHT_MANIFEST 未设：加权 trainer 必须有 weight manifest"
                "（缺 manifest 即失败，不回落成不加权）"
            )
        self.load_weight_manifest(path)
        return self._build_weighted_loss(self._bd_manifest)

    # -- step 接线 ----------------------------------------------------------

    def _base_loss(self) -> nn.Module:
        return (
            self.loss.loss
            if isinstance(self.loss, BDWeightedDeepSupervisionWrapper)
            else self.loss
        )

    def validation_step(self, batch: dict) -> dict:
        """验证损失统一按**未加权**（全 1 权重）计算。

        语义选择：validation loss = 原生 DC_and_CE（全 1 权重的加权 loss 与其
        等价，e1b 验收 1 已证），理由：验证 batch 的 case 权重不参与 val_loss，
        W/U 两臂 val_loss 同义可比，且与 nnU-Net 原生 val_loss 口径一致。
        先前继承的 validation_step 直接调 self.loss，而 W 只在 train_step 更新
        ——验证损失会串用上一个训练 batch 的权重。本实现显式置全 1 并在返回后
        恢复，训练权重不受影响。注意：e1c 既有训练日志的 val_loss 是旧口径
        （上一个训练 batch 的权重），不可与新日志直接对比。
        """
        loss_fn = self._base_loss()
        saved = loss_fn.W
        n = batch["data"].shape[0]
        loss_fn.W = torch.ones(n, saved.shape[1], device=saved.device)
        try:
            return super().validation_step(batch)
        finally:
            loss_fn.W = saved

    def train_step(self, batch: dict) -> dict:
        """权重按 batch['keys']（case_id）查 manifest 生成 [B, C] 张量。

        loss 模块持有的 W 模板按 batch 实际 case 替换（shuffle 后权重跟随
        case，不是 batch 位置——e1b 验收 2）。
        """
        keys = batch.get("keys")
        data = batch["data"]
        target = batch["target"]
        data = data.to(self.device, non_blocking=True)
        if isinstance(target, list):
            target = [i.to(self.device, non_blocking=True) for i in target]
        else:
            target = target.to(self.device, non_blocking=True)

        if keys is not None and self._bd_manifest is not None:
            w = weights_for_batch([str(k) for k in keys], self._bd_manifest)
            loss_fn = (
                self.loss.loss
                if isinstance(self.loss, BDWeightedDeepSupervisionWrapper)
                else self.loss
            )
            loss_fn.W = w.to(self.device)

        self.optimizer.zero_grad(set_to_none=True)

        amp_ctx = (
            autocast(self.device.type, enabled=True)
            if self.device.type == "cuda"
            else dummy_context()
        )
        with amp_ctx:
            output = self.network(data)
            loss = self.loss(output, target)

        if self.grad_scaler is not None:
            self.grad_scaler.scale(loss).backward()
            self.grad_scaler.unscale_(self.optimizer)
            torch.nn.utils.clip_grad_norm_(self.network.parameters(), 12)
            self.grad_scaler.step(self.optimizer)
            self.grad_scaler.update()
        else:
            loss.backward()
            torch.nn.utils.clip_grad_norm_(self.network.parameters(), 12)
            self.optimizer.step()
        return {"loss": loss.detach().cpu().numpy()}


class nnUNetTrainer_BDWeighted5epochs(nnUNetTrainer_BDWeighted):  # noqa: N801 — nnU-Net 命名约定
    """5 epoch 冒烟变体（D1 验收：冒烟必须运行真正的加权 trainer）。"""

    def __init__(self, plans: dict, configuration: str, fold: int, dataset_json: dict,
                 device: torch.device = DEFAULT_DEVICE):
        super().__init__(plans, configuration, fold, dataset_json, device)
        self.num_epochs = 5


class nnUNetTrainer_BDIdentity(nnUNetTrainer_BDWeighted):  # noqa: N801 — nnU-Net 命名约定
    """e1c U 臂（未加权对照）trainer：与 W 共用同一损失类与 train_step，仅类名与
    BD_ARM 不同。

    - 权重来源：U 全 1 manifest（eval/e1c_u_weight_manifest.json，arm_id="u"，
      全部权重 1.0）——加载时校验全 1，非全 1 即拒绝。全 1 时损失与原生
      nnU-Net DC_and_CE 等价（e1b 验收 1），U 与 W 的唯一差别是权重值。
    - 隔离：nnU-Net 输出目录按 trainer 类名建
      （nnUNetTrainer_BDIdentity__nnUNetPlans__3d_lowres），与 W 臂的
      nnUNetTrainer_BDWeighted__… 分离，checkpoint 不互覆。
    """

    BD_ARM = "u"


class nnUNetTrainer_BDIdentity5epochs(nnUNetTrainer_BDIdentity):  # noqa: N801 — nnU-Net 命名约定
    """U 臂 5 epoch 冒烟变体。"""

    def __init__(self, plans: dict, configuration: str, fold: int, dataset_json: dict,
                 device: torch.device = DEFAULT_DEVICE):
        super().__init__(plans, configuration, fold, dataset_json, device)
        self.num_epochs = 5
