#!/usr/bin/env python3
"""切片 2 PR15 / P1-4：预测掩膜回写原始物理网格验证（只读，可复跑）。

比对 `slice2_eval/ts_out/new/<cid>/*.nii.gz`（教师预测）与修复版
`chaos_nii_v2/v2_mr_geometry/<cid>_image.nii.gz`（v2 原图）：
- shape / affine 元素级差 / origin 差 / direction（归一化列）差 / spacing 差；
- 层序：有 GT 的四类（liver/kidney_right/kidney_left/spleen）逐类掩膜与 GT
  原生 Dice 必须高于沿 k 轴翻转后的 Dice（层序未反）。

用法：
  python scripts/verify_slice2_mask_writeback.py [--v2-dir ...] [--ts-dir ...]
         [--cases cid ...] [--json-out path]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
N1_DATA = Path.home() / "data/BodyDonor/downloads/n1"
C2T = {63: "liver", 126: "kidney_right", 189: "kidney_left", 252: "spleen"}
# fail-closed 门控：四项几何最大偏差容差（真实 2000 mask 实测全 0.0）
GEOM_TOL = 1e-6
GEOM_KEYS = (
    "affine_max_abs_diff",
    "origin_max_abs_diff_mm",
    "direction_max_abs_diff",
    "spacing_max_abs_diff_mm",
)
EXPECTED_MASKS = 50  # total_mr 每例输出类数


def _dice(a, b) -> float:
    # 调用前提：仅在 pred 与 GT 均非空时调用（空-空返回 0.0 不代表"完全一致"）
    denom = float(a.sum()) + float(b.sum())
    return 2.0 * float((a & b).sum()) / denom if denom > 0 else 0.0


def verify_case(cid: str, v2_dir: Path, ts_dir: Path) -> dict:
    import nibabel as nib
    import numpy as np

    ref = nib.load(str(v2_dir / f"{cid}_image.nii.gz"))
    gt = np.asarray(nib.load(str(v2_dir / f"{cid}_label.nii.gz")).dataobj)
    masks = sorted((ts_dir / cid).glob("*.nii.gz"))
    if not masks:
        raise FileNotFoundError(f"预测缺失：{ts_dir / cid}")
    ref_cols = ref.affine[:3, :3] / np.linalg.norm(ref.affine[:3, :3], axis=0)
    ref_sp = np.linalg.norm(ref.affine[:3, :3], axis=0)
    worst = {
        "affine_max_abs_diff": 0.0,
        "origin_max_abs_diff_mm": 0.0,
        "direction_max_abs_diff": 0.0,
        "spacing_max_abs_diff_mm": 0.0,
    }
    shape_match = True
    order_ok = True
    order_checked = 0
    gt_classes = sorted(c for v, c in C2T.items() if (gt == v).any())
    present = {f.name.removesuffix(".nii.gz") for f in masks}
    missing_classes = sorted(set(C2T.values()) - present)
    nonfinite: list[str] = []
    if not np.isfinite(ref.affine).all():  # N7：NaN/Inf 会被 max(0.0, NaN) 吞掉
        nonfinite.append("ref image")
    for f in masks:
        m = nib.load(str(f))
        aff = m.affine
        if not np.isfinite(aff).all():
            nonfinite.append(f.name)
            continue
        cols = aff[:3, :3] / np.linalg.norm(aff[:3, :3], axis=0)
        sp = np.linalg.norm(aff[:3, :3], axis=0)
        worst["affine_max_abs_diff"] = max(
            worst["affine_max_abs_diff"], float(np.abs(aff - ref.affine).max())
        )
        worst["origin_max_abs_diff_mm"] = max(
            worst["origin_max_abs_diff_mm"], float(np.abs(aff[:3, 3] - ref.affine[:3, 3]).max())
        )
        worst["direction_max_abs_diff"] = max(
            worst["direction_max_abs_diff"], float(np.abs(cols - ref_cols).max())
        )
        worst["spacing_max_abs_diff_mm"] = max(
            worst["spacing_max_abs_diff_mm"], float(np.abs(sp - ref_sp).max())
        )
        if m.shape != ref.shape:
            shape_match = False
        cls = f.name.removesuffix(".nii.gz")
        if cls in C2T.values():
            val = next(v for v, c in C2T.items() if c == cls)
            pred = np.asarray(m.dataobj) > 0
            gmask = gt == val
            if pred.any() and gmask.any():
                native = _dice(pred, gmask)
                flipped = _dice(np.flip(pred, axis=2), gmask)
                order_checked += 1
                if not native > flipped:  # 相等也不放行（层序不可判定）
                    order_ok = False
    errors = []
    if nonfinite:
        errors.append(f"affine 含非有限值（NaN/Inf）：{nonfinite[:5]}")
    if len(masks) != EXPECTED_MASKS:
        errors.append(f"mask 数 {len(masks)} != {EXPECTED_MASKS}")
    if missing_classes:
        errors.append(f"缺 GT 类预测 {missing_classes}")
    if not shape_match:
        errors.append("shape 不一致")
    errors += [f"{k}={worst[k]:.3e} >= {GEOM_TOL}" for k in GEOM_KEYS if not worst[k] < GEOM_TOL]
    if not gt_classes or order_checked != len(gt_classes):
        errors.append(f"层序可检 {order_checked}/{len(gt_classes)} 个有 GT 类（须全检且 >0）")
    if not order_ok:
        errors.append("层序判定失败（native Dice 未严格高于翻转）")
    return {
        "n_masks": len(masks),
        "shape_match": shape_match,
        **worst,
        "layer_order_ok": order_ok and 0 < order_checked == len(gt_classes),
        "layer_order_classes_checked": order_checked,
        "layer_order_classes_with_gt": len(gt_classes),
        "missing_classes": missing_classes,
        "errors": errors,
        "ok": not errors,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--v2-dir", type=Path, default=N1_DATA / "chaos_nii_v2/v2_mr_geometry")
    ap.add_argument("--ts-dir", type=Path, default=N1_DATA / "slice2_eval/ts_out/new")
    ap.add_argument("--cases", nargs="*", default=None)
    ap.add_argument("--json-out", type=Path, default=None)
    args = ap.parse_args()
    if args.cases:
        ids = list(args.cases)
    else:
        ids = sorted(
            f.name.removesuffix("_image.nii.gz") for f in args.v2_dir.glob("chaos_*_image.nii.gz")
        )
    cases: dict[str, dict] = {}
    for cid in ids:
        cases[cid] = verify_case(cid, args.v2_dir, args.ts_dir)
    if not cases:
        print("[writeback] FAIL 无病例", file=sys.stderr)
        return 1
    worst = {k: max(v[k] for v in cases.values()) for k in GEOM_KEYS}
    summary = {
        "n_cases": len(cases),
        "n_masks_total": sum(v["n_masks"] for v in cases.values()),
        "all_shape_match": all(v["shape_match"] for v in cases.values()),
        "all_layer_order_ok": all(v["layer_order_ok"] for v in cases.values()),
        "geom_tol": GEOM_TOL,
        "failed_cases": sorted(c for c, v in cases.items() if not v["ok"]),
        **worst,
    }
    out = {"summary": summary, "cases": cases}
    if args.json_out:
        args.json_out.write_text(
            json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
    print(
        f"[writeback] cases={summary['n_cases']} masks={summary['n_masks_total']} "
        f"affine={summary['affine_max_abs_diff']:.3e} "
        f"origin={summary['origin_max_abs_diff_mm']:.3e} "
        f"direction={summary['direction_max_abs_diff']:.3e} "
        f"spacing={summary['spacing_max_abs_diff_mm']:.3e} "
        f"shape={summary['all_shape_match']} order={summary['all_layer_order_ok']}"
    )
    for cid in summary["failed_cases"]:
        print(f"FAIL {cid}: {'; '.join(cases[cid]['errors'])}")
    return 1 if summary["failed_cases"] else 0


if __name__ == "__main__":
    sys.exit(main())
