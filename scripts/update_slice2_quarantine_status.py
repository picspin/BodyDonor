#!/usr/bin/env python3
"""切片 2 / A4：把重建后的几何状态写回隔离记录（历史残差原样保留）。

读 `v2_mr_geometry/convert_report.json` + `version.json`，给
`eval/oblique_series_quarantine.json` 的 12 条 series 各补：
- `geometry_status_after_rebuild`：passed / failed
- `residual_after_mm`：逐层四角点未四舍五入最大值
- `rebuilt_conversion_version` / `rebuilt_input_sha256`（修复版 image 内容哈希）
- PR15 机器可读状态：`legacy_geometry_status` / `current_geometry_status` /
  `conversion_version` / `geometry_passed` / `inference_eligible` /
  `score_eligible` / `score_exclusion_reason`（MIN_SLICES=30 逐例判定）
- 顶层 `legacy_archive`：旧 `chaos_nii/` 与历史 summary 只读归档指纹（只留指纹，
  不搬文件内容）。
历史字段（`max_residual_mm` 等）不改写。

用法：python scripts/update_slice2_quarantine_status.py --v2-dir ... [--check]
`--check` 只比对不写盘（CI/测试用）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
QUARANTINE = PROJECT_ROOT / "eval/oblique_series_quarantine.json"
N1_DATA = Path.home() / "data/BodyDonor/downloads/n1"
MIN_SLICES = 30


def _sha256(path: Path) -> str | None:
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _legacy_archive(v2_dir: Path) -> dict:
    """旧 chaos_nii/ 与历史 summary 的只读归档指纹（数据目录层标注，不改内容）。"""
    legacy = N1_DATA / "chaos_nii"
    hist = N1_DATA / "mri_gate"
    n = diff_img = diff_lab = 0
    for old in sorted(legacy.glob("chaos_*_image.nii.gz")):
        new = v2_dir / old.name
        if not new.exists():
            continue
        n += 1
        if _sha256(old) != _sha256(new):
            diff_img += 1
        old_l = legacy / old.name.replace("_image.nii.gz", "_label.nii.gz")
        new_l = v2_dir / old.name.replace("_image.nii.gz", "_label.nii.gz")
        if _sha256(old_l) != _sha256(new_l):
            diff_lab += 1
    return {
        "status": "readonly_legacy",
        "purpose": "只读归档：历史复现用途（A-prime 转换产物与历史 summary），"
        "新研究默认 v2_mr_geometry；不删不改文件内容。数据目录各有 LEGACY_README.md 标注。",
        "legacy_dir": "~/data/BodyDonor/downloads/n1/chaos_nii/",
        "legacy_convert_report_sha256": _sha256(legacy / "convert_report.json"),
        "current_version_json_sha256": _sha256(v2_dir / "version.json"),
        "current_convert_report_sha256": _sha256(v2_dir / "convert_report.json"),
        "historical_chaos_summary_sha256": _sha256(hist / "chaos_summary.json"),
        "historical_chaos_results_sha256": _sha256(hist / "chaos_results.json"),
        "historical_gate_summary_sha256": _sha256(hist / "gate_summary.json"),
        "input_content_comparison": {
            "n_compared": n,
            "n_image_sha256_different": diff_img,
            "n_label_sha256_different": diff_lab,
            "note": "缓存身份按输入内容指纹：新旧转换 40/40 image 与 label sha256 不同，"
            "不能按名单哈希复用旧预测。",
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--v2-dir",
        type=Path,
        default=Path.home() / "data/BodyDonor/downloads/n1/chaos_nii_v2/v2_mr_geometry",
    )
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    conv_p = args.v2_dir / "convert_report.json"
    ver_p = args.v2_dir / "version.json"
    if not conv_p.exists() or not ver_p.exists():
        print(f"重建产物缺失：{args.v2_dir}（先跑 scripts/rebuild_chaos_mr_geometry.py）")
        return 1
    from bodydonor.chaos_mr_geometry import (
        ChaosSourceError,
        check_version_threshold,
        resolve_chaos_nifti_dir,
        series_acceptance_failures,
    )

    try:
        # 入口整目录核验（[54]）：版本号+冻结阈值+40 条+逐 series 验收+文件在盘+哈希
        # 一致，任一不符报错退出、零写入（不产生 repaired/geometry_passed/
        # inference_eligible=true）。
        resolve_chaos_nifti_dir(args.v2_dir)
    except ChaosSourceError as exc:
        print(f"拒绝：{exc}")
        return 1
    conv = json.loads(conv_p.read_text(encoding="utf-8"))
    ver = json.loads(ver_p.read_text(encoding="utf-8"))
    try:  # 阈值以冻结常量为准，不信任 version.json 可变值
        check_version_threshold(ver)
    except ChaosSourceError as exc:
        print(f"拒绝：{exc}")
        return 1
    doc = json.loads(QUARANTINE.read_text(encoding="utf-8"))
    stale = []
    for s in doc["series"]:
        case, seq = s["case_id"].removeprefix("chaos_").rsplit("_", 1)
        e = conv.get(case, {}).get(seq)
        if e is None:  # convert_report 无该例 = 未修复（fail-closed）
            e = {}
        ok = bool(e) and not series_acceptance_failures(e)
        s["geometry_status_after_rebuild"] = "passed" if ok else "failed"
        s["residual_after_mm"] = e.get("residual_after_mm")
        s["rebuilt_conversion_version"] = ver["conversion_version"]
        s["rebuilt_input_sha256"] = e.get("image_sha256")
        if not ok:
            stale.append(s["case_id"])
        n_slices = s["n_slices"]
        score_ok = ok and n_slices >= MIN_SLICES
        s["legacy_geometry_status"] = "quarantined"
        s["current_geometry_status"] = "repaired" if ok else "repair_failed"
        s["conversion_version"] = ver["conversion_version"]
        s["geometry_passed"] = bool(ok)
        s["inference_eligible"] = bool(ok)
        s["score_eligible"] = bool(score_ok)
        s["score_exclusion_reason"] = (
            None if score_ok else ("geometry_failed" if not ok else "insufficient_slices")
        )
    doc["status"] = "repaired_v2_mr_geometry" if not stale else "repair_incomplete"
    doc["legacy_archive"] = _legacy_archive(args.v2_dir)
    doc["status_note"] = (
        "2026-12-31 切片 2：12 个倾斜 series 已按源 DICOM IOP/IPP 重建几何（独立版本目录 "
        f"{ver['conversion_version']}），历史残差（max_residual_mm）原样保留；"
        "有效校准资格另见 ~/data/BodyDonor/downloads/n1/slice2_eval/valid_calib.json。"
    )
    text = json.dumps(doc, ensure_ascii=False, indent=1) + "\n"
    if args.check:
        cur = QUARANTINE.read_text(encoding="utf-8")
        print("identical" if cur == text else "differs")
        return 0 if cur == text else 1
    QUARANTINE.write_text(text, encoding="utf-8")
    print(f"updated {QUARANTINE} status={doc['status']} stale={stale}")
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
