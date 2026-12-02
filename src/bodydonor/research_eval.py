"""研究评估配置（M7 §12，S10 冒烟）：项目自身运行策略——不是上游 License/额度要求。

- 默认关（enabled=false）；启用须显式编辑 config/research_eval.yaml（fail-closed：
  acknowledged=true + purpose/operator 非空 + expires_at 未过期 + budget_mode=independent）。
- max_cases 统计**独立输入数**（不同 image_path 数）；重试、多序列、多轮评估
  另行记录，不混入同一计数。超限 raise ResearchBudgetError（独立异常，
  不复用 TrialLimitError——错误文本不出现「导入被拦截/激活 license」表述）。
- run 维度记录新表 ResearchEvalRun（不复用 UsageLedger 的按病例、按月/年
  去重口径统计运行消耗）；研究运行不写 UsageLedger、不消耗导入额度。
- 默认关闭时现有 trial 计数路径（check_trial_limits / record_case_usage）
  行为不变。
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

RESEARCH_EVAL_PATH = Path(__file__).resolve().parents[2] / "config" / "research_eval.yaml"

ENTRY_SOURCES = ("ingest", "eval", "coldstart", "distill")


class ResearchEvalError(Exception):
    """研究评估配置校验不通过（fail-closed：明确原因，拒绝放行）。"""


class ResearchBudgetError(Exception):
    """研究预算超限（独立输入数口径；独立异常，不复用 TrialLimitError）。"""

    def __init__(self, used: int, limit: int):
        self.used = used
        self.limit = limit
        super().__init__(
            f"研究预算超限：本次运行配置 max_cases={limit}（按独立输入数计），"
            f"已计 {used} 个独立输入。重试与多轮评估另行记录，不混入本计数；"
            f"如需扩大预算请更新运行配置。"
        )


def load_research_eval(path: Path | None = None) -> dict[str, Any]:
    """research_eval.yaml -> 校验后的配置 dict。任一字段缺失/类型错/过期/未确认
    均拒绝放行（fail-closed），带明确原因。"""
    p = path or RESEARCH_EVAL_PATH
    if not p.exists():
        raise ResearchEvalError(f"研究评估配置不存在：{p}（先建 config/research_eval.yaml）")
    raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("research_eval"), dict):
        raise ResearchEvalError(f"研究评估配置损坏（无 research_eval 节）：{p}")
    cfg = raw["research_eval"]

    if not isinstance(cfg.get("enabled"), bool):
        raise ResearchEvalError("research_eval.enabled 须为 bool")
    if not cfg["enabled"]:
        return {"enabled": False}  # 默认关：不做后续校验（研究入口维持现状）

    for key in ("acknowledged",):
        if not isinstance(cfg.get(key), bool):
            raise ResearchEvalError(f"research_eval.{key} 须为 bool")
    if not cfg["acknowledged"]:
        raise ResearchEvalError(
            "research_eval.acknowledged 须为 true（显式确认此运行不走生产 trial 计数）"
        )
    for key in ("purpose", "operator", "dataset_name"):
        v = cfg.get(key)
        if not isinstance(v, str) or not v.strip():
            raise ResearchEvalError(f"research_eval.{key} 须为非空 str（落审计）")
    if cfg.get("budget_mode") != "independent":
        raise ResearchEvalError(
            "research_eval.budget_mode 只支持 independent（首版不提供共享导入额度选项）"
        )
    mc = cfg.get("max_cases")
    if mc is not None and (not isinstance(mc, int) or isinstance(mc, bool) or mc < 1):
        raise ResearchEvalError(
            "research_eval.max_cases 须为正 int 或 null（null=不限；口径=独立输入数）"
        )
    ea = cfg.get("expires_at")
    if not isinstance(ea, str) or not ea.strip():
        raise ResearchEvalError(
            "research_eval.expires_at 须为 ISO 日期（过期后研究入口拒绝放行，"
            "须更新运行配置后重新校验；不自动回落 trial 口径）"
        )
    try:
        exp = datetime.fromisoformat(ea).date()
    except ValueError:
        raise ResearchEvalError(f"research_eval.expires_at 非法日期：{ea}") from None
    if exp < datetime.now(UTC).date():
        raise ResearchEvalError(
            f"research_eval.expires_at 已过期（{ea}）：请更新运行配置后重新校验"
        )
    scope = cfg.get("scope", [])
    if not isinstance(scope, list) or not all(isinstance(x, str) for x in scope):
        raise ResearchEvalError(
            "research_eval.scope 须为 str 列表（适用任务/模态/类别范围，与 §9 Q4 同一表达方式）"
        )
    out = dict(cfg)
    out["scope"] = scope
    return out


def check_research_budget(cfg: dict[str, Any], seen: set[str], input_key: str) -> None:
    """预算预检：独立输入数口径。input_key 已在 seen = 重试/多序列，不重复计。
    超限 raise ResearchBudgetError。"""
    limit = cfg.get("max_cases")
    if limit is None:
        seen.add(input_key)
        return
    if input_key not in seen and len(seen) >= limit:
        raise ResearchBudgetError(used=len(seen), limit=limit)
    seen.add(input_key)


def record_research_run(
    session,  # noqa: ANN001 — Session
    cfg: dict[str, Any],
    entry_source: str,
    run_id: str,
    input_key: str | None = None,
) -> None:
    """run 维度审计记录（新表 ResearchEvalRun）：entry_source + run_id + purpose +
    操作者 + 时间。run 粒度 append-only，不去重、不写 UsageLedger。"""
    from .models import ResearchEvalRun

    if entry_source not in ENTRY_SOURCES:
        raise ResearchEvalError(f"entry_source 须为 {ENTRY_SOURCES} 之一，得 {entry_source!r}")
    session.add(
        ResearchEvalRun(
            entry_source=entry_source,
            run_id=run_id,
            purpose=cfg["purpose"],
            dataset_name=cfg.get("dataset_name", ""),
            operator=cfg["operator"],
            input_key=input_key,
        )
    )
    session.flush()


def log_run_line(
    entry_source: str,
    job_id: str,
    dataset: str,
    operator: str,
    n_cases: int,
) -> None:
    """直调 run_total 的入口在 acquire GPU 锁处落一条结构化日志行（stderr，不落库）。

    格式：时间 / job_id / dataset / 操作者 / case 数。job_id 前缀
    （holdout- / coldstart- / distill-teacher-）是现成的区分键。
    """
    import json as _json
    import sys as _sys

    line = {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "entry_source": entry_source,
        "job_id": job_id,
        "dataset": dataset,
        "operator": operator,
        "n_cases": n_cases,
    }
    print(f"[research_eval] {_json.dumps(line, ensure_ascii=False)}",
          file=_sys.stderr, flush=True)
