"""e1c-freeze task3（用户决定 4）：注册入口对 exp- 强制实验态。

register_model_version：exp- 前缀 → gate_status 只能 pending（要求 passed/failed
直接 RuntimeError 拒绝，不静默改写），gate_metrics 强制 experiment=True。
选择侧兜底：即使 exp- 行事后被误标 passed，student_pred 仍不选。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _reg():
    spec = importlib.util.spec_from_file_location(
        "register_student_model_e1c", ROOT / "scripts/register_student_model.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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
    url = f"sqlite:///{tmp_path / 'reg.db'}"
    init_db(url)
    s = Settings()
    s.data_dir = data_dir
    s.database.url = url
    # 测试用训练清单：不依赖 ~/data（Settings 无该字段，放 data_dir 下约定路径）
    (data_dir / "manifest.json").write_text(json.dumps({"n_cases": 35}), encoding="utf-8")
    return s


def _register(settings, **kw):
    return _reg().register_model_version(
        settings, manifest_path=settings.data_dir / "manifest.json", **kw
    )


def _rows(settings) -> dict:
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from bodydonor import db
    from bodydonor.models import ModelVersion

    engine = db._engine(settings.database.url)
    try:
        with engine.connect() as c:
            s = Session(c)
            out = {
                m.model_version_id: (m.gate_status, dict(m.gate_metrics or {}))
                for m in s.execute(select(ModelVersion)).scalars()
            }
            s.close()
            return out
    finally:
        engine.dispose()


def _force_status(settings, mv_id: str, status: str) -> None:
    """模拟事后误标（绕过入口直接改库）。"""
    from sqlalchemy.orm import Session

    from bodydonor import db
    from bodydonor.models import ModelVersion

    engine = db._engine(settings.database.url)
    try:
        with engine.connect() as c:
            s = Session(c)
            mv = s.get(ModelVersion, mv_id)
            mv.gate_status = status
            mv.weights_key = str(settings.data_dir / "ckpt" / f"{mv_id}.pth")
            s.commit()
            s.close()
    finally:
        engine.dispose()


@pytest.mark.parametrize("status", ["passed", "failed"])
def test_exp_registration_rejects_non_pending(settings_db, status: str) -> None:
    with pytest.raises(RuntimeError, match="exp-"):
        _register(settings_db, model_version_id="exp-e1c-w-seed12345", gate_status=status)
    assert _rows(settings_db) == {}  # 拒绝即不建行


def test_exp_registration_pending_marked_experiment(settings_db) -> None:
    rec = _register(settings_db, model_version_id="exp-e1c-u-seed12345")
    assert rec["gate_status"] == "pending"
    status, metrics = _rows(settings_db)["exp-e1c-u-seed12345"]
    assert status == "pending" and metrics["experiment"] is True


def test_exp_row_mislabelled_passed_still_not_selected(settings_db) -> None:
    from bodydonor.student_pred import StudentPredictionError, load_student_prediction

    _register(settings_db, model_version_id="exp-e1c-w-seed12345")
    _force_status(settings_db, "exp-e1c-w-seed12345", "passed")
    assert _rows(settings_db)["exp-e1c-w-seed12345"][0] == "passed"
    with pytest.raises(StudentPredictionError, match="无已通过门禁"):
        load_student_prediction("amos_9999", settings=settings_db)


def test_normal_registration_unaffected(settings_db) -> None:
    rec = _register(settings_db, model_version_id="student-nnunet-v2-x")
    assert rec["gate_status"] == "pending"
    status, metrics = _rows(settings_db)["student-nnunet-v2-x"]
    assert status == "pending" and "experiment" not in metrics


def test_default_model_version_id_is_production_timestamp() -> None:
    assert _reg().default_model_version_id().startswith("student-nnunet-v2-distill-")
