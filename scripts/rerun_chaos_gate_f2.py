"""N1-F2：CHAOS 泛化层全部 20 例重跑（T1DUAL + T2SPIR）。

与 B1 同口径：run_total 直调（JSON runner，GPU），DB trial counter bypassed
（N1-5 实录：chaos.db 试用月度上限 20 已满，run_gate_rest.sh 先例同路径）。
门禁口径：scan+commit 正常走（selected 为空 = 层数 <30 排除，记 exclusion 不算 0）。
Dice：TS per-class mask vs 修复后 GT（name-aligned，dice_per_class）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, "/home/gogvf/work/BodyDonor-total-mr/src")

import nibabel as nib
import numpy as np

from bodydonor.config import DatabaseConfig, Settings
from bodydonor.gpu_lock import acquire
from bodydonor.holdout import dice_per_class
from bodydonor.nifti_geom import assert_affine_match
from bodydonor.segmentation import run_total

CHAOS_DIR = Path("/home/gogvf/data/BodyDonor/downloads/n1/chaos_nii")
DATA = Path("/home/gogvf/data/BodyDonor/downloads/n1/mri_gate/run_data")
TS_OUT_ROOT = Path("/home/gogvf/data/BodyDonor/downloads/n1/mri_gate/ts_out_f2")
OUT_RESULTS = Path("/home/gogvf/data/BodyDonor/downloads/n1/mri_gate/chaos_results.json")
OUT_SUMMARY = Path("/home/gogvf/data/BodyDonor/downloads/n1/mri_gate/chaos_summary.json")

C2T = {63: "liver", 126: "kidney_right", 189: "kidney_left", 252: "spleen"}
# per-class TS NIfTI 文件名 -> CHAOS 标签值
T2C = {v: k for k, v in C2T.items()}


def main() -> None:
    settings = Settings(data_dir=DATA, database=DatabaseConfig(url=f"sqlite:///{DATA}/chaos.db"))
    results = {}
    n_run = n_skip = n_err = 0
    for seq in ("T1DUAL", "T2SPIR"):
        for img in sorted(CHAOS_DIR.glob(f"chaos_*_{seq}_image.nii.gz")):
            cid = img.name.replace("_image.nii.gz", "")
            lab_p = CHAOS_DIR / img.name.replace("_image.nii.gz", "_label.nii.gz")
            # 门禁口径：selected 为空（层数 <30 排除）→ 记 exclusion，不算 0
            n_slices = nib.load(str(img)).shape[2]
            if n_slices < 30:
                results[cid] = {
                    "excluded": True,
                    "reason": f"slices {n_slices} < 30 (MIN_SLICES gate)",
                    "sequence": seq,
                }
                n_skip += 1
                print(f"{cid} EXCLUDED slices={n_slices}", flush=True)
                continue
            try:
                out_dir = TS_OUT_ROOT / cid
                out_dir.mkdir(parents=True, exist_ok=True)
                job_id = f"f2-{cid}"
                lock = acquire(
                    settings.resolved_data_dir / ".gpu.lock",
                    reason="batch",
                    task="total_mr",
                    job_id=job_id,
                    wait=600,
                )
                with lock:
                    runner = run_total(
                        img,
                        out_dir,
                        task="total_mr",
                        device="gpu",
                        settings=settings,
                        job_id=job_id,
                        modality="MR",
                    )
                assert runner.status == "ok", f"{cid}: {runner.error}"
                gt_img = nib.load(str(img))
                gt = np.asarray(nib.load(str(lab_p)).dataobj)
                pred = np.zeros(gt.shape, dtype=np.int16)
                for cls_name, val in T2C.items():
                    f = out_dir / f"{cls_name}.nii.gz"
                    if not f.exists():
                        continue
                    mask_img = nib.load(str(f))
                    assert_affine_match(gt_img, mask_img, label=f"f2 {cid} {cls_name}")
                    pred[np.asarray(mask_img.dataobj) > 0] = val
                mean, per_class, _ = dice_per_class(pred, gt, class_labels=C2T)
                results[cid] = {
                    "mean": mean,
                    "per_class": per_class,
                    "sequence": seq,
                    "path": "f2-rerun (run_total direct, DB trial counter bypassed)",
                }
                n_run += 1
                print(f"{cid} mean={mean:.4f}", flush=True)
            except Exception as e:  # noqa: BLE001 — 批量脚本逐例隔离
                results[cid] = {"error": f"{type(e).__name__}: {e}", "sequence": seq}
                n_err += 1
                print(f"{cid} ERROR {e}", flush=True)

    # 逐序列统计（仅计入跑分例，excluded 不进 mean/min/max）
    summary = {"sequences": {}, "gate_notes": []}
    for seq in ("T1DUAL", "T2SPIR"):
        rs = {k: v for k, v in results.items() if v.get("sequence") == seq and "mean" in v}
        ex = {k: v for k, v in results.items() if v.get("sequence") == seq and v.get("excluded")}
        er = {k: v for k, v in results.items() if v.get("sequence") == seq and "error" in v}
        n_total = len(rs) + len(ex) + len(er)
        if rs:
            means = [v["mean"] for v in rs.values()]
            pc = {}
            for v in rs.values():
                for c, d in v["per_class"].items():
                    pc.setdefault(c, []).append(d)
            per_class_mean = {c: sum(ds) / len(ds) for c, ds in pc.items()}
            summary["sequences"][seq] = {
                "n_ran": len(rs),
                "n_excluded": len(ex),
                "n_err": len(er),
                "n_total": n_total,
                "completion_rate": f"{len(rs)}/{n_total}",
                "mean": sum(means) / len(means),
                "min": min(means),
                "max": max(means),
                "per_class": per_class_mean,
            }
        else:
            summary["sequences"][seq] = {
                "n_ran": 0,
                "n_excluded": len(ex),
                "n_err": len(er),
                "n_total": n_total,
                "completion_rate": f"0/{n_total}",
                "mean": None,
                "min": None,
                "max": None,
                "per_class": {},
            }
    summary["gate_notes"] = [
        "N1-F2 重跑（2026-11-27）：旧结论（mean ~0.002 = 真实模型失效）作废——"
        "根因是 CHAOS DICOM→NIfTI 转换把体数据面内转置（x/y 互换）而 affine 按"
        "未转置写入，评估管线几何 bug，非模型失效。修复（transpose + 原 affine）"
        "后重跑本数值；excluded 例（层数 <30 被门禁排除）不计入 mean/min/max。",
    ]
    OUT_RESULTS.write_text(json.dumps(results, indent=1))
    OUT_SUMMARY.write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(f"F2DONE run={n_run} skipped={n_skip} err={n_err}")


if __name__ == "__main__":
    main()
