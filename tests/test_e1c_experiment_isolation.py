"""e1c 前置任务 5：实验评估落库隔离（D8：实验权重不进 gate_status=passed 选择集合）。

隔离机制 = 命名空间：model_version_id 以 EXPERIMENT_MV_PREFIX（"exp-"）开头即实验行。
- persist_gate_result 对实验行：gate_status 恒 "pending"（不写 passed/failed），
  判据结果只进 gate_metrics（experiment=True + experiment_passed）。
- student_pred 选择：除 gate_status=passed 外再排除 "exp-" 前缀（双保险：即使
  有人手工把实验行改成 passed 也选不到）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bodydonor.holdout import (
    EXPERIMENT_MV_PREFIX,
    evaluate_gate,
    is_experiment_model_version,
    persist_gate_result,
)
from bodydonor.student_pred import StudentPredictionError, load_student_prediction


@pytest.fixture
def settings_db(tmp_path: Path):
    from bodydonor.config import Settings
    from bodydonor.db import init_db

    data_dir = tmp_path / "data"
    raw = data_dir / "nnUNet_raw" / "Dataset501_BodyDonorDistill"
    raw.mkdir(parents=True)
    raw.joinpath("dataset.json").write_text(
        json.dumps({"labels": {"background": 0, "liver": 6}}), encoding="utf-8"
    )
    url = f"sqlite:///{tmp_path / 'gate.db'}"
    init_db(url)
    s = Settings()
    s.data_dir = data_dir
    s.database.url = url
    return s


def _seed(settings, mv_id: str, gate_status: str = "pending") -> None:
    from sqlalchemy.orm import Session

    from bodydonor import db
    from bodydonor.models import ModelVersion

    engine = db._engine(settings.database.url)
    try:
        with engine.connect() as c:
            s = Session(c)
            s.add(ModelVersion(
                model_version_id=mv_id, name=mv_id, gate_status=gate_status,
                weights_key=str(settings.data_dir / "nnUNet_results/Dataset501_BodyDonorDistill"
                                / mv_id / "fold_0/checkpoint_final.pth"),
            ))
            s.commit()
            s.close()
    finally:
        engine.dispose()


def _get(settings, mv_id: str):
    from sqlalchemy.orm import Session

    from bodydonor import db
    from bodydonor.models import ModelVersion

    engine = db._engine(settings.database.url)
    try:
        with engine.connect() as c:
            s = Session(c)
            mv = s.get(ModelVersion, mv_id)
            out = (mv.gate_status, dict(mv.gate_metrics))
            s.close()
            return out
    finally:
        engine.dispose()


PASSING = evaluate_gate({"liver": 30.0, "spleen": 29.0}, {"liver": 30, "spleen": 30}, n_cases=30)


def test_prefix_helper() -> None:
    assert EXPERIMENT_MV_PREFIX == "exp-"
    assert is_experiment_model_version("exp-e1c-w-seed12345")
    assert not is_experiment_model_version("student-nnunet-v2-distill-20261109T062920Z")


@pytest.mark.parametrize("arm", ["w", "u"])
def test_experiment_passing_gate_stays_pending(settings_db, arm: str) -> None:
    mv_id = f"exp-e1c-{arm}"
    _seed(settings_db, mv_id)
    assert PASSING.passed
    out = persist_gate_result(settings_db, mv_id, PASSING)
    assert out["gate_status"] == "pending"
    status, metrics = _get(settings_db, mv_id)
    assert status == "pending"
    assert metrics["experiment"] is True and metrics["experiment_passed"] is True


def test_production_path_unchanged(settings_db) -> None:
    _seed(settings_db, "student-prod")
    assert persist_gate_result(settings_db, "student-prod", PASSING)["gate_status"] == "passed"
    assert "experiment" not in _get(settings_db, "student-prod")[1]


def test_experiment_never_selected_by_student_pred(settings_db) -> None:
    # 生产 passed 行较早创建；实验行后创建且被强行置 passed（最新）——仍不得被选
    _seed(settings_db, "student-prod")
    persist_gate_result(settings_db, "student-prod", PASSING)
    _seed(settings_db, "exp-e1c-w", gate_status="passed")
    with pytest.raises(StudentPredictionError) as ei:
        load_student_prediction("amos_9999", settings=settings_db)
    # 失败点是 case 预测缺失（已选中生产行），不是"选中了实验行"
    assert "exp-" not in str(ei.value)
    assert "无已通过门禁" not in str(ei.value)


def test_only_experiment_rows_means_no_selection(settings_db) -> None:
    _seed(settings_db, "exp-e1c-w", gate_status="passed")
    with pytest.raises(StudentPredictionError, match="无已通过门禁"):
        load_student_prediction("amos_9999", settings=settings_db)
