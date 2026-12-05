"""M7 Item 4a：几何校验器核心测试（设计稿 §1.4，v2.1 口径）。

三项校验（geometry_check.py，DICOMweb 转换层门禁，不可降级为警告）：

1. check_affine_vs_dicom —— affine 对照 DICOM 原始 IOP/IPP 重建校验：
   用 source_instances_json 逐层 IOP/IPP/PixelSpacing/SliceThickness 独立重建
   期望 affine，与转换后 NIfTI affine 比对，失配即拒收。
2. check_pixel_sampling —— 像素级抽检：每 series 抽 1–3 层，NIfTI 体素切片
   与 DICOM pixel_array 按 IOP/IPP 方向逐像素比对（处理重排与强度缩放）。
3. check_geometry_correspondence —— 几何对应校验：数组索引→患者物理坐标
   完整对应；层间位置用实际 IPP（不用层序号 × 标称层厚推算）。

硬红线：负 determinant 本身不代表错误，任何 case 不得以 determinant 为负
拒收或 flip（determinant 符号无关性有属性测试覆盖）。
"""

from __future__ import annotations

import json
from typing import Any

import nibabel as nib
import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bodydonor.geometry_check import (
    GeomCheckResult,
    check_affine_vs_dicom,
    check_geometry_correspondence,
    check_pixel_sampling,
)

# ---------------------------------------------------------------------------
# 合成 fixture 构造
# ---------------------------------------------------------------------------


def _dicom_source_instances(
    n: int,
    ps: float = 1.0,
    step: float = 2.0,
    iop: list[float] | None = None,
    ipp0: list[float] | None = None,
    shape: tuple[int, int] = (8, 8),
    dtype: Any = np.uint16,
    seed: int = 42,
) -> tuple[list[dict[str, Any]], np.ndarray]:
    """构造合成 DICOM source_instances_json + 逐层 pixel_array。

    返回 (instances_json_dict, voxels)。voxels[k] 是第 k 层像素（帧序 = 法向
    降序，帧 0 = 法向距离最大，与 ingest.extract_source_instances 一致）。
    """
    rng = np.random.default_rng(seed)
    if iop is None:
        iop = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]
    if ipp0 is None:
        ipp0 = [0.0, 0.0, 0.0]
    row_cos = np.asarray(iop[0:3], dtype=float)
    col_cos = np.asarray(iop[3:6], dtype=float)
    normal = np.cross(row_cos, col_cos)
    # 帧序：法向降序（帧 0 法向距离最大）——帧 k 的 IPP = ipp0 - k*step*normal
    ipps = [list(np.asarray(ipp0, dtype=float) - k * step * normal) for k in range(n)]
    voxels = rng.integers(0, 4096, size=(n, shape[0], shape[1]), dtype=dtype)
    entries = []
    for k in range(n):
        entries.append(
            {
                "sop_instance_uid": f"1.2.3.{k}",
                "sop_class_uid": "1.2.840.10008.5.1.4.1.1.4",
                "image_orientation_patient": list(iop),
                "image_position_patient": ipps[k],
                "pixel_spacing": [ps, ps],
                "slice_thickness_mm": step,
            }
        )
    return {"rows": shape[0], "columns": shape[1], "instances": entries}, voxels


def _nifti_from_dicom(
    voxels: np.ndarray,
    instances: dict[str, Any],
    *,
    reorient: bool = False,
    bad_affine_shift: int | None = None,
) -> nib.Nifti1Image:
    """按 DICOM 几何合成 NIfTI（模拟"转换正确"的产物）。

    RAS+ 转换：IOP 行/列余弦是 LPS，RAS affine 列向量 x/y 取负。数组按
    RAS 重排（x/y 面内翻转）。reorient=True 时做面内转置损坏（模拟 CHAOS
    个案：转置数组而 affine 按未转置写）。
    bad_affine_shift=k 时把期望 affine 的平移分量错误偏移 k mm（模拟
    "仅错误修改 affine 破坏对应"的 S5 v2.1 阴性构造）。
    """
    inst = instances["instances"]
    iop = inst[0]["image_orientation_patient"]
    ps = inst[0]["pixel_spacing"]
    # LPS -> RAS：diag(-1,-1,1)（x/y 取负、z 不变号——与 _expected_affine 修正后
    # 同一约定；PR11 P1-1）
    l2r = np.array([-1.0, -1.0, 1.0])
    row_cos = np.asarray(iop[0:3], dtype=float) * l2r
    col_cos = np.asarray(iop[3:6], dtype=float) * l2r
    normal_lps = np.cross(iop[0:3], iop[3:6])
    normal_ras = normal_lps * l2r
    ipp0 = inst[0]["image_position_patient"]
    origin_ras = np.asarray(ipp0, dtype=float) * l2r
    aff = np.eye(4)
    # 标准 DICOM：列索引 c 沿 IOP 前三步进 PS[1]，行索引 r 沿后三步进 PS[0]；
    # .T 约定下 affine 第 0 列对应列索引（F1 订正）
    aff[0:3, 0] = np.asarray(row_cos) * ps[1]
    aff[0:3, 1] = np.asarray(col_cos) * ps[0]
    # 帧 k 沿 -normal_lps 步进（法向降序）：RAS 增量 = -normal_ras * step
    # （与 _expected_affine 的中位 IPP 差重建一致）
    aff[0:3, 2] = -np.asarray(normal_ras) * inst[0]["slice_thickness_mm"]
    aff[0:3, 3] = origin_ras
    if bad_affine_shift is not None:
        aff[0, 3] += bad_affine_shift
    # 帧序法向降序（帧 0 法向距离最大）+ LPS→RAS z 不变号 → NIfTI 切片
    # （世界 z 升序）与帧序同向：切片 k ↔ 帧 k（IPP z 相等，实测与真实 CHAOS
    # 一致）；.T 约定 arr[i,j,k] = pixel_k(row=j, col=i)
    arr = np.transpose(voxels, (2, 1, 0)).copy()
    if reorient:
        arr = np.transpose(arr, (1, 0, 2))
    return nib.Nifti1Image(arr, aff)


def _dicom_pixels_for_nifti(voxels: np.ndarray, instances: dict[str, Any]) -> np.ndarray:
    """构造"与 NIfTI 对应的 DICOM 原始像素序列"（帧序法向降序）。"""
    return voxels.copy()


# ---------------------------------------------------------------------------
# DICOM→RAS 约定（diag(-1,-1,1)）：独立坐标参考回归（PR11 P1-1）
# ---------------------------------------------------------------------------


def _nifti_from_dicom_independent(
    voxels: np.ndarray,
    instances: dict[str, Any],
    *,
    wrong_z_flip: bool = False,
) -> nib.Nifti1Image:
    """独立坐标参考构造 NIfTI（不复用校验器的重建公式）。

    DICOM LPS → NIfTI RAS 用 diag(-1,-1,1)（x/y 取负、z 不变号）逐体素映射：
    标准 DICOM 公式 pixel(row=r, col=c) 的 LPS = IPP0 + c·ps[1]·row_cos + r·ps[0]·col_cos
    - k·step·normal（帧 k 沿 -normal 步进，法向降序），RAS = diag(-1,-1,1) @ LPS。
    数组为 .T 约定：arr[i,j,k] = pixel(row=j, col=i)，故 i（第 0 轴）即列索引。
    wrong_z_flip=True 时对 z 分量也取负（diag(-1,-1,-1)，PR11 P1-1 指控的
    错误约定形态）——正确校验下必须被拒收。
    """
    inst = instances["instances"]
    iop = inst[0]["image_orientation_patient"]
    ps = inst[0]["pixel_spacing"]
    step = inst[0]["slice_thickness_mm"]
    ipp0 = np.asarray(inst[0]["image_position_patient"], dtype=float)
    row_cos = np.asarray(iop[0:3], dtype=float)
    col_cos = np.asarray(iop[3:6], dtype=float)
    normal = np.cross(row_cos, col_cos)
    sx, sy, sz = (-1.0, -1.0, -1.0) if wrong_z_flip else (-1.0, -1.0, 1.0)
    # 列向量与原点按 diag(sx, sy, sz) 逐列变换（体素轴方向 = LPS 方向的 RAS 像）
    c0 = np.asarray([sx * row_cos[0], sy * row_cos[1], sz * row_cos[2]]) * ps[1]
    c1 = np.asarray([sx * col_cos[0], sy * col_cos[1], sz * col_cos[2]]) * ps[0]
    ck = np.asarray([sx * (-normal[0]), sy * (-normal[1]), sz * (-normal[2])]) * step
    origin = np.asarray([sx * ipp0[0], sy * ipp0[1], sz * ipp0[2]])
    aff = np.eye(4)
    aff[0:3, 0], aff[0:3, 1], aff[0:3, 2], aff[0:3, 3] = c0, c1, ck, origin
    arr = np.transpose(voxels, (2, 1, 0)).copy()  # (col, row, k)，.T 约定
    return nib.Nifti1Image(arr, aff)


class TestDicomToRasConvention:
    """PR11 P1-1：LPS→RAS 用 diag(-1,-1,1)，独立坐标参考 + 非方形/非等间距/斜向回归。"""

    # 斜向切层（row_cos 含 z 分量）+ 非方形 + 非等间距 + 非整数层距
    # （0.6/0.8 精确单位向量，0.707 截断误差会引入 ~2.7e-4 affine 残差）
    IOP_OBLIQUE = [0.6, 0.0, 0.8, 0.0, 1.0, 0.0]
    PS = [2.0, 3.0]
    STEP = 2.5
    SHAPE = (8, 6)
    N = 5

    def _source(self, iop: list[float]) -> tuple[dict[str, Any], np.ndarray]:
        return _dicom_source_instances(self.N, ps=1.0, step=self.STEP, iop=iop, shape=self.SHAPE)

    def test_oblique_correct_conversion_passes_all_three(self) -> None:
        """正确转换（diag(-1,-1,1)，独立坐标参考）→ 三项校验全过。"""
        src, voxels = self._source(self.IOP_OBLIQUE)
        for e in src["instances"]:
            e["pixel_spacing"] = self.PS
        img = _nifti_from_dicom_independent(voxels, src)
        res_affine = check_affine_vs_dicom(img, src)
        res_pixel = check_pixel_sampling(img, src, dicom_pixels=voxels)
        res_corr = check_geometry_correspondence(img, src)
        assert res_affine.passed, res_affine.reasons
        assert res_pixel.passed, res_pixel.reasons
        assert res_corr.passed, res_corr.reasons

    def test_oblique_wrong_z_convention_rejected(self) -> None:
        """错误约定（diag(-1,-1,-1)，z 分量也取负）→ 校验拒收（不误放行）。"""
        src, voxels = self._source(self.IOP_OBLIQUE)
        for e in src["instances"]:
            e["pixel_spacing"] = self.PS
        img = _nifti_from_dicom_independent(voxels, src, wrong_z_flip=True)
        res_affine = check_affine_vs_dicom(img, src)
        res_corr = check_geometry_correspondence(img, src)
        assert not res_affine.passed
        assert not res_corr.passed

    def test_axial_standard_convention_invariant(self) -> None:
        """轴向标准 IOP（z 分量全零）下两约定等价：正确构造三项全过（CHAOS 口径不变）。"""
        src, voxels = self._source([1.0, 0.0, 0.0, 0.0, 1.0, 0.0])
        img = _nifti_from_dicom_independent(voxels, src)
        assert check_affine_vs_dicom(img, src).passed
        assert check_pixel_sampling(img, src, dicom_pixels=voxels).passed
        assert check_geometry_correspondence(img, src).passed


# ---------------------------------------------------------------------------
# ① affine 对照 DICOM 原始 IOP/IPP 重建校验
# ---------------------------------------------------------------------------


class TestCheckAffineVsDicom:
    def test_matching_geometry_passes(self) -> None:
        src, voxels = _dicom_source_instances(5)
        img = _nifti_from_dicom(voxels, src)
        res = check_affine_vs_dicom(img, src)
        assert res.passed
        assert res.reasons == []

    def test_wrong_single_iop_rejected(self) -> None:
        """故意改错一层 IOP → 拒收（§8 S4 阴性对照）。"""
        src, voxels = _dicom_source_instances(5)
        img = _nifti_from_dicom(voxels, src)
        src_bad = json.loads(json.dumps(src))
        src_bad["instances"][2]["image_orientation_patient"][3] = 0.5
        res = check_affine_vs_dicom(img, src_bad)
        assert not res.passed
        assert any("IOP" in r or "image_orientation_patient" in r for r in res.reasons)

    def test_wrong_ipp_rejected(self) -> None:
        src, voxels = _dicom_source_instances(5)
        img = _nifti_from_dicom(voxels, src)
        src_bad = json.loads(json.dumps(src))
        src_bad["instances"][1]["image_position_patient"][0] += 3.0
        res = check_affine_vs_dicom(img, src_bad)
        assert not res.passed

    def test_wrong_pixel_spacing_rejected(self) -> None:
        src, voxels = _dicom_source_instances(5)
        img = _nifti_from_dicom(voxels, src)
        src_bad = json.loads(json.dumps(src))
        src_bad["instances"][0]["pixel_spacing"] = [2.0, 2.0]
        res = check_affine_vs_dicom(img, src_bad)
        assert not res.passed
        assert any("spacing" in r.lower() for r in res.reasons)

    def test_shifted_affine_rejected(self) -> None:
        """仅错误修改 affine（平移偏移）→ 拒收（S5 v2.1 阴性构造）。"""
        src, voxels = _dicom_source_instances(5)
        img = _nifti_from_dicom(voxels, src, bad_affine_shift=7.0)
        res = check_affine_vs_dicom(img, src)
        assert not res.passed

    def test_missing_instances_rejected(self) -> None:
        src, voxels = _dicom_source_instances(5)
        img = _nifti_from_dicom(voxels, src)
        res = check_affine_vs_dicom(img, None)
        assert not res.passed


# ---------------------------------------------------------------------------
# ② 像素级抽检
# ---------------------------------------------------------------------------


class TestCheckPixelSampling:
    def test_matching_pixels_pass(self) -> None:
        src, voxels = _dicom_source_instances(5)
        img = _nifti_from_dicom(voxels, src)
        res = check_pixel_sampling(img, src, dicom_pixels=voxels)
        assert res.passed

    def test_transposed_voxels_fail(self) -> None:
        """故意转置一层（CHAOS 损坏模式）→ 抽检失败（§8 S5 阴性对照）。"""
        src, voxels = _dicom_source_instances(5, shape=(8, 6))
        img = _nifti_from_dicom(voxels, src, reorient=True)
        res = check_pixel_sampling(img, src, dicom_pixels=voxels)
        assert not res.passed

    def test_wrong_intensity_scaling_fails(self) -> None:
        """DICOM 有 rescale slope/intercept 而 NIfTI 未统一强度尺度 → 失败。"""
        src, voxels = _dicom_source_instances(5, dtype=np.uint16)
        img = _nifti_from_dicom(voxels, src)
        scaled = (voxels.astype(np.float64) * 2.0 + 100.0).astype(np.uint16)
        res = check_pixel_sampling(img, src, dicom_pixels=scaled, rescale=(2.0, 100.0))
        assert not res.passed

    def test_rescale_applied_passes(self) -> None:
        """DICOM 像素带 rescale slope/intercept，比对前统一到同一强度尺度 → 通过。"""
        src, voxels = _dicom_source_instances(5)
        img = _nifti_from_dicom(voxels, src)
        # 存储值 = (体素值 - intercept) / slope：与 NIfTI 体素值同尺度；
        # intercept=-100 保证 stored 非负（uint16 无负值，负值会回绕失真）
        stored = ((voxels.astype(np.float64) + 100.0) / 2.0).astype(np.uint16)
        res = check_pixel_sampling(img, src, dicom_pixels=stored, rescale=(2.0, -100.0))
        assert res.passed

    def test_no_dicom_pixels_skipped(self) -> None:
        """像素不可得（如仅有 source_instances_json）→ 抽检跳过而非拒收。"""
        src, voxels = _dicom_source_instances(5)
        img = _nifti_from_dicom(voxels, src)
        res = check_pixel_sampling(img, src, dicom_pixels=None)
        assert res.passed
        assert any("skip" in r.lower() or "不可得" in r for r in res.reasons)

    @pytest.mark.parametrize(
        "iop",
        [
            [1.0, 0.0, 0.0, 0.0, 1.0, 0.0],  # axial standard（CHAOS 同款）
            [-1.0, 0.0, 0.0, 0.0, 1.0, 0.0],  # 行 x 分量为负
            [0.0, 1.0, 0.0, 1.0, 0.0, 0.0],  # 面内行列互换
            [0.0, 0.0, -1.0, 0.0, 1.0, 0.0],  # 法向 -z
            [1.0, 0.0, 0.0, 0.0, 0.0, 1.0],  # 列沿 z
            [0.0, -1.0, 0.0, 1.0, 0.0, 0.0],  # 行沿 -y
            [0.707, 0.707, 0.0, 0.0, 1.0, 0.0],  # 斜向行（双非零分量）
            [-0.707, 0.707, 0.0, 0.0, 1.0, 0.0],  # 斜向行 x 负
            [0.0, 1.0, 0.0, -0.707, -0.707, 0.0],  # 斜向列
            [0.6, 0.8, 0.0, -0.8, 0.6, 0.0],  # 全斜面内
        ],
    )
    def test_flip_per_component_all_iop_orientations_pass(self, iop) -> None:
        """nit d：逐分量符号比对——任意轴向/斜向 IOP 下转换产物不翻转、抽检通过。

        现状逐轴 shortcut（flip_rows=iop[0]<0 / flip_cols=iop[4]<0）对行 x 分量
        为负或斜向列分量为负的 orientation 误翻转会拒收正确转换的 series
        （实测 probe：12 种 IOP 转换产物全部 none-flip 对齐）。
        """
        src, voxels = _dicom_source_instances(4, iop=iop, shape=(8, 6))
        img = _nifti_from_dicom(voxels, src)
        res = check_pixel_sampling(img, src, dicom_pixels=voxels)
        assert res.passed, res.reasons


# ---------------------------------------------------------------------------
# ③ 几何对应校验（数组索引→患者物理坐标）
# ---------------------------------------------------------------------------


class TestCheckGeometryCorrespondence:
    def test_correspondence_preserved_passes(self) -> None:
        """S5 v2.1 正向：数组重排并同步补偿 affine（物理对应一致）→ 通过。"""
        src, voxels = _dicom_source_instances(5)
        img = _nifti_from_dicom(voxels, src)
        # 面内重排数组（x/y 互换）并同步补偿 affine（列向量互换）——
        # 物理对应保持一致
        arr = np.asarray(img.dataobj)
        arr_t = np.transpose(arr, (1, 0, 2))
        aff_t = img.affine.copy()
        aff_t[:, 0], aff_t[:, 1] = img.affine[:, 1].copy(), img.affine[:, 0].copy()
        img_t = nib.Nifti1Image(arr_t, aff_t)
        res = check_geometry_correspondence(img_t, src)
        assert res.passed

    def test_affine_only_change_rejected(self) -> None:
        """S5 v2.1 阴性：仅错误修改 affine，破坏数组索引→物理坐标对应 → 拒收。"""
        src, voxels = _dicom_source_instances(5)
        img = _nifti_from_dicom(voxels, src, bad_affine_shift=7.0)
        res = check_geometry_correspondence(img, src)
        assert not res.passed

    def test_layer_positions_use_actual_ipp(self) -> None:
        """层间位置用实际 IPP：非均匀层距（层序号×标称层厚推算会错）仍通过。"""
        src, voxels = _dicom_source_instances(6, step=2.0)
        # 手工打乱层距：第 3 层 IPP 沿法向多移 1mm（非均匀）
        src2 = json.loads(json.dumps(src))
        iop = src2["instances"][0]["image_orientation_patient"]
        normal = np.cross(iop[0:3], iop[3:6])
        src2["instances"][3]["image_position_patient"] = list(
            np.asarray(src2["instances"][3]["image_position_patient"]) - 1.0 * normal
        )
        # 按打乱后的实际 IPP 重建 NIfTI affine（转换层如实记录）
        img = _nifti_from_dicom(voxels, src2)
        res = check_geometry_correspondence(img, src2)
        assert res.passed

    def test_transposed_array_correspondence_broken(self) -> None:
        """转置数组而 affine 按未转置写（CHAOS 个案模式）→ 对应破坏 → 拒收。"""
        src, voxels = _dicom_source_instances(5, shape=(8, 6))
        img = _nifti_from_dicom(voxels, src, reorient=True)
        res = check_geometry_correspondence(img, src)
        assert not res.passed

    def test_negative_determinant_passes(self) -> None:
        """硬红线：负 determinant 但对应正确的 case 必须通过。"""
        src, voxels = _dicom_source_instances(5)
        img = _nifti_from_dicom(voxels, src)
        # 把 affine 一列取负（determinant 变号），同时把对应数组轴翻转——
        # 物理对应保持一致，determinant 为负但正确
        arr = np.asarray(img.dataobj)
        arr_f = arr[:, ::-1, :].copy()
        aff_f = img.affine.copy()
        aff_f[:, 1] = -aff_f[:, 1]
        aff_f[0, 3] = aff_f[0, 3] + (img.shape[1] - 1) * aff_f[1, 1] * 0  # 平移随翻转更新
        # 平移更新：翻转后原点 = 原点 + (n-1)*列向量
        aff_f[0:3, 3] = img.affine[0:3, 3] + (img.shape[1] - 1) * img.affine[0:3, 1]
        aff_f[:, 1] = -img.affine[:, 1]
        img_f = nib.Nifti1Image(arr_f, aff_f)
        assert np.linalg.det(img_f.affine[0:3, 0:3]) * np.linalg.det(img.affine[0:3, 0:3]) < 0
        res = check_geometry_correspondence(img_f, src)
        assert res.passed
        res_a = check_affine_vs_dicom(img_f, src)
        assert not res_a.passed  # affine 重建校验按 DICOM 原几何仍拒收——两函数口径独立


# ---------------------------------------------------------------------------
# Hypothesis 属性测试（derandomize=True 固定 seed）
# ---------------------------------------------------------------------------


@st.composite
def _geom_params(draw) -> dict[str, Any]:
    iop = draw(
        st.sampled_from(
            [
                [1.0, 0.0, 0.0, 0.0, 1.0, 0.0],
                [0.0, 1.0, 0.0, -1.0, 0.0, 0.0],
                [1.0, 0.0, 0.0, 0.0, 0.0, 1.0],
                [0.0, 0.0, -1.0, 0.0, 1.0, 0.0],
                [0.0, -1.0, 0.0, 1.0, 0.0, 0.0],
            ]
        )
    )
    return {
        "n": draw(st.integers(min_value=3, max_value=6)),
        "ps": draw(st.sampled_from([0.5, 1.0, 1.89453125, 2.5])),
        "step": draw(st.sampled_from([1.0, 2.0, 5.0])),
        "iop": iop,
        "seed": draw(st.integers(min_value=0, max_value=10**6)),
    }


class TestProperties:
    @given(params=_geom_params())
    @settings(derandomize=True, max_examples=25, deadline=None)
    def test_reorient_with_compensated_affine_preserves_correspondence(
        self, params: dict[str, Any]
    ) -> None:
        """重排 + 补偿 affine 的不变性：任意合法几何下物理对应一致 → 通过。"""
        src, voxels = _dicom_source_instances(**params)
        img = _nifti_from_dicom(voxels, src)
        arr = np.asarray(img.dataobj)
        arr_t = np.transpose(arr, (1, 0, 2))
        aff_t = img.affine.copy()
        aff_t[:, 0], aff_t[:, 1] = img.affine[:, 1].copy(), img.affine[:, 0].copy()
        img_t = nib.Nifti1Image(arr_t, aff_t)
        res = check_geometry_correspondence(img_t, src)
        assert res.passed

    @given(params=_geom_params())
    @settings(derandomize=True, max_examples=25, deadline=None)
    def test_intensity_scaling_invariance(self, params: dict[str, Any]) -> None:
        """强度缩放不变性：DICOM 存储值带 slope/intercept，统一尺度后像素比对通过。"""
        src, voxels = _dicom_source_instances(**params)
        img = _nifti_from_dicom(voxels, src)
        stored = ((voxels.astype(np.float64) + 7.0) / 3.0).astype(np.uint16)
        res = check_pixel_sampling(img, src, dicom_pixels=stored, rescale=(3.0, -7.0))
        assert res.passed

    @given(params=_geom_params())
    @settings(derandomize=True, max_examples=25, deadline=None)
    def test_determinant_sign_independence(self, params: dict[str, Any]) -> None:
        """determinant 符号无关性：det<0 但对应正确的 case 必须通过。"""
        src, voxels = _dicom_source_instances(**params)
        img = _nifti_from_dicom(voxels, src)
        arr = np.asarray(img.dataobj)
        arr_f = arr[:, ::-1, :].copy()
        aff_f = img.affine.copy()
        aff_f[0:3, 3] = img.affine[0:3, 3] + (img.shape[1] - 1) * img.affine[0:3, 1]
        aff_f[:, 1] = -img.affine[:, 1]
        img_f = nib.Nifti1Image(arr_f, aff_f)
        assert np.linalg.det(img_f.affine[0:3, 0:3]) * np.linalg.det(img.affine[0:3, 0:3]) < 0
        res = check_geometry_correspondence(img_f, src)
        assert res.passed


# ---------------------------------------------------------------------------
# 返回类型契约
# ---------------------------------------------------------------------------


class TestResultContract:
    def test_result_has_reasons_and_details(self) -> None:
        src, voxels = _dicom_source_instances(5)
        img = _nifti_from_dicom(voxels, src, bad_affine_shift=1.0)
        res = check_affine_vs_dicom(img, src)
        assert isinstance(res, GeomCheckResult)
        assert not res.passed
        assert res.reasons
        assert isinstance(res.details, dict)


# ---------------------------------------------------------------------------
# 真实数据冒烟（CHAOS 转置教训个案，本机产物，CI 跳过）
# ---------------------------------------------------------------------------


def _chaos_paths() -> dict[str, Any] | None:
    from pathlib import Path

    nii = Path.home() / "data/BodyDonor/downloads/n1/chaos_nii/chaos_13_T1DUAL_image.nii.gz"
    probe = (
        Path.home()
        / "data/BodyDonor/downloads/n1/chaos_dicom_probe/Train_Sets/MR/13/T1DUAL/DICOM_anon/InPhase"
    )
    if not nii.exists() or not probe.exists():
        return None
    return {"nii": nii, "probe": probe}


class TestChaosRealData:
    @pytest.mark.local_artifacts
    def test_pre_fix_transposed_case_rejected(self) -> None:
        """未修复转置 case（chaos_13 T1DUAL 备份）→ 抽检与对应校验必须拒收。"""
        paths = _chaos_paths()
        if paths is None:
            pytest.skip("本机 CHAOS 产物不在")
        # 备份在 chaos_nii/ 的父目录（downloads/n1/），不在 chaos_nii/ 内
        backup = (
            paths["nii"].parent.parent / "chaos_nii_pre_fix_backup_chaos_13_T1DUAL_image.nii.gz"
        )
        if not backup.exists():
            pytest.skip("未修复备份不在")
        img = nib.load(str(backup))
        dcms = sorted(paths["probe"].glob("*.dcm"))
        import pydicom as _pd

        datasets = [_pd.dcmread(str(p)) for p in dcms]
        inst = _instances_from_pydicom(datasets)
        # inst 与 pixels 同序（真实 probe filename 序 = 切片序，实测 identity）
        pixels = np.stack([d.pixel_array for d in datasets])
        res_corr = check_geometry_correspondence(img, inst)
        res_pix = check_pixel_sampling(img, inst, dicom_pixels=pixels)
        assert not res_corr.passed
        assert not res_pix.passed

    @pytest.mark.local_artifacts
    def test_fixed_case_passes(self) -> None:
        """修复后 case（chaos_nii 主目录）→ 三项校验须通过。"""
        paths = _chaos_paths()
        if paths is None:
            pytest.skip("本机 CHAOS 产物不在")
        img = nib.load(str(paths["nii"]))
        import pydicom as _pd

        dcms = sorted(paths["probe"].glob("*.dcm"))
        datasets = [_pd.dcmread(str(p)) for p in dcms]
        # 真实 probe filename 序 = 切片序（实测 z 升序 identity）——inst 与
        # pixels 须同序（check 的 fk 是 inst 序索引）
        inst = _instances_from_pydicom(datasets)
        pixels = np.stack([d.pixel_array for d in datasets])
        assert check_geometry_correspondence(img, inst).passed
        assert check_pixel_sampling(img, inst, dicom_pixels=pixels).passed


def _instances_from_pydicom(datasets: list[Any]) -> dict[str, Any]:
    """pydicom datasets → source_instances_json 结构（头字段，不取像素）。"""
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
