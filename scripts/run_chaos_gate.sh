#!/bin/bash
# Waits for AMOS batch (pid $1) then runs CHAOS generalization inference
# 无 pid 参数或 pid 已不存在时直接跑，不挂死等待（重跑入口）
# 历史复现入口：读 legacy chaos_nii/（只读归档），须显式 CHAOS_ALLOW_LEGACY=1；
# 新研究默认用 chaos_nii_v2/v2_mr_geometry/。
if [ "${CHAOS_ALLOW_LEGACY:-}" != "1" ]; then
  echo "run_chaos_gate.sh 是 legacy chaos_nii/ 历史复现入口；设 CHAOS_ALLOW_LEGACY=1 才放行（新研究用 v2_mr_geometry）" >&2
  exit 2
fi
if [ -n "$1" ]; then while kill -0 "$1" 2>/dev/null; do sleep 10; done; fi
exec ~/work/BodyDonor/.venv/bin/python - <<'EOF'
import json, os, sys, traceback
from pathlib import Path
sys.path.insert(0, "/home/gogvf/work/BodyDonor-total-mr/src")
import numpy as np, nibabel as nib

from bodydonor.config import DatabaseConfig, Settings
from bodydonor import db
from bodydonor.pipeline import commit, scan
from bodydonor.qc_pipeline import qc_series
from bodydonor.segmentation import segment_series
from bodydonor.storage import LocalFsStorage
from bodydonor.ontology import load_total_mr_classes
from bodydonor.holdout import dice_per_class
from bodydonor.nifti_geom import assert_affine_match
from nibabel.processing import resample_from_to

chaos_dir = Path.home()/"data/BodyDonor/downloads/n1/chaos_nii"
data = Path.home()/"data/BodyDonor/downloads/n1/mri_gate/run_data"
settings = Settings(data_dir=data, database=DatabaseConfig(url=f"sqlite:///{data}/chaos.db"))

# CHAOS 63=liver 126=kidney_right 189=kidney_left 252=spleen
results = {}
for seq in ("T1DUAL","T2SPIR"):
    for img in sorted(chaos_dir.glob(f"chaos_*_{seq}_image.nii.gz")):
        cid = img.name.replace("_image.nii.gz","")
        lab_p = chaos_dir/img.name.replace("_image.nii.gz","_label.nii.gz")
        try:
            outcome = scan(img, settings, modality="MR")
            outcome = commit(outcome, settings, LocalFsStorage(data/"storage"))
            # N1-F2：selected 为空（如层数 <30 被门禁排除）记 error 跳过，不 [0] 硬取
            if not outcome.selected_series_ids:
                results[cid] = {"error": "no series selected (gate rules, e.g. slices < 30)", "sequence": seq}
                print(f"{cid} SKIP no-series-selected", flush=True)
                continue
            sid = outcome.selected_series_ids[0]
            res = segment_series(sid, settings, task="total_mr", device="gpu")
            labels = json.loads(bytes(LocalFsStorage(data/"storage").load(res.labels_json_key)))["labels"]
            idx_to_name = {d["index"]: d["totalseg_class"] for d in labels}
            pred_img = nib.load(str(data/"storage"/res.mask_key))
            pred = np.asarray(pred_img.dataobj)
            # N1-F2 裁决修复：GT 原始 LPS 网格 -> pred（RAS storage 网格）最近邻重采样，再做 affine 守卫
            gt_on_pred = resample_from_to(nib.load(str(lab_p)), (pred_img.shape, pred_img.affine), order=0)
            assert_affine_match(pred_img, gt_on_pred, label=f"chaos {cid}")
            gt = np.round(np.asarray(gt_on_pred.dataobj)).astype(np.int16)
            C2T = {63:"liver", 126:"kidney_right", 189:"kidney_left", 252:"spleen"}
            T2C = {v:k for k,v in C2T.items()}
            proj = np.zeros_like(pred, dtype=np.int16)
            for idx in {int(v) for v in np.unique(pred) if v != 0}:
                cname = idx_to_name.get(idx, "")
                if cname in T2C:
                    proj[pred == idx] = T2C[cname]
            # 重采样后形状必然一致；保留为纵深防御
            if proj.shape != gt.shape:
                results[cid] = {"error": f"shape mismatch pred{proj.shape} gt{gt.shape}"}
                print(f"{cid} SHAPE_MISMATCH", flush=True)
                continue
            mean, per_class, _ = dice_per_class(proj, gt, class_labels=C2T)
            results[cid] = {"mean": mean, "per_class": per_class, "sequence": seq}
            print(f"{cid} mean={mean:.4f}", flush=True)
        except Exception as e:
            results[cid] = {"error": f"{type(e).__name__}: {e}"}
            print(f"{cid} ERROR {e}", flush=True)
# 默认不写 chaos_results.json（ts_out_f2 口径的权威结果，防覆盖）；显式 OUT 环境变量才写
out = os.environ.get("CHAOS_GATE_OUT")
if out:
    json.dump(results, open(out, "w"), indent=1)
print("CHAOSDONE")
EOF
