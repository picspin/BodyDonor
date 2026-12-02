"""M6-a：交互轨迹结构化——provenance.interactionMetrics（过程级指标）。

M5-e 的 provenance {sessionId, baselineTeacherVersion, prompts[],
acceptedClasses[]} 只存档不计算；本模块把 M5-d 推理调度已经产出的中间变量
（每步草稿、放弃事件、提示数）累积成 per-class 过程指标，不改变 provenance
的合规语义（nnInteractive 产物仍不进蒸馏训练集，消费方只读本指标）：

    {"<class>": {
        "numPrompts": int,            # 该类推理输入的提示数（最后一次全量）
        "convergenceSteps": int|null, # 连续 2 步 1−perStepDeltaDice < τ 的步数
        "perStepDeltaDice": [float],  # Dice(draft_{i-1}, draft_i)，草稿间相似度
        "finalLocalDice": float|null, # 最终 mask vs 教师基线（结果级，带标记）
        "teacherReliability": "high"|"low",
        "abandonedAttempts": int,     # M5-b 放弃本类次数
        "metricsVersion": int,        # 指标口径版本（2 = 1−Dice 收敛口径）
    }}

诚实边界（~/M6-PLAN.md M6-a v2 修正）：
- perStepDeltaDice 是草稿间差异（draft_{i-1} vs draft_i），**绝不用教师
  mask 当伪真值算 ΔDice**——M4 实测教师在 prostate 0.5914、AMOS 5/15
  整类漏检、39/117 低频类不可靠；教师作为真值参照会系统性误导。第 1 步
  没有前驱草稿，不产生 delta（perStepDeltaDice 长度 = 推理步数 − 1）。
- finalLocalDice 保留 vs 教师的结果级语义，但必须带 teacherReliability
  标记：高风险类（prostate + 39/117 低频名单）为 "low"（M6-b 对这些类
  的 finalLocalDice 降权或不使用）。
- tracker 是采集期内存缓冲（进程内按 series 实例化）：重启后草稿历史
  丢失——M6-b 起标量状态（abandonedAttempts / numPrompts）经
  restore_tracker_from_metrics 从落盘 provenance 恢复（app._interaction_tracker
  惰性恢复，同 series 最新 MaskVersion 的 interactionMetrics）；草稿序列
  （drafts）不在落盘产物里，不造假重建，恢复后草稿间 delta 从新序列重算。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

# 指标口径版本（M7-INSTITUTION §4.1.1）：perStepDeltaDice 一直是草稿间相似度
# Dice(draft_{i-1}, draft_i)，但收敛判定方向 v1 是错的（相似度 < τ 即收敛——
# 实为最大不稳定）。v2（当前）改用 1−Dice 口径：连续 consecutive 步
# 1−Dice < τ 即 Dice > 1−τ 时收敛。历史落库条目无 metricsVersion 键 = v1
# 口径（相似度 < τ 判收敛，方向反），新判定不得直接消费。
METRICS_VERSION = 2

# 收敛判定：连续 2 步草稿间差异度 1−Dice < τ（等价 Dice > 1−τ；M7-INSTITUTION
# §4.1.1 修复口径，替换 v1 的"ΔDice < τ 即收敛"反向判定）
TAU_CONVERGENCE = 0.01
CONVERGENCE_CONSECUTIVE = 2

# 教师低频类阈值（与 holdout.MIN_PER_CLASS 同口径：<10 cases 伪真值不可靠）
MIN_PER_CLASS = 10

# 显式高风险类（M4 实测：教师 prostate Dice 0.5914，学生略高于教师——
# 教师伪真值在该类不可靠，与低频无关，显式点名）
HIGH_RISK_TEACHER_CLASSES = frozenset({"prostate"})

# 教师评估产物（M4 阶段 4：117 类 per_class_cases，低频名单来源）
_TEACHER_EVAL_PATH = Path(__file__).resolve().parents[2] / "eval" / "holdout_results.json"


def dice_binary(a: np.ndarray, b: np.ndarray) -> float:
    """二值前景 Dice（>0 为前景）。两个空集定义为 1.0（无差异）。"""
    a = np.asarray(a) > 0
    b = np.asarray(b) > 0
    denom = int(a.sum()) + int(b.sum())
    if denom == 0:
        return 1.0
    return 2.0 * int((a & b).sum()) / denom


def convergence_steps(
    per_step_delta_dice: list[float],
    tau: float = TAU_CONVERGENCE,
    consecutive: int = CONVERGENCE_CONSECUTIVE,
) -> int | None:
    """收敛判定（M7-INSTITUTION §4.1.1 v2 口径）：连续 consecutive 步满足
    1−Dice < τ（即 Dice > 1−τ，草稿间几乎无变化）时返回触发步数（1-based，
    相对 delta 序列）；未收敛 None。

    per_step_delta_dice 是草稿间相似度 Dice(draft_{i-1}, draft_i)，接近 1 才
    稳定。例（τ=0.01）：
    - [0.12, 1.0, 1.0] → 第 3 步触发（第 2、3 步 1−Dice=0 < 0.01）→ 3。
    - [0.12, 1.0] → 仅 1 步满足 → None。
    - [1.0, 0.98, 1.0, 1.0] → 0.98 重置 → 第 4 步触发 → 4。
    - [0.0, 0.0]（两草稿几乎不重叠 = 最大不稳定）→ 1−Dice=1.0 ≥ τ → None。

    跨版本比较注意：本函数输出是 v2 口径步数，不得与历史 v1 口径（无
    metricsVersion 键、"相似度 < τ 判收敛"）的步数直接相减（如"DPO 后收敛
    步数下降"须声明版本差，v2 §4.1.1）。"""
    run = 0
    for i, d in enumerate(per_step_delta_dice, start=1):
        if (1.0 - d) < tau:
            run += 1
            if run >= consecutive:
                return i
        else:
            run = 0
    return None


def teacher_reliability(
    cls: str,
    per_class_case_count: dict[str, int] | None = None,
) -> str:
    """教师伪真值在该类是否可靠："low"（高风险）/ "high"。

    - 显式高风险类（prostate，M4 实测 0.5914）→ "low"。
    - 低频类（出现 case 数 < MIN_PER_CLASS，M4 阶段 4 的
      low_frequency_classes() 口径）→ "low"。
    - 计数数据缺（per_class_case_count=None 或无该类）时只按显式名单判，
      不猜数字。

    M7-S2 备注：低频与显式高风险现在是两个独立信号（见
    teacher_reliability_entry —— 低频作为独立特征返回，不再与显式 low 折
    成同一个 "low"）。本函数保留作调用方（tracker.build_metrics 打标）的
    兼容入口，语义不变。
    """
    if cls in HIGH_RISK_TEACHER_CLASSES:
        return "low"
    if per_class_case_count and per_class_case_count.get(cls, 0) < MIN_PER_CLASS:
        return "low"
    return "high"


def teacher_reliability_entry(
    cls: str,
    per_class_case_count: dict[str, int] | None = None,
    task: str = "total",
    modality: str = "ct",
    teacher: str = "totalsegmentator",
) -> dict[str, Any]:
    """教师可靠性条目（M7-S2 重构）：按 (teacher, task, modality, class) 组织。

    - 键维度：teacher/task/modality/class（四元组唯一标识一个可靠性度量；
      现有教师评估产物只有 TS total CT 117 类，其余维度如实填缺省）。
    - **n 附支持数**：per_class_case_count 里该类的 case 数（缺名单/缺类
      如实 None/0，不猜）。
    - reliability：显式高风险（prostate，M4 实测教师 prostate Dice 0.5914，
      依据见 HIGH_RISK_TEACHER_CLASSES 注释）→ "low"；低频（< MIN_PER_CLASS
      cases）→ "unknown"（支持数不足，可靠性无法判定）；缺数据 → "unknown"
      （不猜）；其余 → "high"。
    - **低频是独立特征**（low_frequency 布尔，< MIN_PER_CLASS cases），不再
      折进 reliability——同一信号不再在可靠性先验与 w4 里被重复计入为不可靠
      （消费方按需加权，w4 用 low_frequency，w1 用 reliability）。
    """
    n = None
    if per_class_case_count is not None:
        n = int(per_class_case_count.get(cls, 0))
    low_frequency = n is not None and n < MIN_PER_CLASS
    if cls in HIGH_RISK_TEACHER_CLASSES:
        reliability = "low"  # 显式依据：M4 实测教师 prostate Dice 0.5914
    elif n is None:
        reliability = "unknown"  # 缺名单/缺类：不猜，缺数据本身是信号
    elif low_frequency:
        # 支持数不足，可靠性无法判定——信号在 low_frequency（独立特征），不再折成 "low"
        reliability = "unknown"
    else:
        reliability = "high"
    return {
        "teacher": teacher,
        "task": task,
        "modality": modality,
        "class": cls,
        "n": n,
        "reliability": reliability,
        "low_frequency": low_frequency,
    }


def load_teacher_eval(
    path: Path | None = None,
) -> dict[str, int] | None:
    """教师评估的 per_class_case_count（117 类）；文件缺失/损坏返回 None。"""
    p = path or _TEACHER_EVAL_PATH
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        cases = data["gate"]["per_class_cases"]
        if isinstance(cases, dict):
            return {str(k): int(v) for k, v in cases.items()}
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    return None


@dataclass
class InteractionTracker:
    """per-series 采集缓冲：草稿序列 + 放弃计数 + 提示数（内存，不落盘）。

    - record_draft：每步推理产出新草稿时调用；上一版草稿仍在内存时直接算
      该步 delta（不重跑推理、不从事后落盘产物重建——M6-PLAN v2 实现要点）。
    - record_abandoned：M5-b「越改越差 → 放弃本类」事件（前端放弃 → 后端
      端点 → 本计数；DraftStore.discard 同语义）。
    - build_metrics：submit 时产出 provenance.interactionMetrics 的该类条目。
    """

    drafts: dict[str, list[np.ndarray]] = field(default_factory=dict)
    abandoned: dict[str, int] = field(default_factory=dict)
    prompt_counts: dict[str, int] = field(default_factory=dict)

    def record_draft(self, cls: str, draft: np.ndarray, n_prompts: int) -> float | None:
        """记录一步新草稿；有前驱草稿时返回该步 ΔDice（无前驱返回 None）。"""
        seq = self.drafts.setdefault(cls, [])
        delta: float | None = None
        if seq:
            delta = dice_binary(seq[-1], draft)
        seq.append(draft)
        self.prompt_counts[cls] = int(n_prompts)
        return delta

    def per_step_delta_dice(self, cls: str) -> list[float]:
        """草稿间 ΔDice 序列（长度 = 推理步数 − 1；第 1 步无前驱）。"""
        seq = self.drafts.get(cls, [])
        return [dice_binary(seq[i - 1], seq[i]) for i in range(1, len(seq))]

    def record_abandoned(self, cls: str) -> int:
        """放弃本类 +1（返回累计次数）。放弃后草稿序列清空（回 teacher）。"""
        self.abandoned[cls] = self.abandoned.get(cls, 0) + 1
        self.drafts.pop(cls, None)
        self.prompt_counts.pop(cls, None)
        return self.abandoned[cls]

    def build_metrics(
        self,
        cls: str,
        final_local_dice: float | None = None,
        per_class_case_count: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        """该类的 interactionMetrics 条目（M6-PLAN M6-a JSON 结构 + metricsVersion）。

        final_local_dice：调用方（submit 端点）用教师基线算出的 vs 教师
        结果级 Dice；tracker 不持教师 mask，None 时如实写 null。

        metricsVersion：指标口径版本（当前 METRICS_VERSION=2，收敛判定是
        1−Dice 口径）——历史落库条目无此键 = v1 口径（方向反），消费方据此
        区分（consumable_convergence_steps：v1 条目的 convergenceSteps 按
        缺失处理，不得被 v2 判定直接消费）。

        收敛判定用原始相似度（未舍入），round(4) 只做展示舍入——阈值边界
        （1−Dice 恰 0.01 附近）的判定不因展示精度漂移。
        """
        raw_deltas = self.per_step_delta_dice(cls)
        return {
            "numPrompts": self.prompt_counts.get(cls, 0),
            "convergenceSteps": convergence_steps(raw_deltas),
            "perStepDeltaDice": [round(d, 4) for d in raw_deltas],
            "finalLocalDice": (
                round(float(final_local_dice), 4) if final_local_dice is not None else None
            ),
            "teacherReliability": teacher_reliability(cls, per_class_case_count),
            "abandonedAttempts": self.abandoned.get(cls, 0),
            "metricsVersion": METRICS_VERSION,
        }


def consumable_convergence_steps(
    entry: dict[str, Any],
) -> int | None:
    """条目的 convergenceSteps（仅 v2 口径可消费；v1/未知版本返回 None）。

    M7-INSTITUTION §4.1.1 历史版本标注的消费侧：metricsVersion==METRICS_VERSION
    的条目收敛步数按 v2 口径（1−Dice）可信；无 metricsVersion 键（历史 v1
    落库数据，收敛判定方向反）或其他版本 → 返回 None（按缺失/未知处理，不猜、
    不直接消费）。跨版本比较不得拿 v1 步数与 v2 步数相减（v2 §4.1.1）。
    """
    if entry.get("metricsVersion") != METRICS_VERSION:
        return None
    steps = entry.get("convergenceSteps")
    if isinstance(steps, bool) or not isinstance(steps, int):
        return None
    return steps


def restore_tracker_from_metrics(
    tracker: InteractionTracker,
    class_metrics: dict[str, Any],
) -> None:
    """从落盘的 provenance.interactionMetrics 恢复 tracker 标量状态（M6-b 任务 6）。

    跨重启持久化：abandonedAttempts / numPrompts 是标量，可诚实恢复（重启后
    再 correct/submit 仍能累计到上一进程的放弃计数与提示数）；草稿序列
    （drafts）无法从 provenance 恢复——像素级历史不在落盘产物里，不造假重建
    （M6-a 诚实边界不变），恢复后 convergenceSteps/perStepDeltaDice 从新草稿
    序列重算（重启前的草稿间 delta 不可恢复，如实缺失）。

    只恢复非负 int 标量（类型异常跳过该字段——不猜）；无条目/结构异常不 raise。
    """
    if not isinstance(class_metrics, dict):
        return
    for cls, entry in class_metrics.items():
        if not isinstance(entry, dict):
            continue
        abandoned = entry.get("abandonedAttempts")
        if isinstance(abandoned, int) and not isinstance(abandoned, bool) and abandoned > 0:
            tracker.abandoned[cls] = tracker.abandoned.get(cls, 0) + abandoned
        prompts = entry.get("numPrompts")
        # 提示数只在该类无草稿序列时恢复（有草稿 = 本进程已 record，
        # record_draft 会覆盖；无草稿 = 重启后首次 correct 前的兜底）
        if (
            isinstance(prompts, int)
            and not isinstance(prompts, bool)
            and prompts > 0
            and not tracker.drafts.get(cls)
        ):
            tracker.prompt_counts[cls] = prompts


__all__ = [
    "CONVERGENCE_CONSECUTIVE",
    "HIGH_RISK_TEACHER_CLASSES",
    "METRICS_VERSION",
    "MIN_PER_CLASS",
    "TAU_CONVERGENCE",
    "InteractionTracker",
    "consumable_convergence_steps",
    "convergence_steps",
    "dice_binary",
    "load_teacher_eval",
    "restore_tracker_from_metrics",
    "teacher_reliability",
    "teacher_reliability_entry",
]
