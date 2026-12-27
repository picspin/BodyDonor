"""M7 §4#5 CrossPan MCF_T1_0021 排除记录守卫（D14）。

- 排除记录在仓内，字段完整、manifest_present=false。
- 不改 manifest 计数口径：本机有 crosspan_gate/manifest.json 时断言 MCF 例不在
  66 条推理清单里，且总数仍 66。
- 本机有 CrossPan 数据时复证图像 LPS / 标签 RAS 的 affine 方向不一致。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
RECORD = REPO / "eval/crosspan_exclusions.json"
N1_DATA = Path.home() / "data/BodyDonor/downloads/n1"
MANIFEST = N1_DATA / "crosspan_gate/manifest.json"
CROSSPAN = N1_DATA / "crosspan"


def test_exclusion_record_complete() -> None:
    """记录在仓内：MCF_T1_0021 排除、manifest_present=false、原因非空。"""
    doc = json.loads(RECORD.read_text(encoding="utf-8"))
    assert "66" in doc["counting_note"]
    ex = {e["case_id"]: e for e in doc["exclusions"]}
    assert "MCF_T1_0021" in ex
    e = ex["MCF_T1_0021"]
    assert e["manifest_present"] is False
    assert e["status"] == "excluded_not_in_inference"
    assert "LPS" in e["reason"] and "RAS" in e["reason"]


@pytest.mark.local_artifacts
def test_manifest_count_unchanged_and_mcf_absent() -> None:
    """不改计数口径：manifest 仍 66 条，MCF 例不在其中（记录与实际一致）。"""
    if not MANIFEST.exists():
        pytest.skip("crosspan_gate manifest not on this machine")
    man = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert len(man) == 66
    assert not [k for k in man if "MCF" in k]


@pytest.mark.local_artifacts
def test_mcf_affine_lps_vs_ras() -> None:
    """复证：图像 LPS、标签 RAS，max|affine diff|≈2.19。"""
    img_p = CROSSPAN / "T1/train/images/MCF_T1_0021_0000.nii.gz"
    lab_p = CROSSPAN / "T1/train/labels/MCF_T1_0021.nii.gz"
    if not img_p.exists() or not lab_p.exists():
        pytest.skip("CrossPan MCF_T1_0021 not on this machine")
    import nibabel as nib
    import numpy as np

    img, lab = nib.load(str(img_p)), nib.load(str(lab_p))
    assert img.shape == lab.shape
    assert nib.aff2axcodes(img.affine) == ("L", "P", "S")
    assert nib.aff2axcodes(lab.affine) == ("R", "A", "S")
    assert abs(float(np.abs(img.affine - lab.affine).max()) - 2.1875) < 1e-3
