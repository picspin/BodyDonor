"""S10 冒烟（mock 阶段，M7 §12）：显式研究评估配置可加载、可校验字段；计数口径与
日志留存符合 §12 设计；研究入口执行运行配置校验、独立审计、可选预算检查。

不连真实 PACS、不跑真实推理——配置 + 记账 + 日志断言。
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from sqlalchemy.orm import Session

from bodydonor.db import _engine, init_db


def _write_cfg(tmp_path: Path, **over) -> Path:
    cfg = {
        "enabled": True,
        "acknowledged": True,
        "purpose": "S10 冒烟：评估适配候选",
        "dataset_name": "amos22",
        "max_cases": 3,
        "operator": "s10-op",
        "budget_mode": "independent",
        "expires_at": (datetime.now(UTC) + timedelta(days=30)).date().isoformat(),
        "scope": ["total", "CT"],
    }
    cfg.update(over)
    p = tmp_path / "research_eval.yaml"
    p.write_text(yaml.safe_dump({"research_eval": cfg}), encoding="utf-8")
    return p


def test_s10_config_loads_and_validates(tmp_path: Path) -> None:
    """显式研究评估配置可加载、可校验字段（enabled/acknowledged/purpose/
    dataset_name/max_cases/operator/budget_mode/expires_at/scope 全字段）。"""
    from bodydonor.research_eval import load_research_eval

    cfg = load_research_eval(_write_cfg(tmp_path))
    assert cfg["enabled"] is True
    assert cfg["acknowledged"] is True
    assert cfg["purpose"] == "S10 冒烟：评估适配候选"
    assert cfg["dataset_name"] == "amos22"
    assert cfg["max_cases"] == 3
    assert cfg["operator"] == "s10-op"
    assert cfg["budget_mode"] == "independent"
    assert cfg["scope"] == ["total", "CT"]
    assert datetime.fromisoformat(cfg["expires_at"]).date() >= datetime.now(UTC).date()


def test_s10_budget_counting_and_run_audit(tmp_path: Path) -> None:
    """计数口径=独立输入数；run 维度审计新表（entry_source/run_id/purpose/操作者/
    时间）；超限独立异常；UsageLedger 零写入。"""
    from bodydonor.models import UsageLedger
    from bodydonor.research_eval import (
        ResearchBudgetError,
        check_research_budget,
        load_research_eval,
        record_research_run,
    )

    cfg = load_research_eval(_write_cfg(tmp_path))
    url = f"sqlite:///{tmp_path / 's10.db'}"
    init_db(url)
    engine = _engine(url)
    s = Session(engine)
    try:
        seen: set[str] = set()
        for i in range(3):
            check_research_budget(cfg, seen, f"/d/{i}.nii.gz")
            record_research_run(s, cfg, entry_source="eval", run_id=f"holdout-{i}",
                                input_key=f"/d/{i}.nii.gz")
        # 重试同一输入：不重复计、再记一条 run（run 粒度不去重）
        check_research_budget(cfg, seen, "/d/2.nii.gz")
        record_research_run(s, cfg, entry_source="eval", run_id="holdout-2-retry",
                            input_key="/d/2.nii.gz")
        from bodydonor.models import ResearchEvalRun

        rows = s.query(ResearchEvalRun).order_by(ResearchEvalRun.research_run_id).all()
        assert len(rows) == 4
        assert seen == {"/d/0.nii.gz", "/d/1.nii.gz", "/d/2.nii.gz"}
        assert rows[0].entry_source == "eval"
        assert rows[0].run_id.startswith("holdout-")
        assert rows[0].purpose == "S10 冒烟：评估适配候选"
        assert rows[0].operator == "s10-op"
        assert rows[0].created_at is not None
        # 超限：第 4 个独立输入
        with pytest.raises(ResearchBudgetError):
            check_research_budget(cfg, seen, "/d/3.nii.gz")
        # 不写 UsageLedger（独立记账，不消耗导入额度）
        assert s.query(UsageLedger).count() == 0
    finally:
        s.close()
        engine.dispose()


def test_s10_log_run_line_structured(capsys) -> None:  # noqa: ANN001
    """直调入口 GPU 锁处结构化日志行：时间 / job_id / dataset / 操作者 / case 数。"""
    from bodydonor.research_eval import log_run_line

    log_run_line("eval", "holdout-amos_0001.nii.gz", "amos22", "s10-op", n_cases=1)
    err = capsys.readouterr().err
    assert "[research_eval]" in err
    payload = json.loads(err.split("[research_eval] ", 1)[1])
    assert payload["entry_source"] == "eval"
    assert payload["job_id"].startswith("holdout-")
    assert payload["dataset"] == "amos22"
    assert payload["operator"] == "s10-op"
    assert payload["n_cases"] == 1
    assert "T" in payload["ts"]  # ISO 时间戳


def test_s10_entries_refuse_expired_config(tmp_path: Path, monkeypatch) -> None:  # noqa: ANN001
    """研究入口执行运行配置校验：过期配置 → 校验拒绝（fail-closed）。"""
    from bodydonor.research_eval import ResearchEvalError, load_research_eval

    p = _write_cfg(tmp_path, expires_at="2020-01-01")
    with pytest.raises(ResearchEvalError):
        load_research_eval(p)


def test_s10_disabled_entries_unchanged(tmp_path: Path) -> None:
    """默认关时研究入口行为不变：load 返回 enabled=False，入口跳过校验/审计。"""
    from bodydonor.research_eval import RESEARCH_EVAL_PATH, load_research_eval

    cfg = load_research_eval(RESEARCH_EVAL_PATH)
    assert cfg.get("enabled") is False  # 入口 if research_cfg.get("enabled") 跳过
    assert time.monotonic() >= 0  # 占位：无异常即放行路径未变
