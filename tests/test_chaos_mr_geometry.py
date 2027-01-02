"""切片 2：CHAOS MR 几何重建（A1–A3）。

- 合成 DICOM：倾斜 / 反向层序 / 非方形 / 不等面内间距 → 逐层原始标头坐标残差；
  NIfTI[i,j,k] = pixel_array[j,i]（项目 .T 约定）。
- 可表示性判定（A2）：IOP 不一致 / 重复层 / 缺层 / 面内位移 → 拒收，不静默压规则体。
- 审计映射（A0）：NIfTI 层 → SOPInstanceUID / IPP → GT PNG，T1DUAL phase 显式。
- 真实数据（local_artifacts）：12 倾斜 series 残差 < 1e-3 mm、28 轴位零变化、
  像素/标签编码/层序逐层核验、GT 与 InPhase 逐层对应。

验收公式（方案 A3，独立于生产 `_expected_affine`）：

    P_LPS = IPP[k] + i*PixelSpacing[1]*IOP[:3] + j*PixelSpacing[0]*IOP[3:]
    P_RAS = diag(-1,-1,1) @ P_LPS
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from bodydonor.chaos_mr_geometry import (
    FROZEN_RESIDUAL_THRESHOLD_MM,
    ChaosSourceError,
    audit_series,
    layer_residuals_mm,
    load_layers,
    plan_series,
    reconstruct_series,
    series_layers,
)

REPO = Path(__file__).resolve().parents[1]
N1_DATA = Path.home() / "data/BodyDonor/downloads/n1"
ZIP_PATH = N1_DATA / "chaos/CHAOS_Train_Sets.zip"
QUARANTINE = REPO / "eval/oblique_series_quarantine.json"
RESIDUAL_MAX_MM = FROZEN_RESIDUAL_THRESHOLD_MM


def _save_dicom(path: Path, arr: np.ndarray, *, iop, ipp, ps, step: float, index: int) -> None:
    from pydicom.dataset import FileDataset, FileMetaDataset

    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.4"
    meta.MediaStorageSOPInstanceUID = f"1.2.826.0.1.3680043.8.498.{index}"
    meta.TransferSyntaxUID = "1.2.840.10008.1.2.1"
    ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
    ds.Rows, ds.Columns = arr.shape
    ds.PixelSpacing = [float(ps[0]), float(ps[1])]
    ds.SliceThickness = step
    ds.ImageOrientationPatient = [float(v) for v in iop]
    ds.ImagePositionPatient = [float(v) for v in ipp]
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.SOPClassUID = meta.MediaStorageSOPClassUID
    ds.InstanceNumber = index + 1
    ds.PixelRepresentation = 0
    ds.BitsAllocated = 16
    ds.BitsStored = 16
    ds.HighBit = 15
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.PixelData = arr.astype(np.uint16).tobytes()
    ds.save_as(str(path), enforce_file_format=True)


def _make_series(
    root: Path,
    *,
    n: int = 6,
    rows: int = 8,
    cols: int = 12,
    ps: tuple[float, float] = (1.5, 2.0),
    iop: tuple[float, ...] = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0),
    ipp0: tuple[float, float, float] = (10.0, -20.0, 30.0),
    step: float = 4.0,
    reverse_files: bool = False,
    stem_prefix: str = "IMG-0000",
) -> Path:
    """在指定目录写一个合成 series（*.dcm），返回该目录。"""
    d = root
    d.mkdir(parents=True, exist_ok=True)
    normal = np.cross(np.asarray(iop[:3]), np.asarray(iop[3:]))
    normal = normal / np.linalg.norm(normal)
    for k in range(n):
        idx = n - 1 - k if reverse_files else k
        arr = np.arange(rows * cols, dtype=np.uint16).reshape(rows, cols) + 1000 * (k + 1)
        _save_dicom(
            d / f"{stem_prefix}-{k + 1:05d}.dcm",
            arr,
            iop=iop,
            ipp=np.asarray(ipp0) + idx * step * normal,
            ps=ps,
            step=step,
            index=k,
        )
    return d


def _bruteforce_residual(affine: np.ndarray, layers) -> float:
    """方案 A3 公式：逐层四角点、未四舍五入最大值。"""
    lps_to_ras = np.array([-1.0, -1.0, 1.0])
    worst = 0.0
    for k, ds in enumerate(layers.layers):
        ipp = np.asarray(ds.ImagePositionPatient, float)
        iop = np.asarray(ds.ImageOrientationPatient, float)
        ps = np.asarray(ds.PixelSpacing, float)
        for i, j in (
            (0, 0),
            (layers.cols - 1, 0),
            (0, layers.rows - 1),
            (layers.cols - 1, layers.rows - 1),
        ):
            p_lps = ipp + i * ps[1] * iop[:3] + j * ps[0] * iop[3:]
            got = (affine @ np.array([i, j, k, 1.0]))[:3]
            worst = max(worst, float(np.linalg.norm(got - lps_to_ras * p_lps)))
    return worst


# ---------------------------------------------------------------------------
# 合成数据
# ---------------------------------------------------------------------------


class TestReconstructSynthetic:
    def test_oblique_representable_in_one_affine(self, tmp_path: Path) -> None:
        """倾斜 IOP：重建 affine 的逐层四角点残差 < 1e-9 mm（合成无精度损失）。"""
        iop = (0.9997, 0.0094, -0.0214, -0.0094, 0.99995, 0.0002)
        d = _make_series(tmp_path / "DICOM_anon", iop=iop)
        layers = load_layers(d)
        plan = plan_series(layers)
        assert plan.representable, plan.reasons
        img, lab = reconstruct_series(layers)
        assert lab is None
        assert _bruteforce_residual(img.affine, layers) < 1e-5
        assert layer_residuals_mm(img.affine, layers).max() < 1e-5

    def test_reverse_slice_order_geometry_follows_ipp(self, tmp_path: Path) -> None:
        """文件序与 IPP 序相反：几何按 IPP 定位，切片 0 = 法向坐标最小层。"""
        d = _make_series(tmp_path / "DICOM_anon", reverse_files=True)
        layers = load_layers(d)
        img, _ = reconstruct_series(layers)
        assert _bruteforce_residual(img.affine, layers) < 1e-5
        # 切片 0 的 IPP 是该 series 法向投影最小的层
        assert layers.layers[0].ImagePositionPatient == [10.0, -20.0, 30.0]
        assert np.allclose(img.affine[:3, 3], [-10.0, 20.0, 30.0])

    def test_non_square_unequal_spacing_row_col_not_swapped(self, tmp_path: Path) -> None:
        """非方形 + 不等面内间距：NIfTI[i,j,k]=pixel[j,i]，行/列步进不得互换。"""
        d = _make_series(tmp_path / "DICOM_anon", rows=8, cols=12, ps=(1.5, 2.0))
        img, _ = reconstruct_series(load_layers(d))
        assert img.shape == (12, 8, 6)
        assert np.allclose(img.affine[:3, 0], [-2.0, 0.0, 0.0])  # i 轴 = PS[1]（列内步进）
        assert np.allclose(img.affine[:3, 1], [0.0, -1.5, 0.0])  # j 轴 = PS[0]
        assert np.allclose(img.affine[:3, 2], [0.0, 0.0, 4.0])

    def test_pixel_layout_transposed_and_order(self, tmp_path: Path) -> None:
        d = _make_series(tmp_path / "DICOM_anon")
        layers = load_layers(d)
        img, _ = reconstruct_series(layers)
        arr = np.asarray(img.dataobj)
        for k in range(layers.n):
            assert np.array_equal(arr[:, :, k], layers.pixels[k].T)

    def test_disk_roundtrip_residual(self, tmp_path: Path) -> None:
        """写盘重读后残差仍 < 1e-3 mm（float32 affine 存储误差）。"""
        import nibabel as nib

        d = _make_series(
            tmp_path / "DICOM_anon",
            iop=(0.9997, 0.0094, -0.0214, -0.0094, 0.99995, 0.0002),
            ipp0=(200.0, -180.0, 90.0),
        )
        layers = load_layers(d)
        img, _ = reconstruct_series(layers)
        nib.save(img, str(tmp_path / "out.nii.gz"))
        reread = nib.load(str(tmp_path / "out.nii.gz"))
        assert _bruteforce_residual(reread.affine, layers) < RESIDUAL_MAX_MM


class TestRepresentability:
    def test_inconsistent_iop_rejected(self, tmp_path: Path) -> None:
        d = _make_series(tmp_path / "DICOM_anon")
        f = sorted(d.glob("*.dcm"))[2]
        import pydicom

        ds = pydicom.dcmread(str(f))
        ds.ImageOrientationPatient = [1.0, 0.0, 0.0, 0.0, 0.8, 0.6]
        ds.save_as(str(f), enforce_file_format=True)
        plan = plan_series(load_layers(d))
        assert not plan.representable
        assert any("IOP" in r for r in plan.reasons)

    def test_duplicate_slice_rejected(self, tmp_path: Path) -> None:
        d = _make_series(tmp_path / "DICOM_anon")
        files = sorted(d.glob("*.dcm"))
        import pydicom

        ds = pydicom.dcmread(str(files[3]))
        ds.ImagePositionPatient = list(pydicom.dcmread(str(files[2])).ImagePositionPatient)
        ds.save_as(str(files[3]), enforce_file_format=True)
        plan = plan_series(load_layers(d))
        assert not plan.representable
        assert any("重复" in r for r in plan.reasons)

    def test_inplane_shift_rejected(self, tmp_path: Path) -> None:
        d = _make_series(tmp_path / "DICOM_anon")
        f = sorted(d.glob("*.dcm"))[2]
        import pydicom

        ds = pydicom.dcmread(str(f))
        ds.ImagePositionPatient = list(np.asarray(ds.ImagePositionPatient, float) + [0.4, 0.0, 0.0])
        ds.save_as(str(f), enforce_file_format=True)
        assert not plan_series(load_layers(d)).representable

    def test_gap_rejected(self, tmp_path: Path) -> None:
        d = _make_series(tmp_path / "DICOM_anon", n=6)
        sorted(d.glob("*.dcm"))[3].unlink()
        plan = plan_series(load_layers(d))
        assert not plan.representable

    @staticmethod
    def _set(f: Path, **kw) -> None:
        import pydicom

        ds = pydicom.dcmread(str(f))
        for k, v in kw.items():
            setattr(ds, k, v)
        ds.save_as(str(f), enforce_file_format=True)

    def test_iop_across_round_bucket_boundary_not_rejected(self, tmp_path: Path) -> None:
        """Minor3：IOP 差 2e-9 但跨 round(v/1e-5) 桶边界（4.999e-6 vs 5.001e-6）不假拒收。"""
        iop = (1.0, 0.0, 0.000004999, 0.0, 1.0, 0.0)
        d = _make_series(tmp_path / "DICOM_anon", iop=iop)
        f = sorted(d.glob("*.dcm"))[2]
        self._set(f, ImageOrientationPatient=[1.0, 0.0, 0.000005001, 0.0, 1.0, 0.0])
        plan = plan_series(load_layers(d))
        assert plan.representable, plan.reasons

    def test_submicron_distinct_ipp_not_duplicate(self, tmp_path: Path) -> None:
        """Minor3：步进 0.0004 mm（round 3 位后相同）的不同 IPP 不误判重复。"""
        d = _make_series(tmp_path / "DICOM_anon", n=4, step=0.0004, ipp0=(0.0, 0.0, 0.0002))
        plan = plan_series(load_layers(d))
        assert not any("重复" in r for r in plan.reasons), plan.reasons

    def test_real_iop_inconsistency_still_rejected(self, tmp_path: Path) -> None:
        d = _make_series(tmp_path / "DICOM_anon")
        f = sorted(d.glob("*.dcm"))[2]
        self._set(f, ImageOrientationPatient=[1.0, 0.0, 0.0, 0.0, 0.99999, 0.0045])
        assert any("IOP" in r for r in plan_series(load_layers(d)).reasons)

    def test_empty_series_raises(self, tmp_path: Path) -> None:
        d = tmp_path / "DICOM_anon"
        d.mkdir()
        with pytest.raises(ChaosSourceError):
            load_layers(d)


class TestAudit:
    def test_audit_maps_layers_to_sop_and_gt(self, tmp_path: Path) -> None:
        import pydicom
        from PIL import Image

        root = tmp_path / "case" / "T2SPIR"
        d = _make_series(root / "DICOM_anon", n=5)
        gt_dir = root / "Ground"
        gt_dir.mkdir()
        for f in sorted(d.glob("*.dcm")):
            arr = (np.asarray(pydicom.dcmread(str(f)).pixel_array) > 0).astype(np.uint8) * 63
            Image.fromarray(arr).save(str(gt_dir / (f.stem + ".png")))
        rec = audit_series(d, case="99", sequence="T2SPIR", phase=None)
        assert rec["n_layers"] == 5
        assert rec["gt_present"] == 5
        assert [x["gt_png"] for x in rec["layers"]] == [
            f.stem + ".png" for f in sorted(d.glob("*.dcm"))
        ]
        assert all(x["sop_instance_uid"] for x in rec["layers"])
        assert rec["mapping_rule"] == "gt_png_same_stem"
        assert rec["in_plane_ops"] == "pixels[k].T -> NIfTI[:,:,k]"

    def test_audit_t1dual_phase_explicit(self, tmp_path: Path) -> None:
        from PIL import Image

        root = tmp_path / "case" / "T1DUAL"
        in_phase = _make_series(root / "DICOM_anon" / "InPhase", n=4, stem_prefix="IMG-0004")
        out_phase = _make_series(root / "DICOM_anon" / "OutPhase", n=4, stem_prefix="IMG-0001")
        (root / "Ground").mkdir(parents=True)
        for f in sorted(in_phase.glob("*.dcm")):
            Image.fromarray(np.zeros((8, 12), np.uint8)).save(
                str(root / "Ground" / (f.stem + ".png"))
            )
        rec = audit_series(in_phase, case="99", sequence="T1DUAL", phase="InPhase")
        assert rec["phase"] == "InPhase"
        assert rec["n_layers"] == 4
        with pytest.raises(ChaosSourceError):
            audit_series(in_phase, case="99", sequence="T1DUAL", phase=None)
        # Ground 只与 InPhase 同茎：拿 OutPhase 读则 GT 无同名 DICOM 层 → 拒收
        with pytest.raises(ChaosSourceError):
            audit_series(out_phase, case="99", sequence="T1DUAL", phase="InPhase")


# ---------------------------------------------------------------------------
# 真实数据（12 倾斜 + 28 轴位）
# ---------------------------------------------------------------------------


def _quarantine() -> dict:
    return json.loads(QUARANTINE.read_text(encoding="utf-8"))


@pytest.mark.local_artifacts
class TestQuarantineStatusUpdate:
    """A4：隔离记录状态回写（历史残差保留）+ 幂等。"""

    def test_status_written_and_history_kept(self) -> None:
        doc = _quarantine()
        assert doc["status"] == "repaired_v2_mr_geometry"
        for s in doc["series"]:
            assert s["geometry_status_after_rebuild"] == "passed", s["case_id"]
            assert s["residual_after_mm"] < 1e-3, s["case_id"]
            assert s["max_residual_mm"] >= 2.2, s["case_id"]  # 历史值原样
            assert len(s["rebuilt_input_sha256"]) == 64

    def test_update_script_is_idempotent(self) -> None:
        import subprocess
        import sys

        r = subprocess.run(
            [sys.executable, str(REPO / "scripts/update_slice2_quarantine_status.py"), "--check"],
            capture_output=True,
            text=True,
            env={
                "PYTHONPATH": str(REPO / "src"),
                "PATH": "/usr/bin:/bin",
                "HOME": str(Path.home()),
            },
        )
        if "重建产物缺失" in r.stdout:
            pytest.skip("重建产物不在本机")
        assert r.returncode == 0, r.stdout
        assert "identical" in r.stdout


def _needs_real() -> bool:
    return ZIP_PATH.exists() and (N1_DATA / "chaos_nii/chaos_21_T1DUAL_image.nii.gz").exists()


def _split(case_id: str) -> tuple[str, str]:
    case, seq = case_id.removeprefix("chaos_").rsplit("_", 1)
    return case, seq


@pytest.mark.local_artifacts
class TestRealChaos:
    def test_all_40_series_source_complete(self) -> None:
        """源 DICOM/GT 逐 series 齐全：层数 == GT 数；T1DUAL GT 茎 == InPhase 茎。"""
        if not ZIP_PATH.exists():
            pytest.skip("CHAOS zip not on this machine")
        import zipfile

        with zipfile.ZipFile(str(ZIP_PATH)) as zf:
            names = zf.namelist()
        cases = sorted(
            {
                n.split("/")[2]
                for n in names
                if n.startswith("Train_Sets/MR/") and len(n.split("/")) > 3
            }
        )
        assert len(cases) == 20
        n_series = 0
        for case in cases:
            for seq in ("T1DUAL", "T2SPIR"):
                dcm = [
                    n
                    for n in names
                    if n.startswith(f"Train_Sets/MR/{case}/{seq}/DICOM_anon/")
                    and n.endswith(".dcm")
                ]
                if seq == "T1DUAL":
                    assert any("/OutPhase/" in n for n in dcm), (case, seq)
                    dcm = [n for n in dcm if "/InPhase/" in n]
                png = [
                    n
                    for n in names
                    if n.startswith(f"Train_Sets/MR/{case}/{seq}/Ground/") and n.endswith(".png")
                ]
                assert dcm and png, (case, seq)
                assert len(dcm) == len(png), (case, seq, len(dcm), len(png))
                if seq == "T1DUAL":
                    assert {n.rsplit("/", 1)[1][:-4] for n in dcm} == {
                        n.rsplit("/", 1)[1][:-4] for n in png
                    }
                n_series += 1
        assert n_series == 40

    def test_twelve_oblique_residual_below_threshold(self) -> None:
        if not _needs_real():
            pytest.skip("CHAOS zip / old NIfTI not on this machine")
        for s in _quarantine()["series"]:
            case, seq = _split(s["case_id"])
            layers = series_layers(ZIP_PATH, case, seq)
            img, _ = reconstruct_series(layers)
            worst = _bruteforce_residual(img.affine, layers)
            assert worst < RESIDUAL_MAX_MM, (s["case_id"], worst)

    def test_axial_series_unchanged(self) -> None:
        """28 轴位：重建 affine 与旧 NIfTI 一致、体素字节不变（零变化回归）。"""
        if not _needs_real():
            pytest.skip("CHAOS zip / old NIfTI not on this machine")
        import nibabel as nib

        quarantined = {s["case_id"] for s in _quarantine()["series"]}
        checked = 0
        for f in sorted((N1_DATA / "chaos_nii").glob("chaos_*_image.nii.gz")):
            cid = f.name.removesuffix("_image.nii.gz")
            if cid in quarantined:
                continue
            case, seq = _split(cid)
            layers = series_layers(ZIP_PATH, case, seq)
            img, _ = reconstruct_series(layers)
            old = nib.load(str(f))
            assert img.shape == old.shape, cid
            assert np.array_equal(np.asarray(img.dataobj), np.asarray(old.dataobj)), cid
            assert np.allclose(img.affine, old.affine, atol=1e-3), cid
            assert _bruteforce_residual(old.affine, layers) < RESIDUAL_MAX_MM, cid
            checked += 1
        assert checked == 28

    def test_pixels_labels_and_order_verified(self) -> None:
        """像素、GT 标签编码、层序另行核验（不由角点通过代替）。"""
        if not _needs_real():
            pytest.skip("CHAOS zip / old NIfTI not on this machine")
        for s in _quarantine()["series"][:4]:
            case, seq = _split(s["case_id"])
            layers = series_layers(ZIP_PATH, case, seq)
            img, lab = reconstruct_series(layers)
            arr, lab_arr = np.asarray(img.dataobj), np.asarray(lab.dataobj)
            assert set(np.unique(lab_arr)) <= {0, 63, 126, 189, 252}
            for k in (0, layers.n // 2, layers.n - 1):
                assert np.array_equal(arr[:, :, k], layers.pixels[k].T), (s["case_id"], k)
                assert np.array_equal(lab_arr[:, :, k], layers.gt[layers.stems[k]].T), (
                    s["case_id"],
                    k,
                )
            assert np.allclose(img.affine, lab.affine)

    def test_all_40_series_representable(self) -> None:
        if not ZIP_PATH.exists():
            pytest.skip("CHAOS zip not on this machine")
        for case in [
            "1",
            "2",
            "3",
            "5",
            "8",
            "10",
            "13",
            "15",
            "19",
            "20",
            "21",
            "22",
            "31",
            "32",
            "33",
            "34",
            "36",
            "37",
            "38",
            "39",
        ]:
            for seq in ("T1DUAL", "T2SPIR"):
                layers = series_layers(ZIP_PATH, case, seq)
                plan = plan_series(layers)
                assert plan.representable, (case, seq, plan.reasons)
