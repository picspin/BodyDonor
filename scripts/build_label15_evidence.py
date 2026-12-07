#!/usr/bin/env python3
"""e1c 前置任务 3：AMOS label-15 语义独立证据制品（不调用 judge_label15）。

判定来源（与 e1b 的"教师 Dice + 体素 z 差"独立）：
1. 主判据 = AMOS 官方元数据 Patient's Sex（Zenodo record 7262581 的
   labeled_data_meta_0000_0599.csv，与影像无关）：M → prostate，F → uterus；
   GT 无 label 15 → none。
2. 影像交叉核对（独立重算，世界坐标 mm，经 affine 转 RAS，不依赖体素轴向）：
   - si_delta_mm：label-15 质心 S 坐标 − 膀胱（label 14）质心 S 坐标；
   - ap_delta_mm：同上 A 坐标（RAS 的 +A=前；前列腺/子宫均在膀胱后方 → 负）；
   - volume_ml：label-15 体积（第二量度，与质心位置无关）。
3. 教师 prostate Dice（ts_out/prostate.nii.gz vs GT==15）独立重算，供推导
   prostate reliability = mean(Dice | sex=M 且含 label 15)。

用法：
  .venv/bin/python scripts/build_label15_evidence.py           # 生成 eval/label15_…json
  .venv/bin/python scripts/build_label15_evidence.py --verify  # 凭原始数据重算并比对
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

import nibabel as nib
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "eval" / "label15_semantics_evidence.json"
SPLIT = ROOT / "eval" / "e1a_calib_split.json"
CALIB = Path.home() / "data/BodyDonor/calib/amos22_ct"
META = Path.home() / "data/BodyDonor/amos22_meta/labeled_data_meta_0000_0599.csv"
META_URL = "https://zenodo.org/api/records/7262581/files/labeled_data_meta_0000_0599.csv/content"
META_SHA256 = "cdb3ba1abe26940e71288fcae1c8f5839ff6428d169c2d7261453e8cc413e143"
SEX_TO_LABEL15 = {"M": "prostate", "F": "uterus"}


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _ras_centroid(mask: np.ndarray, affine: np.ndarray) -> list[float]:
    idx = np.argwhere(mask).mean(axis=0)
    xyz = affine[:3, :3] @ idx + affine[:3, 3]
    # nibabel affine 是 RAS+（x=R, y=A, z=S）
    return [round(float(v), 3) for v in xyz]


def load_sex() -> dict[str, str]:
    if _sha(META) != META_SHA256:
        raise SystemExit(f"元数据 CSV 哈希不符：{META}")
    with META.open(encoding="utf-8") as f:
        rows = csv.DictReader(f)
        return {f"amos_{int(r['amos_id']):04d}": r["Patient's Sex"].strip() for r in rows}


def case_record(cid: str, sex: str) -> dict:
    gt_p, t_p = CALIB / cid / "labelsTr.nii.gz", CALIB / cid / "ts_out" / "prostate.nii.gz"
    img = nib.load(str(gt_p))
    gt = np.asarray(img.dataobj)
    aff = img.affine
    l15, l14 = gt == 15, gt == 14
    teacher = np.asarray(nib.load(str(t_p)).dataobj) > 0
    denom = int(teacher.sum()) + int(l15.sum())
    dice = 1.0 if denom == 0 else 2.0 * int((teacher & l15).sum()) / denom
    rec: dict = {
        "case_id": cid,
        "sex_meta": sex,
        "label15_present": bool(l15.any()),
        "teacher_prostate_dice": round(dice, 6),
        "teacher_prostate_voxels": int(teacher.sum()),
        "gt_sha256": _sha(gt_p),
        "teacher_sha256": _sha(t_p),
    }
    if not l15.any():
        rec["judgment"] = "none"
        rec["basis"] = "GT 不含 label 15"
        return rec
    voxel_ml = abs(float(np.linalg.det(aff[:3, :3]))) / 1000.0
    c15, c14 = _ras_centroid(l15, aff), _ras_centroid(l14, aff)
    rec.update({
        "label15_centroid_ras_mm": c15,
        "bladder_centroid_ras_mm": c14,
        "si_delta_mm": round(c15[2] - c14[2], 3),
        "ap_delta_mm": round(c15[1] - c14[1], 3),
        "volume_ml": round(float(l15.sum()) * voxel_ml, 3),
    })
    rec["judgment"] = SEX_TO_LABEL15[sex]
    image_says = "prostate" if rec["si_delta_mm"] < 0 else "uterus"
    rec["image_si_agrees"] = image_says == rec["judgment"]
    rec["basis"] = (f"元数据 sex={sex} → {rec['judgment']}；"
                    f"影像 S-I 差 {rec['si_delta_mm']} mm → {image_says}")
    return rec


def build() -> dict:
    sex = load_sex()
    case_ids = sorted(json.loads(SPLIT.read_text(encoding="utf-8"))["case_ids"])
    cases = [case_record(cid, sex[cid]) for cid in case_ids]
    pros = [c for c in cases if c["judgment"] == "prostate"]
    dices = [c["teacher_prostate_dice"] for c in pros]
    groups = {g: sorted(c["case_id"] for c in cases if c["judgment"] == g)
              for g in ("prostate", "uterus", "none")}

    def _rng(g: str, k: str) -> list[float]:
        vals = [c[k] for c in cases if c["judgment"] == g]
        return [min(vals), max(vals)] if vals else []

    return {
        "artifact": "label15_semantics_evidence",
        "version": 1,
        "rule": {
            "primary": "AMOS 元数据 Patient's Sex：M→prostate、F→uterus；GT 无 label 15→none",
            "cross_check_image": ("si_delta_mm<0（label-15 在膀胱下方）应对应 prostate，"
                                  ">0 对应 uterus"),
            "second_measure": "volume_ml 与 ap_delta_mm（与 S-I 质心差独立的量度）按组给范围",
            "not_used": "未调用 bodydonor.label15_semantics.judge_label15（不以教师 Dice 作判据）",
        },
        "sources": {
            "metadata_csv": {"url": META_URL, "local": str(META), "sha256": META_SHA256,
                             "zenodo_record": "7262581", "license": "CC BY 4.0"},
            "calib_split": {"path": "eval/e1a_calib_split.json", "sha256": _sha(SPLIT)},
            "calib_root": str(CALIB),
            "gt": "{case}/labelsTr.nii.gz（label 14=膀胱，15=prostate/uterus）",
            "teacher": "{case}/ts_out/prostate.nii.gz",
            "coordinates": "nibabel affine → RAS+ mm",
        },
        "groups": {g: {"n": len(v), "case_ids": v} for g, v in groups.items()},
        "group_ranges": {
            g: {k: _rng(g, k)
                for k in ("teacher_prostate_dice", "si_delta_mm", "ap_delta_mm", "volume_ml")}
            for g in ("prostate", "uterus")
        },
        "image_si_disagreements": [
            c["case_id"] for c in cases if c.get("image_si_agrees") is False
        ],
        "prostate_reliability": {
            "per_case_dice": {c["case_id"]: c["teacher_prostate_dice"] for c in pros},
            "n": len(dices),
            "sum": round(sum(dices), 6),
            "mean": round(sum(dices) / len(dices), 6),
            "manifest_v2_value": 0.740475,
        },
        "cases": cases,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify", action="store_true", help="重算并与入仓制品比对（不写文件）")
    args = ap.parse_args()
    doc = build()
    if args.verify:
        old = json.loads(OUT.read_text(encoding="utf-8"))
        ok = old == doc
        print(f"[label15-evidence] verify {'OK' if ok else 'MISMATCH'}")
        return 0 if ok else 1
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    r = doc["prostate_reliability"]
    print(f"[label15-evidence] -> {OUT}")
    print(f"[label15-evidence] groups={ {g: v['n'] for g, v in doc['groups'].items()} } "
          f"prostate mean={r['mean']} n={r['n']} disagreements={doc['image_si_disagreements']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
