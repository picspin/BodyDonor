"""e1b 加权训练器核心（M7-NEXT-PLAN §1.4 第 2 项，用户已定 D2/D6）。

按修正后的协议 §6 实现 sample×class 加权 loss 消费：

- CE 逐体素加权：体素权重 = 该体素 GT 类的权重，逐样本内归一化加权均值。
- Dice 按类加权取负：DiceScore 为正分数，loss 中 ``-weight_dice · DiceScore``；
  ``batch_dice=False`` 逐样本口径；"unknown" 位置 W=1。
- 深监督：``L = Σd factor_d · mean_b(loss_d[b])``，factor 沿用 plans
  （``1/2^i``，末层 0，归一化）。
- **先得 batch 标量 loss 再乘平均权重不接受**（D2）。

torch 仅在 .venv-nnunet 可用；本模块由该 venv 下的测试与 trainer 导入。
纯函数（权重张量构造 / 加权 loss）与 manifest 校验在此，nnUNetTrainer 子类
在 scripts/nnunet_trainers/nnunet_trainer_bd_weighted.py（nnU-Net venv
可发现的子包路径）。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

# e1b 消费的 manifest 版本（v2 = 0.2 第 15 类语义修正后）
BD_MANIFEST_VERSION = 2

BD_WEIGHTED_LOSS_CLS_NAME = "BDWeightedDeepSupervisionWrapper"

# e1c W 臂运行身份 pin（用户决定 3）：e1b v2 manifest 的 manifest_sha256。
# 与 config/e1c_frozen_config.yaml arms.w.manifest_sha256 一致（测试断言）。
E1C_W_MANIFEST_SHA256 = "98ff4d5c46a5a38b549593039cac8adbbfec6ae7760342319c03a00ab19f0f4f"

# e1c 冻结配置 config/e1c_frozen_config.yaml 的文件 sha256（U1：训练入口核对；
# 改配置即破冻结，入口拒绝启动）。
E1C_FROZEN_CONFIG_SHA256 = "0ae1c71109bda98f266c27e79abd9f963f2e747f56213a38542a86571ce36315"

# e1c 种子对验证（2026-12-17 预注册）：冻结原件 + 两份种子变体（seed 12346/12347，除种子与
# 输出路径外与原件一致）。训练入口 --config 所选文件 sha 须 ∈ 本集合；改任一文件即破冻结。
E1C_CONFIG_SHA256_ALLOWLIST = frozenset({
    E1C_FROZEN_CONFIG_SHA256,
    "d03d1146dc7f24c054ed6e7f8c67918ccf59ef1007a52f3cc8ac2d3f8536f007",  # e1c_seedpair_12346.yaml
    "eab21b9768cc929a03fa9a0cb77ec7535ed8eb93ddb9bc5b3fe245c8f2d9ae16",  # e1c_seedpair_12347.yaml
})


def file_sha256(path: Path) -> str:
    """文件 sha256（64 hex）。"""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _weighted_loss_cls():
    """BDWeightedDeepSupervisionWrapper 类（torch 侧，延迟导入）。

    以子包模块名导入（scripts/nnunet_trainers/，nnUNet_extTrainer 的
    recursive_find_python_class 递归子包同款 sys.path 机制）——与测试/
    nnU-Net 发现路径同一个 module 对象，避免平铺/包双路径产生第二个
    module 对象（isinstance 失败）。
    """
    import sys as _sys

    scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
    if str(scripts_dir) not in _sys.path:
        _sys.path.insert(0, str(scripts_dir))
    from nnunet_trainers import nnunet_trainer_bd_weighted as _m

    return _m.BDWeightedDeepSupervisionWrapper


def weights_for_batch(case_ids: list[str], manifest: dict[str, Any]) -> Any:
    """batch 的 (B, C=16) 权重张量（torch；背景恒 1，"unknown" → 1）。

    按 case_id 查 manifest['weights']——不是 batch 位置（e1b 验收 2：shuffle
    后权重跟随 case）。缺 case / 缺类即 raise，不静默补值。
    """
    import torch

    from .distill_data import DISTILL_CLASSES

    # one-hot 通道 c = label 值 c（label_manager.all_labels = 排序后的 label 值
    # [1..15]）；类名按 label 值序（= dataset.json labels 序），不是字母序
    d15 = [DISTILL_CLASSES[i] for i in sorted(DISTILL_CLASSES)]
    weights = manifest["weights"]
    out = torch.ones(len(case_ids), 16)
    for b, cid in enumerate(case_ids):
        per_class = weights.get(cid)
        if per_class is None:
            raise RuntimeError(
                f"case {cid} 不在 weight manifest 中（缺 case 不静默补值）"
            )
        missing = [c for c in d15 if c not in per_class]
        if missing:
            raise RuntimeError(
                f"manifest 缺类（case {cid}）：{missing}（缺类不静默补值）"
            )
        for i, cls in enumerate(d15, start=1):
            w = per_class[cls]
            out[b, i] = 1.0 if w == "unknown" else float(w)
    return out


def weights_for_case(case_id: str, manifest: dict[str, Any]) -> dict[str, float | str]:
    """单 case 的权重行（缺 case 即 raise）。"""
    row = manifest["weights"].get(case_id)
    if row is None:
        raise RuntimeError(
            f"case {case_id} 不在 weight manifest 中（缺 case 不静默补值）"
        )
    return row


def load_manifest_checked(
    path: Path,
    *,
    expect_manifest_version: int = BD_MANIFEST_VERSION,
    expect_file_sha256: str | None = None,
    expect_arm_id: str | None = None,
) -> dict[str, Any]:
    """读 manifest + 双重哈希校验（文件 sha256 + manifest_sha256 自校验）。

    任一不符即 raise，不回落（e1b 输入清单：manifest_sha256 与文件哈希双重
    校验，任一不符即失败、不回落）。expect_arm_id 给出时校验 arm_id（W/U
    两臂取不同值，协议 §6 cache_isolation）。
    """
    if not path.exists():
        raise RuntimeError(f"weight manifest 缺失：{path}")
    file_sha = hashlib.sha256(path.read_bytes()).hexdigest()
    if expect_file_sha256 is not None and file_sha != expect_file_sha256:
        raise RuntimeError(
            f"manifest 文件哈希不符：expect {expect_file_sha256[:16]}… actual {file_sha[:16]}…"
            "（任一不符即失败，不回落）"
        )
    manifest = json.loads(path.read_text(encoding="utf-8"))
    load_manifest_checked_doc(
        manifest,
        expect_manifest_version=expect_manifest_version,
        expect_arm_id=expect_arm_id,
    )
    # manifest_sha256 自校验（canonical JSON 除自身外的哈希）
    claimed = manifest.get("manifest_sha256")
    actual = manifest_content_sha256(manifest)
    if claimed != actual:
        raise RuntimeError(
            f"manifest_sha256 自校验不符：expect {str(claimed)[:16]}… actual {actual[:16]}…"
        )
    return manifest


def manifest_content_sha256(manifest: dict[str, Any]) -> str:
    """按内容重算 manifest_sha256（canonical JSON，除 manifest_sha256 字段自身）。"""
    doc_for_hash = {k: v for k, v in manifest.items() if k != "manifest_sha256"}
    canonical = json.dumps(doc_for_hash, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_manifest_checked_doc(
    manifest: dict[str, Any],
    *,
    expect_manifest_version: int = BD_MANIFEST_VERSION,
    expect_arm_id: str | None = None,
) -> None:
    """manifest 文档级校验（版本 / arm_id），不符即 raise。"""
    version = manifest.get("manifest_version")
    if version != expect_manifest_version:
        raise RuntimeError(
            f"manifest_version {version} 不受支持：e1b 消费指定版本"
            f" {expect_manifest_version}（版本不符即失败，不回落）"
        )
    if expect_arm_id is not None:
        arm = manifest.get("cache_isolation", {}).get("arm_id")
        if arm != expect_arm_id:
            raise RuntimeError(
                f"manifest arm_id {arm!r} != 期望 {expect_arm_id!r}"
                "（W/U 两臂取不同 manifest，不回落）"
            )


def manifest_is_identity(manifest: dict[str, Any]) -> bool:
    """全部权重 == 1.0（"unknown" 在 loss 中按 1 消费，也算 1）。"""
    return all(
        w == "unknown" or float(w) == 1.0
        for row in manifest["weights"].values()
        for w in row.values()
    )


def check_arm_manifest(manifest: dict[str, Any], arm: str) -> None:
    """臂与 manifest 语义绑定（e1c 双臂隔离，不符即 raise 不回落）。

    - u：arm_id 必须 "u" 且权重全 1（未加权对照）。
    - w：权重不得全 1（防 U manifest 误入 W 臂）+ 按内容重算的 manifest_sha256
      必须等于冻结 pin E1C_W_MANIFEST_SHA256（用户决定 3：运行身份）。不校验
      arm_id——e1b v2 冻结时 arm_id 记为 "u"（产物身份，已进哈希，不可改）。
    """
    identity = manifest_is_identity(manifest)
    if arm == "u":
        load_manifest_checked_doc(
            manifest, expect_manifest_version=manifest.get("manifest_version"),
            expect_arm_id="u",
        )
        if not identity:
            raise RuntimeError("U 臂 manifest 权重必须全 1（未加权对照），不回落")
    elif arm == "w":
        if identity:
            raise RuntimeError("W 臂拿到全 1 manifest（疑似 U manifest 互换），不回落")
        actual = manifest_content_sha256(manifest)
        if actual != E1C_W_MANIFEST_SHA256:
            raise RuntimeError(
                f"W 臂 manifest 内容哈希 {actual[:16]}… 不符冻结 pin "
                f"{E1C_W_MANIFEST_SHA256[:16]}…（e1c 冻结配置），不回落"
            )
    else:
        raise RuntimeError(f"未知臂 {arm!r}（只接受 'w' / 'u'）")


def seed_everything(seed: int) -> None:
    """固定 python/numpy/torch 种子 + cudnn 确定性（e1c W/U 同种子）。"""
    import random

    import numpy as np
    import torch

    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)
    torch.backends.cudnn.deterministic = True
    torch.backends.cudnn.benchmark = False


def require_frozen_launch(num_epochs: int, env: Any) -> None:
    """e1c U1 trainer 侧：全预算（≥1000 epoch）BD trainer 必须经
    run_nnunet_stage2b train（冻结配置 + prelaunch 核对通过后设
    BD_E1C_FROZEN_CHECKED=所选配置 sha，须 ∈ E1C_CONFIG_SHA256_ALLOWLIST）启动；
    直跑 nnUNetv2_train 即拒绝。5 epoch 冒烟变体不受限。"""
    if num_epochs < 1000:
        return
    got = env.get("BD_E1C_FROZEN_CHECKED", "")
    if got not in E1C_CONFIG_SHA256_ALLOWLIST:
        raise RuntimeError(
            "BD_E1C_FROZEN_CHECKED 期望 ∈ 冻结配置 allowlist（"
            + ", ".join(sorted(s[:16] + "…" for s in E1C_CONFIG_SHA256_ALLOWLIST))
            + f"）实际 {got[:16] or '(未设)'}"
            "：e1c 全训须经 scripts/run_nnunet_stage2b.py train 启动（冻结配置 + "
            "e1c_prelaunch_check 核对），拒绝绕过"
        )


E1C_RESULTS_ROOT_ENV = "BD_E1C_EXPECTED_RESULTS_ROOT"


def require_expected_results_root(
    output_folder: str | None, env: Any, num_epochs: int | None = None
) -> None:
    """e1c 全训修复：trainer 实际输出位置必须在包装经专用通道
    BD_E1C_EXPECTED_RESULTS_ROOT 传入的 results root 之下（= --results-root，train 时已
    与冻结配置 output_dir 核对）。不走普通 nnUNet_results——那正是被 scripts/ 模块顶层
    赋值劫持的通道（2026-12-10 W 臂写进 /tmp）。未设期望根：全预算（≥1000 epoch）拒绝，
    冒烟/直接实例化放行。"""
    want = env.get(E1C_RESULTS_ROOT_ENV, "")
    if not want:
        if num_epochs is not None and num_epochs >= 1000:
            raise RuntimeError(
                f"{E1C_RESULTS_ROOT_ENV} 未设：e1c 全训须经 scripts/run_nnunet_stage2b.py "
                "train --results-root 启动，拒绝在未核对的位置训练"
            )
        return
    root = Path(want).expanduser().resolve()
    got = Path(output_folder).expanduser().resolve() if output_folder else None
    if got is None or not got.is_relative_to(root):
        raise RuntimeError(
            f"{E1C_RESULTS_ROOT_ENV} 期望输出在 {root} 之下，实际 {got or '(未设 nnUNet_results)'}"
            "：nnUNet_results 被改写（检查 scripts/ 模块导入副作用），拒绝训练"
        )

def write_run_manifest(
    path: Path,
    *,
    run_id: str,
    weight_manifest_path: Path,
    arm_id: str,
    trainer: str = "nnUNetTrainer_BDWeighted",
) -> Path:
    """不可变 run manifest（M7-NEXT-PLAN §1.4 第 4 项：批次级证据的持久事实源）。

    - 训练批次不能伪造 DecisionTrace 的 series_id/mask_version_id——批次级
      证据（manifest 哈希、trainer、arm_id）落本 manifest。
    - 不可变：路径已存在即 raise（不原地改写既有 manifest；不同 run 用
      不同路径）。
    """
    manifest_path = Path(path)
    if manifest_path.exists():
        raise RuntimeError(f"run manifest 已存在（不可变，不覆盖）：{manifest_path}")
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "run_id": run_id,
        "arm_id": arm_id,
        "trainer": trainer,
        "weight_manifest_path": str(weight_manifest_path),
        "weight_manifest_sha256": file_sha256(Path(weight_manifest_path)),
        "data_source": "e1a_frozen_train_pool(Dataset501_BodyDonorDistill)",
    }
    manifest_path.write_text(
        json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return manifest_path


__all__ = [
    "BD_MANIFEST_VERSION",
    "BD_WEIGHTED_LOSS_CLS_NAME",
    "E1C_CONFIG_SHA256_ALLOWLIST",
    "E1C_FROZEN_CONFIG_SHA256",
    "E1C_W_MANIFEST_SHA256",
    "check_arm_manifest",
    "file_sha256",
    "load_manifest_checked",
    "load_manifest_checked_doc",
    "manifest_content_sha256",
    "manifest_is_identity",
    "require_frozen_launch",
    "seed_everything",
    "weights_for_batch",
    "weights_for_case",
    "write_run_manifest",
]
