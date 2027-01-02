"""切片 2 PR15 / P1-1：坐标约定（SimpleITK LPS / Nibabel RAS / DICOM IPP）断言。

终报原句「SimpleITK origin 与首层 IPP×diag(-1,-1,1) 一致」不成立：
SimpleITK 内部 LPS 读出 NIfTI（RAS 存储）→ origin 直接等于 DICOM IPP；
Nibabel affine 平移列才是 LPS→RAS @ IPP。真实数据路径缺失时 skip。

容差依据：NIfTI affine 以 float32 存储，坐标量级 ~250 mm 时量化步长 ~1.5e-5 mm；
DICOM DS 文本 15 位有效数字；实测 12 个倾斜 series 最大偏差 7.4e-6 mm；取冻结
残差阈值 1e-3 mm 作断言容差。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
N1 = Path.home() / "data/BodyDonor/downloads/n1"
V2 = N1 / "chaos_nii_v2/v2_mr_geometry"
SRC = N1 / "chaos_src"
QUARANTINE = REPO / "eval/oblique_series_quarantine.json"


def _oblique_ids() -> list[str]:
    doc = json.loads(QUARANTINE.read_text(encoding="utf-8"))
    return [s["case_id"] for s in doc["series"]]


def _first_ipp_lps(case_id: str) -> object:
    import numpy as np
    import pydicom

    case, seq = case_id.removeprefix("chaos_").rsplit("_", 1)
    d = SRC / f"Train_Sets/MR/{case}/{seq}/DICOM_anon"
    if seq == "T1DUAL":
        d = d / "InPhase"
    ds = [pydicom.dcmread(str(f)) for f in sorted(d.glob("*.dcm"))]
    iop = np.asarray(ds[0].ImageOrientationPatient, float)
    n = np.cross(iop[:3], iop[3:])
    n = n / np.linalg.norm(n)
    ds.sort(key=lambda x: float(np.dot(np.asarray(x.ImagePositionPatient, float), n)))
    return np.asarray(ds[0].ImagePositionPatient, float)


# ---------------------------------------------------------------------------
# P1-1 坐标关系（SimpleITK LPS / Nibabel RAS / DICOM IPP）
# ---------------------------------------------------------------------------


@pytest.mark.local_artifacts
class TestCoordinateConventions:
    """终报原句「SimpleITK origin 与首层 IPP×diag(-1,-1,1) 一致」不成立：
    SimpleITK 内部 LPS 读出 NIfTI（RAS 存储）→ origin 直接等于 DICOM IPP；
    Nibabel affine 平移列才是 LPS→RAS @ IPP。

    容差依据：NIfTI affine 以 float32 存储，坐标量级 ~250 mm 时量化步长约
    250 * 2^-24 ≈ 1.5e-5 mm；DICOM DS 文本 15 位有效数字；实测 12 个倾斜
    series 最大偏差 7.4e-6 mm。取冻结残差阈值 1e-3 mm 作断言容差（同一量级假设）。
    """

    TOL_MM = 1e-3

    def _require(self) -> None:
        if not SRC.exists() or not V2.exists():
            pytest.skip("CHAOS 源 DICOM 或 v2_mr_geometry 不在本机")

    def test_sitk_origin_is_ipp_and_nibabel_is_ras(self) -> None:
        import nibabel as nib
        import numpy as np
        import SimpleITK as sitk  # noqa: N813 — sitk 官方惯用别名

        self._require()
        ids = _oblique_ids()
        assert len(ids) == 12
        # 先收集缺失清单：v2 目录在盘时单例缺失即 fail（不 skip 掩盖其余已通过例）
        missing = [cid for cid in ids if not (V2 / f"{cid}_image.nii.gz").exists()]
        assert not missing, f"v2 目录在盘但缺倾斜 series：{missing}"
        for cid in ids:
            img_p = V2 / f"{cid}_image.nii.gz"
            ipp = _first_ipp_lps(cid)
            ras = ipp * np.array([-1.0, -1.0, 1.0])
            img = nib.load(str(img_p))
            sitk_img = sitk.ReadImage(str(img_p))
            origin = np.asarray(sitk_img.GetOrigin(), float)
            # SimpleITK（LPS）origin == DICOM 首层 IPP（同坐标约定）
            assert np.abs(origin - ipp).max() < self.TOL_MM, cid
            # 与 LPS→RAS 变换后的值差两个 x/y 轴（~500 mm），明确排除该解释
            assert np.abs(origin - ras).max() > 100.0, cid
            # Nibabel（RAS）affine 平移列 == diag(-1,-1,1) @ IPP
            assert np.abs(img.affine[:3, 3] - ras).max() < self.TOL_MM, cid
            assert np.abs(img.affine[:3, 3] - ipp).max() > 100.0, cid
            # 方向矩阵：SITK direction（LPS）== diag(-1,-1,1) @ nibabel 归一化列
            cols = img.affine[:3, :3] / np.linalg.norm(img.affine[:3, :3], axis=0)
            d_sitk = np.asarray(sitk_img.GetDirection(), float).reshape(3, 3)
            assert np.abs(d_sitk - np.diag([-1.0, -1.0, 1.0]) @ cols).max() < 1e-3, cid
            # spacing 一致（SITK 取 affine 列范数）
            spacing = np.linalg.norm(img.affine[:3, :3], axis=0)
            assert np.abs(np.asarray(sitk_img.GetSpacing(), float) - spacing).max() < 1e-3, cid


def test_report_and_runlog_record_three_values_and_erratum() -> None:
    report = (REPO / "M7-SLICE2-REPORT.md").read_text(encoding="utf-8")
    # 终报已订正：不再声称 SimpleITK origin == IPP×diag(-1,-1,1)
    assert "与首层 IPP×diag(−1,−1,1) 一致" not in report
    assert "SimpleITK origin" in report and "IPP" in report
    assert "Nibabel affine 平移列" in report
    runlog = (REPO / "M7-SLICE2-RUNLOG.md").read_text(encoding="utf-8")
    assert "勘误" in runlog
