"""M7 Item 4a：几何校验器核心（设计稿 §1.4，v2.1 口径）。

DICOMweb/转换层门禁项（不可降级为警告），三个校验函数各自独立：

1. **check_affine_vs_dicom** —— affine 对照 DICOM 原始 IOP/IPP 重建校验：
   用 `source_instances_json` 逐层 IOP/IPP/PixelSpacing/SliceThickness 独立
   重建期望 affine，与转换后 NIfTI 的 affine 比对，失配即拒收（不静默修正、
   不 fallback）。
2. **check_pixel_sampling** —— 像素级抽检：每 series 抽 1–3 层，NIfTI 体素
   切片与 DICOM 原始 `pixel_array` 按 IOP/IPP 方向逐像素比对；处理重排
   （reorient/转置）与强度缩放（rescale slope/intercept，窗值不改变体素值
   本身，比对前统一到同一强度尺度）。抽检失败即拒收。
3. **check_geometry_correspondence** —— 几何对应校验：数组索引→患者物理
   坐标完整对应；层间位置用实际 IPP（**不得用层序号 × 标称层厚推算**）。

硬红线：负 determinant 本身不代表错误，不写通用 `flip @ affine` 修复。
determinant 为负但对应正确的 case 必须通过。只有当"数组索引→物理坐标"
完整对应被证实失配、且失配模式与已知转换错误逐项吻合时，才允许按该个案
修复路径处理（如 N1 分支已确诊的 CHAOS 转置个案修复脚本）；不允许以
"determinant 为负"或"疑似手性反了"为由自动 flip。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

# affine 元素级比对容差（与 nifti_geom.AFFINE_MATCH_TOLERANCE 同口径）
AFFINE_REBUILD_TOLERANCE = 1e-4
# 每系列抽检层数上下限（§1.4 ②：1–3 层）
PIXEL_SAMPLE_MIN = 1
PIXEL_SAMPLE_MAX = 3
# 像素比对容差：统一强度尺度后逐像素 |diff| 上限（整数存储值经缩放后允许
# 浮点舍入；截断/舍入误差内视为一致）
PIXEL_MATCH_TOLERANCE = 1e-3


@dataclass
class GeomCheckResult:
    """单项几何校验结果：通过/拒收 + 拒收原因（指明哪一项失配）。"""

    passed: bool
    reasons: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)


def _reject(reasons: list[str], **details: Any) -> GeomCheckResult:
    return GeomCheckResult(passed=False, reasons=reasons, details=details)


def _first_valid_instance(instances: list[dict[str, Any]]) -> dict[str, Any] | None:
    for e in instances:
        iop = e.get("image_orientation_patient") or []
        ipp = e.get("image_position_patient") or []
        ps = e.get("pixel_spacing") or []
        if len(iop) == 6 and len(ipp) == 3 and len(ps) == 2:
            return e
    return None


def _expected_affine(instances: dict[str, Any]) -> np.ndarray | None:
    """从 source_instances_json 逐层 IOP/IPP/PixelSpacing/SliceThickness 独立
    重建期望 RAS affine（DICOM LPS → NIfTI RAS：diag(-1,-1,1)，x/y 取负、z 不变号）。

    IOP/PixelSpacing 逐层独立取值，与多数层不一致的层由 check 层拒收
    （此函数只用多数层的中位数几何，避免单层损坏被静默采信）；层间方向用
    相邻两层的实际 IPP 差求法向步进（非层序号 × 标称层厚）；单层（或全部
    IPP 共线退化）时退回 row×col 余弦叉积 × slice_thickness。
    """
    entries = instances.get("instances") or []
    valid = [
        e
        for e in entries
        if len(e.get("image_orientation_patient") or []) == 6
        and len(e.get("image_position_patient") or []) == 3
        and len(e.get("pixel_spacing") or []) == 2
    ]
    if not valid:
        return None
    # 多数层中位数几何：单层 IOP/PixelSpacing 损坏时逐元素比对仍会失配拒收
    iops = np.asarray([e["image_orientation_patient"] for e in valid], dtype=float)
    pss = np.asarray([e["pixel_spacing"] for e in valid], dtype=float)
    iop = np.median(iops, axis=0)
    ps = np.median(pss, axis=0)
    row_cos, col_cos = iop[0:3], iop[3:6]
    # LPS → RAS：diag(-1,-1,1)（x/y 取负、z 不变号；与 origin 列同一变换，
    # PR11 P1-1——此前方向列三全负与 origin 列 (-x,-y,+z) 内部矛盾）
    lps_to_ras = np.array([-1.0, -1.0, 1.0])
    # 标准 DICOM：列索引 c 沿 IOP 前三（R）步进 PS[1]，行索引 r 沿后三（C）步进 PS[0]；
    # 数组 .T 约定下 affine 第 0 列对应列索引（F1 同一假设的订正）
    c0_ras = row_cos * lps_to_ras * ps[1]
    c1_ras = col_cos * lps_to_ras * ps[0]
    normal_lps = np.cross(row_cos, col_cos)
    normal_ras = normal_lps * lps_to_ras
    if not np.any(normal_ras):
        return None

    # 层间步进：实际 IPP 差的中位数（非均匀层距如实反映；不得用标称层厚推算）
    ipps = [np.asarray(e["image_position_patient"], dtype=float) for e in valid]
    step_vec: np.ndarray | None = None
    if len(ipps) >= 2:
        diffs = [ipps[i + 1] - ipps[i] for i in range(len(ipps) - 1)]
        # 剔除沿法向为 0 的差（同位置多帧），取沿法向非零的中位步长
        perp = [d for d in diffs if abs(float(np.dot(d, normal_lps))) > 1e-6]
        if perp:
            # d 是 LPS，normal_ras 是 RAS——投影前先把 d 变换到 RAS
            lengths = np.asarray(
                [
                    float(np.dot(d * lps_to_ras, normal_ras) / np.linalg.norm(normal_ras))
                    for d in perp
                ]
            )
            med = float(np.median(lengths))
            step_vec = normal_ras * med
    if step_vec is None:
        sts = [e.get("slice_thickness_mm") for e in valid if e.get("slice_thickness_mm")]
        if not sts:
            return None
        step_vec = normal_ras * float(np.median(sts))

    # 原点：基准层（entries[0]，_sort_by_normal_descending 排布后的帧 0）的
    # IPP——转换层以帧 0 为体数据原点（帧序法向降序，切片 0 ↔ 帧 0）；逐层
    # IPP 独立取证由层间步进（中位 IPP 差）与像素抽检承担
    ipp0 = ipps[0]
    origin_ras = ipp0 * lps_to_ras
    aff = np.eye(4)
    aff[0:3, 0] = c0_ras
    aff[0:3, 1] = c1_ras
    aff[0:3, 2] = step_vec
    aff[0:3, 3] = origin_ras
    return aff


def _expected_pixel_axis(
    img: Any,
    source_instances: dict[str, Any],
    voxel_k: int,
) -> int:
    """NIfTI k 轴索引 → DICOM 帧序索引：按世界坐标对齐（切片 k 的法向位置
    取 aff 平移 + k×法向步进，与逐层 IPP 的法向投影最近者对应）。不假设帧序
    方向（帧 0 法向最大/最小由转换层决定，实测两种都存在）。

    IPP 是 LPS，affine 是 RAS——投影前先把 IPP 变换到 RAS
    （diag(-1,-1,1)，PR11 P1-1：此前 RAS 步进向量直接投影 LPS IPP，
    斜向 IOP 下帧定位错位）。"""
    entries = source_instances.get("instances") or []
    iop = np.asarray(entries[0]["image_orientation_patient"], dtype=float)
    normal = np.cross(iop[0:3], iop[3:6])
    if not np.any(normal):
        return min(voxel_k, len(entries) - 1)
    unit = normal / np.linalg.norm(normal)
    aff = np.asarray(img.affine, dtype=float)
    step = aff[0:3, 2]
    step_len = float(np.linalg.norm(step))
    step_dir = step / step_len if step_len > 1e-12 else unit
    lps_to_ras = np.array([-1.0, -1.0, 1.0])
    pos_k = float(np.dot(aff[0:3, 3] + step * voxel_k, step_dir))
    projs = [
        float(np.dot(np.asarray(e["image_position_patient"], dtype=float) * lps_to_ras, step_dir))
        for e in entries
    ]
    return int(np.argmin([abs(p - pos_k) for p in projs]))


def check_affine_vs_dicom(
    img: Any,
    source_instances: dict[str, Any] | None,
    tolerance: float = AFFINE_REBUILD_TOLERANCE,
) -> GeomCheckResult:
    """① affine 对照 DICOM 原始 IOP/IPP 重建校验：失配即拒收。

    source_instances：ingest.extract_source_instances 产出的
    source_instances_json 结构（rows/columns/instances）。缺失或无有效
    几何三要素时拒收（不 fallback）。
    """
    if not source_instances or not (source_instances.get("instances") or []):
        return _reject(["source_instances_json 缺失或无实例，无法重建期望 affine"])
    expected = _expected_affine(source_instances)
    if expected is None:
        return _reject(
            ["source_instances_json 无有效几何三要素（IOP/IPP/PixelSpacing），无法重建期望 affine"]
        )
    # 逐层一致性：单层 IOP/PixelSpacing 与多数层中位数不一致 → source 头内部
    # 失配，拒收（中位数重建会吞掉单层损坏，靠此检查取证；§1.4 逐层独立重建）
    instances = source_instances.get("instances") or []
    valid = [
        e
        for e in instances
        if len(e.get("image_orientation_patient") or []) == 6
        and len(e.get("pixel_spacing") or []) == 2
    ]
    if len(valid) >= 2:
        med_iop = np.median(
            np.asarray([e["image_orientation_patient"] for e in valid], dtype=float), axis=0
        )
        med_ps = np.median(np.asarray([e["pixel_spacing"] for e in valid], dtype=float), axis=0)
        for idx, e in enumerate(instances):
            iop = e.get("image_orientation_patient") or []
            ps = e.get("pixel_spacing") or []
            if len(iop) == 6 and len(ps) == 2:
                d_iop = float(np.max(np.abs(np.asarray(iop, dtype=float) - med_iop)))
                d_ps = float(np.max(np.abs(np.asarray(ps, dtype=float) - med_ps)))
                if d_iop > 1e-6 or d_ps > 1e-6:
                    return _reject(
                        [
                            f"source_instances_json 第 {idx} 层 IOP/PixelSpacing 与多数层"
                            f"中位数不一致（IOP max|diff|={d_iop:.3e}, PS max|diff|={d_ps:.3e}）"
                            "——source 头内部失配"
                        ],
                        slice_index=idx,
                        iop_diff=d_iop,
                        ps_diff=d_ps,
                    )
    # IPP 逐层取证：每层 IPP 须与期望重建（基准层 IPP + 层序 × 中位步进）一致；
    # 单层 IPP 损坏（面内位移/层距错）不被中位数捕获，靠逐层比对取证
    with_ipp = [
        (idx, e)
        for idx, e in enumerate(instances)
        if len(e.get("image_position_patient") or []) == 3
    ]
    if len(with_ipp) >= 2:
        ipp0 = np.asarray(with_ipp[0][1]["image_position_patient"], dtype=float)
        iop_ref = np.asarray(valid[0]["image_orientation_patient"], dtype=float)
        normal_lps = np.cross(iop_ref[0:3], iop_ref[3:6])
        ipps = [np.asarray(e["image_position_patient"], dtype=float) for _, e in with_ipp]
        diffs = [ipps[i + 1] - ipps[i] for i in range(len(ipps) - 1)]
        perp = [d for d in diffs if abs(float(np.dot(d, normal_lps))) > 1e-6]
        if perp:
            step = float(np.median([float(np.dot(d, normal_lps)) for d in perp]))
            for pos, (idx, _) in enumerate(with_ipp):
                want = ipp0 + pos * step * normal_lps
                d = float(np.max(np.abs(ipps[pos] - want)))
                if d > max(1e-4, 1e-3 * abs(step)):
                    return _reject(
                        [
                            f"source_instances_json 第 {idx} 层 IPP 与逐层重建期望不一致"
                            f"（max|diff|={d:.3e}）——单层 IPP 失配"
                        ],
                        slice_index=idx,
                        ipp_diff=d,
                    )
    aff = np.asarray(img.affine, dtype=float)
    diff = np.abs(aff - expected)
    max_diff = float(diff.max())
    if max_diff > tolerance:
        k = int(np.argmax(diff.max(axis=0)))
        col_names = ["行余弦(IOP 行)", "列余弦(IOP 列)", "法向步进(IPP 层间)", "平移(IPP0)"]
        return _reject(
            [
                f"affine 与 DICOM IOP/IPP 重建期望失配：第 {k} 列（{col_names[k]}）"
                f"max |diff| = {max_diff:.3e} > {tolerance:.0e}"
            ],
            max_diff=max_diff,
            worst_column=k,
            expected=expected.tolist(),
            actual=aff.tolist(),
        )
    return GeomCheckResult(passed=True, details={"max_diff": max_diff})


def check_pixel_sampling(
    img: Any,
    source_instances: dict[str, Any] | None,
    dicom_pixels: np.ndarray | None = None,
    rescale: tuple[float, float] | None = None,
    n_samples: int = PIXEL_SAMPLE_MAX,
) -> GeomCheckResult:
    """② 像素级抽检：NIfTI 体素切片与 DICOM pixel_array 逐像素比对。

    dicom_pixels：shape (n_frames, rows, cols)，按 DICOM 帧序（法向降序）。
    rescale：DICOM (slope, intercept)——DICOM 存储值 × slope + intercept =
    强度值；比对前统一到同一强度尺度（窗值不改体素值本身，不参与比对）。
    dicom_pixels 不可得时跳过（不拒收，原因写明"跳过"）。
    """
    if dicom_pixels is None:
        return GeomCheckResult(
            passed=True, reasons=["像素抽检跳过：DICOM 原始像素不可得"], details={"skipped": True}
        )
    if not source_instances or not (source_instances.get("instances") or []):
        return _reject(["像素抽检拒收：source_instances_json 缺失，无法定位对应帧"])
    pixels = np.asarray(dicom_pixels)
    if pixels.ndim != 3:
        return _reject([f"DICOM 像素序列形状异常：{pixels.shape}（期望 (n, rows, cols)）"])
    n_dicom = pixels.shape[0]
    vox = np.asarray(img.dataobj)
    if vox.shape[2] != n_dicom:
        return _reject(
            [f"层数失配：NIfTI {vox.shape[2]} 层 vs DICOM {n_dicom} 帧"],
            nifti_slices=int(vox.shape[2]),
            dicom_frames=n_dicom,
        )
    slope, intercept = rescale if rescale else (1.0, 0.0)
    k = int(vox.shape[2])
    picks = sorted(
        {max(0, k // 2), min(k - 1, k // 4), min(k - 1, (3 * k) // 4)} if k >= 3 else set(range(k))
    )
    picks = picks[: max(PIXEL_SAMPLE_MIN, min(PIXEL_SAMPLE_MAX, n_samples))]
    iop = np.asarray(source_instances["instances"][0]["image_orientation_patient"], dtype=float)
    # 行/列方向对应按逐分量符号比对：转换层（真实 ingest 路径 + 合成构造）
    # 的不变式是 affine 第 0/1 列 = IOP 行/列余弦经 diag(-1,-1,1) 变换（x/y
    # 取负、z 不变，PR11 P1-1 修正后的约定）。NIfTI 数组轴方向 = 实际
    # affine 列；与期望轴点积 < 0 ⇒ 数组轴与 DICOM 序反向 ⇒ 翻转该轴。
    # 对任意轴向/斜向 IOP 完备（逐轴 iop[0]/iop[4] shortcut 对行 x 负与
    # 斜向列负的 orientation 误翻转会拒收正确 series——probe 实测）。
    # 面内置换（先于 flip）：标准 DICOM 公式 P(r,c) = IPP + c·PS[1]·R + r·PS[0]·C，
    # R=IOP 前三（列索引 c 的步进方向），C=后三（行索引 r 的步进方向）。
    # 数组轴 0 与 affine 第 0 列对齐的 DICOM 方向决定配对：对齐 R ⇒ 轴 0 是列索引，
    # 数组 == pixel.T（CHAOS 所用的 .T 约定）；对齐 C ⇒ 数组 == pixel（未转置）。
    # 之后再按符号定翻转（dir0/dir1 为变换后各轴的 RAS 步进方向）。
    aff = np.asarray(img.affine, dtype=float)
    lps_to_ras = np.array([-1.0, -1.0, 1.0])
    dir_r = np.asarray(iop[0:3], dtype=float) * lps_to_ras  # 列索引 c 的步进
    dir_c = np.asarray(iop[3:6], dtype=float) * lps_to_ras  # 行索引 r 的步进
    a0, a1 = aff[0:3, 0], aff[0:3, 1]
    swap = abs(float(np.dot(a0, dir_r))) > abs(float(np.dot(a0, dir_c)))
    dir0, dir1 = (dir_r, dir_c) if swap else (dir_c, dir_r)
    flip0 = float(np.dot(a0, dir0)) < 0
    flip1 = float(np.dot(a1, dir1)) < 0
    n_checked = 0
    for zk in picks:
        fk = _expected_pixel_axis(img, source_instances, zk)
        nifti_slice = np.asarray(vox[:, :, zk], dtype=np.float64)
        dcm = pixels[fk].astype(np.float64) * float(slope) + float(intercept)
        if swap:
            dcm = dcm.T
        if flip0:
            dcm = dcm[::-1, :]
        if flip1:
            dcm = dcm[:, ::-1]
        if nifti_slice.shape != dcm.shape:
            return _reject(
                [
                    f"像素抽检失败：切片 {zk} 形状失配 NIfTI {nifti_slice.shape} "
                    f"vs DICOM {dcm.shape}（疑似面内转置/重排未同步 affine——CHAOS 个案模式）"
                ],
                slice_k=zk,
                frame_k=fk,
            )
        max_diff = float(np.max(np.abs(nifti_slice - dcm)))
        # 整数存储值经 slope 缩放：半步舍入 0.5×|slope| + 整数截断 0.5，容差须覆盖
        tol = max(PIXEL_MATCH_TOLERANCE, abs(float(slope)) * 0.5 + 0.5 + PIXEL_MATCH_TOLERANCE)
        if max_diff > tol:
            return _reject(
                [
                    f"像素抽检失败：切片 {zk}（DICOM 帧 {fk}）max |diff| = {max_diff:.1f} "
                    f"> {tol:.0e}（体素值未统一到同一强度尺度或面内重排失配）"
                ],
                slice_k=zk,
                frame_k=fk,
                max_pixel_diff=max_diff,
            )
        n_checked += 1
    return GeomCheckResult(
        passed=True, details={"slices_checked": n_checked, "n_dicom_frames": n_dicom}
    )


def _axis_perm(
    act_cols: np.ndarray, source_instances: dict[str, Any]
) -> tuple[list[int] | None, list[int] | None]:
    """解数组轴 → 物理轴的置换（含符号）：每个实际列须与某个期望列平行。

    返回 (perm, signs)；无有效期望几何时 (None, None)。"""
    entries = source_instances.get("instances") or []
    if not entries or len(entries[0].get("image_orientation_patient") or []) != 6:
        return None, None
    iop = np.asarray(entries[0]["image_orientation_patient"], dtype=float)
    normal = np.cross(iop[0:3], iop[3:6])
    lps_to_ras = np.array([-1.0, -1.0, 1.0])
    # 第三列（法向）步长用实际 affine 的法向列长（期望重建的层间步进在
    # _expected_affine 里做；此处只解方向对应，长度检查在外层）
    exp_cols = np.stack(
        [
            iop[0:3] * lps_to_ras,  # LPS→RAS：x/y 取负、z 不变（行方向）
            iop[3:6] * lps_to_ras,
            normal * lps_to_ras,
        ],
        axis=1,
    )
    exp_norms = np.linalg.norm(exp_cols, axis=0)
    act_norms = np.linalg.norm(act_cols, axis=0)
    perm: list[int] = []
    signs: list[int] = []
    for j in range(3):
        cands = []
        for i in range(3):
            denom = float(exp_norms[i] * act_norms[j])
            if denom <= 1e-12:
                continue
            cos = abs(float(np.dot(exp_cols[:, i], act_cols[:, j]))) / denom
            if cos > 1 - 1e-6:
                cands.append((i, cos))
        if not cands:
            return None, None
        perm.append(cands[0][0])
        signs.append(1 if float(np.dot(exp_cols[:, cands[0][0]], act_cols[:, j])) > 0 else -1)
    return perm, signs


def check_geometry_correspondence(
    img: Any,
    source_instances: dict[str, Any] | None,
    tolerance: float = AFFINE_REBUILD_TOLERANCE,
) -> GeomCheckResult:
    """③ 几何对应校验：数组索引→患者物理坐标完整对应。

    与 ① 的口径区别：① 按 DICOM 原几何逐元素比对 affine（转换产物必须与
    DICOM 头一致）；③ 验证**对应关系本身**——任意数组重排只要同步补偿了
    affine（物理坐标不变）就通过；仅错误修改 affine（破坏对应）就拒收。
    层间位置用实际 IPP（相邻层 IPP 差），不得用层序号 × 标称层厚推算。
    负 determinant 不参与判定（符号无关）。
    """
    if not source_instances or not (source_instances.get("instances") or []):
        return _reject(["source_instances_json 缺失或无实例，无法校验物理对应"])
    expected = _expected_affine(source_instances)
    if expected is None:
        return _reject(["source_instances_json 无有效几何三要素，无法校验物理对应"])
    aff = np.asarray(img.affine, dtype=float)
    vox_shape = tuple(int(v) for v in img.shape[:3])

    # 数组形状 vs DICOM rows/columns 对应：标准 DICOM 下 IOP[0:3]（R）是列索引
    # 方向，故其轴长须 = columns；IOP[3:6]（C）是行索引方向，轴长须 = rows——
    # 面内转置损坏（数组轴序换而 affine 不换）在 ps 对称时 affine 不可区分，
    # 靠轴长对应检测（CHAOS 个案口径：轴长是对应的一部分）
    rows = source_instances.get("rows")
    columns = source_instances.get("columns")
    if rows and columns:
        perm0, signs0 = _axis_perm(aff[0:3, 0:3], source_instances)
        if perm0 is not None:
            col_axis = perm0[0]  # IOP[0:3]（列索引方向）对应的数组轴
            row_axis = perm0[1]  # IOP[3:6]（行索引方向）对应的数组轴
            if vox_shape[row_axis] != rows or vox_shape[col_axis] != columns:
                return _reject(
                    [
                        f"几何对应失配：数组轴长 {vox_shape} 与 DICOM rows/columns "
                        f"({rows}/{columns}) 不对应（疑似面内转置/重排未同步 affine——"
                        "CHAOS 个案模式）"
                    ],
                    voxel_shape=vox_shape,
                    rows=rows,
                    columns=columns,
                )

    # 对应校验：对每个体素轴，affine 列向量的方向/步长须与期望重排后逐项对应。
    # 做法：求解置换 P（含轴翻转）使 P @ expected ≈ aff——重排+补偿 affine 等
    # 价于列向量集合相同（方向/长度逐项一致），仅排列与符号可能不同。
    exp_cols = expected[0:3, 0:3]
    act_cols = aff[0:3, 0:3]
    # 轴间对应：每个实际列必须与某个期望列平行（|cos| ≈ 1）且长度一致
    exp_norms = np.linalg.norm(exp_cols, axis=0)
    act_norms = np.linalg.norm(act_cols, axis=0)
    perm: list[int] = []
    signs: list[int] = []
    for j in range(3):
        cands = []
        for i in range(3):
            denom = float(np.linalg.norm(exp_cols[:, i]) * np.linalg.norm(act_cols[:, j]))
            dot = abs(float(np.dot(exp_cols[:, i], act_cols[:, j])))
            cos = dot / denom if denom > 1e-12 else 0.0
            if cos > 1 - 1e-6:
                cands.append((i, cos))
        if not cands:
            return _reject(
                [
                    f"几何对应失配：affine 第 {j} 列（数组索引轴 {j} → 物理方向）"
                    "与 DICOM IOP/IPP 重建期望的任何轴都不平行——数组索引→物理坐标对应被破坏"
                ],
                column=j,
            )
        i = cands[0][0]
        if i in perm:
            return _reject(
                [f"几何对应失配：两数组轴映射到同一物理方向（轴 {i}）——对应不完整"],
                column=j,
            )
        perm.append(i)
        signs.append(1 if float(np.dot(exp_cols[:, i], act_cols[:, j])) > 0 else -1)
        if abs(act_norms[j] - exp_norms[i]) > max(1e-4, 1e-3 * exp_norms[i]):
            return _reject(
                [
                    f"几何对应失配：数组轴 {j} 步长 {act_norms[j]:.4f} mm 与期望 "
                    f"{exp_norms[i]:.4f} mm 不一致（spacing/层距失配）"
                ],
                column=j,
            )
    # 平移分量对应：起点须为对应轴重排后的原点（含翻转补偿）
    # 期望物理坐标下体素 (0,0,0) 与重排后体素 (0,0,0) 应重合于原点或翻转补偿点
    for j in range(3):
        i = perm[j]
        if signs[j] > 0:
            expected_origin_j = expected[0:3, i] * 0  # 正向：轴起点即期望原点分量
            # 原点差：act origin 沿期望轴 i 的投影应为期望 origin 同投影
            d = aff[0:3, 3] - expected[0:3, 3]
            proj = abs(float(np.dot(d, exp_cols[:, i] / (exp_norms[i] + 1e-12))))
            # 允许沿该轴为 0 或 (n_i-1)*step（翻转情形归入 signs<0 处理）——
            # 正向对应要求投影为 0
            if proj > max(1e-3, 1e-3 * exp_norms[i]):
                return _reject(
                    [
                        f"几何对应失配：数组轴 {j}（物理轴 {i}）原点偏移 {proj:.4f} mm——"
                        "仅修改 affine 破坏数组索引→物理坐标对应"
                    ],
                    column=j,
                    origin_offset_mm=proj,
                )
            del expected_origin_j
        else:
            # 翻转对应：沿该轴原点差应为 (n_i-1)*step（体素轴末端对齐期望起点）
            n_i = vox_shape[perm.index(i)] if False else vox_shape[j]
            d = aff[0:3, 3] - expected[0:3, 3]
            u = exp_cols[:, i] / (exp_norms[i] + 1e-12)
            proj = float(np.dot(d, u))
            want = (n_i - 1) * exp_norms[i]
            if abs(proj - want) > max(1e-3, 1e-3 * exp_norms[i]):
                return _reject(
                    [
                        f"几何对应失配：数组轴 {j}（物理轴 {i}，反向）原点偏移 "
                        f"{proj:.4f} mm ≠ 期望 {want:.4f} mm——对应被破坏"
                    ],
                    column=j,
                    origin_offset_mm=proj,
                    expected_offset_mm=want,
                )
    det = float(np.linalg.det(aff[0:3, 0:3]))
    return GeomCheckResult(
        passed=True,
        details={"axis_perm": perm, "axis_signs": signs, "determinant": det},
    )
