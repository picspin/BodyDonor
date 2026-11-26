"""N1-3：合成 MR 端到端冒烟（管线连通性检查，不是精度证据）。

ingest(modality=MR) -> commit -> segment_series(total_mr, 真实 TS 推理) -> 50 类落盘
-> qc_series -> trace（modality=MR、teacher=total_mr；HU 规则 skipped 留记录）。
合成体只在 tmp_path；依赖本机 TS venv + 权重 + GPU/CPU，CI 跳过。
"""

from __future__ import annotations

import json

import nibabel as nib
import numpy as np
import pytest
from sqlalchemy import select

from bodydonor.config import DatabaseConfig, Settings
from bodydonor.license_registry import TEACHER_REGISTRY
from bodydonor.models import DecisionTrace, MaskVersion, QCReport
from bodydonor.ontology import load_total_mr_classes

pytestmark = pytest.mark.local_artifacts


def _synthetic_mr(path) -> None:  # noqa: ANN001
    rng = np.random.default_rng(0)
    a = rng.normal(100, 15, (96, 96, 64)).astype(np.float32)
    z, y, x = np.ogrid[:96, :96, :64]
    a[((z - 48) ** 2 + (y - 48) ** 2 + (x - 32) ** 2) < 30**2] += 250  # 假“躯干”块
    nib.save(nib.Nifti1Image(a, np.diag([3.0, 3.0, 3.0, 1.0])), str(path))


def test_total_mr_pipeline_smoke(tmp_path) -> None:  # noqa: ANN001
    from bodydonor import db
    from bodydonor.pipeline import commit, scan
    from bodydonor.qc_pipeline import qc_series
    from bodydonor.segmentation import segment_series
    from bodydonor.storage import LocalFsStorage

    data = tmp_path / "data"
    (data / "tmp").mkdir(parents=True)
    settings = Settings(
        data_dir=data,
        database=DatabaseConfig(url=f"sqlite:///{tmp_path / 'smoke.db'}"),
    )
    nii = tmp_path / "synth_mr.nii.gz"
    _synthetic_mr(nii)

    outcome = scan(nii, settings, modality="MR")
    outcome = commit(outcome, settings, LocalFsStorage(data / "storage"))
    sid = outcome.selected_series_ids[0]

    res = segment_series(sid, settings, task="total_mr", device="gpu")
    assert res.task == "total_mr"
    expected = [c["totalseg_class"] for c in load_total_mr_classes()]
    assert res.n_classes == 50 and sorted(res.class_names) == sorted(expected)
    st = LocalFsStorage(data / "storage")
    assert st.exists(res.mask_key) and st.exists(res.labels_json_key)
    labels = json.loads(bytes(st.load(res.labels_json_key)))["labels"]
    assert len(labels) == 50

    qc = qc_series(sid, settings, case_id=res.case_id)
    assert qc["rule_scores"]["hu_distribution"] == {"skipped": "modality unsupported"}

    engine = db._engine(settings.database.url)
    try:
        from sqlalchemy.orm import Session

        with Session(engine) as s:
            mv = s.execute(select(MaskVersion)).scalars().one()
            assert mv.created_by == "totalsegmentator-total_mr" and mv.source == "teacher"
            rpt = s.execute(select(QCReport)).scalars().one()
            assert rpt.rule_scores["hu_distribution"] == {"skipped": "modality unsupported"}
            tr = s.execute(select(DecisionTrace)).scalars().one()
            assert tr.modality == "MR"
            # 教师血缘经 trace.mask_version_id -> MaskVersion（created_by/source）。
            # 已知缺口（S3 有意留 NULL，未新造 plumbing）：trace.teacher_id 列生产路径
            # 从不写入，故不在此断言；是否由 qc_series 回填留待 batch 2 拍板。
            assert tr.mask_version_id == mv.mask_version_id
            assert "modality unsupported" in (tr.skip_reason or "")  # 其余两项为显式 skipped（无学生 mask / 无交互）
    finally:
        engine.dispose()
    assert any(e["task"] == "total_mr" for e in TEACHER_REGISTRY)
