#!/usr/bin/env python3
"""切片 2 PR15 补充统计（只读已有产物，不重跑推理）。

1. P2-5 同患者 14 对（两序列都 >= MIN_SLICES=30）逐器官配对统计：
   T2SPIR − T1DUAL 差值、均值、配对 t 95% 区间、符号检验（二项 p）。
2. P2-5 短序列探索性附报：MIN_SLICES=30 排除的 10 个 series（T1DUAL 4 +
   T2SPIR 6），附物理覆盖范围 / 层厚 / 层间距。
3. P2-6 AMOS 空类双轨附报（主评分不变）：
   - `positive_case_dice`：仅 GT 标注且存在（labeled_present）的病例均值；
   - `confirmed_absent_fp_rate`：GT 确认不存在的病例中预测非空的比率；
   - `confirmed_absent_fp_volume_ml_mean_over_fp_cases`：仅预测非空（假阳性）病例的
     预测体积均值（ml）；`confirmed_absent_pred_volume_ml_mean_over_all_absent`：全部
     confirmed_absent 病例（预测空记 0）的预测体积均值（ml）；
   - `unlabeled` / `coverage_uncertain` / `not_applicable`：不参与该类质量判定，
     单列。
   预测文件缺失（pred_missing）≠ 空预测：不进 confirmed_absent 分母、不按 0 计 FP、
   不计 Dice，逐类 `prediction_missing_n` 单列。预测目录按 calib 结果记录的实际
   目录读取（复用 mri_gate 历史目录时也一致），目录缺失即报错。
   GT 状态五分类：labeled_present / confirmed_absent / unlabeled /
   coverage_uncertain / not_applicable。prostate/uterus/bladder 结合性别语义
   （AMOS metadata）与盆腔解剖覆盖（hip/sacrum/gluteus 等教师标志体素 >=1000，
   视为覆盖充分）判定，不把空标签直接当器官缺席。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bodydonor.series_selector import MIN_SLICES  # noqa: E402

N1_DATA = Path.home() / "data/BodyDonor/downloads/n1"
COMMON4 = ("liver", "kidney_right", "kidney_left", "spleen")
AMOS_MAP = {
    1: "spleen",
    2: "kidney_right",
    3: "kidney_left",
    4: "gallbladder",
    5: "esophagus",
    6: "liver",
    7: "stomach",
    8: "aorta",
    9: "inferior_vena_cava",
    10: "pancreas",
    11: "adrenal_gland_right",
    12: "adrenal_gland_left",
    13: "duodenum",
    14: "urinary_bladder",
    15: "prostate",
}
PELVIS_LANDMARKS = (
    "hip_left",
    "hip_right",
    "sacrum",
    "gluteus_maximus_left",
    "gluteus_maximus_right",
    "gluteus_medius_left",
    "gluteus_medius_right",
    "femur_left",
    "femur_right",
)
PELVIS_COVERAGE_MIN_VOX = 1000
GT_STATES = (
    "labeled_present",
    "confirmed_absent",
    "unlabeled",
    "coverage_uncertain",
    "not_applicable",
)


def paired_stats(diffs: list[float]) -> dict:
    """配对差值统计：均值 + 配对 t 95% 区间 + 符号检验（scipy）。"""
    from scipy import stats

    n = len(diffs)
    mean = statistics.fmean(diffs)
    sd = statistics.stdev(diffs) if n > 1 else 0.0
    hw = float(stats.t.ppf(0.975, n - 1)) * sd / math.sqrt(n) if n > 1 else 0.0
    pos = sum(1 for d in diffs if d > 0)
    neg = sum(1 for d in diffs if d < 0)
    sign_p = float(stats.binomtest(pos, pos + neg, 0.5).pvalue) if pos + neg else None
    return {
        "n": n,
        "diffs": [float(d) for d in diffs],
        "mean": float(mean),
        "sd": float(sd),
        "ci95_paired_t": [float(mean - hw), float(mean + hw)],
        "n_positive": pos,
        "n_negative": neg,
        "sign_test_binom_p": sign_p,
        "min": float(min(diffs)),
        "max": float(max(diffs)),
    }


def pair_cases(chaos_new: dict, geo: dict) -> tuple[list[dict], list[dict]]:
    """同患者配对：同一 case 的 T1DUAL 与 T2SPIR 均合格（几何+指纹+无 error）且
    >= MIN_SLICES。返回 (pairs, excluded)：被资格判定排除的逐对显式列出
    （短序列属层数门禁、不计入 excluded，仍留在 short_series 附报）。"""
    from bodydonor.chaos_mr_geometry import chaos_record_eligibility

    ok: dict[str, dict[str, str]] = {}
    excluded: dict[str, str] = {}
    for cid, rec in chaos_new.items():
        if rec.get("n_slices") is None or rec["n_slices"] < MIN_SLICES or "mean" not in rec:
            continue  # 层数门禁/无分数：不算资格不合格（short_series 附报口径）
        status, why = chaos_record_eligibility(cid, rec, geo)
        if status != "eligible":
            _, case, seq = cid.split("_", 2)
            if case not in excluded or seq == "T1DUAL":  # 两序列都不合格时原因优先 T1DUAL
                excluded[case] = f"{cid}：{why}"
            continue
        _, case, seq = cid.split("_", 2)
        ok.setdefault(case, {})[seq] = cid
    pairs = [
        {"patient": case, "t1": ok[case]["T1DUAL"], "t2": ok[case]["T2SPIR"]}
        for case in sorted(ok, key=int)
        if "T1DUAL" in ok[case] and "T2SPIR" in ok[case]
    ]
    # excluded 聚合到 patient 级：任一序列不合格 → 该患者不进配对
    for case in list(ok):
        if case in excluded:
            ok.pop(case)
    return pairs, [
        {"patient": case, "reason": why}
        for case, why in sorted(excluded.items(), key=lambda kv: int(kv[0]))
    ]


def eligible_amos_ids(amos_res: dict) -> tuple[list[str], list[dict]]:
    """AMOS 双轨资格：error 记录不进统计（无指纹/几何判定，AMOS 沿既有转换路径）。

    返回 (合格 id 列表, 被排除逐例)。
    """
    eligible: list[str] = []
    excluded: list[dict] = []
    for cid, rec in sorted(amos_res.items()):
        if cid.startswith("chaos_"):
            continue
        if rec and "error" in rec:
            excluded.append({"case_id": cid, "reason": f"推理 error：{str(rec['error'])[:200]}"})
            continue
        m = (rec or {}).get("mean")
        if not isinstance(m, (int, float)) or not math.isfinite(m):  # 空记录/NaN 不放行
            excluded.append({"case_id": cid, "reason": "结果记录无有限 mean"})
            continue
        eligible.append(cid)
    return eligible, excluded


def paired_by_organ(chaos_new: dict, pairs: list[dict]) -> dict:
    out = {}
    for cls in COMMON4:
        diffs = [
            chaos_new[p["t2"]]["per_class"][cls] - chaos_new[p["t1"]]["per_class"][cls]
            for p in pairs
        ]
        st = paired_stats(diffs)
        worst_i = st["diffs"].index(st["min"])
        best_i = st["diffs"].index(st["max"])
        st["min_case"] = pairs[worst_i]["t1"].removeprefix("chaos_").removesuffix("_T1DUAL")
        st["max_case"] = pairs[best_i]["t1"].removeprefix("chaos_").removesuffix("_T1DUAL")
        out[cls] = st
    return out


def short_series_report(chaos_new: dict, src_root: Path) -> list[dict]:
    """MIN_SLICES 排除的短序列：物理覆盖范围 / 层厚 / 层间距 + 已有分数（附报）。"""
    import numpy as np
    import pydicom

    rows = []
    for cid in sorted(
        chaos_new,
        key=lambda c: (int(c.split("_")[1]), c.endswith("T2SPIR")),
    ):
        rec = chaos_new[cid]
        n_slices = rec.get("n_slices")
        if n_slices is None or n_slices >= MIN_SLICES:
            continue
        _, case, seq = cid.split("_", 2)
        d = src_root / f"Train_Sets/MR/{case}/{seq}/DICOM_anon"
        if seq == "T1DUAL":
            d = d / "InPhase"
        ds = [pydicom.dcmread(str(f)) for f in sorted(d.glob("*.dcm"))]
        iop = np.asarray(ds[0].ImageOrientationPatient, float)
        nrm = np.cross(iop[:3], iop[3:])
        nrm = nrm / np.linalg.norm(nrm)
        proj = sorted(float(np.dot(np.asarray(x.ImagePositionPatient, float), nrm)) for x in ds)
        rows.append(
            {
                "case_id": cid,
                "sequence": seq,
                "n_slices": n_slices,
                "slice_thickness_mm": float(getattr(ds[0], "SliceThickness", 0.0)),
                "spacing_between_slices_mm": float(getattr(ds[0], "SpacingBetweenSlices", 0.0)),
                "step_mm": float((proj[-1] - proj[0]) / (len(ds) - 1)),
                "coverage_mm": float(proj[-1] - proj[0]),
                "in_plane_mm": float(ds[0].PixelSpacing[0]),
                "mean_dice": rec.get("mean"),
                "per_class": rec.get("per_class"),
            }
        )
    return rows


def _voxel_volume_ml(img) -> float:
    import numpy as np

    return float(abs(np.linalg.det(img.affine[:3, :3])) / 1000.0)


def classify_gt_state(
    cls: str,
    *,
    gt_present: bool,
    sex: str | None,
    pelvis_covered: bool,
    has_teacher_channel: bool,
) -> str:
    """GT 状态五分类（prostate/uterus/bladder 结合性别与解剖覆盖；不确定归覆盖不确定）。"""
    # 性别语义先行：女性无前列腺、男性无子宫（不因无输出通道而误判）
    if cls == "prostate" and sex == "F":
        return "confirmed_absent"
    if cls == "uterus" and sex == "M":
        return "confirmed_absent"
    if not has_teacher_channel:
        return "not_applicable"
    if gt_present:
        return "labeled_present"
    if cls == "prostate":
        if sex == "M":
            return "unlabeled" if pelvis_covered else "coverage_uncertain"
        return "coverage_uncertain"
    if cls == "uterus":
        if sex == "F":
            return "unlabeled" if pelvis_covered else "coverage_uncertain"
        return "coverage_uncertain"
    if cls == "urinary_bladder":
        return "unlabeled" if pelvis_covered else "coverage_uncertain"
    # 其余器官：GT 无标注按未标注处理（不凭空标签断言缺席）
    return "unlabeled"


def _amos_gt_path(amos_root: Path, cid: str) -> Path:
    """AMOS GT 路径；缺失即报错（不静默 continue 缩小分母）。"""
    for lab in ("labelsTr", "labelsVa"):
        p = amos_root / lab / f"{cid}.nii.gz"
        if p.exists():
            return p
    raise FileNotFoundError(f"AMOS GT 缺失：{cid}（{amos_root}/labelsTr|labelsVa）")


def amos_pred_dirs(amos_res: dict, default_root: Path) -> dict[str, Path]:
    """calib 结果逐例的实际预测目录（新记录 ts_dir > 复用记录 inference.ts_dir > 本地缺省）。

    目录不存在即报错（不把整例静默当空预测）。
    """
    out = {}
    for cid, rec in amos_res.items():
        rec = rec or {}
        d = rec.get("ts_dir") or (rec.get("inference") or {}).get("ts_dir")
        p = Path(d) if d else default_root / cid
        if not p.is_dir():
            raise FileNotFoundError(f"AMOS 预测目录缺失：{cid} -> {p}")
        out[cid] = p
    return out


def amos_dual_track(
    amos_ids: list[str],
    *,
    amos_root: Path,
    ts_root: Path,
    meta_csv: Path,
    ts_dirs: dict[str, Path] | None = None,
) -> dict:
    import nibabel as nib
    import numpy as np

    from bodydonor.nifti_geom import assert_affine_match
    from bodydonor.ontology import load_total_mr_classes

    teacher_classes = {c["totalseg_class"] for c in load_total_mr_classes()}

    meta = {}
    if meta_csv.exists():
        for row in csv.DictReader(meta_csv.open(encoding="utf-8")):
            meta[int(row["amos_id"])] = row
    cells: list[dict] = []
    for cid in amos_ids:
        gt_img = nib.load(str(_amos_gt_path(amos_root, cid)))
        gt = np.asarray(gt_img.dataobj)
        vv = _voxel_volume_ml(gt_img)
        ts_dir = (ts_dirs or {}).get(cid, ts_root / cid)
        sex = meta.get(int(cid.split("_")[1]), {}).get("Patient's Sex")
        pelvis_cover = 0
        for lm in PELVIS_LANDMARKS:
            f = ts_dir / f"{lm}.nii.gz"
            if f.exists():
                lm_img = nib.load(str(f))
                # C9：读体素前核 shape/affine（与 GT 一致），不符显式报错不静默广播
                if tuple(lm_img.shape) != tuple(gt_img.shape):
                    raise ValueError(
                        f"{cid} 教师 {lm} shape 与 GT 不一致："
                        f"{tuple(lm_img.shape)} vs {tuple(gt_img.shape)}（拒绝广播）"
                    )
                from bodydonor.nifti_geom import assert_affine_match

                assert_affine_match(gt_img, lm_img, label=f"pr15-supplement {cid} {lm}")
                pelvis_cover += int((np.asarray(lm_img.dataobj) > 0).sum())
        covered = pelvis_cover >= PELVIS_COVERAGE_MIN_VOX
        for val, cls in AMOS_MAP.items():
            gt_present = bool((gt == val).any())
            pred_path = ts_dir / f"{cls}.nii.gz"
            # 通道存在与否看教师类表；文件缺失是 pred_missing（不是"无通道"，也不是空预测）
            has_channel = cls in teacher_classes
            pred_missing = has_channel and not pred_path.exists()
            if has_channel and not pred_missing:
                pred_img = nib.load(str(pred_path))
                # C9：Dice/体积读预测体素前核 shape/affine，不符显式报错
                if tuple(pred_img.shape) != tuple(gt_img.shape):
                    raise ValueError(
                        f"{cid} 预测 {cls} shape 与 GT 不一致："
                        f"{tuple(pred_img.shape)} vs {tuple(gt_img.shape)}（拒绝广播）"
                    )
                assert_affine_match(gt_img, pred_img, label=f"pr15-supplement {cid} {cls}")
                pmask = np.asarray(pred_img.dataobj) > 0
            else:
                pmask = None
            # label 15 语义按性别：M→prostate，F→uterus；女性 case 的 label 15
            # 不是前列腺（prostate 对该病例标注语义不适用）
            cls_for_state = cls
            if val == 15 and sex == "F":
                cls_for_state = "uterus"
            # 女性无前列腺 → confirmed_absent（有标注也算语义不适用，非假阳性）
            if cls == "prostate" and sex == "F":
                state = "confirmed_absent"
            else:
                state = classify_gt_state(
                    cls_for_state,
                    gt_present=gt_present,
                    sex=sex,
                    pelvis_covered=covered,
                    has_teacher_channel=has_channel if cls_for_state == cls else False,
                )
            pred_vox = int(pmask.sum()) if (has_channel and not pred_missing) else None
            dice = None
            if (
                state == "labeled_present"
                and has_channel
                and not pred_missing
                and cls_for_state == cls
            ):
                gmask = gt == val
                denom = float(pmask.sum()) + float(gmask.sum())
                dice = 2.0 * float((pmask & gmask).sum()) / denom if denom > 0 else 0.0
            cells.append(
                {
                    "case_id": cid,
                    "class": cls,
                    "gt_state": state,
                    "pred_missing": pred_missing,
                    "sex": sex,
                    "pelvis_covered": covered,
                    "gt_voxels": int((gt == val).sum()),
                    "pred_voxels": pred_vox,
                    "pred_volume_ml": (float(pred_vox * vv) if pred_vox is not None else None),
                    "dice": dice,
                }
            )
    # uterus 单列（无 teacher 通道）
    per_class = {}
    for cls in AMOS_MAP.values():
        rows = [c for c in cells if c["class"] == cls]
        states = {s: sum(1 for c in rows if c["gt_state"] == s) for s in GT_STATES}
        scored = [c for c in rows if not c["pred_missing"]]
        labeled = [c for c in scored if c["gt_state"] == "labeled_present"]
        absents = [c for c in scored if c["gt_state"] == "confirmed_absent"]
        fp_cases = [c for c in absents if (c["pred_voxels"] or 0) > 0]
        per_class[cls] = {
            "gt_state_counts": states,
            "prediction_missing_n": sum(1 for c in rows if c["pred_missing"]),
            "positive_case_dice": (
                float(statistics.fmean([c["dice"] for c in labeled])) if labeled else None
            ),
            "positive_case_n": len(labeled),
            "confirmed_absent_fp_rate": (len(fp_cases) / len(absents)) if absents else None,
            # 分母不同，两口径并列且字段名自带分母，避免把 FP 病例均值误读为全体均值
            "confirmed_absent_fp_volume_ml_mean_over_fp_cases": (
                float(statistics.fmean([c["pred_volume_ml"] for c in fp_cases]))
                if fp_cases
                else None
            ),
            "confirmed_absent_fp_n": len(fp_cases),
            "confirmed_absent_pred_volume_ml_mean_over_all_absent": (
                float(statistics.fmean([c["pred_volume_ml"] or 0.0 for c in absents]))
                if absents
                else None
            ),
            "confirmed_absent_n": len(absents),
            "unlabeled_or_uncertain_pred_nonempty": [
                {
                    "case_id": c["case_id"],
                    "gt_state": c["gt_state"],
                    "pred_volume_ml": c["pred_volume_ml"],
                }
                for c in rows
                if c["gt_state"] in ("unlabeled", "coverage_uncertain")
                and (c["pred_voxels"] or 0) > 0
            ],
        }
    # 女性病例 label 15 = uterus：无 teacher 输出通道，单列
    uterus_cells = []
    for cid in amos_ids:
        sex = meta.get(int(cid.split("_")[1]), {}).get("Patient's Sex")
        if sex != "F":
            continue
        gt = np.asarray(nib.load(str(_amos_gt_path(amos_root, cid))).dataobj)
        uterus_cells.append(
            {
                "case_id": cid,
                "sex": sex,
                "gt_state": "labeled_present" if (gt == 15).any() else "not_applicable",
                "gt_voxels": int((gt == 15).sum()),
                "teacher_channel": False,
            }
        )
    return {
        "classes": per_class,
        "cells": cells,
        "uterus": {
            "n_female_cases": len(uterus_cells),
            "n_labeled_present": sum(1 for c in uterus_cells if c["gt_state"] == "labeled_present"),
            "teacher_channel": False,
            "note": "total_mr 输出仅 prostate 通道、无 uterus 通道；label 15 在女性"
            "病例代表 uterus（女性病例的 label 15 不计入 prostate Dice）。 uterus "
            "无教师预测通道，标注状态单列、不参与预测质量判定。",
            "cells": uterus_cells,
        },
        "coverage_rule": f"盆腔覆盖 = 教师 hip/sacrum/gluteus/femur 标志体素合计 >= "
        f"{PELVIS_COVERAGE_MIN_VOX}；不足归 coverage_uncertain。",
        "gt_state_definitions": {
            "labeled_present": "GT 标注含该类（gt_voxels > 0）→ 正常 Dice（预测空记 0）",
            "confirmed_absent": "解剖/性别语义确认器官不存在 → 假阳性率 + 体积（FP 病例均值"
            "与全体 confirmed_absent 均值分列）/ 正确阴性",
            "unlabeled": "GT 无该类标注且不能确认缺席（prostate/uterus/urinary_bladder 另须"
            "盆腔覆盖充分；其余器官 GT 空即记此）→ 不参与该类质量判定，单列",
            "coverage_uncertain": "仅 prostate/uterus/urinary_bladder：无盆腔覆盖证据，"
            "无法判定存在/缺席 → 单列",
            "not_applicable": "无教师输出通道或标注语义不适用 → 单列",
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--slice2-dir", type=Path, default=N1_DATA / "slice2_eval")
    ap.add_argument("--src-root", type=Path, default=N1_DATA / "chaos_src")
    ap.add_argument("--amos-root", type=Path, default=N1_DATA / "amos22_mri/amos22")
    ap.add_argument(
        "--meta-csv",
        type=Path,
        default=Path.home() / "data/BodyDonor/amos22_meta/labeled_data_meta_0000_0599.csv",
    )
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()
    chaos_new = json.loads(
        (args.slice2_dir / "chaos_new_results.json").read_text(encoding="utf-8")
    )["results"]
    amos_res = json.loads(
        (args.slice2_dir / "amos_calib_results.json").read_text(encoding="utf-8")
    )["results"]
    from bodydonor.chaos_mr_geometry import resolve_chaos_nifti_dir

    conv = json.loads(
        (
            resolve_chaos_nifti_dir(N1_DATA / "chaos_nii_v2/v2_mr_geometry") / "convert_report.json"
        ).read_text(encoding="utf-8")
    )
    geo = {f"{case}_{seq}": e for case, seqs in conv.items() for seq, e in seqs.items()}
    pairs, pair_excluded = pair_cases(chaos_new, geo)
    stats = paired_by_organ(chaos_new, pairs)
    case_diffs = [chaos_new[p["t2"]]["mean"] - chaos_new[p["t1"]]["mean"] for p in pairs]
    amos_ids, amos_excluded = eligible_amos_ids(amos_res)
    ts_dirs = amos_pred_dirs({c: amos_res[c] for c in amos_ids}, args.slice2_dir / "ts_out")
    dual = amos_dual_track(
        sorted(amos_ids),
        amos_root=args.amos_root,
        ts_root=args.slice2_dir / "ts_out",
        meta_csv=args.meta_csv,
        ts_dirs=ts_dirs,
    )
    out = {
        "meta": {
            "generated_by": "scripts/slice2_pr15_supplement.py",
            "inputs": {
                "chaos_new": str(args.slice2_dir / "chaos_new_results.json"),
                "amos_calib": str(args.slice2_dir / "amos_calib_results.json"),
                "src_root": str(args.src_root),
                "amos_root": str(args.amos_root),
                "amos_pred_dirs": {c: str(p) for c, p in sorted(ts_dirs.items())},
            },
            "note": "只读已有产物，不重跑推理。配对统计为同一患者两序列描述性观察，"
            "不构成患者独立外部验证；主评分口径不变。",
        },
        "paired": {
            "min_slices": MIN_SLICES,
            "n_pairs": len(pairs),
            "pairs": pairs,
            "eligibility_excluded": pair_excluded,
            "ci_method": "配对 t 分布 95% 置信区间（scipy.stats.t.ppf）；"
            "符号检验为精确二项检验（p=0.5）",
            "per_organ": stats,
            "case_mean_diff": paired_stats(case_diffs),
        },
        "short_series": short_series_report(chaos_new, args.src_root),
        "amos_dual_track": {**dual, "eligibility_excluded": amos_excluded},
    }
    out_path = args.out or (args.slice2_dir / "pr15_supplement.json")
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(
        f"[pr15] pairs={len(pairs)} short={len(out['short_series'])} "
        f"dual_classes={len(dual['classes'])} -> {out_path}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
