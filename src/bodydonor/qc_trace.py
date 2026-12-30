"""M6-f：DecisionTrace——决策审计痕迹（决策在哪发生就在哪记一条）。

M6 主题「结果信任 → 过程信任」：M4 hold-out 门禁是结果信任；M6-a/b/c/d 把
过程信号采集成规则、priority、三档 gating，本模块把「一次决策用到什么输入、
什么过程信号、触发什么规则、落到什么档位、人工如何处置」记录成可回溯痕迹
（DecisionTrace 实体，models.py）。痕迹的价值在 M7 校准：决策回流标签足够后
重算 gating 比例 / priority 权重时，trace.calibration 是「当时用什么参数、
样本是什么过程信号分布」的对照基准。

形态决策（任务书 1）：轻量实体而非 JSON 列。理由：一条决策一个阶段一行
（qc_scoring / gate_decision），M7 校准要按 stage / tier / 信号分布查询
（SQL where），JSON 列挂 QCReport 需要先 join 再解 JSON，查询性差；churn
可控——一个实体 + 一个迁移，不改既有实体任何列。

Append/update 语义（任务书 2）：决策痕迹 append-only——signals/rules/tier
等决策内容不回写；唯一的事后变更是 human_outcome 补填（决策回流端点：
status/decision 写进 ReviewTask 的同一事务里同步补填 trace.human_outcome，
updated_at 随 onupdate 走）。历史不改写：已补填的 human_outcome 不覆盖
（重放决策时幂等，见 update_human_outcome docstring）。

降级语义（任务书 5，不造假）：
- 无 interactionMetrics（纯自动 case）→ interaction_coverage=False，M6-b
  规则信号记 skipped 原文（"no interaction metrics"），不硬造信号。
- multi_teacher skipped / 无学生 mask → w3_available=False，w3 置零
  （priority 采样同语义）。
- human_outcome 恒 null 直至人工决策——null = "尚无人工决策"，空缺本身是
  信号（M4 报告决策回流 0/20，M6 大概率仍空，M7 决策回流后补填）。
"""

from __future__ import annotations

from typing import Any

from .models import DecisionTrace

# 校准参数快照（M7 对照基准）：gating 三比例 + priority 权重 + source 注记。
# 从 thresholds dict 提取，缺省与冷启动声明一致（qc_priority 同默认）。
_CAL_DEFAULTS = {
    "weights": {k: 1.0 for k in ("w1", "w2", "w3", "w4")},
    "ratios": {"forced_ratio": 0.20, "suggested_ratio": 0.60, "auto_ratio": 0.20},
}


def snapshot_calibration(thresholds: dict[str, Any]) -> dict[str, Any]:
    """thresholds -> 校准参数快照（gating 比例 + priority 权重 + source）。

    M7 校准重算的对照基准：trace 记录「决策发生时生效的比例/权重/来源」，
    重算前后可 diff（改参数 = config diff，trace 可见何时生效）。
    """
    sp = thresholds.get("sampling_priority")
    sp = sp if isinstance(sp, dict) else {}
    g = thresholds.get("gating")
    g = g if isinstance(g, dict) else {}
    w = sp.get("weights")
    w = w if isinstance(w, dict) else {}
    return {
        "priority_weights": {
            k: float(w.get(k, _CAL_DEFAULTS["weights"][k])) for k in ("w1", "w2", "w3", "w4")
        },
        "gating_ratios": {
            "forced_ratio": float(g.get("forced_ratio", _CAL_DEFAULTS["ratios"]["forced_ratio"])),
            "suggested_ratio": float(
                g.get("suggested_ratio", _CAL_DEFAULTS["ratios"]["suggested_ratio"])
            ),
            "auto_ratio": float(g.get("auto_ratio", _CAL_DEFAULTS["ratios"]["auto_ratio"])),
        },
        "source": {
            "sampling_priority": str(sp.get("source", "cold_start")),
            "gating": str(g.get("source", "cold_start")),
        },
    }


def _interaction_signals(
    interaction_metrics: dict[str, Any] | None,
    rule_scores: dict[str, Any],
    flags: list[str],
) -> dict[str, Any]:
    """M6-b 过程规则信号 + 交互覆盖（小样本本身是要记录的事实）。

    - coverage：该 case 是否有过 nnInteractive 交互（interactionMetrics 非空）。
      纯自动 case coverage=False——「无交互样本少」是 M7 校准要看到的分布事实，
      不硬造信号。
    - 规则信号：rule_scores 里两条规则的原文（skipped 时含原文 reason，
      flagged 时含逐类 flagged_classes）。
    """
    has_interaction = bool(interaction_metrics)
    out: dict[str, Any] = {"interaction_coverage": has_interaction}
    for rule in ("interaction_convergence", "interaction_abandonment"):
        rs = rule_scores.get(rule) if isinstance(rule_scores.get(rule), dict) else None
        if rs is not None:
            out[rule] = {
                "flagged": rule in flags,
                "detail": rs,
            }
    return out


def _priority_signals(
    ranked_row: Any | None,
    component_availability: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """M6-c priority 信号（gate_decision 阶段）：w1–w4 + availability + w3_available。

    ranked_row：PriorityRow（qc_priority）。无 priority 路径（旧 70/30 采样）
    返回 None——不硬造分量值。
    """
    if ranked_row is None:
        return None
    d = ranked_row.to_dict()
    signals: dict[str, Any] = {
        "priority": d["priority"],
        "components": d["components"],
        "availability": d["availability"],
        "gating_tier": d["gating_tier"],
    }
    if component_availability:
        w3a = component_availability.get("w3_available")
        signals["w3_available"] = bool(w3a)
        signals["note"] = component_availability.get("note", "")
    return signals


def _skip_reasons(rule_scores: dict[str, Any]) -> str | None:
    """rule_scores 里各规则的 skipped 原文 → 去重 "; " 拼接（S3 skip_reason 列）。

    "disabled" 是配置态不是本决策的回退原因，不记；全部是 disabled/无 skip
    → None（不造假空串）。逐规则明细已在 QCReport.rule_scores，此处只记摘要。
    """
    seen: list[str] = []
    for rs in rule_scores.values():
        if isinstance(rs, dict) and "skipped" in rs:
            reason = str(rs["skipped"])
            if reason != "disabled" and reason not in seen:
                seen.append(reason)
    return "; ".join(seen) or None


def record_qc_trace(
    *,
    case_id: str | None,
    series_id: str,
    mask_version_id: str,
    qc_report_id: str,
    flags: list[str],
    rule_scores: dict[str, Any],
    interaction_metrics: dict[str, Any] | None,
    student_source: str | None,
    thresholds: dict[str, Any],
    modality: str | None = None,
    teacher_id: str | None = None,
    extra_input_refs: dict[str, Any] | None = None,
) -> DecisionTrace:
    """构造 qc_scoring 阶段 trace（qc_series 产 QCReport 的同一事务里 add）。

    rules_triggered = flags（同一来源变量，验收 b 的逐项一致由构造保证）；
    gate_decision 尚未发生 → null（gate_decision 阶段另记一条）。
    S3 增列：modality 由调用方传入（qc_series 已查 Series.modality）；
    skip_reason 从 rule_scores 的 skipped 原文提取（写入处已有，不新造 plumbing）。
    N1-6/F4：teacher_id = 本次决策中被评估 mask 的基线教师身份（形如
    {registry_id}:{task}，调用方传入）；无教师上下文（review-ui 人工 mask、
    nnInteractive 基线解析不到）→ None，不硬造。extra_input_refs：基线 mask
    标识与版本号另存（baseline_mask_version_id / baseline_teacher_version /
    baseline_teacher_id_reason，解析不到时的原因记录处）。
    """
    return DecisionTrace(
        case_id=case_id,
        series_id=series_id,
        mask_version_id=mask_version_id,
        pipeline_stage="qc_scoring",
        input_refs={
            "mask_version_id": mask_version_id,
            "qc_report_id": qc_report_id,
            "student_source": student_source,  # ModelVersion id / "no case_id" / "unavailable: …"
            **(extra_input_refs or {}),
        },
        process_signals={
            **_interaction_signals(interaction_metrics, rule_scores, flags),
        },
        rules_triggered=list(flags),
        gate_decision=None,
        human_outcome=None,  # 尚无人工决策，不造假
        calibration=snapshot_calibration(thresholds),
        modality=modality,
        skip_reason=_skip_reasons(rule_scores),
        teacher_id=teacher_id,
    )


def record_gate_trace(
    *,
    case_id: str | None,
    series_id: str,
    mask_version_id: str,
    qc_report_id: str,
    flags: list[str],
    rule_scores: dict[str, Any],
    interaction_metrics: dict[str, Any] | None,
    ranked_row: Any | None,
    component_availability: dict[str, Any] | None,
    tier: str,
    review_task_id: str | None,
    sample_group: str | None,
    thresholds: dict[str, Any],
    modality: str | None = None,
    teacher_id: str | None = None,
    extra_input_refs: dict[str, Any] | None = None,
) -> DecisionTrace:
    """构造 gate_decision 阶段 trace（generate_review_tasks 分档+建任务同一事务）。

    gate_decision：{tier, review_task_generated, review_task_id?, sample_group?}；
    tier=auto → 不生成 ReviewTask（M6-d 语义）→ review_task_generated=False。
    S3 W10：modality/skip_reason 与 qc_scoring trace 同源——modality 由
    qc_pipeline 从 persisted QCReport.rule_scores 所属 Series 传入（generate_
    review_tasks 候选池行含 Series.modality），skip_reason 从 rule_scores 提取。
    N1-6/F4：teacher_id = 本次路由决策中被路由 mask 的基线教师身份（与
    qc_scoring 同一 mask 同一解析，调用方传入）；无教师上下文 → None。
    extra_input_refs：基线 mask 标识与版本号另存（解析不到时的原因记录处）。
    """
    return DecisionTrace(
        case_id=case_id,
        series_id=series_id,
        mask_version_id=mask_version_id,
        pipeline_stage="gate_decision",
        input_refs={
            "mask_version_id": mask_version_id,
            "qc_report_id": qc_report_id,
            **(extra_input_refs or {}),
        },
        process_signals={
            **_interaction_signals(interaction_metrics, rule_scores, flags),
            **(_priority_signals(ranked_row, component_availability) or {}),
        },
        rules_triggered=list(flags),
        gate_decision={
            "tier": tier,
            "review_task_generated": review_task_id is not None,
            **({"review_task_id": review_task_id} if review_task_id else {}),
            **({"sample_group": sample_group} if sample_group else {}),
        },
        human_outcome=None,
        calibration=snapshot_calibration(thresholds),
        review_task_id=review_task_id,
        modality=modality,
        skip_reason=_skip_reasons(rule_scores),
        teacher_id=teacher_id,
    )


def record_geometry_trace(
    *,
    series_id: str,
    mask_version_id: str,
    results: dict[str, Any],
    modality: str | None = None,
    case_id: str | None = None,
) -> DecisionTrace:
    """构造 geometry_check 阶段 trace（M7 §1.4 第 4 条：几何校验写入 DecisionTrace）。

    results：{校验名: GeomCheckResult}（geometry_check 三项校验的结果）。
    - rules_triggered：通过的校验名（通过即触发放行）；
    - skip_reason：拒收项 "校验名: 首条拒收原因" "; " 拼接（§1.4：拒收进
      skip_reason）；全部通过 → None；
    - process_signals：逐项 passed/reasons 明细 + determinant（对应校验有值时）。
    与 qc_scoring/gate_decision 两阶段并列的独立 pipeline_stage 取值；gate_decision/
    human_outcome 尚未发生 → null（不造假）。
    """
    passed_names = [name for name, r in results.items() if r.passed]
    skips: list[str] = []
    details: dict[str, Any] = {}
    for name, r in results.items():
        entry: dict[str, Any] = {"passed": r.passed, "reasons": list(r.reasons)}
        det = r.details.get("determinant")
        if det is not None:
            entry["determinant"] = det
        details[name] = entry
        if not r.passed:
            reason = str(r.reasons[0]) if r.reasons else "拒收（无原因明细）"
            skips.append(f"{name}: {reason}")
    return DecisionTrace(
        case_id=case_id,
        series_id=series_id,
        mask_version_id=mask_version_id,
        pipeline_stage="geometry_check",
        input_refs={"mask_version_id": mask_version_id},
        process_signals={"checks": details},
        rules_triggered=passed_names,
        gate_decision=None,
        human_outcome=None,
        calibration=None,
        modality=modality,
        skip_reason="; ".join(skips) or None,
    )


def update_human_outcome(
    trace: DecisionTrace,
    decision: str,
    notes: str | None = None,
    decided_at: str | None = None,
) -> None:
    """决策回流补填 human_outcome（唯一的事后变更；其余列不回写）。

    - 幂等不覆盖：已补填的 trace 不改写（决策历史保留——重放回流端点时不
      覆盖首次决策；重决策产生新 ReviewTask 的场景由新 trace 承接）。
    - null 语义：human_outcome 为 null = 尚无人工决策（不造假）；补填后
      {"decision": accepted|corrected|rejected, "notes": …, "decided_at": …}。
    """
    if trace.human_outcome is not None:
        return
    from datetime import UTC, datetime

    ts = decided_at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    entry: dict[str, Any] = {"decision": decision}
    if notes:
        entry["notes"] = notes
    entry["decided_at"] = ts
    trace.human_outcome = entry


def record_distill_weighting_trace(
    *,
    series_id: str,
    mask_version_id: str,
    run_id: str,
    manifest_sha256: str,
    arm_id: str | None = None,
) -> DecisionTrace:
    """构造 distill_weighting 阶段 trace（M7-NEXT-PLAN §1.4 第 4 项，D6 已定）。

    - 新 pipeline_stage 取值 `distill_weighting`（String(32)，仅新增取值
      不需要改表——D13：本轮不加表/列）。
    - series_id / mask_version_id 是 DecisionTrace 的非空列：训练批次
      **不伪造**这两个标识——给空即 raise（批次级证据放 run manifest，
      不进 trace；逐样本 trace 引用真实病例和 mask）。
    - 批次级证据（run_id、manifest 哈希、arm_id）进 input_refs 的
      run_manifest 块（D18：run manifest 记录独立 data_source）。
    """
    if not series_id:
        raise ValueError(
            "distill_weighting trace 需要真实 series_id（训练批次不伪造标识，"
            "批次级证据放 run manifest）"
        )
    if not mask_version_id:
        raise ValueError(
            "distill_weighting trace 需要真实 mask_version_id（非空列不造假填充）"
        )
    run_manifest: dict[str, Any] = {
        "run_id": run_id,
        "weight_manifest_sha256": manifest_sha256,
        "data_source": "e1a_frozen_train_pool(Dataset501_BodyDonorDistill)",
    }
    if arm_id:
        run_manifest["arm_id"] = arm_id
    return DecisionTrace(
        case_id=None,
        series_id=series_id,
        mask_version_id=mask_version_id,
        pipeline_stage="distill_weighting",
        input_refs={"run_manifest": run_manifest},
        process_signals=None,
        rules_triggered=None,
        gate_decision=None,
        human_outcome=None,
        calibration=None,
        modality="ct",
    )


__all__ = [
    "record_distill_weighting_trace",
    "record_gate_trace",
    "record_geometry_trace",
    "record_qc_trace",
    "snapshot_calibration",
    "update_human_outcome",
    "_skip_reasons",
]
