"""CHAOS MR DICOM→NIfTI 几何重建（切片 2 / A0–A3）。

旧转换对倾斜 series 保留理想轴位 affine（残差 2.249–25.579 mm，见
`eval/oblique_series_quarantine.json`）；像素层与层序本身是正确的。本模块按
源 DICOM 标头重建 image 与 GT 的 affine，不做任何像素插值（A2 判定：40 个
series 的 IOP 逐层一致、IPP 步进规则、无重复层与面内位移，可由单一 affine
精确表示）。

约定（与生产 `institution_session` / `_expected_affine` 一致，但实现独立）：

- 层序：按 IPP 在层法向（IOP 叉积）上的投影升序；帧 0 = 投影最小层。
- 数组：NIfTI[i, j, k] = pixel_array[j, i]（项目 .T 约定）。
- 几何：P_LPS = IPP + col·PS[1]·IOP[:3] + row·PS[0]·IOP[3:]；RAS = diag(-1,-1,1)。

本模块只读源数据，不写旧 `chaos_nii/` 目录；写盘由 `scripts/rebuild_chaos_mr_geometry.py`
负责（独立版本目录）。
"""

from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

LPS_TO_RAS = np.array([-1.0, -1.0, 1.0])

# A2 判定阈值（源标头精度：IPP/PS 以 1e-5 mm 级文本存储，层间步进偏差实测
# ≤ 2.4e-5 mm；面内位移实测 ≤ 1.7e-6 mm）
IOP_TOL = 1e-5
INPLANE_SHIFT_TOL_MM = 1e-3
STEP_TOL_MM = 1e-2
# 重复层：相邻（法向排序后）IPP 欧氏距离 <= 此值视为同一位置（精确判定，亚微米不同不算重复）
DUP_IPP_TOL_MM = 1e-9

PHASE_BY_SEQUENCE = {"T1DUAL": "InPhase", "T2SPIR": None}

CONVERSION_VERSION = "v2_mr_geometry"
# 残差阈值冻结（2026-12-31 用户裁决）：实测底噪 1.86e-4 mm，阈值 1e-3 mm 留 5 倍
# 余量。后续新数据直接用冻结值，不按病例结果动态放宽。
FROZEN_RESIDUAL_THRESHOLD_MM = 1e-3
_DEFAULT_N1 = Path.home() / "data/BodyDonor/downloads/n1"
# CHAOS MR Train_Sets：20 例 × (T1DUAL, T2SPIR)
EXPECTED_SERIES = 40


def default_chaos_nifti_dir() -> Path:
    """新研究默认消费的 CHAOS MR 几何产物目录（v2_mr_geometry，旧 chaos_nii 只读归档）。"""
    return _DEFAULT_N1 / "chaos_nii_v2" / CONVERSION_VERSION


def check_version_threshold(ver: dict) -> None:
    """version.json 的 residual_threshold_mm 必须等于冻结常量（不信任可变产物值）。"""
    t = ver.get("residual_threshold_mm")
    if t != FROZEN_RESIDUAL_THRESHOLD_MM:
        raise ChaosSourceError(
            f"version.json residual_threshold_mm={t!r} 与冻结阈值 "
            f"{FROZEN_RESIDUAL_THRESHOLD_MM} 不一致（拒绝信任可变产物值）"
        )


def series_acceptance_failures(e: dict) -> list[str]:
    """convert_report 单 series 完整验收（build / quarantine / resolve 共用）。

    像素/GT 层标志 + GT 全层覆盖 + 数学残差 + 写盘重读残差均须 < 冻结阈值。
    GT 覆盖按 n_slices_with_gt == n_slices 判定（新字段 gt_covers_all_layers 存在时
    须同为 True；旧报告字段 gt_names_subset_of_dcm 恒真、不作覆盖证据）。
    """
    bad: list[str] = []
    for flag in ("pixel_layer_check", "gt_layer_check"):
        if e.get(flag) is not True:
            bad.append(f"{flag}={e.get(flag)!r}")
    n, n_gt = e.get("n_slices"), e.get("n_slices_with_gt")
    if n is None or n_gt != n or e.get("gt_covers_all_layers", True) is not True:
        bad.append(f"GT 未覆盖全部层（{n_gt}/{n}）")
    for key in ("residual_after_mm", "residual_reread_mm"):
        r = e.get(key)
        if not isinstance(r, (int, float)) or not r < FROZEN_RESIDUAL_THRESHOLD_MM:
            bad.append(f"{key}={r!r} 未低于冻结阈值 {FROZEN_RESIDUAL_THRESHOLD_MM}")
    return bad


def chaos_record_eligibility(cid: str, rec: dict | None, geo: dict) -> tuple[str, str | None]:
    """切片 2 结果记录的统一资格判定（build / supplement 共用；fail-closed）。

    返回 (状态, 原因)：状态 `eligible` 才可进有效校准清单 / 配对统计 / 双轨统计。
    判定：结果记录存在且非 error、几何通过（CHAOS 依 convert_report，AMOS 沿既有
    路径）、input/gt 指纹记录齐全且与 convert_report 一致。
    """
    if rec is None:
        return "ineligible", "推理结果缺失"
    if "error" in rec:
        return "ineligible", f"推理 error：{str(rec['error'])[:200]}"
    if not cid.startswith("chaos_"):
        return "eligible", None  # AMOS：本切片未改动其转换入口
    e = geo.get(cid.removeprefix("chaos_"))
    if e is None:
        return "ineligible", "convert_report 无该例（几何 missing）"
    bad = series_acceptance_failures(e)
    if bad:
        return "ineligible", "几何未通过：" + "；".join(bad)
    img, gt = rec.get("input_sha256"), rec.get("gt_sha256")
    if not img or img != e.get("image_sha256"):
        return "ineligible", "结果 input_sha256 与 convert_report image_sha256 不一致或缺失"
    if not gt:
        return "ineligible", "结果未记录 gt_sha256（不可核验）"
    if gt != e.get("label_sha256"):
        return "ineligible", "结果 gt_sha256 与 convert_report label_sha256 不一致"
    return "eligible", None


def resolve_chaos_nifti_dir(path: Path | None = None, *, verify_hashes: bool = True) -> Path:
    """解析并校验 CHAOS NIfTI 目录：必须是带版本记录的修复版，legacy chaos_nii 拒绝。

    核验：version.json 版本号/冻结阈值与 n_series、convert_report.json 存在且覆盖
    40 series、逐 series 完整验收（series_acceptance_failures）、每 series
    image/label 文件在盘；verify_hashes 时逐文件 sha256 对 convert_report。
    """
    import hashlib

    p = Path(path) if path is not None else default_chaos_nifti_dir()
    ver_p = p / "version.json"
    if not ver_p.exists():
        raise ChaosSourceError(f"拒绝非版本化 CHAOS NIfTI 目录（legacy 只读归档）：{p}")
    ver = json.loads(ver_p.read_text(encoding="utf-8"))
    if ver.get("conversion_version") != CONVERSION_VERSION:
        raise ChaosSourceError(
            "CHAOS NIfTI 转换版本不符"
            f"（{ver.get('conversion_version')!r} != {CONVERSION_VERSION}）：{p}"
        )
    rep_p = p / "convert_report.json"
    if not rep_p.exists():
        raise ChaosSourceError(f"convert_report.json 缺失：{p}")
    check_version_threshold(ver)
    rep = json.loads(rep_p.read_text(encoding="utf-8"))
    entries = {f"chaos_{c}_{q}": e for c, v in rep.items() for q, e in v.items()}
    if len(entries) != EXPECTED_SERIES or ver.get("n_series") != EXPECTED_SERIES:
        raise ChaosSourceError(
            f"series 数不符（report {len(entries)} / version {ver.get('n_series')!r}"
            f" != {EXPECTED_SERIES}）：{p}"
        )
    for cid, e in sorted(entries.items()):
        bad = series_acceptance_failures(e)
        if bad:
            raise ChaosSourceError(f"{cid} 验收未通过：{'；'.join(bad)}：{p}")
        for kind in ("image", "label"):
            f = p / f"{cid}_{kind}.nii.gz"
            if not f.exists():
                raise ChaosSourceError(f"文件清单不全，缺 {f.name}：{p}")
            if verify_hashes:
                want = e.get(f"{kind}_sha256")
                if not want or hashlib.sha256(f.read_bytes()).hexdigest() != want:
                    raise ChaosSourceError(f"{f.name} sha256 与 convert_report 不符：{p}")
    return p


class ChaosSourceError(RuntimeError):
    """源 DICOM/GT 缺失、不一致或不可由单一 affine 表示。"""


@dataclass
class LayerSet:
    """一个 series 的逐层 DICOM（已按 IPP 法向投影升序）+ GT PNG 数组。"""

    case: str
    sequence: str
    phase: str | None
    layers: list[Any] = field(default_factory=list)  # pydicom Dataset（含像素）
    stems: list[str] = field(default_factory=list)  # 源文件名（不含扩展名），层序对齐
    pixels: list[np.ndarray] = field(default_factory=list)  # 原始 pixel_array（row, col）
    gt: dict[str, np.ndarray] = field(default_factory=dict)  # GT PNG 数组（row, col），按 stem
    gt_names: list[str] = field(default_factory=list)  # GT 文件名（层序）
    source: str = ""

    @property
    def n(self) -> int:
        return len(self.layers)

    @property
    def rows(self) -> int:
        return int(self.layers[0].Rows)

    @property
    def cols(self) -> int:
        return int(self.layers[0].Columns)


@dataclass
class Plan:
    representable: bool
    reasons: list[str] = field(default_factory=list)
    normal: np.ndarray | None = None
    step_mm: float | None = None


def _normal(iop: np.ndarray) -> np.ndarray:
    n = np.cross(iop[:3], iop[3:])
    norm = float(np.linalg.norm(n))
    if norm < 1e-9:
        raise ChaosSourceError("IOP 行/列方向共线（法向退化）")
    return n / norm


def _finish(
    case: str,
    sequence: str,
    phase: str | None,
    source: str,
    layers: list[Any],
    stems: list[str],
    gt_raw: dict[str, np.ndarray],
) -> LayerSet:
    """层序排序 + GT 与 DICOM 逐层对应核验（GT 必须是 DICOM 层名的子集）。"""
    iop = np.asarray(layers[0].ImageOrientationPatient, float)
    normal = _normal(iop)
    order = sorted(
        range(len(layers)),
        key=lambda k: float(np.dot(np.asarray(layers[k].ImagePositionPatient, float), normal)),
    )
    layers = [layers[k] for k in order]
    stems = [stems[k] for k in order]
    extra = set(gt_raw) - set(stems)
    if extra:
        raise ChaosSourceError(
            f"GT {sorted(extra)[:3]} 无同名 DICOM 层（GT 与源层序对应不成立）：{source}"
        )
    gt_names = [s + ".png" for s in stems if s in gt_raw]
    return LayerSet(
        case=case,
        sequence=sequence,
        phase=phase,
        layers=layers,
        stems=stems,
        pixels=[d.pixel_array for d in layers],
        gt=gt_raw,
        gt_names=gt_names,
        source=source,
    )


def load_layers(series_dir: Path) -> LayerSet:
    """读一个 series 目录（DICOM/*.dcm [+ 同级 Ground/*.png]），按 IPP 法向升序排列。

    目录结构沿用 CHAOS 源布局：`<case>/<seq>/DICOM_anon/`（T1DUAL 下再分
    InPhase/OutPhase），GT 在同级 `Ground/`。
    """
    import pydicom
    from PIL import Image

    series_dir = Path(series_dir)
    files = sorted(series_dir.glob("*.dcm"))
    if not files:
        raise ChaosSourceError(f"DICOM 缺失：{series_dir}")
    phase = series_dir.name if series_dir.name in ("InPhase", "OutPhase") else None
    seq_dir = series_dir.parent.parent if phase else series_dir.parent
    if seq_dir.name == "DICOM_anon":  # 调用方直接传了 DICOM_anon
        seq_dir = seq_dir.parent
    layers = [pydicom.dcmread(str(f)) for f in files]
    stems = [f.stem for f in files]
    gt_dir = seq_dir / "Ground"  # InPhase/OutPhase 共用一份 Ground
    gt_raw = (
        {f.stem: np.asarray(Image.open(f)) for f in sorted(gt_dir.glob("*.png"))}
        if gt_dir.is_dir()
        else {}
    )
    return _finish(seq_dir.parent.name, seq_dir.name, phase, str(series_dir), layers, stems, gt_raw)


def _zip_prefix(case: str, sequence: str, phase: str | None) -> str:
    base = f"Train_Sets/MR/{case}/{sequence}/DICOM_anon/"
    return base + (f"{phase}/" if phase else "")


def load_series_from_zip(
    zip_path: Path, case: str, sequence: str, phase: str | None = "InPhase"
) -> LayerSet:
    """从 CHAOS 源 zip 直读一个 series（不依赖解压目录）。"""
    import pydicom
    from PIL import Image

    if sequence not in PHASE_BY_SEQUENCE:
        raise ChaosSourceError(f"未知序列：{sequence}")
    if sequence == "T1DUAL" and phase is None:
        raise ChaosSourceError("T1DUAL 必须显式指定 phase（InPhase/OutPhase 不混成同一体数据）")
    if sequence != "T1DUAL" and phase is not None:
        raise ChaosSourceError(f"{sequence} 无 phase 子目录")
    prefix = _zip_prefix(case, sequence, phase)
    with zipfile.ZipFile(str(zip_path)) as zf:
        names = sorted(n for n in zf.namelist() if n.startswith(prefix) and n.endswith(".dcm"))
        if not names:
            raise ChaosSourceError(f"DICOM 缺失：{prefix}")
        layers = [pydicom.dcmread(io.BytesIO(zf.read(n))) for n in names]
        stems = [n.rsplit("/", 1)[1][:-4] for n in names]
        gt_prefix = f"Train_Sets/MR/{case}/{sequence}/Ground/"
        gt_names = sorted(
            n for n in zf.namelist() if n.startswith(gt_prefix) and n.endswith(".png")
        )
        gt_raw = {
            n.rsplit("/", 1)[1][:-4]: np.asarray(Image.open(io.BytesIO(zf.read(n))))
            for n in gt_names
        }
    return _finish(case, sequence, phase, prefix, layers, stems, gt_raw)


def series_layers(zip_path: Path, case: str, sequence: str) -> LayerSet:
    """按序列取默认 phase（T1DUAL → InPhase，与既有转换/评分口径一致）。"""
    return load_series_from_zip(zip_path, case, sequence, PHASE_BY_SEQUENCE[sequence])


def plan_series(ls: LayerSet) -> Plan:
    """A2：能否由一个 affine 表示（IOP 一致 / IPP 步进规则 / 无重复层或缺层）。"""
    reasons: list[str] = []
    if ls.n < 2:
        return Plan(False, [f"层数 {ls.n} < 2，无法由 affine 表示"])
    iops = np.asarray([np.asarray(d.ImageOrientationPatient, float) for d in ls.layers])
    iop_ref = iops[0]
    iop_dev = float(np.abs(iops - iop_ref).max())
    if iop_dev > IOP_TOL:
        reasons.append(f"IOP 逐层不一致（最大偏差 {iop_dev:.3e} > {IOP_TOL}）")
    pss = np.asarray([np.asarray(d.PixelSpacing, float) for d in ls.layers])
    if np.abs(pss - pss[0]).max() > 1e-6:
        reasons.append("PixelSpacing 逐层不一致")
    normal = _normal(iop_ref)
    ipps = np.asarray([np.asarray(d.ImagePositionPatient, float) for d in ls.layers])
    diffs = np.diff(ipps, axis=0)
    proj = diffs @ normal
    inplane = diffs - np.outer(proj, normal)
    if np.abs(inplane).max() > INPLANE_SHIFT_TOL_MM:
        reasons.append(f"IPP 含面内位移（最大 {np.abs(inplane).max():.6f} mm），需重采样")
    step = float(np.median(proj))
    if step <= 0:
        reasons.append("IPP 法向步进非正（层序或方向异常）")
    elif np.abs(proj - step).max() > STEP_TOL_MM:
        reasons.append(f"IPP 步进不规则或存在重复/缺层（偏差 {np.abs(proj - step).max():.6f} mm）")
    # ls.layers 已按法向投影排序：重复层必相邻
    if (np.linalg.norm(diffs, axis=1) <= DUP_IPP_TOL_MM).any():
        reasons.append("重复层（相同 IPP 多帧）")
    return Plan(not reasons, reasons, normal=normal, step_mm=step)


def affine_from_layers(ls: LayerSet) -> np.ndarray:
    """按源标头重建 RAS affine（帧 0 = 法向投影最小层）。"""
    plan = plan_series(ls)
    if not plan.representable:
        raise ChaosSourceError(f"{ls.case}/{ls.sequence}: " + "；".join(plan.reasons))
    iop = np.asarray(ls.layers[0].ImageOrientationPatient, float)
    ps = np.asarray(ls.layers[0].PixelSpacing, float)
    aff = np.eye(4)
    aff[:3, 0] = iop[:3] * ps[1] * LPS_TO_RAS
    aff[:3, 1] = iop[3:] * ps[0] * LPS_TO_RAS
    aff[:3, 2] = plan.normal * plan.step_mm * LPS_TO_RAS
    aff[:3, 3] = np.asarray(ls.layers[0].ImagePositionPatient, float) * LPS_TO_RAS
    return aff


def voxel_volume(ls: LayerSet) -> np.ndarray:
    """image 体数据：NIfTI[i, j, k] = pixel_array[j, i]。"""
    return np.stack([px.T for px in ls.pixels], axis=-1)


def gt_volume(ls: LayerSet) -> np.ndarray | None:
    """GT 体数据（与 image 同形、层层对应）；GT 缺失层填 0（不伪造标注）。"""
    if not ls.gt:
        return None
    vol = np.zeros((ls.cols, ls.rows, ls.n), dtype=np.uint8)
    for k, stem in enumerate(ls.stems):
        if stem in ls.gt:
            vol[:, :, k] = ls.gt[stem].T
    return vol


def reconstruct_series(ls: LayerSet):
    """返回 (image Nifti1Image, label Nifti1Image|None)，几何均由源标头重建。"""
    import nibabel as nib

    aff = affine_from_layers(ls)
    vol = voxel_volume(ls)
    img = nib.Nifti1Image(vol.astype(np.float32), aff)
    img.set_qform(aff, code=1)
    img.set_sform(aff, code=2)
    lab_vol = gt_volume(ls)
    if lab_vol is None:
        return img, None
    lab = nib.Nifti1Image(lab_vol, aff)
    lab.set_qform(aff, code=1)
    lab.set_sform(aff, code=2)
    return img, lab


def layer_residuals_mm(affine: np.ndarray, ls: LayerSet) -> np.ndarray:
    """方案 A3 公式逐层四角点残差（mm），返回长度 n 的数组（未四舍五入）。"""
    aff = np.asarray(affine, float)
    out = np.zeros(ls.n)
    i_grid = np.array([0, ls.cols - 1, 0, ls.cols - 1], float)
    j_grid = np.array([0, 0, ls.rows - 1, ls.rows - 1], float)
    for k, d in enumerate(ls.layers):
        ipp = np.asarray(d.ImagePositionPatient, float)
        iop = np.asarray(d.ImageOrientationPatient, float)
        ps = np.asarray(d.PixelSpacing, float)
        p_lps = (
            ipp[None, :]
            + i_grid[:, None] * ps[1] * iop[None, :3]
            + j_grid[:, None] * ps[0] * iop[None, 3:]
        )
        vox = np.stack([i_grid, j_grid, np.full(4, float(k)), np.ones(4)], axis=1)
        got = (aff @ vox.T).T[:, :3]
        out[k] = np.linalg.norm(got - LPS_TO_RAS * p_lps, axis=1).max()
    return out


def audit_series(series_dir: Path, *, case: str, sequence: str, phase: str | None) -> dict:
    """A0：NIfTI 层索引 → SOPInstanceUID/IPP → GT PNG → 转置/翻转操作 的可审计映射。"""
    if sequence == "T1DUAL" and phase not in ("InPhase", "OutPhase"):
        raise ChaosSourceError("T1DUAL 必须显式指定 phase")
    if sequence != "T1DUAL" and phase is not None:
        raise ChaosSourceError(f"{sequence} 无 phase 子目录")
    ls = load_layers(series_dir)
    plan = plan_series(ls)
    return {
        "case_id": f"chaos_{case}_{sequence}",
        "case": case,
        "sequence": sequence,
        "phase": phase,
        "source": ls.source,
        "shape_nifti": [ls.cols, ls.rows, ls.n],
        "n_layers": ls.n,
        "gt_present": len(ls.gt_names),
        "in_plane_ops": "pixels[k].T -> NIfTI[:,:,k]",
        "slice_order": "IPP 在 IOP 叉积法向上的投影升序（k=0 = 投影最小层）",
        "mapping_rule": "gt_png_same_stem",
        "representable": plan.representable,
        "representability_reasons": plan.reasons,
        "layers": [
            {
                "k": k,
                "source_file": stem + ".dcm",
                "sop_instance_uid": str(d.SOPInstanceUID),
                "instance_number": int(getattr(d, "InstanceNumber", 0) or 0),
                "ipp_lps": [float(v) for v in d.ImagePositionPatient],
                "gt_png": stem + ".png" if stem in ls.gt else None,
            }
            for k, (d, stem) in enumerate(zip(ls.layers, ls.stems, strict=True))
        ],
    }
