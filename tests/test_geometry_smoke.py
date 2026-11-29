"""M7 Item 4b：S4/S5 真实数据冒烟 + DecisionTrace 接线（设计稿 §1.4、§8 S4/S5）。

S4 冒烟（§8 S4）：affine-vs-IOP/IPP 重建校验在真实 CHAOS DICOM（case 13
T1DUAL probe）上通过；阴性对照：故意改错一层 IOP → 拒收（校验不是摆设）。

S5 冒烟（§8 S5 v2.1 口径）：
- 正向：像素级抽检（NIfTI 切片 vs DICOM pixel_array 逐像素）+ 几何对应校验；
- 阴性对照①：故意面内转置一层 → 抽检失败；
- 阴性对照②：仅错误修改 affine（破坏数组索引→物理坐标对应）→ 拒收；
- 几何对应对照：数组重排并同步补偿 affine（物理对应保持一致）→ 通过。
已废止的错误构造不得使用："仅把 affine 行列式变号（不改动任何体素对应）"。

DecisionTrace 接线（§1.4 第 4 条）：三项校验结果写入 DecisionTrace
（构造模式参照 qc_trace.record_qc_trace），拒收进 skip_reason。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import nibabel as nib
import numpy as np
import pytest

from bodydonor.geometry_check import (
    check_affine_vs_dicom,
    check_geometry_correspondence,
    check_pixel_sampling,
)
from bodydonor.models import DecisionTrace

N1 = Path.home() / "data/BodyDonor/downloads/n1"
PROBE = N1 / "chaos_dicom_probe/Train_Sets/MR/13/T1DUAL/DICOM_anon/InPhase"


def _chaos_available() -> bool:
    return (N1 / "chaos_nii/chaos_13_T1DUAL_image.nii.gz").exists() and PROBE.exists()


def _chaos_instances() -> dict[str, Any]:
    import pydicom

    datasets = [pydicom.dcmread(str(p)) for p in sorted(PROBE.glob("*.dcm"))]
    entries = []
    for ds in datasets:
        entries.append(
            {
                "sop_instance_uid": str(getattr(ds, "SOPInstanceUID", "") or ""),
                "sop_class_uid": str(getattr(ds, "SOPClassUID", "") or ""),
                "image_orientation_patient": [float(v) for v in (ds.ImageOrientationPatient or [])],
                "image_position_patient": [float(v) for v in (ds.ImagePositionPatient or [])],
                "pixel_spacing": [float(v) for v in (ds.PixelSpacing or [])],
                "slice_thickness_mm": float(ds.SliceThickness)
                if getattr(ds, "SliceThickness", None)
                else None,
            }
        )
    return {
        "rows": int(datasets[0].Rows),
        "columns": int(datasets[0].Columns),
        "instances": entries,
    }


def _chaos_pixels() -> np.ndarray:
    import pydicom

    return np.stack([pydicom.dcmread(str(p)).pixel_array for p in sorted(PROBE.glob("*.dcm"))])


# ---------------------------------------------------------------------------
# S4：affine-vs-IOP/IPP 重建校验冒烟（真实 CHAOS，本地产物，CI 跳过）
# ---------------------------------------------------------------------------


@pytest.mark.local_artifacts
class TestS4AffineRebuildSmoke:
    def test_real_chaos_passes(self) -> None:
        """S4 正向：真实 CHAOS case13 三项校验通过。"""
        if not _chaos_available():
            pytest.skip("本机 CHAOS 产物不在")
        img = nib.load(str(N1 / "chaos_nii/chaos_13_T1DUAL_image.nii.gz"))
        inst = _chaos_instances()
        assert check_affine_vs_dicom(img, inst).passed

    def test_negative_single_iop_corruption_rejected(self) -> None:
        """S4 阴性对照：真实 DICOM 头故意改错一层 IOP → 拒收（校验不是摆设）。"""
        if not _chaos_available():
            pytest.skip("本机 CHAOS 产物不在")
        img = nib.load(str(N1 / "chaos_nii/chaos_13_T1DUAL_image.nii.gz"))
        inst = _chaos_instances()
        bad = json.loads(json.dumps(inst))
        bad["instances"][2]["image_orientation_patient"][3] = 0.5
        res = check_affine_vs_dicom(img, bad)
        assert not res.passed
        assert res.reasons


# ---------------------------------------------------------------------------
# S5：像素级抽检 + 几何对应校验冒烟（v2.1 口径，真实 CHAOS）
# ---------------------------------------------------------------------------


@pytest.mark.local_artifacts
class TestS5PixelAndCorrespondenceSmoke:
    def test_real_chaos_pixels_and_correspondence_pass(self) -> None:
        """S5 正向：抽检层 NIfTI 切片与 DICOM pixel_array 逐像素一致 + 对应通过。"""
        if not _chaos_available():
            pytest.skip("本机 CHAOS 产物不在")
        img = nib.load(str(N1 / "chaos_nii/chaos_13_T1DUAL_image.nii.gz"))
        inst = _chaos_instances()
        pixels = _chaos_pixels()
        assert check_pixel_sampling(img, inst, dicom_pixels=pixels).passed
        assert check_geometry_correspondence(img, inst).passed

    def test_negative_transposition_fails_sampling(self) -> None:
        """S5 阴性对照：故意面内转置 → 抽检失败（288×288 方形时 affine 不可区分，
        像素级抽检才是检测手段——CHAOS 破案史口径）。"""
        if not _chaos_available():
            pytest.skip("本机 CHAOS 产物不在")
        img = nib.load(str(N1 / "chaos_nii/chaos_13_T1DUAL_image.nii.gz"))
        inst = _chaos_instances()
        pixels = _chaos_pixels()
        arr = np.asarray(img.dataobj)
        img_t = nib.Nifti1Image(np.transpose(arr, (1, 0, 2)), img.affine)
        res = check_pixel_sampling(img_t, inst, dicom_pixels=pixels)
        assert not res.passed

    def test_geometry_correspondence_compensated_swap_passes(self) -> None:
        """S5 几何对应对照：数组重排并同步补偿 affine（物理对应一致）→ 通过。"""
        if not _chaos_available():
            pytest.skip("本机 CHAOS 产物不在")
        img = nib.load(str(N1 / "chaos_nii/chaos_13_T1DUAL_image.nii.gz"))
        inst = _chaos_instances()
        arr = np.asarray(img.dataobj)
        arr_t = np.transpose(arr, (1, 0, 2))
        aff_c = img.affine.copy()
        aff_c[:, 0], aff_c[:, 1] = img.affine[:, 1].copy(), img.affine[:, 0].copy()
        img_c = nib.Nifti1Image(arr_t, aff_c)
        assert check_geometry_correspondence(img_c, inst).passed

    def test_geometry_correspondence_affine_only_change_rejected(self) -> None:
        """S5 几何对应阴性：仅错误修改 affine、破坏数组索引→物理坐标对应 → 拒收。"""
        if not _chaos_available():
            pytest.skip("本机 CHAOS 产物不在")
        img = nib.load(str(N1 / "chaos_nii/chaos_13_T1DUAL_image.nii.gz"))
        inst = _chaos_instances()
        aff_b = img.affine.copy()
        aff_b[0, 3] += 7.0
        img_b = nib.Nifti1Image(np.asarray(img.dataobj), aff_b)
        res = check_geometry_correspondence(img_b, inst)
        assert not res.passed


# ---------------------------------------------------------------------------
# CHAOS 修复/未修复对照（§8 S5：已破案个案的回归）
# ---------------------------------------------------------------------------


@pytest.mark.local_artifacts
class TestChaosFixRegression:
    def test_unfixed_backup_rejected_by_all_three(self) -> None:
        """未修复转置 case（备份 sha256=manifest chaos_13 条目）→ 三项全拒收。"""
        backup = N1 / "chaos_nii_pre_fix_backup_chaos_13_T1DUAL_image.nii.gz"
        if not _chaos_available() or not backup.exists():
            pytest.skip("本机 CHAOS 产物不在")
        img = nib.load(str(backup))
        inst = _chaos_instances()
        pixels = _chaos_pixels()
        assert not check_affine_vs_dicom(img, inst).passed
        assert not check_pixel_sampling(img, inst, dicom_pixels=pixels).passed
        assert not check_geometry_correspondence(img, inst).passed


# ---------------------------------------------------------------------------
# DecisionTrace 接线（§1.4 第 4 条：校验结果写入 trace，拒收进 skip_reason）
# ---------------------------------------------------------------------------


class TestGeometryTrace:
    def test_passed_check_records_trace_with_rules(self) -> None:
        """通过 → pipeline_stage=geometry_check、rules_triggered 含三项、skip_reason None。"""
        from bodydonor.qc_trace import record_geometry_trace

        results = {
            "affine_vs_dicom": check_affine_vs_dicom(
                nib.Nifti1Image(np.zeros((4, 4, 2), np.uint8), np.eye(4)),
                {"rows": 4, "columns": 4, "instances": []},
            )
        }
        results["affine_vs_dicom"].passed = True
        trace = record_geometry_trace(
            series_id="s-geo",
            mask_version_id="mv-geo",
            results=results,
            modality="MR",
        )
        assert isinstance(trace, DecisionTrace)
        assert trace.pipeline_stage == "geometry_check"
        assert trace.series_id == "s-geo"
        assert trace.mask_version_id == "mv-geo"
        assert trace.rules_triggered == ["affine_vs_dicom"]
        assert trace.skip_reason is None
        assert trace.gate_decision is None
        assert trace.human_outcome is None

    def test_rejected_check_records_skip_reason(self) -> None:
        """拒收 → skip_reason 含拒收原因（§1.4：拒收进 skip_reason）。"""
        from bodydonor.qc_trace import record_geometry_trace

        res = check_affine_vs_dicom(
            nib.Nifti1Image(np.zeros((4, 4, 2), np.uint8), np.eye(4)),
            None,
        )
        trace = record_geometry_trace(
            series_id="s-geo",
            mask_version_id="mv-geo",
            results={"affine_vs_dicom": res},
            modality="MR",
        )
        assert not res.passed
        assert trace.skip_reason
        assert "affine_vs_dicom" in trace.skip_reason
        assert trace.rules_triggered == []

    def test_mixed_results_split_passed_and_rejected(self) -> None:
        """混合结果：通过项进 rules_triggered、拒收项进 skip_reason（逐项对应）。"""
        from bodydonor.qc_trace import record_geometry_trace

        ok = check_geometry_correspondence(
            nib.Nifti1Image(np.zeros((4, 4, 2), np.uint8), np.eye(4)),
            {"rows": 4, "columns": 4, "instances": []},
        )
        ok.passed = True
        # 真实拒收构造：像素抽检 source_instances 缺失（走 skip 路径的 None 入参
        # 是 passed=True，不作拒收样本）
        bad = check_pixel_sampling(
            nib.Nifti1Image(np.zeros((4, 4, 2), np.uint8), np.eye(4)),
            {"rows": 4, "columns": 4, "instances": []},
            dicom_pixels=np.zeros((3, 4, 4)),
        )
        trace = record_geometry_trace(
            series_id="s-geo",
            mask_version_id="mv-geo",
            results={"geometry_correspondence": ok, "pixel_sampling": bad},
            modality="MR",
        )
        assert trace.rules_triggered == ["geometry_correspondence"]
        assert "pixel_sampling" in (trace.skip_reason or "")
