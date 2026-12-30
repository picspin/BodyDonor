"""M7 §4#1 倾斜 series 隔离（D10）守卫测试。

- 隔离记录（eval/oblique_series_quarantine.json）在仓内，12 条，字段完整。
- 本轮 CT train / calib / gate / 扩容评估集与隔离清单零交集（D10 前提：
  "须确认不影响本轮 CT train/calib/gate"）。
- 本机有 CHAOS DICOM 几何快照与 NIfTI 时，重算残差复证记录值（不跑 GPU）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
QUARANTINE = REPO / "eval/oblique_series_quarantine.json"
N1_DATA = Path.home() / "data/BodyDonor/downloads/n1"


def _quarantine() -> dict:
    return json.loads(QUARANTINE.read_text(encoding="utf-8"))


def _case_ids(path: Path) -> list[str]:
    return [
        line.split("\t")[0]
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]


def test_quarantine_record_tracked_and_complete() -> None:
    """记录在仓内：12 条、残差区间与原因字段齐全、标记为 MR。"""
    doc = _quarantine()
    assert doc["modality"] == "MR"
    assert doc["affects_e1c_ct_train_calib_gate"] is False
    series = doc["series"]
    assert len(series) == 12
    assert len({s["case_id"] for s in series}) == 12
    for s in series:
        for key in (
            "case_id",
            "tilt_row_deg",
            "tilt_col_deg",
            "max_residual_mm",
            "in_mr_calib",
            "chaos_gate_status",
        ):
            assert key in s, (s["case_id"], key)
        assert 2.2 <= s["max_residual_mm"] <= 25.8, s
        assert "tilt_row_deg" in s and "tilt_col_deg" in s
    # 倾斜判据自洽：只收录真的有倾斜的 series
    assert all(max(s["tilt_row_deg"], s["tilt_col_deg"]) > 0.01 for s in series)


def test_ct_sets_contain_no_quarantined_series() -> None:
    """隔离清单与 CT train / calib / gate 零交集（D10：不影响本轮 CT 三路）。"""
    quarantined = {s["case_id"] for s in _quarantine()["series"]}
    ct_sets = {
        "train": set(
            json.loads((REPO / "eval/e1b_weight_manifest_v2.json").read_text(encoding="utf-8"))[
                "weights"
            ]
        ),
        "calib": set(
            json.loads((REPO / "eval/e1a_calib_split.json").read_text(encoding="utf-8"))["case_ids"]
        ),
        "gate": set(_case_ids(REPO / "eval/holdout.txt")),
    }
    expanded = REPO / "eval/e1c_expanded_integrity.json"
    if expanded.exists():
        ct_sets["expanded"] = {
            c["case_id"] for c in json.loads(expanded.read_text(encoding="utf-8"))["cases"]
        }
    for name, ids in ct_sets.items():
        assert ids, f"{name} 集为空，守卫失效"
        assert not (ids & quarantined), f"{name} 与隔离清单相交：{sorted(ids & quarantined)}"


@pytest.mark.local_artifacts
def test_residual_matches_recomputation() -> None:
    """本机重算 NIfTI vs DICOM 角点残差，与记录值一致（±0.01 mm）。"""
    geom_path = N1_DATA / "chaos_dicom_geometry.json"
    nii_dir = N1_DATA / "chaos_nii"
    if not geom_path.exists() or not nii_dir.exists():
        pytest.skip("CHAOS DICOM geometry / NIfTI not on this machine")
    import math

    import nibabel as nib
    import numpy as np

    geom = json.loads(geom_path.read_text(encoding="utf-8"))
    lps2ras = np.diag([-1.0, -1.0, 1.0, 1.0])

    def dicom_affine(rec: dict) -> np.ndarray:
        iop = rec["iop"]
        aff = np.eye(4)
        aff[:3, 0] = np.array(iop[:3]) * rec["ps"]
        aff[:3, 1] = np.array(iop[3:]) * rec["ps"]
        aff[:3, 2] = np.cross(iop[:3], iop[3:]) * rec["step"]
        aff[:3, 3] = rec["ipp0"]
        return lps2ras @ aff

    for s in _quarantine()["series"]:
        key = s["case_id"][len("chaos_") :]
        rec = geom[key]
        img = nib.load(str(nii_dir / f"{s['case_id']}_image.nii.gz"))
        shape = img.shape
        corners = np.array(
            [
                [0, 0, 0, 1],
                [shape[0] - 1, 0, 0, 1],
                [0, shape[1] - 1, 0, 1],
                [0, 0, shape[2] - 1, 1],
                [shape[0] - 1, shape[1] - 1, shape[2] - 1, 1],
            ],
            dtype=float,
        )
        got = np.linalg.norm(
            (img.affine @ corners.T).T[:, :3] - (dicom_affine(rec) @ corners.T).T[:, :3],
            axis=1,
        ).max()
        assert abs(got - s["max_residual_mm"]) < 0.01, s["case_id"]
        # 倾斜角复证
        iop = rec["iop"]
        tilt_row = math.degrees(math.atan2(math.hypot(iop[1], iop[2]), iop[0]))
        tilt_col = math.degrees(math.atan2(math.hypot(iop[3], iop[5]), iop[4]))
        assert abs(tilt_row - s["tilt_row_deg"]) < 0.01, s["case_id"]
        assert abs(tilt_col - s["tilt_col_deg"]) < 0.01, s["case_id"]
