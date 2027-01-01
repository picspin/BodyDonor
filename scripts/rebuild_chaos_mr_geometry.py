#!/usr/bin/env python3
"""切片 2 / A1：CHAOS MR 几何重建（独立版本目录，幂等，不覆盖旧 NIfTI）。

- 输入：CHAOS 源 zip（DICOM + GT PNG）。
- 输出：`<out-root>/v2_mr_geometry/`（convert_report.json、version.json、audit/），
  与旧 `chaos_nii/` 完全分离。
- 幂等：同输入同版本重跑，产物逐字节不变；版本/输入哈希落 version.json，二次
  运行核验一致即跳过重写（仍复算残差）。
- 验收：逐层原始标头四角点残差（未四舍五入最大值）、像素/GT/层序逐层核验、
  写盘重读残差。任一不过即非零退出（fail-closed）。

用法：
  python scripts/rebuild_chaos_mr_geometry.py --zip ... --out-root ... [--audit-only]

--audit-only：只核验（数学残差门控 + 像素/GT/层序），**不写盘**（不建目录、不写
NIfTI/convert_report/version/audit）；任一不过 exit 1。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bodydonor.chaos_mr_geometry import CONVERSION_VERSION  # noqa: E402
from bodydonor.chaos_mr_geometry import (  # noqa: E402
    FROZEN_RESIDUAL_THRESHOLD_MM as RESIDUAL_MAX_MM,  # 冻结阈值单点定义
)

SEQUENCES = ("T1DUAL", "T2SPIR")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _cases(zip_path: Path) -> list[str]:
    import zipfile

    with zipfile.ZipFile(str(zip_path)) as zf:
        names = zf.namelist()
    return sorted(
        {
            n.split("/")[2]
            for n in names
            if n.startswith("Train_Sets/MR/") and len(n.split("/")) > 3
        },
        key=int,
    )


def main() -> int:
    import nibabel as nib
    import numpy as np

    from bodydonor.chaos_mr_geometry import (
        PHASE_BY_SEQUENCE,
        audit_series,
        layer_residuals_mm,
        load_series_from_zip,
        plan_series,
        reconstruct_series,
    )

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--zip", type=Path, required=True)
    ap.add_argument(
        "--out-root",
        type=Path,
        required=True,
        help="版本目录的父目录（产物写 <out-root>/v2_mr_geometry/）",
    )
    ap.add_argument(
        "--src-root",
        type=Path,
        default=None,
        help="解压后的 Train_Sets 根（给 A0 审计用；缺省只审计 zip 映射）",
    )
    ap.add_argument("--audit-only", action="store_true")
    args = ap.parse_args()

    out_dir = args.out_root / CONVERSION_VERSION
    audit_dir = out_dir / "audit"
    if not args.audit_only:
        audit_dir.mkdir(parents=True, exist_ok=True)

    report: dict[str, dict] = {}
    residual_max = 0.0
    failures: list[str] = []
    for case in _cases(args.zip):
        for seq in SEQUENCES:
            cid = f"chaos_{case}_{seq}"
            phase = PHASE_BY_SEQUENCE[seq]
            ls = load_series_from_zip(args.zip, case, seq, phase)
            plan = plan_series(ls)
            if not plan.representable:
                failures.append(f"{cid}: 不可由单一 affine 表示 {plan.reasons}")
                continue
            img, lab = reconstruct_series(ls)
            assert lab is not None, cid
            r_before = (
                layer_residuals_mm(nib.load(str(_old_nii_path(cid))).affine, ls).max()
                if _old_nii_path(cid).exists()
                else None
            )
            r_math = float(layer_residuals_mm(img.affine, ls).max())
            residual_max = max(residual_max, r_math)
            if not r_math < RESIDUAL_MAX_MM:
                failures.append(f"{cid}: 数学残差 {r_math:.6f} mm 超限")
            # 像素 / GT / 层序逐层核验
            arr, lab_arr = np.asarray(img.dataobj), np.asarray(lab.dataobj)
            pixel_ok = all(np.array_equal(arr[:, :, k], ls.pixels[k].T) for k in range(ls.n))
            gt_ok = all(
                np.array_equal(lab_arr[:, :, k], ls.gt[ls.stems[k]].T)
                for k in range(ls.n)
                if ls.stems[k] in ls.gt
            )
            # GT 缺层不静默填 0 通过：每个 DICOM 层须有同名 GT PNG
            gt_cov_ok = len(ls.gt_names) == ls.n

            entry: dict = {
                "n_slices": ls.n,
                "n_slices_with_gt": len(ls.gt_names),
                "shape": list(img.shape),
                "phase": phase,
                "residual_before_mm": r_before,
                "residual_after_mm": r_math,
                "pixel_layer_check": bool(pixel_ok),
                "gt_layer_check": bool(gt_ok),
                "gt_covers_all_layers": bool(gt_cov_ok),
                "labels": sorted(int(v) for v in np.unique(lab_arr) if v != 0),
            }
            if not (pixel_ok and gt_ok and gt_cov_ok):
                failures.append(f"{cid}: 像素/GT/层序核验失败 {entry}")
            report[cid] = entry

            if not args.audit_only:
                img_p = out_dir / f"{cid}_image.nii.gz"
                lab_p = out_dir / f"{cid}_label.nii.gz"
                _save_idempotent(img, img_p)
                _save_idempotent(lab, lab_p)
                # 写盘重读残差
                r_disk = float(layer_residuals_mm(nib.load(str(img_p)).affine, ls).max())
                entry["residual_reread_mm"] = r_disk
                entry["image_sha256"] = _sha256(img_p)
                entry["label_sha256"] = _sha256(lab_p)
                if r_disk >= RESIDUAL_MAX_MM:
                    failures.append(f"{cid}: 写盘重读残差 {r_disk:.6f} mm 超限")

            # A0 审计：可审计映射逐层落文件
            if args.src_root is not None and not args.audit_only:
                d = args.src_root / f"Train_Sets/MR/{case}/{seq}/DICOM_anon"
                series_dir = d / phase if phase else d
                rec = audit_series(series_dir, case=case, sequence=seq, phase=phase)
                (audit_dir / f"{cid}.json").write_text(
                    json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8"
                )

    if args.audit_only:
        print(
            f"[rebuild] audit-only series={len(report)} residual_max={residual_max:.3e} mm "
            f"failures={len(failures)}（未写盘）"
        )
        for f in failures:
            print(f"FAIL {f}")
        return 1 if failures else 0

    # convert_report 沿用旧格式（case -> {seq: entry}），便于对照
    convert_report: dict[str, dict] = {}
    for cid, entry in report.items():
        _, case, seq = cid.split("_", 2)
        convert_report.setdefault(case, {})[seq] = entry
    (out_dir / "convert_report.json").write_text(
        json.dumps(convert_report, ensure_ascii=False, indent=1), encoding="utf-8"
    )

    old = {
        "conversion_version": CONVERSION_VERSION,
        "zip_sha256": _sha256(args.zip),
        "n_series": len(report),
        "residual_max_mm": residual_max,
        "residual_threshold_mm": RESIDUAL_MAX_MM,
        "source_dicom_dir": str(args.src_root) if args.src_root else None,
        "code_sha256": _sha256(Path(__file__)),
        "geometry_module_sha256": _sha256(PROJECT_ROOT / "src/bodydonor/chaos_mr_geometry.py"),
    }
    ver_p = out_dir / "version.json"
    prev = json.loads(ver_p.read_text(encoding="utf-8")) if ver_p.exists() else None
    identical = prev == old if prev else None
    ver_p.write_text(json.dumps(old, ensure_ascii=False, indent=1), encoding="utf-8")

    print(
        f"[rebuild] series={len(report)} residual_max={residual_max:.3e} mm "
        f"failures={len(failures)} second_run_identical={identical}"
    )
    for f in failures:
        print(f"FAIL {f}")
    return 1 if failures else 0


def _old_nii_path(cid: str) -> Path:
    return Path.home() / f"data/BodyDonor/downloads/n1/chaos_nii/{cid}_image.nii.gz"


def _save_idempotent(img, path: Path) -> None:
    """内容不变则不重写（NIfTI gzip 头含时间戳以外的确定性字段，逐字节比对）。"""
    import nibabel as nib

    if path.exists():
        tmp = path.with_suffix(".tmp.nii.gz")
        nib.save(img, str(tmp))
        if _sha256(tmp) == _sha256(path):
            tmp.unlink()
            return
        tmp.replace(path)
        return
    nib.save(img, str(path))


if __name__ == "__main__":
    sys.exit(main())
