#!/usr/bin/env python3
"""M7-e1c 门禁集 W/U 对照评估驱动（按臂隔离；口径 = 协调方第二轮拍板）。

    predict --arm w|u [--checkpoint final|best]   # 一臂 30 例 nnUNetv2_predict（持 GPU 锁）
    score [--checkpoint final|best]               # 两臂拆分 + 计分 + 落盘

隔离：输入/预测/拆分都在 ~/data/BodyDonor/e1c_gate_eval/<arm>/{input,pred,split}_<ckpt>/，
预测目录非空即拒绝（不复用、不读 student_holdout/pred/）。

主口径（与 0.8014 同代码同规则）：split_pred + dice_one_case + main() 同款 gt_classes 累加
（evaluate_student_holdout.py main 中 `for cls in gt_classes:` 段，逐行同义）
+ in_scope_gate_inputs + evaluate_gate。附报 v2 empty_empty_eq_1 由逐格原始计数算。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import numpy as np  # noqa: E402
from eval.evaluate_holdout import AMOS_LABEL_MAP, _standard_values, dice_one_case  # noqa: E402
from eval.evaluate_student_holdout import (  # noqa: E402
    DATA_ROOT,
    STUDENT_DIR,
    _paths_for,
    in_scope_gate_inputs,
    split_pred,
)

from bodydonor.holdout import case_ids_hash, evaluate_gate, load_holdout  # noqa: E402

EVAL_ROOT = DATA_ROOT / "e1c_gate_eval"
RESULTS = {"w": DATA_ROOT / "nnUNet_results_e1c/w", "u": DATA_ROOT / "nnUNet_results_e1c/u"}
TRAINERS = {"w": "nnUNetTrainer_BDWeighted", "u": "nnUNetTrainer_BDIdentity"}
CKPT_FILE = {"final": "checkpoint_final.pth", "best": "checkpoint_best.pth"}
FROZEN_CFG = PROJECT_ROOT / "config/e1c_frozen_config.yaml"
AMOS_META = DATA_ROOT / "amos22_meta/labeled_data_meta_0000_0599.csv"
REGRESSION_LINE = 0.8014  # 冻结配置 acceptance.regression_line（下方从 yaml 读出核对）
OUT_CELLS = PROJECT_ROOT / "eval/e1c_gate_eval_per_cell.json"
OUT_SUMMARY = PROJECT_ROOT / "eval/e1c_gate_eval_summary.json"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def checkpoint_path(arm: str, ckpt: str) -> Path:
    return (
        RESULTS[arm]
        / "Dataset501_BodyDonorDistill"
        / f"{TRAINERS[arm]}__nnUNetPlans__3d_lowres/fold_0"
        / CKPT_FILE[ckpt]
    )


def arm_dir(arm: str, kind: str, ckpt: str) -> Path:
    return EVAL_ROOT / arm / f"{kind}_{ckpt}"


def dataset_labels() -> dict[int, str]:
    dj = json.loads(
        (DATA_ROOT / "nnUNet_raw/Dataset501_BodyDonorDistill/dataset.json").read_text(
            encoding="utf-8"
        )
    )
    return {int(v): k for k, v in dj["labels"].items() if k != "background"}


def model_input(case_id: str) -> Path:
    """nnU-Net 实际读的图：s0209 等 ITK 不可读例用既有 orthofix 副本（student_predict 同规则，
    split_pred 也以该副本 affine 为基准）；其余原图。"""
    fixed = STUDENT_DIR / "_orthofix" / f"{case_id}.nii.gz"
    return fixed if fixed.exists() else _paths_for(case_id)["image"]


# ---------------------------------------------------------------- predict
def cmd_predict(args: argparse.Namespace) -> int:
    from scripts.run_nnunet_stage2b import NNUNET_BIN, NNUNET_ENV

    from bodydonor.gpu_lock import acquire

    arm, ckpt = args.arm, args.checkpoint
    ck = checkpoint_path(arm, ckpt)
    inp, pred = arm_dir(arm, "input", ckpt), arm_dir(arm, "pred", ckpt)
    if pred.exists() and any(pred.iterdir()):
        raise SystemExit(f"预测目录非空，拒绝覆盖/复用：{pred}")
    entries = load_holdout()
    inp.mkdir(parents=True, exist_ok=True)
    for stale in inp.glob("*"):
        stale.unlink()
    inputs = {}
    for e in entries:
        src = model_input(e.case_id).resolve()
        (inp / f"{e.case_id}_0000.nii.gz").symlink_to(src)
        inputs[e.case_id] = str(src)
    pred.mkdir(parents=True, exist_ok=True)
    env_extra = dict(NNUNET_ENV)
    env_extra.update(
        {
            "nnUNet_results": str(RESULTS[arm]),
            # 外部 trainer 发现（与训练同：scripts/ → 递归 scripts/nnunet_trainers/）
            "nnUNet_extTrainer": str(PROJECT_ROOT / "scripts"),
            "PYTHONPATH": f"{PROJECT_ROOT / 'src'}{os.pathsep}{PROJECT_ROOT / 'scripts'}",
        }
    )
    env = os.environ.copy()
    env.update(env_extra)
    env["PATH"] = str(NNUNET_BIN) + os.pathsep + env.get("PATH", "")
    cmd = [
        str(NNUNET_BIN / "nnUNetv2_predict"),
        "-i",
        str(inp),
        "-o",
        str(pred),
        "-d",
        "501",
        "-c",
        "3d_lowres",
        "-f",
        "0",
        "-tr",
        TRAINERS[arm],
        "-chk",
        CKPT_FILE[ckpt],
        "-npp",
        "1",
        "-nps",
        "1",
        "-device",
        "cuda",
        "--disable_progress_bar",
    ]
    ck_sha = sha256(ck)
    print(f"[e1c-gate] {arm}/{ckpt} checkpoint {ck} sha256={ck_sha}", flush=True)
    lock = acquire(
        DATA_ROOT / ".gpu.lock",
        reason="batch",
        task="student",
        job_id=f"e1c-gate-eval-{arm}-{ckpt}",
        wait=30,
    )
    if lock is None:
        raise SystemExit("GPU 锁被占，中止")
    t_start = time.time()
    try:
        print("[e1c-gate] " + " ".join(cmd), flush=True)
        rc = subprocess.run(cmd, env=env).returncode
    finally:
        lock.release()
    t_end = time.time()
    files = sorted(pred.glob("*.nii.gz"))
    rec = {
        "arm": arm,
        "checkpoint": ckpt,
        "checkpoint_path": str(ck),
        "checkpoint_sha256": ck_sha,
        "checkpoint_sha256_after": sha256(ck),
        "cmd": cmd,
        "env": env_extra,
        "exit_code": rc,
        "t_start": t_start,
        "t_end": t_end,
        "inputs": inputs,
        "pred_dir": str(pred),
        "n_pred": len(files),
        "pred_mtimes": {f.name: f.stat().st_mtime for f in files},
    }
    (EVAL_ROOT / arm / f"predict_{ckpt}.json").write_text(
        json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"[e1c-gate] exit={rc} n_pred={len(files)} elapsed={t_end - t_start:.0f}s", flush=True)
    return 0 if rc == 0 and len(files) == len(entries) else 1


# ---------------------------------------------------------------- aggregation
def dice_from_counts(g: int, p: int, i: int) -> float | None:
    """2I/(G+P)；双空 None（由规则决定怎么记）。"""
    return None if g + p == 0 else 2.0 * i / (g + p)


def v2_rule(cells: list[dict], classes: list[str]) -> dict:
    """协议 v2 empty_empty_eq_1：全部格子计分（双空 1.0，单边空 0.0），逐类均值 → 等权平均。"""
    per_class = {}
    for c in classes:
        vals = [
            dice_from_counts(r["gt_voxels"], r["pred_voxels"], r["intersection_voxels"])
            for r in cells
            if r["class_name"] == c
        ]
        vals = [1.0 if v is None else v for v in vals]
        per_class[c] = sum(vals) / len(vals)
    return {
        "mean_dice": sum(per_class.values()) / len(per_class),
        "per_class_dice": per_class,
        "n_per_class": {c: len(cells) // len(classes) for c in classes},
    }


def gt_present_rule(cells: list[dict], classes: list[str]) -> dict:
    """主口径的独立复算（仅交叉核对用）：GT 出现的格子计分，逐类均值 → 等权平均。"""
    per_class, n = {}, {}
    for c in classes:
        vals = [
            dice_from_counts(r["gt_voxels"], r["pred_voxels"], r["intersection_voxels"])
            for r in cells
            if r["class_name"] == c and r["gt_voxels"] > 0
        ]
        if vals:
            per_class[c], n[c] = sum(vals) / len(vals), len(vals)
    return {
        "mean_dice": sum(per_class.values()) / len(per_class),
        "per_class_dice": per_class,
        "n_per_class": n,
    }


def stats(xs: list[float]) -> dict:
    a = np.asarray(xs, dtype=float)
    return {
        "n": len(xs),
        "mean": float(a.mean()),
        "median": float(np.median(a)),
        "p10": float(np.percentile(a, 10)),
        "p25": float(np.percentile(a, 25)),
        "min": float(a.min()),
        "max": float(a.max()),
    }


# ---------------------------------------------------------------- score
def score_arm(
    arm: str,
    ckpt: str,
    entries,
    labels: dict[int, str],
    pred_dir: Path | None = None,
    split_root: Path | None = None,
) -> dict:
    """pred_dir/split_root 缺省 = 本模块隔离目录；种子对评估传各自隔离目录。"""
    import nibabel as nib

    std_values = _standard_values()
    amos_name_to_value = {name: val for val, name in AMOS_LABEL_MAP.items()}
    student_classes = set(labels.values())
    pred_dir = pred_dir or arm_dir(arm, "pred", ckpt)
    split_root = split_root or arm_dir(arm, "split", ckpt)

    dice_sum_by_class: dict[str, float] = {}
    case_count_by_class: dict[str, int] = {}
    zero_by_class: dict[str, int] = {}
    zero_dice_cases: dict[str, list[str]] = {}
    cells: list[dict] = []
    gt_classes_per_case: dict[str, list[str]] = {}
    per_case_mean: dict[str, float] = {}
    for e in entries:
        case_id = e.case_id
        p = _paths_for(case_id)
        image_path, gt_path = p["image"], p["gt"]
        pred_path = pred_dir / f"{case_id}.nii.gz"
        split_dir = split_pred(pred_path, image_path, case_id, labels, out_dir=split_root / case_id)
        gt_arr = np.asarray(nib.load(str(gt_path)).dataobj)
        if case_id.startswith("amos_"):
            name_to_value = amos_name_to_value
            value_to_name = dict(AMOS_LABEL_MAP)
        else:
            name_to_value = std_values
            value_to_name = {v: k for k, v in std_values.items()}
        gt_classes = {
            value_to_name[int(v)] for v in np.unique(gt_arr) if v != 0 and int(v) in value_to_name
        }
        # ↓ evaluate_student_holdout.main 同款累加（逐行同义）
        _mean, per_class = dice_one_case(split_dir, gt_arr, image_path, name_to_value)
        for cls in gt_classes:
            dice_sum_by_class[cls] = dice_sum_by_class.get(cls, 0.0) + per_class.get(cls, 0.0)
            case_count_by_class[cls] = case_count_by_class.get(cls, 0) + 1
            if per_class.get(cls, 0.0) == 0.0:
                zero_by_class[cls] = zero_by_class.get(cls, 0) + 1
                zero_dice_cases.setdefault(cls, []).append(case_id)
        # ↑
        in_scope = sorted(gt_classes & student_classes)
        gt_classes_per_case[case_id] = in_scope
        per_case_mean[case_id] = sum(per_class.get(c, 0.0) for c in in_scope) / len(in_scope)
        pred_arr = np.asarray(nib.load(str(pred_path)).dataobj)
        for val, cls in sorted(labels.items()):
            g = gt_arr == name_to_value[cls]
            pm = pred_arr == val
            cells.append(
                {
                    "arm": arm,
                    "checkpoint": ckpt,
                    "case_id": case_id,
                    "class_name": cls,
                    "gt_voxels": int(g.sum()),
                    "pred_voxels": int(pm.sum()),
                    "intersection_voxels": int((g & pm).sum()),
                }
            )
        print(
            f"[score] {arm}/{ckpt} {case_id} per-case(GT in-scope)={per_case_mean[case_id]:.4f}",
            flush=True,
        )

    whole_missed = sorted(
        cls
        for cls, cnt in zero_by_class.items()
        if cnt > 0 and cnt == case_count_by_class.get(cls, 0)
    )
    in_dice, in_cc, in_wm = in_scope_gate_inputs(
        dice_sum_by_class, case_count_by_class, whole_missed, student_classes
    )
    gate = evaluate_gate(in_dice, in_cc, n_cases=len(entries), whole_class_missed=in_wm)

    # 交叉核对：原始计数独立复算 == 现有函数链（防 dice_one_case 与计数口径漂移）
    classes = [labels[k] for k in sorted(labels)]
    recomputed = gt_present_rule(cells, classes)
    assert abs(recomputed["mean_dice"] - gate.mean_dice) < 1e-9, (recomputed, gate.mean_dice)
    for c, d in gate.per_class_dice.items():
        assert abs(recomputed["per_class_dice"][c] - d) < 1e-9, c
    return {
        "gate": gate,
        "cells": cells,
        "gt_classes_per_case": gt_classes_per_case,
        "per_case_mean": per_case_mean,
        "zero_dice_cases": zero_dice_cases,
    }


def male_amos_cases(entries) -> list[str]:
    with open(AMOS_META, encoding="utf-8") as f:
        sex = {int(r["amos_id"]): r["Patient's Sex"].strip() for r in csv.DictReader(f)}
    return [
        e.case_id
        for e in entries
        if e.case_id.startswith("amos_") and sex.get(int(e.case_id[5:])) == "M"
    ]


def cmd_score(args: argparse.Namespace) -> int:
    import yaml

    ckpt = args.checkpoint
    frozen_before = sha256(FROZEN_CFG)
    cfg = yaml.safe_load(FROZEN_CFG.read_text(encoding="utf-8"))
    reg = cfg["acceptance"]["regression_line"]
    assert reg["threshold"] == REGRESSION_LINE, reg
    entries = load_holdout()
    case_ids = [e.case_id for e in entries]
    labels = dataset_labels()
    classes = [labels[k] for k in sorted(labels)]
    preds = {}
    for arm in ("w", "u"):
        rec = json.loads((EVAL_ROOT / arm / f"predict_{ckpt}.json").read_text(encoding="utf-8"))
        assert rec["exit_code"] == 0 and rec["n_pred"] == len(entries), rec["n_pred"]
        files = sorted(arm_dir(arm, "pred", ckpt).glob("*.nii.gz"))
        assert [f.name for f in files] == sorted(f"{c}.nii.gz" for c in case_ids)
        mt = [f.stat().st_mtime for f in files]
        assert rec["t_start"] <= min(mt) and max(mt) <= rec["t_end"], "预测 mtime 不在运行窗口"
        assert rec["checkpoint_sha256"] == sha256(checkpoint_path(arm, ckpt))
        rec["pred_mtime_min"], rec["pred_mtime_max"] = min(mt), max(mt)
        preds[arm] = rec
    res = {arm: score_arm(arm, ckpt, entries, labels) for arm in ("w", "u")}
    gw, gu = res["w"]["gate"], res["u"]["gate"]

    per_class_table = [
        {
            "class_name": c,
            "support": gw.per_class_cases.get(c, 0),
            "w": gw.per_class_dice.get(c),
            "u": gu.per_class_dice.get(c),
            "w_minus_u": gw.per_class_dice[c] - gu.per_class_dice[c],
        }
        for c in classes
        if c in gw.per_class_dice
    ]
    floor = {
        arm: [
            {"class_name": c, "dice": d, "support": res[arm]["gate"].per_class_cases[c]}
            for c, d in sorted(res[arm]["gate"].per_class_dice.items())
            if res[arm]["gate"].per_class_cases[c] >= 10 and d < 0.5
        ]
        for arm in ("w", "u")
    }

    cells_all = res["w"]["cells"] + res["u"]["cells"]
    v2 = {arm: v2_rule(res[arm]["cells"], classes) for arm in ("w", "u")}
    males = male_amos_cases(entries)
    gt15 = res["w"]["gt_classes_per_case"]
    male_prostate = [c for c in males if "prostate" in gt15[c]]
    ts_prostate = [c for c in case_ids if not c.startswith("amos_") and "prostate" in gt15[c]]

    def prostate_subset(arm: str, subset: list[str]) -> dict:
        per = {}
        for r in res[arm]["cells"]:
            if r["class_name"] == "prostate" and r["case_id"] in subset:
                per[r["case_id"]] = dice_from_counts(
                    r["gt_voxels"], r["pred_voxels"], r["intersection_voxels"]
                )
        return {"mean": sum(per.values()) / len(per), "n": len(per), "per_case": per}

    def gate_dict(g) -> dict:
        return {
            "mean_dice": g.mean_dice,
            "passed_abs_gate": g.passed,
            "failures": g.failures,
            "whole_class_missed": g.whole_class_missed,
            "per_class_dice": g.per_class_dice,
            "per_class_cases": g.per_class_cases,
        }

    frozen_after = sha256(FROZEN_CFG)
    summary = {
        "checkpoint": ckpt,
        "secondary": ckpt != "final",
        "primary": {
            "rule": (
                "现行门禁规则：只计 GT 出现的 (case,class)；GT 有预测空=0；GT 无整格排除；"
                "逐类均值（分母=该类 GT 出现例数）→ 15 类等权；label 15 = prostate/uterus 合并"
            ),
            "code_chain": (
                "split_pred → dice_one_case → evaluate_student_holdout.main 同款 "
                "gt_classes 累加 → in_scope_gate_inputs → evaluate_gate"
            ),
            "w": gate_dict(gw),
            "u": gate_dict(gu),
            "w_minus_u": gw.mean_dice - gu.mean_dice,
            "per_class": per_class_table,
            "floor_violations_support_ge10_below_0_5": floor,
            "zero_dice_cases_by_class_in_scope": {
                a: {k: v for k, v in res[a]["zero_dice_cases"].items() if k in classes}
                for a in ("w", "u")
            },
            "regression_line": {
                "source": "config/e1c_frozen_config.yaml acceptance.regression_line",
                "spec": reg,
                "w_mean": gw.mean_dice,
                "w_passes": gw.mean_dice >= REGRESSION_LINE,
                "baseline_note": (
                    "0.8014 = S0 学生，同 CT 门禁 30 例、同代码同规则；M7-S2 已标「样本内开发指标」"
                ),
            },
            "per_case_mean": {
                "definition": (
                    "该例 GT 中出现的 in-scope 类 Dice 均值（GT 缺席类不计）；"
                    "不是 dice_one_case 返回的 per-case mean（后者含 GT 缺席的假阳性类）"
                ),
                "w": res["w"]["per_case_mean"],
                "u": res["u"]["per_case_mean"],
                "w_stats": stats(list(res["w"]["per_case_mean"].values())),
                "u_stats": stats(list(res["u"]["per_case_mean"].values())),
            },
        },
        "secondary_v2_empty_empty_eq_1": {
            "rule": "450 格全计分：双空=1.0、单边空=0.0；逐类均值分母 30 → 15 类等权",
            "w": v2["w"],
            "u": v2["u"],
            "w_minus_u": v2["w"]["mean_dice"] - v2["u"]["mean_dice"],
            "per_class_w_minus_u": {
                c: v2["w"]["per_class_dice"][c] - v2["u"]["per_class_dice"][c] for c in classes
            },
        },
        "secondary_prostate_male": {
            "definition": (
                "AMOS 门禁例中 Patient's Sex=M 且 GT label 15 存在；prostate Dice 逐例均值"
            ),
            "cases": male_prostate,
            "w": prostate_subset("w", male_prostate),
            "u": prostate_subset("u", male_prostate),
            "ts_public_prostate_sex_unknown": {
                "cases": ts_prostate,
                "note": "性别未知，不并入男性子集",
                "w": prostate_subset("w", ts_prostate),
                "u": prostate_subset("u", ts_prostate),
            },
        },
        "reference_correction": (
            "0.7616 是 AMOS MRI 教师（TS total_mr）门禁，不同集/模型/类表；"
            "按 D9 不能验收 CT 学生，不作对照"
        ),
        "provenance": {
            "predict": preds,
            "holdout": {
                "path": "eval/holdout.txt",
                "sha256": sha256(PROJECT_ROOT / "eval/holdout.txt"),
                "n": len(case_ids),
                "case_ids_hash": case_ids_hash(case_ids),
            },
            "gt_paths": {c: str(_paths_for(c)["gt"]) for c in case_ids},
            "frozen_config_sha256_before": frozen_before,
            "frozen_config_sha256_after": frozen_after,
            "amos_meta": str(AMOS_META),
            "gt_classes_per_case_in_scope": gt15,
        },
    }
    suffix = "" if ckpt == "final" else f"_{ckpt}"
    cells_out = OUT_CELLS.with_name(OUT_CELLS.stem + suffix + ".json")
    sum_out = OUT_SUMMARY.with_name(OUT_SUMMARY.stem + suffix + ".json")
    cells_out.write_text(
        json.dumps(
            {
                "checkpoint": ckpt,
                "classes": classes,
                "gt_classes_per_case_in_scope": gt15,
                "cells": cells_all,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    sum_out.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(
        f"W={gw.mean_dice:.4f} U={gu.mean_dice:.4f} W-U={gw.mean_dice - gu.mean_dice:+.4f} "
        f"v2 W-U={summary['secondary_v2_empty_empty_eq_1']['w_minus_u']:+.4f}"
    )
    print(f"-> {cells_out}\n-> {sum_out}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("predict")
    p.add_argument("--arm", choices=["w", "u"], required=True)
    p.add_argument("--checkpoint", choices=["final", "best"], default="final")
    s = sub.add_parser("score")
    s.add_argument("--checkpoint", choices=["final", "best"], default="final")
    args = ap.parse_args()
    return cmd_predict(args) if args.cmd == "predict" else cmd_score(args)


if __name__ == "__main__":
    sys.exit(main())
