"""N1-4：真实 AMOS MR 端到端首跑（精度合理预期，不是门禁）。

ingest(真实 AMOS imagesTr MR, modality=MR) -> commit -> segment_series(total_mr,
真实 TS 推理) -> 50 类落盘 -> qc_series -> trace（modality=MR、teacher=total_mr）。
真实体素 Dice 对照 AMOS labelsTr；>=0.75 只作合理预期、不作硬门禁（低于也不判失败）。
依赖本机 AMOS 数据 + TS venv + 权重 + GPU/CPU，CI 跳过；数据只在 tmp 环境引用本仓外路径。
"""

from __future__ import annotations

import json
from pathlib import Path

import nibabel as nib
import numpy as np
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from bodydonor.config import DatabaseConfig, Settings
from bodydonor.license_registry import TEACHER_REGISTRY
from bodydonor.models import DecisionTrace, MaskVersion, QCReport
from bodydonor.ontology import load_total_mr_classes

pytestmark = pytest.mark.local_artifacts

# AMOS label id -> total_mr 类名（AMOS 15 类与 total_mr 50 类的交集；
# label 15 是 prostate/uterus 合并类，不映射 total_mr 的 prostate，留空）。
_AMOS_ID_TO_TOTAL_MR_NAME: dict[int, str] = {
    1: "spleen",
    2: "kidney_right",
    3: "kidney_left",
    4: "gallbladder",
    5: "esophagus",
    6: "liver",
    7: "stomach",
    8: "aorta",
    9: "inferior_vena_cava",  # AMOS "postcava"
    10: "pancreas",
    11: "adrenal_gland_right",
    12: "adrenal_gland_left",
    13: "duodenum",
    14: "urinary_bladder",
}


def _amos_paths() -> tuple[Path, Path] | None:
    p = Path.home() / "data/BodyDonor/downloads/n1/amos22_mri/amos22"
    img, lab = p / "imagesTr/amos_0507.nii.gz", p / "labelsTr/amos_0507.nii.gz"
    return (img, lab) if img.exists() and lab.exists() else None


def test_total_mr_real_amos_pipeline(tmp_path) -> None:  # noqa: ANN001
    paths = _amos_paths()
    if paths is None:
        pytest.skip("AMOS imagesTr/labelsTr amos_0507 not on this machine")
    img_path, lab_path = paths

    from bodydonor import db
    from bodydonor.pipeline import commit, scan
    from bodydonor.qc_pipeline import qc_series
    from bodydonor.segmentation import segment_series
    from bodydonor.storage import LocalFsStorage

    data = tmp_path / "data"
    (data / "tmp").mkdir(parents=True)
    settings = Settings(
        data_dir=data,
        database=DatabaseConfig(url=f"sqlite:///{tmp_path / 'amos.db'}"),
    )

    outcome = scan(img_path, settings, modality="MR")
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
        with Session(engine) as s:
            mv = s.execute(select(MaskVersion)).scalars().one()
            assert mv.created_by == "totalsegmentator:total_mr" and mv.source == "teacher"
            rpt = s.execute(select(QCReport)).scalars().one()
            assert rpt.rule_scores["hu_distribution"] == {"skipped": "modality unsupported"}
            tr = s.execute(select(DecisionTrace)).scalars().one()
            assert tr.modality == "MR" and tr.mask_version_id == mv.mask_version_id
            # N1-6：teacher_id 主查询字段写入（被评估 mask 的教师）
            assert tr.teacher_id == "totalsegmentator:total_mr"
    finally:
        engine.dispose()
    assert any(e["task"] == "total_mr" for e in TEACHER_REGISTRY)

    # ---- Dice 对照（合理预期非门禁）：50 类 mask -> AMOS 15 类投影 ----
    pred = np.asarray(nib.load(str(data / "storage" / res.mask_key)).dataobj)
    gt = np.asarray(nib.load(str(lab_path)).dataobj)
    assert pred.shape == gt.shape
    from bodydonor.holdout import dice_per_class

    # mask.nii.gz 是 uint8 索引图（1..N，labels.json 的 index -> totalseg_class）。
    # 投影：把 pred 的 50 类映射到 AMOS 14 类（交集），再逐类算 Dice。
    idx_to_name = {d["index"]: d["totalseg_class"] for d in labels}
    name_to_amos_id = {v: k for k, v in _AMOS_ID_TO_TOTAL_MR_NAME.items()}
    proj = np.zeros_like(pred, dtype=np.int16)
    for idx in {int(v) for v in np.unique(pred) if v != 0}:
        cname = idx_to_name.get(idx, "")
        if cname in name_to_amos_id:
            proj[pred == idx] = name_to_amos_id[cname]
    mean, per_class, _ = dice_per_class(proj, gt, class_labels=_AMOS_ID_TO_TOTAL_MR_NAME)
    # 报告而非门禁：打印每类明细，mean 仅作合理预期对照
    print(f"\n[N1-4] amos_0507 mean_dice={mean:.4f} (expectation >=0.75, not a gate)")
    for name in sorted(per_class):
        print(f"[N1-4]   {name}: {per_class[name]:.4f}")
    assert mean >= 0.0  # 只要求管线产出了可比的数
