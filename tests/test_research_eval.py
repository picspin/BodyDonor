"""研究评估配置（M7 §12，S10 冒烟 mock）：加载/校验、独立预算、独立审计、run 维度记录。

- research_eval 属项目自身运行策略，错误文本不得含「导入被拦截/激活 license」表述
- 超限 raise 独立研究预算异常（不复用 TrialLimitError）
- 默认关闭时现有 trial 计数路径行为不变（差分 = 0）
- run 维度记录新表 research_eval_runs（不复用 UsageLedger 按病例/按月/年去重口径）
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from sqlalchemy.orm import Session

from bodydonor.db import _engine, init_db
from bodydonor.usage_counter import TrialLimitError, check_trial_limits, record_case_usage

RESEARCH_EVAL_PATH = (
    Path(__file__).resolve().parents[1] / "config" / "research_eval.yaml"
)


def _write_cfg(tmp_path: Path, **over) -> Path:
    cfg = {
        "enabled": True,
        "acknowledged": True,
        "purpose": "评估适配候选",
        "dataset_name": "amos22",
        "max_cases": None,
        "operator": "op-1",
        "budget_mode": "independent",
        "expires_at": (datetime.now(UTC) + timedelta(days=30)).date().isoformat(),
        "scope": ["total", "CT"],
    }
    cfg.update(over)
    p = tmp_path / "research_eval.yaml"
    p.write_text(yaml.safe_dump({"research_eval": cfg}), encoding="utf-8")
    return p


@pytest.fixture
def session(tmp_path: Path):
    url = f"sqlite:///{tmp_path / 't.db'}"
    init_db(url)
    e = _engine(url)
    s = Session(e)
    yield s
    s.close()
    e.dispose()


@pytest.fixture
def valid_cfg(tmp_path: Path):
    from bodydonor.research_eval import load_research_eval

    return load_research_eval(_write_cfg(tmp_path))


# ---------------------------------------------------------------------------
# 加载/校验：字段缺失 / 类型错 / 过期 / 未确认 / purpose 空 —— 均拒绝放行
# ---------------------------------------------------------------------------

def test_load_default_config_disabled() -> None:
    from bodydonor.research_eval import load_research_eval

    cfg = load_research_eval(RESEARCH_EVAL_PATH)
    assert cfg["enabled"] is False


@pytest.mark.parametrize(
    "over, reason_part",
    [
        ({"acknowledged": False}, "acknowledged"),
        ({"purpose": ""}, "purpose"),
        ({"purpose": None}, "purpose"),
        ({"operator": ""}, "operator"),
        ({"expires_at": "2020-01-01"}, "expires_at"),
        ({"expires_at": None}, "expires_at"),
        ({"budget_mode": "shared"}, "budget_mode"),
        ({"max_cases": "ten"}, "max_cases"),
    ],
)
def test_validation_rejects(tmp_path: Path, over: dict, reason_part: str) -> None:
    from bodydonor.research_eval import ResearchEvalError, load_research_eval

    p = _write_cfg(tmp_path, **over)
    with pytest.raises(ResearchEvalError) as ei:
        load_research_eval(p)
    assert reason_part in str(ei.value)


def test_missing_file_rejects(tmp_path: Path) -> None:
    from bodydonor.research_eval import ResearchEvalError, load_research_eval

    with pytest.raises(ResearchEvalError):
        load_research_eval(tmp_path / "nope.yaml")


def test_valid_config_loads(tmp_path: Path) -> None:
    from bodydonor.research_eval import load_research_eval

    cfg = load_research_eval(_write_cfg(tmp_path))
    assert cfg["max_cases"] is None
    assert cfg["budget_mode"] == "independent"
    assert cfg["scope"] == ["total", "CT"]


# ---------------------------------------------------------------------------
# 预算：独立输入数口径；超限独立异常，错误文本不带 trial 表述
# ---------------------------------------------------------------------------

def test_budget_over_limit_independent_exception(tmp_path: Path, session) -> None:
    from bodydonor.research_eval import (
        ResearchBudgetError,
        check_research_budget,
        load_research_eval,
        record_research_run,
    )

    p = _write_cfg(tmp_path, max_cases=2)
    cfg = load_research_eval(p)
    seen: set[str] = set()
    for path in ("/a/one.nii.gz", "/a/two.nii.gz"):
        check_research_budget(cfg, seen, path)
        record_research_run(session, cfg, entry_source="eval", run_id="holdout-x",
                            input_key=path)
    with pytest.raises(ResearchBudgetError) as ei:
        check_research_budget(cfg, seen, "/a/four.nii.gz")
    msg = str(ei.value)
    assert "独立输入数" in msg or "independent" in msg
    assert "导入被拦截" not in msg
    assert "激活 license" not in msg
    # 同一输入重试不重复计（不超限）
    check_research_budget(cfg, seen, "/a/two.nii.gz")


def test_budget_none_unlimited(tmp_path: Path) -> None:
    from bodydonor.research_eval import check_research_budget

    cfg = __import__("bodydonor.research_eval", fromlist=["load_research_eval"]).load_research_eval(
        _write_cfg(tmp_path, max_cases=None)
    )
    seen: set[str] = set()
    for i in range(50):
        check_research_budget(cfg, seen, f"/a/{i}.nii.gz")


def test_research_budget_error_not_trial_limit() -> None:
    from bodydonor.research_eval import ResearchBudgetError

    e = ResearchBudgetError(used=3, limit=2)
    assert not isinstance(e, TrialLimitError)


# ---------------------------------------------------------------------------
# run 维度记录：新表 research_eval_runs，run 粒度非按病例/月/年去重
# ---------------------------------------------------------------------------

def test_record_research_run_new_table(session, valid_cfg) -> None:
    from bodydonor.models import ResearchEvalRun
    from bodydonor.research_eval import record_research_run

    record_research_run(session, valid_cfg, entry_source="eval", run_id="holdout-c1",
                        input_key="/a/1.nii.gz")
    record_research_run(session, valid_cfg, entry_source="coldstart", run_id="coldstart-c1",
                        input_key="/a/1.nii.gz")
    rows = session.query(ResearchEvalRun).all()
    assert len(rows) == 2  # run 粒度：两次 run 两行，不做去重
    assert {r.entry_source for r in rows} == {"eval", "coldstart"}
    assert rows[0].purpose == "评估适配候选"
    assert rows[0].operator == "op-1"
    assert rows[0].run_id.startswith("holdout-")


def test_research_run_does_not_touch_usage_ledger(session, valid_cfg) -> None:
    from bodydonor.models import UsageLedger
    from bodydonor.research_eval import record_research_run

    record_research_run(session, valid_cfg, entry_source="distill", run_id="distill-teacher-c1",
                        input_key="/a/1.nii.gz")
    assert session.query(UsageLedger).count() == 0


# ---------------------------------------------------------------------------
# 默认关闭：现有 trial 计数路径行为不变（差分测试）
# ---------------------------------------------------------------------------

def test_disabled_config_trial_path_unchanged(session) -> None:
    """默认关（enabled=false）时 check_trial_limits/record_case_usage 行为与
    新模块引入前一致：trial 照常计数、licensed 照常短路，research_eval 不干预。"""
    from bodydonor.research_eval import load_research_eval

    assert load_research_eval(RESEARCH_EVAL_PATH)["enabled"] is False
    fp = "fp-" + "a" * 8
    r1 = check_trial_limits(session, fp)
    assert r1["enforced"] is True
    r2 = record_case_usage(session, "case-1", fp)
    assert r2["recorded"] is True
    r3 = record_case_usage(session, "case-1", fp)
    assert r3["recorded"] is False  # 幂等不变
    # 200 年上限语义不变：超限仍是 TrialLimitError
    for i in range(199):
        record_case_usage(session, f"case-{i}", fp)
    with pytest.raises(TrialLimitError):
        check_trial_limits(session, fp)
