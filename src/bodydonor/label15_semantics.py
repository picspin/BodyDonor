"""AMOS 第 15 类标注语义修正（0.2，2026-12-06）。

协议 v1 称"AMOS 1–15 与项目 15 类完全一致、零映射成本"是错的：AMOS label 15
是 **prostate/uterus**（男 prostate、女 uterus，eval/evaluate_holdout.py L56
记录），项目输出类则是 prostate。reliability 推导前逐例判定标注语义，
**不许猜**；无法从证据判定的记 unknown，不纳入 prostate 可靠性计算。

证据（本机 calib 25 例亲测，呈双峰、无边界例）：

- 教师前列腺检出（dice > 0）且 GT label 15 质心在膀胱（label 14）**下方**
  （z 差 < 0）→ prostate（前列腺在膀胱后下方）。
- 教师前列腺未检出且质心在膀胱**上方**（z 差 > 0）→ uterus（子宫在膀胱上方）。
- 两证据矛盾或缺失 → unknown（amos_0104 GT 完全不含 label 15，无第 15 类 GT）。
"""

from __future__ import annotations

from typing import Any

# 语义修正后的 reliability[prostate]（calib 18 例明确 prostate GT，2026-12-06 亲测；
# v1 的 0.5731 / n=25 含 6 例 uterus GT 错误计入，作废另存不覆盖）
REAL_V2_PROSTATE: dict[str, Any] = {
    "reliability_score": 0.740475,
    "n": 18,
    "method": "mean_dice_on_calib_teacher_vs_gt_label15_prostate_only",
    "note": (
        "0.2 第 15 类语义修正：AMOS label 15 = prostate(男)/uterus(女)；"
        "18 例教师检出+质心在膀胱下方 = prostate；6 例教师未检出+质心在膀胱上方"
        " = uterus（不纳入）；amos_0104 GT 无 label 15（不纳入）。"
        "v1 的 0.5731/n=25 含 uterus GT 错误计入，作废另存。"
    ),
}


def judge_label15(
    teacher_prostate_dice: float | None,
    centroid_z_delta: float | None,
) -> str:
    """逐例标注语义判定（证据双峰，不许猜）。

    - teacher_prostate_dice > 0 且 centroid_z_delta < 0 → "prostate"
    - teacher_prostate_dice == 0 且 centroid_z_delta > 0 → "uterus"
    - 证据矛盾或缺失 → "unknown"
    """
    if teacher_prostate_dice is None or centroid_z_delta is None:
        return "unknown"
    detected = teacher_prostate_dice > 0.0
    below_bladder = centroid_z_delta < 0.0
    if detected and below_bladder:
        return "prostate"
    if not detected and not below_bladder:
        return "uterus"
    return "unknown"


def reliability_prostate_fixed(
    dices_by_semantics: dict[str, list[float]],
) -> tuple[float, int]:
    """只按明确有效的 prostate GT 计算 reliability（unknown 例不纳入）。

    返回 (reliability, n)；无有效样本 → ("unknown", 0)。
    """
    valid = dices_by_semantics.get("prostate", [])
    n = len(valid)
    if n == 0:
        return "unknown", 0  # type: ignore[return-value]
    return sum(valid) / n, n


__all__ = [
    "REAL_V2_PROSTATE",
    "judge_label15",
    "reliability_prostate_fixed",
]
