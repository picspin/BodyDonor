"""N1-F2：CHAOS DICOM→NIfTI 转置修复 + 像素级自检（可复现）。

根因（F1 诊断）：一次性转换脚本把体数据 (x,y) 面内转置而 affine 按未转置
写入，图像与 GT 同损坏互洽，骗过全部 affine 级校验。

本脚本两步：
1. fix    —— 面内转置还原 np.transpose(arr, (1, 0, 2)) + affine 手性修正
   flip @ affine（图像与 GT 同步；数组转置只进一次，axcodes 已 LPS 时幂等跳过）。
2. verify —— 像素级校验：任抽 1 例，NIfTI 切片 == 源 DICOM pixel_array
   （图像）且 == 源 PNG（GT），直接相等；不一致 raise 非零退出。

用法（.venv）：
  python scripts/fix_chaos_nii_transpose.py fix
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


def fix() -> None:
    import nibabel as nib
    import numpy as np

    if not CHAOS_NII.exists():
        sys.exit(f"chaos_nii 目录不存在：{CHAOS_NII}")
    # 真实 DICOM 几何：IOP=[1,0,0,0,1,0]、IPP0 为 LPS -> NIfTI RAS affine 的
    # x/y 列方向为负（F1 实测 diag(-ps,-ps,step) origin 翻转）。现存储 affine
    # 是未翻转的 LPS 数值（正对角 RAS axcodes）——手性仍是错的，TS canonical
    # 对它是 no-op，看到的是镜像解剖。修复 = flip @ affine（数组不变）。
    flip = np.diag([-1.0, -1.0, 1.0, 1.0])
    n = 0
    for p in sorted(CHAOS_NII.glob("chaos_*_*.nii.gz")):
        img = nib.load(str(p))
        aff = img.affine
        arr = np.asarray(img.dataobj)
        if nib.aff2axcodes(aff) != ("L", "P", "S"):
            arr = np.transpose(arr, (1, 0, 2))  # 面内转置还原（一次性）
            aff = flip @ aff  # 手性修正（幂等：LPS axcodes 后不再进此分支）
        nib.save(nib.Nifti1Image(arr, aff), str(p))
        n += 1
        print(f"fixed {p.name}", flush=True)
    print(f"FIXDONE {n} files")


def verify() -> None:
    import nibabel as nib
    import numpy as np
    import pydicom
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
                arr = np.asarray(nib.load(str(img_p)).dataobj)
                lab = np.asarray(nib.load(str(lab_p)).dataobj)
                gts = sorted(
                    n
                    for n in z.namelist()
                    if n.startswith(f"Train_Sets/MR/{cid}/{seq}/Ground/") and n.endswith(".png")
                )
                k = len(gts) // 2
                png = np.array(Image.open(io.BytesIO(z.read(gts[k]))))
                dcm_dir = (
                    f"Train_Sets/MR/{cid}/{seq}/DICOM_anon/InPhase/"
                    if seq == "T1DUAL"
                    else f"Train_Sets/MR/{cid}/{seq}/DICOM_anon/"
                )
                dcms = sorted(
                    n for n in z.namelist() if n.startswith(dcm_dir) and n.endswith(".dcm")
                )
                px = pydicom.dcmread(io.BytesIO(z.read(dcms[k]))).pixel_array
                if not np.array_equal(arr[:, :, k], px):
                    sys.exit(
                        f"FAIL chaos_{cid}_{seq} slice {k}: 图像 != 源 DICOM "
                        "pixel_array（转换面内转置未修复或复现）"
                    )
                if not np.array_equal(lab[:, :, k], png):
                    sys.exit(f"FAIL chaos_{cid}_{seq} slice {k}: GT != 源 PNG")
                # 手性校验：真实 DICOM 几何下 NIfTI affine 为 LPS axcodes
                # （IOP=[1,0,0,0,1,0] LPS IPP0 -> RAS affine x/y 列为负）
                for name, im in (("image", img_p), ("label", lab_p)):
                    axc = nib.aff2axcodes(nib.load(str(im)).affine)
                    if axc != ("L", "P", "S"):
                        sys.exit(
                            f"FAIL chaos_{cid}_{seq} {name}: axcodes {axc} "
                            "非 LPS（affine 手性仍是错的，TS 会看到镜像解剖）"
                        )
                checked += 1
                print(f"ok chaos_{cid}_{seq} slice {k}", flush=True)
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
