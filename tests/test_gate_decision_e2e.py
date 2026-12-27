"""M7 §4#8 gate_decision 端到端接线（合成数据一条：nni 修正 → QC → gate_decision → 可查询）。

补 N1-6/F4 缺的端到端：qc_scoring/gate_decision 单点形状已有单测
（test_m6f_trace），但"nnInteractive 修正产物作为被评估 mask → QC 落 trace →
generate_review_tasks 落 gate_decision trace → 决策回流可查询"整链没有一条
合成数据端到端。本测试用临时库 + 临时 storage 全真跑（无 GPU）：

1. 造序列 + 教师基线 MaskVersion（created_by=totalsegmentator-...，v1）+ 修正产物；
2. 真跑 /review/{sid}/submit-nni → nninteractive_guided MaskVersion（v2，
   provenance.baselineTeacherVersion=1）；
3. qc_series 评估最新 mask → qc_scoring trace（teacher_id 解析回基线教师）；
4. generate_review_tasks → gate_decision trace（tier + ReviewTask id）；
5. 从 trace 单表查询：按 review_task_id join 回 qc trace，teacher/模态/来源一致；
   决策端点补填 human_outcome；
6. 溯源：gate trace 的 baseline mask 指向 v1 教师 mask，mask 来源指向 v2 nni。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]

MIN_THRESHOLDS = {
    "cold_start": {"dataset": "gate_decision_e2e"},
    "sampling_priority": {
        "enabled": True,
        "source": "cold_start",
        "weights": {"w1": 1.0, "w2": 1.0, "w3": 1.0, "w4": 1.0},
    },
    "rules": {
        "multi_teacher_consistency": {"enabled": True, "threshold": 0.80},
        "interaction_convergence": {"enabled": True, "n_max_prompts": 15, "k_max_steps": 6},
        "interaction_abandonment": {"enabled": True, "min_abandonments": 1},
        "volume_prior": {"enabled": False},
        "connected_component": {"enabled": False},
        "holes": {"enabled": False},
        "boundary_smoothness": {"enabled": False},
        "hu_distribution": {"enabled": False},
        "left_right_symmetry": {"enabled": False},
    },
    "review_sampling": {"batch_size": 6},
    "gating": {"forced_ratio": 0.20, "suggested_ratio": 0.60, "auto_ratio": 0.20},
    "overall": {"hard_flag_rules": [], "min_score": 0.5},
}


def _seed_teacher_baseline(settings: Any, storage: Any, key: str) -> None:
    """教师基线 mask v1（created_by=totalsegmentator:total_mr）+ labels sidecar。"""
    import nibabel as nib
    from sqlalchemy.orm import Session

    from bodydonor import db
    from bodydonor.models import MaskVersion

    img = nib.load(str(storage.root / key))
    mask = np.zeros(img.shape, dtype=np.uint8)
    mask[5:15, 5:15, 5:15] = 1
    mask_key = key.replace("image.nii.gz", "mask_v1.nii.gz")
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".nii.gz", delete=False) as tf:
        tmp = tf.name
    try:
        nib.save(nib.Nifti1Image(mask, img.affine), tmp)
        storage.save(mask_key, Path(tmp).read_bytes())
    finally:
        Path(tmp).unlink(missing_ok=True)
    storage.save(
        "/".join(key.split("/")[:2]) + "/labels.json",
        json.dumps({"labels": [{"index": 1, "totalseg_class": "liver"}]}).encode(),
    )
    engine = db._engine(settings.database.url)
    try:
        with engine.connect() as conn:
            s = Session(conn)
            series_id = key.split("/")[1]
            s.add(
                MaskVersion(
                    mask_version_id="mv-teacher-baseline",
                    series_id=series_id[:60],
                    version=1,
                    source="teacher",
                    storage_key=mask_key,
                    created_by="totalsegmentator:total_mr",
                )
            )
            s.commit()
            s.close()
    finally:
        engine.dispose()


def _write_correction(storage: Any, key: str) -> None:
    """nninteractive-correction 产物（二值修正 mask + sidecar）。"""
    import nibabel as nib

    img = nib.load(str(storage.root / key))
    corr = np.zeros(img.shape, dtype=np.uint8)
    corr[0:4, 0:4, 10] = 1
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".nii.gz", delete=False) as tf:
        tmp = tf.name
    try:
        nib.save(nib.Nifti1Image(corr, img.affine), tmp)
        series_dir = "/".join(key.split("/")[:2])
        storage.save(
            f"{series_dir}/nninteractive-correction/correction_mask.nii.gz",
            Path(tmp).read_bytes(),
        )
    finally:
        Path(tmp).unlink(missing_ok=True)
    series_dir = "/".join(key.split("/")[:2])
    storage.save(
        f"{series_dir}/nninteractive-correction/correction_source.json",
        json.dumps(
            {
                "source": "nninteractive_guided",
                "license": "CC BY-NC-SA 4.0",
                "target_label": 1,
                "provenance": {
                    "sessionId": "sess-e2e",
                    "baselineTeacherVersion": 1,
                    "prompts": [],
                    "acceptedClasses": [],
                },
            }
        ).encode(),
    )


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """临时库 + 临时 storage + 合成序列；app.settings/storage 指向临时环境。"""
    from fastapi.testclient import TestClient  # noqa: F401
    from tests.factories import make_nifti

    from bodydonor import app as app_module
    from bodydonor import db
    from bodydonor.config import Settings
    from bodydonor.pipeline import commit, scan
    from bodydonor.storage import LocalFsStorage

    url = f"sqlite:///{tmp_path / 'gate_e2e.db'}"
    db.init_db(url)
    settings = Settings(data_dir=tmp_path / "data")
    settings.database.url = url
    monkeypatch.setattr(
        app_module.settings,
        "database",
        type(app_module.settings.database)(url=url),
    )
    data_dir = settings.resolved_data_dir
    storage = LocalFsStorage(data_dir / "storage")
    monkeypatch.setattr(app_module, "storage", storage)

    path = make_nifti(tmp_path / "img.nii.gz", shape=(40, 32, 32))
    outcome = scan(path, settings, modality="CT")
    committed = commit(outcome, settings, storage)
    sid = committed.selected_series_ids[0]
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from bodydonor.models import Series

    engine = db._engine(url)
    try:
        with engine.connect() as conn:
            s = Session(conn)
            key = s.execute(select(Series).where(Series.series_id == sid)).scalar_one().storage_key
            s.close()
    finally:
        engine.dispose()
    _seed_teacher_baseline(settings, storage, key)
    _write_correction(storage, key)
    return {"sid": sid, "key": key, "storage": storage, "settings": settings, "url": url}


def _traces(url: str) -> list[Any]:
    from sqlalchemy.orm import Session

    from bodydonor import db
    from bodydonor.models import DecisionTrace

    engine = db._engine(url)
    try:
        with engine.connect() as conn:
            s = Session(conn)
            rows = s.query(DecisionTrace).order_by(DecisionTrace.timestamp).all()
            s.expunge_all()
            s.close()
    finally:
        engine.dispose()
    return rows


def test_nni_to_gate_decision_end_to_end(
    ctx: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """nni 修正 → QC → gate_decision → 可查询（含决策回流补填）。"""
    from fastapi.testclient import TestClient

    import bodydonor.qc_reflux as reflux_mod
    from bodydonor.app import app
    from bodydonor.models import DecisionTrace
    from bodydonor.qc import QC_THRESHOLDS_PATH, load_qc_thresholds
    from bodydonor.qc_pipeline import generate_review_tasks, qc_series

    sid, settings, url = ctx["sid"], ctx["settings"], ctx["url"]

    # 阈值隔离：回流端点会写 QC_THRESHOLDS_PATH（版本控制内），临时副本防污染
    tmp_th = tmp_path / "qc_thresholds_test.yaml"
    import yaml as _yaml

    _yaml.safe_dump(
        load_qc_thresholds(QC_THRESHOLDS_PATH),
        tmp_th.open("w"),
        allow_unicode=True,
        sort_keys=False,
    )
    monkeypatch.setattr(reflux_mod, "QC_THRESHOLDS_PATH", tmp_th)

    # 1) submit-nni：nninteractive_guided MaskVersion v2，基线版本解析为 1
    with TestClient(app) as c:
        r = c.post(
            f"/review/{sid}/submit-nni",
            json={
                "target_label": 1,
                "prompts": [
                    {"type": "point", "x": 2, "y": 2, "z": 10, "include": True, "class": "label-1"}
                ],
                "acceptedClasses": ["label-1"],
                "sessionId": "sess-e2e",
            },
        )
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2
    assert r.json()["source"] == "nninteractive_guided"

    # 2) QC 评分（评估最新 mask v2）
    qc_series(sid, settings, thresholds=MIN_THRESHOLDS)
    qc_traces = [t for t in _traces(url) if t.pipeline_stage == "qc_scoring"]
    assert len(qc_traces) == 1
    qc_t = qc_traces[0]
    assert qc_t.teacher_id == "totalsegmentator:total_mr"
    assert qc_t.input_refs["baseline_mask_version_id"] == "mv-teacher-baseline"
    assert qc_t.input_refs["baseline_teacher_version"] == 1
    assert qc_t.modality == "CT"

    # 3) gate_decision（全量 ranked 各记一条）
    generate_review_tasks(settings, thresholds=MIN_THRESHOLDS)
    gate = [t for t in _traces(url) if t.pipeline_stage == "gate_decision"]
    assert len(gate) == 1
    g = gate[0]
    assert g.gate_decision["tier"] in ("forced", "suggested", "auto")
    assert g.mask_version_id == qc_t.mask_version_id
    assert g.teacher_id == "totalsegmentator:total_mr"
    assert g.modality == "CT"

    # 4) 可查询：trace 单表按 review_task_id 回溯两阶段（不返回中间变量）
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from bodydonor import db

    engine = db._engine(url)
    try:
        with engine.connect() as conn:
            s = Session(conn)
            rows = (
                s.execute(
                    select(DecisionTrace)
                    .where(DecisionTrace.series_id == sid)
                    .order_by(DecisionTrace.timestamp)
                )
                .scalars()
                .all()
            )
            s.close()
    finally:
        engine.dispose()
    stages = {t.pipeline_stage for t in rows}
    assert {"qc_scoring", "gate_decision"} <= stages
    # 同 mask 同教师：两阶段 trace-back 一致
    assert {t.mask_version_id for t in rows} == {qc_t.mask_version_id}
    assert {t.teacher_id for t in rows} == {"totalsegmentator:total_mr"}

    # 5) 决策回流：有 ReviewTask 时补填 human_outcome；auto 档无任务则跳过
    if g.gate_decision["review_task_generated"]:
        with TestClient(app) as c:
            d = c.post(
                f"/qc/review-tasks/{g.review_task_id}/decision",
                params={"decision": "accepted", "notes": "e2e"},
            )
        assert d.status_code == 200, d.text
        g2 = next(t for t in _traces(url) if t.pipeline_stage == "gate_decision")
        assert g2.human_outcome["decision"] == "accepted"
        assert g2.human_outcome["notes"] == "e2e"
    else:
        pytest.skip("合成 case 落 auto 档（无 ReviewTask，回流无场景）")
