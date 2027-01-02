"""N1-F2 / F1：CHAOS DICOM→NIfTI 修复 + 像素与几何自检（可复现）。

根因（F1 裁决）：一次性转换把体数据 (row,col) 面内转置写入，affine 按未转置
排布（LPS 数值直接存进 RAS affine）。图像与 GT 同损坏互洽，骗过 affine 级校验。

数据约定（修复后）：NIfTI[i,j,k] = DICOM pixel(row=j, col=i)，即数组 == DICOM.T，
affine 为 RAS（axcodes LPS 对应的手性已修正）。

本脚本两步：
1. fix    —— 只翻手性 flip @ affine，**不转置数组**。针对 pre-fix 原始状态
   （转置数组 + 未翻 affine）：只翻 affine 即得到正确配对。axcodes 已是
   LPS 的文件幂等跳过（修复后的文件重跑不改动任何字节）。
2. verify —— 抽检病例：图像切片 == 源 DICOM pixel_array.T、GT 切片 == 源 PNG.T；
   axcodes == LPS；几何按标准 DICOM 公式（PS3.3 C.7.6.2.1-1）逐体素核对。
   轴向 series（IOP 精确 [1,0,0,0,1,0]）严格断言 ≤ 半体素；倾斜 series 的
   affine 未编码小幅 IOP 倾斜（残留 2–26 mm，F1 审计 §3.3），严格断言会失败，
   故跳过严格断言并打印残留（完整修复 = 按标头重算 affine，由用户定）。

legacy 守卫（PR15 M2）：chaos_nii/ 已是只读归档，`fix` 会原地改写，须显式
CHAOS_ALLOW_LEGACY=1 才放行（与 rerun_chaos_gate_f2.py 同口径）；`verify` 只读不设防。

用法（.venv）：
  CHAOS_ALLOW_LEGACY=1 python scripts/fix_chaos_nii_transpose.py fix
  python scripts/fix_chaos_nii_transpose.py verify
"""

from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

CHAOS_NII = Path.home() / "data/BodyDonor/downloads/n1/chaos_nii"
CHAOS_ZIP = Path.home() / "data/BodyDonor/downloads/n1/chaos/CHAOS_Train_Sets.zip"
SAMPLE_CASES = ("13", "10")  # 像素级抽检病例（任抽口径，F1/F2 验证同源）


def _require_legacy_opt_in() -> None:
    import os

    if os.environ.get("CHAOS_ALLOW_LEGACY") != "1":
        raise SystemExit(
            f"fix 会原地改写 legacy 只读归档（{CHAOS_NII}）；历史复现请设 "
            "CHAOS_ALLOW_LEGACY=1，新研究默认用 chaos_nii_v2/v2_mr_geometry/"
        )


def fix() -> None:
    import nibabel as nib
    import numpy as np

    _require_legacy_opt_in()
    if not CHAOS_NII.exists():
        sys.exit(f"chaos_nii 目录不存在：{CHAOS_NII}")
    # IOP=[1,0,0,0,1,0] 的 LPS IPP0 -> RAS affine 的 x/y 列为负；存储 affine 是
    # 未翻转的 LPS 数值（正对角 RAS axcodes），手性错误。修复 = flip @ affine，
    # 数组不变（数组转置已由 A-prime 数据修复或是 pre-fix 原状，不在此处理）。
    flip = np.diag([-1.0, -1.0, 1.0, 1.0])
    n = 0
    for p in sorted(CHAOS_NII.glob("chaos_*_*.nii.gz")):
        img = nib.load(str(p))
        aff = img.affine
        if nib.aff2axcodes(aff) == ("L", "P", "S"):
            continue  # 幂等：已修复
        nib.save(nib.Nifti1Image(np.asarray(img.dataobj), flip @ aff), str(p))
        n += 1
        print(f"fixed {p.name}", flush=True)
    print(f"FIXDONE {n} files")


def _sorted_dicoms(z: zipfile.ZipFile, cid: str, seq: str):
    import numpy as np
    import pydicom

    pre = f"Train_Sets/MR/{cid}/{seq}/DICOM_anon/"
    names = [n for n in z.namelist() if n.startswith(pre) and n.endswith(".dcm")]
    if seq == "T1DUAL":
        names = [n for n in names if "/InPhase/" in n]
    ds = [pydicom.dcmread(io.BytesIO(z.read(n))) for n in names]
    rd = np.array(ds[0].ImageOrientationPatient[:3], float)
    cd = np.array(ds[0].ImageOrientationPatient[3:], float)
    nrm = np.cross(rd, cd)
    ds.sort(key=lambda d: float(np.dot(np.array(d.ImagePositionPatient, float), nrm)))
    return ds, rd, cd


def verify() -> None:
    import nibabel as nib
    import numpy as np
    from PIL import Image

    if not CHAOS_ZIP.exists():
        sys.exit(f"源 zip 不存在（修复可重做依赖）：{CHAOS_ZIP}")
    checked = 0
    with zipfile.ZipFile(str(CHAOS_ZIP)) as z:
        for cid in SAMPLE_CASES:
            for seq in ("T1DUAL", "T2SPIR"):
                img_p = CHAOS_NII / f"chaos_{cid}_{seq}_image.nii.gz"
                lab_p = CHAOS_NII / f"chaos_{cid}_{seq}_label.nii.gz"
                if not img_p.exists() or not lab_p.exists():
                    print(f"skip chaos_{cid}_{seq}（产物不在）", flush=True)
                    continue
                img = nib.load(str(img_p))
                lab_img = nib.load(str(lab_p))
                arr = np.asarray(img.dataobj)
                lab = np.asarray(lab_img.dataobj)
                for name, im in (("image", img), ("label", lab_img)):
                    axc = nib.aff2axcodes(im.affine)
                    if axc != ("L", "P", "S"):
                        sys.exit(
                            f"FAIL chaos_{cid}_{seq} {name}: axcodes {axc} "
                            "非 LPS（affine 手性仍是错的，TS 会看到镜像解剖）"
                        )
                gts = sorted(
                    n
                    for n in z.namelist()
                    if n.startswith(f"Train_Sets/MR/{cid}/{seq}/Ground/") and n.endswith(".png")
                )
                ds, rd, cd = _sorted_dicoms(z, cid, seq)
                k = len(gts) // 2
                png = np.array(Image.open(io.BytesIO(z.read(gts[k]))))
                if png.ndim == 3:
                    png = png[..., 0]
                px = ds[k].pixel_array
                if not np.array_equal(arr[:, :, k], px.T):
                    sys.exit(
                        f"FAIL chaos_{cid}_{seq} slice {k}: 图像 != 源 DICOM pixel_array.T"
                        "（面内转置未修复或复现）"
                    )
                if not np.array_equal(lab[:, :, k], png.T):
                    sys.exit(f"FAIL chaos_{cid}_{seq} slice {k}: GT != 源 PNG.T")

                # 几何：NIfTI[i,j,k] = pixel(row=j, col=i)；标准公式
                # P(row,col) = IPP + col·dc·R + row·dr·C（PS3.3 C.7.6.2.1-1）
                dr, dc = float(ds[0].PixelSpacing[0]), float(ds[0].PixelSpacing[1])
                tol = 0.5 * max(dr, dc)
                axial = np.allclose(rd, [1, 0, 0], atol=1e-6) and np.allclose(
                    cd, [0, 1, 0], atol=1e-6
                )
                aff = img.affine
                worst = 0.0
                nh, nw = int(ds[0].Rows), int(ds[0].Columns)
                for kk in (0, k, len(ds) - 1):
                    ipp = np.array(ds[kk].ImagePositionPatient, float)
                    for i, j in ((0, 0), (nw - 1, 0), (0, nh - 1), (nw - 1, nh - 1)):
                        p_lps = ipp + i * dc * rd + j * dr * cd
                        a = aff @ np.array([i, j, kk, 1.0])
                        q = np.array([-a[0], -a[1], a[2]])
                        worst = max(worst, float(np.linalg.norm(q - p_lps)))
                if axial and worst > tol:
                    sys.exit(
                        f"FAIL chaos_{cid}_{seq}: 轴向几何误差 {worst:.3f} mm > 半体素 {tol:.3f}"
                    )
                tag = "strict" if axial else f"oblique residual {worst:.3f} mm (strict skipped)"
                checked += 1
                print(f"ok chaos_{cid}_{seq} slice {k} geom {tag}", flush=True)
    if checked == 0:
        sys.exit("FAIL：无任何抽检通过（源或产物缺失）")
    print(f"VERIFYDONE {checked} series")


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action == "fix":
        fix()
    elif action == "verify":
        verify()
    else:
        sys.exit("用法：fix_chaos_nii_transpose.py fix|verify")
