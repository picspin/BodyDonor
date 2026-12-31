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


def _dice(a, b) -> float:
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
    for f in masks:
        m = nib.load(str(f))
        aff = m.affine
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
                if native < flipped:
                    order_ok = False
    return {
        "n_masks": len(masks),
        "shape_match": shape_match,
        **worst,
        "layer_order_ok": order_ok,
        "layer_order_classes_checked": order_checked,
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
    worst = {
        k: max(v[k] for v in cases.values())
        for k in (
            "affine_max_abs_diff",
            "origin_max_abs_diff_mm",
            "direction_max_abs_diff",
            "spacing_max_abs_diff_mm",
        )
    }
    summary = {
        "n_cases": len(cases),
        "n_masks_total": sum(v["n_masks"] for v in cases.values()),
        "all_shape_match": all(v["shape_match"] for v in cases.values()),
        "all_layer_order_ok": all(v["layer_order_ok"] for v in cases.values()),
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
    ok = summary["all_shape_match"] and summary["all_layer_order_ok"]
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
