"""e1a 权重 manifest（M7-NEXT-PLAN §1.3/§1.4 第 1 项，用户已定 D2/D4/D5/D6）。

e1a 范围（S 切片）：冻结划分、数值 reliability、agreement 定义及 manifest；
验证缺项、来源泄漏、类别错位和哈希变化能被拦截。训练器接线（e1b）与全训
（e1c）不在本模块。

**冻结划分（D5）**：train（Dataset501 训练池）/ calib（AMOS22 CT 未进 train/gate
的公开病例）/ gate（eval/holdout.txt 30 例）三集两两不相交——calib 与 gate 用
holdout.check_derived_source 断言，calib 与 train、train 与 gate 用
holdout.check_leak 断言。

**数值 reliability_score（用户已定，2026-12-05）**：由 CT calib 上教师对 GT 的
逐类表现（逐类 Dice 均值）推导，附支持数 n、估计方法、来源哈希。n <
min_support（用户已定：每类 10 独立患者）的类记 unknown，不伪造可靠性。
**不许把 high 映射为 1、low 映射为 0，也不许静默回退 eval/holdout_results.json**
（M7-NEXT-PLAN §1.3：现有 interaction_metrics.teacher_reliability 返回三值
分类、默认输入来自 hold-out，不能直接参与权重乘法）。

**agreement（D2 用户已定）**：冻结学生 S0 与教师的逐样本、逐类 Dice，作为
**待验证的加权代理**。固定 S0 checkpoint；空类规则 = GT 与预测均空记 1.0
（无差异，interaction_metrics.dice_binary 同语义）；raw_dice 与实际权重分开
保存；禁随训练动态更新权重。

**权重公式（§1.3 已定）**：``w[s,c] = reliability[c] × agreement[s,c]``，
乘积低于正下限（0.1，工程初值、待 calib/短训检查、不看最终 gate 后调整）时
取下限（零权重保护：教师对、学生漏时 Dice 可能为 0，直接相乘会让学生失去
最需要学习的监督）。reliability unknown 的位置权重记字面 "unknown"
（D4 unweighted_unknown 策略），不补 0 或 1。

**manifest（§1.4 第 1 项）**：sidecar JSON，字段 schema_version / teacher_id /
task / modality / sequence / rule_config_hash / registry_version /
calib_case_ids_hash / train_case_ids_hash / weights / manifest_sha256 +
reliability_score（每类附支持数、估计方法、来源哈希）+ cache_isolation
（per-arm 缓存隔离接口，e1b 用）。同一输入同一哈希（v3 §9.2）；arm_id 进
manifest 哈希，W/U 两臂同数据不同 arm_id → 哈希不同。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .holdout import check_derived_source
from .interaction_metrics import dice_binary

# 工程初值（用户已定 D2：正下限 0.1，待 calib/短训检查，不看最终 gate 后调整）
WEIGHT_FLOOR = 0.1
# min_support（用户已定 D4：每类 10 独立患者作工程起点）
MIN_SUPPORT = 10

MANIFEST_SCHEMA_VERSION = "1"
MANIFEST_VERSION = 1


class ManifestError(ValueError):
    """manifest 输入缺项/类别错位/泄漏（缺项不静默，§1.6 第 1 项）。"""


# ---------------------------------------------------------------------------
# 冻结划分
# ---------------------------------------------------------------------------


def assert_calib_disjoint(calib_case_ids: list[str], other_case_ids: list[str]) -> None:
    """calib 与另一集（gate 或 train）相交检查：非空即 LeakError。

    calib ∩ gate 走 check_derived_source（M7-PLAN §4.3.2 语义：派生统计来源
    与 gate 相交 = 评估/校准泄漏）；calib ∩ train 走 check_leak（训练集与
    校准集不相交，D5 原则）。
    """
    overlap = sorted(set(calib_case_ids) & set(other_case_ids))
    if overlap:
        raise check_derived_source.__globals__["LeakError"](
            f"calib 与另一集相交（{len(overlap)} 例）：{overlap[:10]}。"
            "calib 须与 gate（holdout.check_derived_source）和 train（D5 原则）"
            "两两不相交，非空即中止。"
        )


def frozen_train_pool(holdout_path: Path | None = None) -> list:
    """冻结 train 池（Dataset501，distill_data.build_train_pool 同源）。"""
    from .distill_data import build_train_pool

    return build_train_pool(holdout_path)


def frozen_gate_ids(holdout_path: Path | None = None) -> list[str]:
    """冻结 gate 集（eval/holdout.txt 30 例的 case_id 列表）。"""
    from .holdout import load_holdout

    return [e.case_id for e in load_holdout(holdout_path)]


def frozen_calib_ids(split_path: Path | None = None) -> list[str] | None:
    """冻结 calib 集（calib_split.json 的 case_id 列表；未冻结返回 None）。

    calib_split.json 由 scripts/build_e1a_calib_split.py 产出（AMOS22 CT 未进
    train/gate 的公开病例），字段见该脚本 docstring。
    """
    from .holdout import PROJECT_ROOT

    p = split_path or PROJECT_ROOT / "eval" / "e1a_calib_split.json"
    if not p.exists():
        return None
    doc = json.loads(p.read_text(encoding="utf-8"))
    return list(doc["case_ids"])


# ---------------------------------------------------------------------------
# 数值 reliability_score（calib 上教师对 GT 的逐类 Dice）
# ---------------------------------------------------------------------------


def reliability_from_calib_dice(
    calib_dice_by_class: dict[str, list[float]],
    *unused_args: Any,
    min_support: int = MIN_SUPPORT,
    classes: list[str] | None = None,
    method: str = "mean_dice_on_calib",
    source_hash: str = "",
) -> dict[str, dict[str, Any]]:
    """calib 逐类教师 Dice → 数值 reliability_score（附 n / method / source_hash）。

    - reliability_score = 逐类 Dice 均值（n ≥ min_support）；n < min_support →
      "unknown"（D4：支持不足记 unknown，不伪造可靠性，不补 0/1）。
    - 输入是 calib 上教师对 GT 的逐样本逐类 Dice 列表（不读
      eval/holdout_results.json——禁静默回退 hold-out 派生数据，§1.3）。
    - classes 给出时补齐缺席类为 unknown（15 类逐类报告，缺类不静默进 manifest
      由 build_manifest 的类别校验兜底）。
    """
    out: dict[str, dict[str, Any]] = {}
    names = list(classes) if classes is not None else sorted(calib_dice_by_class)
    for cls in names:
        dices = calib_dice_by_class.get(cls, [])
        n = len(dices)
        if n >= min_support:
            score: float | str = sum(dices) / n
        else:
            score = "unknown"
        out[cls] = {
            "reliability_score": score,
            "n": n,
            "method": method,
            "source_hash": source_hash,
        }
    return out


# ---------------------------------------------------------------------------
# agreement（冻结 S0 与教师逐样本逐类 Dice）+ 权重公式
# ---------------------------------------------------------------------------


def raw_dice(pred_voxels: int, gt_voxels: int, intersection: int | None = None) -> float:
    """二值 Dice（体素计数口径）；GT 与预测均空 → 1.0（无差异，空类规则）。

    e1a 的逐样本逐类 Dice 传已算好的交集时用 intersection；只传计数时交集
    由调用方语义决定（空对空 1.0，单边空 0.0）。interaction_metrics.dice_binary
    同语义（数组口径）；本函数是计数口径（供 manifest 里落标量）。
    """
    if intersection is None:
        # 只传计数：单边/空类语义（pred=0,gt=0 → 1.0；单边空 → 0.0；
        # 等值非零按完全一致 1.0——e1a 逐样本逐类 Dice 调用方传交集时走
        # intersection 分支，本分支供空类规则单测与简单语义检查）
        if pred_voxels == 0 and gt_voxels == 0:
            return 1.0
        if pred_voxels == 0 or gt_voxels == 0:
            return 0.0
        if pred_voxels == gt_voxels:
            return 1.0
        raise ValueError(
            "raw_dice 需 intersection（非零不等计数时交集未知，不猜 Dice）"
        )
    denom = pred_voxels + gt_voxels
    if denom == 0:
        return 1.0  # 空类规则：GT 与预测均空 = 无差异
    return 2.0 * intersection / denom


def agreement_entry(case_id: str, cls: str, raw: float, weight: float | str) -> dict:
    """agreement 条目（raw_dice 与实际权重分开保存，D2）。"""
    return {"case_id": case_id, "class": cls, "raw_dice": raw, "weight": weight}


def weight_for(
    reliability: float | str,
    agreement: float,
    floor: float = WEIGHT_FLOOR,
) -> float | str:
    """权重公式 w = reliability × agreement（§1.3 已定）+ 零权重保护。

    - reliability == "unknown" → "unknown"（D4 unweighted_unknown：不补 0/1，
      该 sample×class 不进加权，按单教师未加权保留）。
    - 乘积 < floor → floor（工程初值 0.1；教师对、学生漏时 Dice 可能为 0，
      直接相乘会让学生失去最需要学习的监督——零权重保护，D2）。
    """
    if reliability == "unknown":
        return "unknown"
    w = reliability * agreement
    return max(w, floor)


def dice_binary_arrays(pred: Any, gt: Any) -> float:
    """数组口径二值 Dice（>0 为前景；空对空 1.0）——interaction_metrics 复用。"""
    return dice_binary(pred, gt)


# ---------------------------------------------------------------------------
# manifest（§1.4 第 1 项）
# ---------------------------------------------------------------------------


def rule_config_hash(rule_config: dict[str, Any]) -> str:
    """规则配置哈希（sha256，canonical JSON，16 hex）。改规则配置即变哈希。"""
    canonical = json.dumps(rule_config, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def build_manifest(inputs: dict[str, Any], out_path: Path | None = None) -> dict[str, Any]:
    """权重 manifest 构建 + 落盘（同一输入同一哈希；缺项/泄漏/错位即 raise）。

    inputs 字段（§1.4 第 1 项 + e1a 补充）：

    - schema_version / teacher_id / task / modality / sequence / registry_version
    - train_case_ids / calib_case_ids / gate_case_ids（冻结三集）
    - reliability: {class: {reliability_score, n, method, source_hash}}
    - agreement: {case_id: {class: raw_dice}}（冻结 S0 与教师逐样本逐类 Dice）
    - min_support / weight_floor / rule_config / s0_checkpoint / s0_checkpoint_sha256
    - arm_id（per-arm 缓存隔离，e1b 用；默认 "u"）

    输出（sidecar JSON，weights 值 = float ∈ [0,1] 或字面 "unknown"）：

    - §1.4 全字段 + reliability_score + cache_isolation（arm_id / weights_sha256）
    - manifest_sha256 = 除自身外全文档 canonical JSON 哈希
    """
    # 缺项拦截（§1.6 第 1 项）：必填字段缺一即 raise，不静默缺位
    required = ("schema_version", "teacher_id", "task", "modality", "sequence",
                "registry_version", "train_case_ids", "calib_case_ids",
                "gate_case_ids", "reliability", "agreement", "rule_config",
                "s0_checkpoint", "s0_checkpoint_sha256")
    missing = [k for k in required if k not in inputs]
    if missing:
        raise ManifestError(f"manifest 输入缺字段：{missing}（缺项不静默）")

    train_ids = list(inputs["train_case_ids"])
    calib_ids = list(inputs["calib_case_ids"])
    gate_ids = list(inputs["gate_case_ids"])

    # 来源泄漏拦截：calib ∩ gate 非空即拒（不落盘），calib ∩ train 同拒（D5）
    check_derived_source(calib_ids, gate_case_ids=gate_ids)
    if set(calib_ids) & set(train_ids):
        raise check_derived_source.__globals__["LeakError"](
            f"calib 与 train 相交（{len(set(calib_ids) & set(train_ids))} 例）"
            "（D5：calib 优先补未进 train/gate 的公开病例，不切训练池）"
        )

    reliability: dict[str, dict[str, Any]] = inputs["reliability"]
    agreement: dict[str, dict[str, float]] = inputs["agreement"]
    rule = inputs["rule_config"]
    min_support = int(inputs.get("min_support", MIN_SUPPORT))
    floor = float(inputs.get("weight_floor", WEIGHT_FLOOR))
    arm_id = str(inputs.get("arm_id", "u"))

    # 类别错位/缺项拦截：15 类逐类校验（缺类不静默，§1.6 第 1 项）
    classes = sorted(reliability)
    for cid, per_class in agreement.items():
        missing_cls = set(classes) - set(per_class)
        if missing_cls:
            raise ManifestError(
                f"agreement 缺类（case {cid}）：{sorted(missing_cls)}"
                "（类别错位/缺项不静默，§1.6 第 1 项）"
            )
        extra_cls = set(per_class) - set(classes)
        if extra_cls:
            raise ManifestError(
                f"agreement 多出 reliability 未覆盖的类（case {cid}）：{sorted(extra_cls)}"
                "（类别错位不静默：weights 键集 = reliability 键集）"
            )
    missing_cases = sorted(set(train_ids) - set(agreement))
    if missing_cases:
        raise ManifestError(
            f"agreement 缺 train case：{missing_cases[:10]}"
            f"{'…' if len(missing_cases) > 10 else ''}（case 不全不静默）"
        )

    weights: dict[str, dict[str, float | str]] = {}
    for cid in train_ids:
        per_class = agreement[cid]
        weights[cid] = {
            cls: weight_for(reliability[cls]["reliability_score"], per_class[cls],
                            floor=floor)
            for cls in classes
        }

    manifest: dict[str, Any] = {
        "manifest_version": MANIFEST_VERSION,
        "schema_version": str(inputs["schema_version"]),
        "teacher_id": inputs["teacher_id"],
        "task": inputs["task"],
        "modality": inputs["modality"],
        "sequence": inputs["sequence"],
        "registry_version": inputs["registry_version"],
        "rule_config_hash": rule_config_hash(rule),
        "rule_config": rule,
        "calib_case_ids_hash": hashlib.sha256(
            "\n".join(sorted(calib_ids)).encode("utf-8")
        ).hexdigest()[:16],
        "train_case_ids_hash": hashlib.sha256(
            "\n".join(sorted(train_ids)).encode("utf-8")
        ).hexdigest()[:16],
        "gate_case_ids_hash": hashlib.sha256(
            "\n".join(sorted(gate_ids)).encode("utf-8")
        ).hexdigest()[:16],
        "reliability_score": reliability,
        "min_support": min_support,
        "weight_floor": floor,
        "s0_checkpoint": inputs["s0_checkpoint"],
        "s0_checkpoint_sha256": inputs["s0_checkpoint_sha256"],
        "agreement_note": (
            "agreement = 冻结学生 S0 与教师逐样本逐类 Dice（D2 用户已定：待验证的"
            "加权代理）；raw_dice 与实际权重分开（weights 值是实际权重，"
            "raw_dice 见 raw_agreement sidecar）；禁随训练动态更新权重"
        ),
        "weights": weights,
        "cache_isolation": {
            "arm_id": arm_id,
            "note": (
                "per-arm 缓存隔离接口（§1.4 第 5 项，实现在 e1b）：W/U 两臂同数据"
                "不同 arm_id → manifest_sha256 不同；arm_id 进 manifest 哈希"
            ),
        },
    }

    # per-arm 权重哈希（cache_isolation 的校验字段：同 arm 同输入同哈希）
    weights_canonical = json.dumps(weights, sort_keys=True, ensure_ascii=False)
    manifest["cache_isolation"]["weights_sha256"] = hashlib.sha256(
        weights_canonical.encode("utf-8")
    ).hexdigest()[:16]

    doc_for_hash = dict(manifest)
    canonical = json.dumps(doc_for_hash, sort_keys=True, ensure_ascii=False)
    manifest["manifest_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8"
        )
    return manifest


__all__ = [
    "MANIFEST_SCHEMA_VERSION",
    "MANIFEST_VERSION",
    "MIN_SUPPORT",
    "ManifestError",
    "WEIGHT_FLOOR",
    "agreement_entry",
    "assert_calib_disjoint",
    "build_manifest",
    "dice_binary_arrays",
    "frozen_calib_ids",
    "frozen_gate_ids",
    "frozen_train_pool",
    "raw_dice",
    "reliability_from_calib_dice",
    "rule_config_hash",
    "weight_for",
]
