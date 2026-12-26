#!/usr/bin/env python3
"""M7-e1c 扩评估集（AMOS22 CT 新队列 218 例）W/U 只推理 + 计分 + 分析。

口径唯一依据：M7-E1C-EXPANDED-EVAL-FROZEN.md（sha256 见 FROZEN_DOC_SHA256，开工即核对）。

    PYTHONPATH=src:. ~/work/BodyDonor/.venv/bin/python eval/e1c_expanded_eval.py predict --arm w
    PYTHONPATH=src:. ~/work/BodyDonor/.venv/bin/python eval/e1c_expanded_eval.py predict --arm u
    PYTHONPATH=src:. ~/work/BodyDonor/.venv/bin/python eval/e1c_expanded_eval.py score

隔离：~/data/BodyDonor/e1c_expanded_eval/{input,pred/<arm>,split/<arm>,retry/<arm>}；
预测目录非空即拒绝。主口径代码链与 eval/e1c_gate_eval.py 同（split_pred → dice_one_case →
gt_classes 累加 → in_scope_gate_inputs → evaluate_gate，原始计数独立复算交叉核对）；
统计复用 eval/e1c_stats_recheck.py（aggregate / per_case / paired_stats /
class_equal_bootstrap / fp_analysis，同参数 B=20000 种子 20261216）。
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

DATA_ROOT = Path.home() / "data/BodyDonor"
EX_ROOT = DATA_ROOT / "e1c_expanded_eval"
FROZEN_DOC = PROJECT_ROOT / "M7-E1C-EXPANDED-EVAL-FROZEN.md"
FROZEN_DOC_SHA256 = "e67db8f53120ea6418f6dff6b48ecdbae12b0e4f89950d58b47c954403e097ba"
INVENTORY = PROJECT_ROOT / "eval/e1c_expand_inventory.json"
INVENTORY_SHA256 = "b6fdf85516d81cf064d5786f6d6fc0a0f9fa8f2074a261672af4cc2c761d30e5"
CASE_LIST_SHA256 = "445ffb02721ea35bc7601e4d8c0f507678ba55ef5344d927b704ffda67f5af77"
INTEGRITY = PROJECT_ROOT / "eval/e1c_expanded_integrity.json"
FROZEN_CFG = PROJECT_ROOT / "config/e1c_frozen_config.yaml"
AMOS_META = DATA_ROOT / "amos22_meta/labeled_data_meta_0000_0599.csv"
CKPT_SHA256 = {
    "w": "0ad36f65e7d1b1ddb5fe0c61ad213b184fca959a1a9a60bcba0fe736ec6083eb",
    "u": "2705338a20c6e7e9dca3049ce21462734ebdfab6a2e436f50fab0813f8457e3f",
}
MAX_EXCLUDED = 10  # 冻结 §8：剔除 >5%（>10 例）暂停
OUT_CELLS = PROJECT_ROOT / "eval/e1c_expanded_per_cell.json"
OUT_SUMMARY = PROJECT_ROOT / "eval/e1c_expanded_summary.json"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def log(msg: str) -> None:
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def case_ids() -> list[str]:
    """冻结 §1 名单（顺序 = clean_case_ids），文件哈希与名单哈希双核对。"""
    assert sha256(INVENTORY) == INVENTORY_SHA256, "盘点 JSON sha256 与冻结 §1 不符"
    ids = json.loads(INVENTORY.read_text(encoding="utf-8"))["clean_case_ids"]
    assert hashlib.sha256("\n".join(sorted(ids)).encode()).hexdigest() == CASE_LIST_SHA256
    assert len(ids) == len(set(ids)) == 218
    return ids


def check_frozen_doc() -> str:
    h = sha256(FROZEN_DOC)
    if h != FROZEN_DOC_SHA256:
        raise SystemExit(f"冻结文档 sha256 不符：{h}")
    return h


def checkpoint_path(arm: str) -> Path:
    from eval.e1c_gate_eval import checkpoint_path as gate_ckpt

    return gate_ckpt(arm, "final")


def check_ckpt(arm: str) -> str:
    h = sha256(checkpoint_path(arm))
    if h != CKPT_SHA256[arm]:
        raise SystemExit(
            f"{arm} checkpoint sha256 变化：{h} != {CKPT_SHA256[arm]}（冻结 §8 立即停止）"
        )
    return h


def image_path(c: str) -> Path:
    return EX_ROOT / "images" / f"{c}.nii.gz"


def label_path(c: str) -> Path:
    return EX_ROOT / "labels" / f"{c}.nii.gz"


def pred_dir(arm: str) -> Path:
    return EX_ROOT / "pred" / arm


def missing_cases(pdir: Path, ids: list[str]) -> list[str]:
    return [c for c in ids if not (pdir / f"{c}.nii.gz").is_file()]


def excluded_union(recs: dict[str, dict]) -> list[str]:
    """冻结 §8：任一臂重试后仍失败 → 两臂同剔。"""
    return sorted(set().union(*(set(r["excluded"]) for r in recs.values())))


# ---------------------------------------------------------------- predict
def build_input_dir(ids: list[str]) -> Path:
    """nnU-Net 通道命名输入：amos_XXXX_0000.nii.gz → images/amos_XXXX.nii.gz 绝对软链。
    已存在则逐个核对软链目标，不一致拒绝。"""
    inp = EX_ROOT / "input"
    inp.mkdir(parents=True, exist_ok=True)
    want = {f"{c}_0000.nii.gz": image_path(c).resolve() for c in ids}
    have = {p.name for p in inp.iterdir()}
    extra = have - set(want)
    if extra:
        raise SystemExit(f"输入目录有名单外文件：{sorted(extra)[:5]}")
    for name, src in want.items():
        p = inp / name
        if p.is_symlink():
            if p.resolve() != src:
                raise SystemExit(f"输入软链目标不符：{p}")
        else:
            p.symlink_to(src)
    return inp


def predict_cmd(arm: str, inp: Path, out: Path) -> list[str]:
    from eval.e1c_gate_eval import TRAINERS
    from scripts.run_nnunet_stage2b import NNUNET_BIN

    return [
        str(NNUNET_BIN / "nnUNetv2_predict"),
        "-i", str(inp), "-o", str(out),
        "-d", "501", "-c", "3d_lowres", "-f", "0",
        "-tr", TRAINERS[arm], "-chk", "checkpoint_final.pth",
        "-npp", "1", "-nps", "1", "-device", "cuda", "--disable_progress_bar",
    ]  # fmt: skip


def predict_env(arm: str) -> tuple[dict, dict]:
    from eval.e1c_gate_eval import RESULTS
    from scripts.run_nnunet_stage2b import NNUNET_BIN, NNUNET_ENV

    extra = dict(NNUNET_ENV)
    extra.update(
        {
            "nnUNet_results": str(RESULTS[arm]),
            "nnUNet_extTrainer": str(PROJECT_ROOT / "scripts"),
            "PYTHONPATH": f"{PROJECT_ROOT / 'src'}{os.pathsep}{PROJECT_ROOT / 'scripts'}",
        }
    )
    env = os.environ.copy()
    env.update(extra)
    env["PATH"] = str(NNUNET_BIN) + os.pathsep + env.get("PATH", "")
    return env, extra


def cmd_predict(args: argparse.Namespace) -> int:
    from bodydonor.gpu_lock import acquire

    arm = args.arm
    doc_sha = check_frozen_doc()
    ids = case_ids()
    pdir = pred_dir(arm)
    if pdir.exists() and any(pdir.iterdir()):
        raise SystemExit(f"预测目录非空，拒绝覆盖/复用：{pdir}")
    ck_before = check_ckpt(arm)
    inp = build_input_dir(ids)
    pdir.mkdir(parents=True, exist_ok=True)
    env, env_extra = predict_env(arm)
    lock = acquire(
        DATA_ROOT / ".gpu.lock",
        reason="batch",
        task="student",
        job_id=f"e1c-expanded-eval-{arm}",
        wait=args.lock_wait,
    )
    runs = []
    t_start = time.time()
    try:
        cmd = predict_cmd(arm, inp, pdir)
        log(f"{arm} main run: {' '.join(cmd)}")
        t0 = time.time()
        rc = subprocess.run(cmd, env=env).returncode
        runs.append({"kind": "main", "cmd": cmd, "exit_code": rc, "t0": t0, "t1": time.time()})
        log(f"{arm} main exit={rc} elapsed={time.time() - t0:.0f}s")
        # 冻结 §8：单例失败重试 1 次（单例输入目录，同一预测目录，只写缺失例）
        for c in missing_cases(pdir, ids):
            rdir = EX_ROOT / "retry" / arm / c
            rdir.mkdir(parents=True, exist_ok=True)
            link = rdir / f"{c}_0000.nii.gz"
            if not link.is_symlink():
                link.symlink_to(image_path(c).resolve())
            cmd = predict_cmd(arm, rdir, pdir)
            log(f"{arm} retry {c}")
            t0 = time.time()
            rc_r = subprocess.run(cmd, env=env).returncode
            runs.append(
                {
                    "kind": "retry",
                    "case": c,
                    "cmd": cmd,
                    "exit_code": rc_r,
                    "t0": t0,
                    "t1": time.time(),
                }
            )
    finally:
        lock.release()
    t_end = time.time()
    ck_after = check_ckpt(arm)
    excluded = missing_cases(pdir, ids)
    files = sorted(pdir.glob("*.nii.gz"))
    rec = {
        "arm": arm,
        "frozen_doc_sha256": doc_sha,
        "checkpoint_path": str(checkpoint_path(arm)),
        "checkpoint_sha256_before": ck_before,
        "checkpoint_sha256_after": ck_after,
        "env": env_extra,
        "runs": runs,
        "t_start": t_start,
        "t_end": t_end,
        "t_start_iso": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(t_start)),
        "t_end_iso": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(t_end)),
        "input_dir": str(inp),
        "input_method": "symlink（绝对路径）images/<case>.nii.gz ← input/<case>_0000.nii.gz",
        "pred_dir": str(pdir),
        "n_pred": len(files),
        "excluded": excluded,
        "pred_mtimes": {f.name: f.stat().st_mtime for f in files},
    }
    (EX_ROOT / f"predict_{arm}.json").write_text(
        json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    log(f"{arm} done n_pred={len(files)} excluded={excluded}")
    if len(excluded) > MAX_EXCLUDED:
        raise SystemExit(f"剔除 {len(excluded)} > {MAX_EXCLUDED}，冻结 §8 暂停")
    return 0


# ---------------------------------------------------------------- score
def score_arm(
    arm: str,
    ids: list[str],
    labels: dict[int, str],
    pdir: Path | None = None,
    split_root: Path | None = None,
) -> dict:
    """e1c_gate_eval.score_arm 同代码链，路径换为扩集目录（AMOS 编码，无 orthofix）。
    pdir/split_root 缺省 = 本模块隔离目录；种子对评估传各自隔离目录。"""
    pdir = pdir or pred_dir(arm)
    split_root = split_root or EX_ROOT / "split" / arm
    import nibabel as nib
    from eval.e1c_gate_eval import gt_present_rule
    from eval.evaluate_holdout import AMOS_LABEL_MAP, dice_one_case
    from eval.evaluate_student_holdout import in_scope_gate_inputs, split_pred

    from bodydonor.holdout import evaluate_gate

    name_to_value = {name: val for val, name in AMOS_LABEL_MAP.items()}
    value_to_name = dict(AMOS_LABEL_MAP)
    student_classes = set(labels.values())
    dice_sum: dict[str, float] = {}
    count: dict[str, int] = {}
    zero: dict[str, int] = {}
    cells, voxel_ml = [], {}
    for c in ids:
        pp = pdir / f"{c}.nii.gz"
        sdir = split_pred(pp, image_path(c), c, labels, out_dir=split_root / c)
        gt_img, pr_img = nib.load(str(label_path(c))), nib.load(str(pp))
        assert gt_img.shape == pr_img.shape, c
        zg = np.asarray(gt_img.header.get_zooms()[:3], dtype=float)
        assert np.allclose(zg, pr_img.header.get_zooms()[:3], atol=1e-4), c
        voxel_ml[c] = float(np.prod(zg)) / 1000.0
        gt_arr = np.asarray(gt_img.dataobj)
        gt_classes = {value_to_name[int(v)] for v in np.unique(gt_arr) if v != 0}
        _m, per_class = dice_one_case(sdir, gt_arr, image_path(c), name_to_value)
        for cls in gt_classes:  # evaluate_student_holdout.main 同款累加
            dice_sum[cls] = dice_sum.get(cls, 0.0) + per_class.get(cls, 0.0)
            count[cls] = count.get(cls, 0) + 1
            if per_class.get(cls, 0.0) == 0.0:
                zero[cls] = zero.get(cls, 0) + 1
        pred_arr = np.asarray(pr_img.dataobj)
        for val, cls in sorted(labels.items()):
            g, pm = gt_arr == name_to_value[cls], pred_arr == val
            cells.append(
                {
                    "arm": arm,
                    "checkpoint": "final",
                    "case_id": c,
                    "class_name": cls,
                    "gt_voxels": int(g.sum()),
                    "pred_voxels": int(pm.sum()),
                    "intersection_voxels": int((g & pm).sum()),
                }
            )
        log(f"score {arm} {c}")
    whole_missed = sorted(k for k, n in zero.items() if n == count.get(k, 0))
    in_dice, in_cc, in_wm = in_scope_gate_inputs(dice_sum, count, whole_missed, student_classes)
    gate = evaluate_gate(in_dice, in_cc, n_cases=len(ids), whole_class_missed=in_wm)
    classes = [labels[k] for k in sorted(labels)]
    re = gt_present_rule(cells, classes)
    assert abs(re["mean_dice"] - gate.mean_dice) < 1e-9, (re["mean_dice"], gate.mean_dice)
    for k, d in gate.per_class_dice.items():
        assert abs(re["per_class_dice"][k] - d) < 1e-9, k
    return {"gate": gate, "cells": cells, "voxel_ml": voxel_ml}


def build_cd(cells: list[dict], classes: list[str]) -> dict:
    """e1c_stats_recheck 的 cd 结构：(arm, case, class) → cell；两臂 GT 逐格一致。"""
    t = {}
    for r in cells:
        key = (r["arm"], r["case_id"], r["class_name"])
        assert key not in t, key
        t[key] = r
    cases = sorted({k[1] for k in t})
    for c in cases:
        for k in classes:
            assert t[("w", c, k)]["gt_voxels"] == t[("u", c, k)]["gt_voxels"], (c, k)
    return {"classes": classes, "cases": cases, "t": t}


def meta_rows(ids: list[str]) -> dict[str, dict]:
    with open(AMOS_META, encoding="utf-8") as f:
        rows = {f"amos_{int(r['amos_id']):04d}": r for r in csv.DictReader(f)}
    integ = {r["case_id"]: r for r in json.loads(INTEGRITY.read_text(encoding="utf-8"))["cases"]}
    out = {
        c: {
            "source": integ[c]["split"],  # zip 成员路径 labelsTr/labelsVa（冻结 §1）
            "site": rows[c]["Site"].strip(),
            "manufacturer": rows[c]["Manufacturer"].strip(),
            "sex": rows[c]["Patient's Sex"].strip(),
        }
        for c in ids
    }
    for c, m in out.items():  # 元数据 CSV 与冻结时完整性记录逐例一致
        assert (m["site"], m["manufacturer"], m["sex"]) == (
            integ[c]["site"],
            integ[c]["manufacturer"],
            integ[c]["sex"],
        ), c
    return out


def subset_stats(cd: dict, cases: list[str], pw: dict, pu: dict) -> dict:
    from eval.e1c_stats_recheck import aggregate, paired_stats

    w, u = aggregate(cd, "w", "primary", cases), aggregate(cd, "u", "primary", cases)
    d = np.array([pw[c] - pu[c] for c in cases])
    return {
        "n": len(cases),
        "w": w["mean"],
        "u": u["mean"],
        "w_minus_u": w["mean"] - u["mean"],
        "n_classes_scored": len(w["per_class"]),
        "paired_per_case": paired_stats(d, with_tests=False) if len(cases) > 1 else None,
    }


def judge(ci_main: list[float], ci_paired: list[float]) -> str:
    """冻结 §9：两区间下限均 >0 支持收益；上限均 <0 提示损害；其余证据不足。"""
    if ci_main[0] > 0 and ci_paired[0] > 0:
        return "支持加权收益"
    if ci_main[1] < 0 and ci_paired[1] < 0:
        return "提示加权损害"
    return "证据不足（收益未证实）"


def label15_subset(cd: dict, cases: list[str], ml: dict) -> dict:
    """label 15 在子集上：GT 出现例的逐例 Dice 均值 + GT 缺席例的假阳性。"""
    from eval.e1c_stats_recheck import dice

    pos = [c for c in cases if cd["t"][("w", c, "prostate")]["gt_voxels"] > 0]
    absent = [c for c in cases if c not in pos]
    out = {"n_cases": len(cases), "n_gt_present": len(pos), "gt_absent_cases": absent}
    for a in ("w", "u"):
        per = {c: dice(cd["t"][(a, c, "prostate")]) for c in pos}
        fp = {c: cd["t"][(a, c, "prostate")]["pred_voxels"] for c in absent}
        out[a] = {
            "dice_mean_gt_present": sum(per.values()) / len(per) if per else None,
            "dice_per_case": per,
            "fp_cases": sum(1 for v in fp.values() if v > 0),
            "fp_ml_by_case": {c: v * ml[c] for c, v in fp.items()},
        }
    if pos:
        out["w_minus_u_dice"] = out["w"]["dice_mean_gt_present"] - out["u"]["dice_mean_gt_present"]
    return out


def cmd_score(args: argparse.Namespace) -> int:
    from eval.e1c_gate_eval import dataset_labels
    from eval.e1c_stats_recheck import (
        PARAMS,
        aggregate,
        class_equal_bootstrap,
        fp_analysis,
        load_cells,
        paired_stats,
        per_case,
    )

    doc_sha = check_frozen_doc()
    cfg_before = sha256(FROZEN_CFG)
    ids = case_ids()
    recs = {}
    for arm in ("w", "u"):
        rec = json.loads((EX_ROOT / f"predict_{arm}.json").read_text(encoding="utf-8"))
        assert rec["checkpoint_sha256_before"] == rec["checkpoint_sha256_after"] == CKPT_SHA256[arm]
        recs[arm] = rec
    excluded = excluded_union(recs)
    if len(excluded) > MAX_EXCLUDED:
        raise SystemExit(f"剔除 {len(excluded)} > {MAX_EXCLUDED}，冻结 §8 暂停，不出分")
    kept = [c for c in ids if c not in excluded]
    # 预测隔离证据：文件集合 = 名单、mtime 全在本臂运行窗口、两臂同名文件字节不同
    isolation = {}
    for arm in ("w", "u"):
        files = sorted(pred_dir(arm).glob("*.nii.gz"))
        names = {f.name for f in files}
        assert names <= {f"{c}.nii.gz" for c in ids}, "预测目录有名单外文件（污染）"
        assert {f"{c}.nii.gz" for c in kept} <= names
        assert {p.name for p in pred_dir(arm).iterdir()} - names <= {
            "dataset.json",
            "plans.json",
            "predict_from_raw_data_args.json",
        }
        mt = [f.stat().st_mtime for f in files]
        assert recs[arm]["t_start"] <= min(mt) and max(mt) <= recs[arm]["t_end"], "mtime 越窗"
        isolation[arm] = {
            "n_files": len(files),
            "mtime_min": min(mt),
            "mtime_max": max(mt),
            "run_window": [recs[arm]["t_start"], recs[arm]["t_end"]],
            "other_entries": sorted({p.name for p in pred_dir(arm).iterdir()} - names),
        }
    shas = {a: {c: sha256(pred_dir(a) / f"{c}.nii.gz") for c in kept} for a in ("w", "u")}
    same = [c for c in kept if shas["w"][c] == shas["u"][c]]
    isolation["w_u_same_bytes_cases"] = same
    isolation["w_u_compared"] = len(kept)
    assert recs["w"]["t_end"] <= recs["u"]["t_start"] or recs["u"]["t_end"] <= recs["w"]["t_start"]

    labels = dataset_labels()
    classes = [labels[k] for k in sorted(labels)]
    res = {arm: score_arm(arm, kept, labels) for arm in ("w", "u")}
    ml = res["w"]["voxel_ml"]
    assert ml == res["u"]["voxel_ml"]
    cd = build_cd(res["w"]["cells"] + res["u"]["cells"], classes)
    gw, gu = res["w"]["gate"], res["u"]["gate"]
    # 统计复核模块独立聚合 == 门禁代码链
    agg = {a: aggregate(cd, a, "primary", kept) for a in ("w", "u")}
    for a, g in (("w", gw), ("u", gu)):
        assert abs(agg[a]["mean"] - g.mean_dice) < 1e-9

    pw, pu = per_case(cd, "w"), per_case(cd, "u")
    diff = np.array([pw[c] - pu[c] for c in kept])
    paired = paired_stats(diff)
    boot_main = class_equal_bootstrap(cd, "primary")
    verdict = judge(boot_main["bootstrap_ci95"], paired["bootstrap_ci95"])

    per_class = [
        {
            "class_name": k,
            "support": agg["w"]["n"].get(k, 0),
            "w": agg["w"]["per_class"].get(k),
            "u": agg["u"]["per_class"].get(k),
            "w_minus_u": (agg["w"]["per_class"][k] - agg["u"]["per_class"][k])
            if k in agg["w"]["per_class"]
            else None,
        }
        for k in classes
    ]
    fp = fp_analysis(cd, ml)
    for a in ("w", "u"):
        fp["totals"][a]["fp_ml_total"] = sum(r[a]["fp_ml_total"] for r in fp["per_class"].values())
    fp_judgement = {}
    for k, r in fp["per_class"].items():
        if r["gt_absent_cells"] == 0:
            fp_judgement[k] = "无 GT 缺席格，不可判"
            continue
        dw, du = r["w"]["fp_cases"], r["u"]["fp_cases"]
        vw, vu = r["w"]["fp_ml_total"], r["u"]["fp_ml_total"]
        fp_judgement[k] = (
            f"缺席格 {r['gt_absent_cells']}；假阳性例 W {dw} / U {du}；"
            f"体积 W {vw:.3f} / U {vu:.3f} mL；"
            + (
                "两臂相同"
                if (dw, round(vw, 6)) == (du, round(vu, 6))
                else ("W 较少" if (dw < du or (dw == du and vw < vu)) else "W 较多")
            )
            + ("（缺席格 <10，描述性，不作统计推断）" if r["gt_absent_cells"] < 10 else "")
        )

    meta = meta_rows(kept)
    strata = {}
    for key, vals in (
        ("site", ("center", "people")),
        ("manufacturer", ("Philips", "TOSHIBA", "SIEMENS")),
        ("sex", ("M", "F")),
        ("source", ("Tr", "Va")),
    ):
        strata[key] = {
            v: subset_stats(cd, [c for c in kept if meta[c][key] == v], pw, pu) for v in vals
        }
    v2 = {a: aggregate(cd, a, "v2", kept) for a in ("w", "u")}
    males = [c for c in kept if meta[c]["sex"] == "M"]
    females = [c for c in kept if meta[c]["sex"] == "F"]

    # 附报：旧门禁 30 例 + 新队列合并（门禁既有 per-cell 原始计数，不重推理）
    gate_cd = load_cells("final")
    merged_t = dict(cd["t"])
    for key, r in gate_cd["t"].items():
        assert key not in merged_t
        merged_t[key] = r
    mcd = {
        "classes": classes,
        "cases": sorted(set(cd["cases"]) | set(gate_cd["cases"])),
        "t": merged_t,
    }
    mpw, mpu = per_case(mcd, "w"), per_case(mcd, "u")
    magg = {a: aggregate(mcd, a, "primary", mcd["cases"]) for a in ("w", "u")}
    mboot = class_equal_bootstrap(mcd, "primary")
    mpaired = paired_stats(np.array([mpw[c] - mpu[c] for c in mcd["cases"]]))

    cfg_after = sha256(FROZEN_CFG)
    ck_now = {a: check_ckpt(a) for a in ("w", "u")}
    summary = {
        "frozen_protocol": {"path": FROZEN_DOC.name, "sha256": doc_sha},
        "stats_params": PARAMS,
        "n_listed": len(ids),
        "n_scored": len(kept),
        "excluded": excluded,
        "excluded_by_arm": {a: recs[a]["excluded"] for a in ("w", "u")},
        "stop_conditions": {
            "excluded_gt_10": len(excluded) > MAX_EXCLUDED,
            "checkpoint_hash_changed": False,
            "pred_contamination": False,
            "retries": {
                a: [r["case"] for r in recs[a]["runs"] if r["kind"] == "retry"] for a in "wu"
            },
        },
        "primary": {
            "rule": (
                "只计 GT 出现格；GT 有预测空=0；GT 无整格排除；"
                "逐类均值（分母=该类 GT 出现例数）→ 15 类等权"
            ),
            "code_chain": "split_pred → dice_one_case → gt_classes 累加 → in_scope_gate_inputs → "
            "evaluate_gate；gt_present_rule 与 e1c_stats_recheck.aggregate 双复算 <1e-9",
            "w": gw.mean_dice,
            "u": gu.mean_dice,
            "w_minus_u": gw.mean_dice - gu.mean_dice,
            "bootstrap_w_minus_u": boot_main,
            "per_class": per_class,
            "gate_failures": {"w": gw.failures, "u": gu.failures},
        },
        "paired_per_case": {
            "definition": (
                "逐例值 = 该例 GT 出现的 in-scope 类 Dice 均值（GT 缺席类不计）；配对差 = W − U"
            ),
            **paired,
            "w": pw,
            "u": pu,
        },
        "verdict_frozen_s9": {
            "main_ci95": boot_main["bootstrap_ci95"],
            "paired_ci95": paired["bootstrap_ci95"],
            "reading": verdict,
            "note": "按冻结 §9 机械判读；效果最终裁决留用户",
        },
        "false_positive_gt_absent": {
            "wording": "GT 缺席（人工全类标注下）",
            **fp,
            "per_organ_reading": fp_judgement,
        },
        "label15_tradeoff": {
            "all": label15_subset(cd, kept, ml),
            "male": label15_subset(cd, males, ml),
            "female": label15_subset(cd, females, ml),
        },
        "strata": strata,
        "secondary_v2_empty_empty_eq_1": {
            "w": v2["w"]["mean"],
            "u": v2["u"]["mean"],
            "w_minus_u": v2["w"]["mean"] - v2["u"]["mean"],
            "per_class": {
                k: {"w": v2["w"]["per_class"][k], "u": v2["u"]["per_class"][k]} for k in classes
            },
            "bootstrap_w_minus_u": class_equal_bootstrap(cd, "v2"),
        },
        "secondary_merged_gate30_plus_new": {
            "note": "仅附报：门禁 30 例（e1c_gate_eval_per_cell.json final）+ 新队列合并重算",
            "n": len(mcd["cases"]),
            "w": magg["w"]["mean"],
            "u": magg["u"]["mean"],
            "w_minus_u": magg["w"]["mean"] - magg["u"]["mean"],
            "bootstrap_w_minus_u": mboot,
            "paired_per_case": mpaired,
        },
        "isolation": isolation,
        "provenance": {
            "predict": recs,
            "inventory_sha256": INVENTORY_SHA256,
            "case_list_sha256": CASE_LIST_SHA256,
            "frozen_config_sha256_before": cfg_before,
            "frozen_config_sha256_after": cfg_after,
            "checkpoint_sha256_at_score": ck_now,
            "pred_sha256": shas,
            "amos_meta": str(AMOS_META),
            "meta": meta,
        },
    }
    OUT_CELLS.write_text(
        json.dumps(
            {
                "checkpoint": "final",
                "classes": classes,
                "cases": kept,
                "voxel_ml": ml,
                "spacing_note": "voxel_ml = GT NIfTI zooms 乘积 / 1000（预测 zooms 一致已断言）",
                "cells": cd_cells(cd),
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    OUT_SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    log(
        f"W={gw.mean_dice:.6f} U={gu.mean_dice:.6f} W-U={gw.mean_dice - gu.mean_dice:+.6f} "
        f"main CI={boot_main['bootstrap_ci95']} paired CI={paired['bootstrap_ci95']} -> {verdict}"
    )
    return 0


def cd_cells(cd: dict) -> list[dict]:
    return [cd["t"][(a, c, k)] for a in ("w", "u") for c in cd["cases"] for k in cd["classes"]]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("predict")
    p.add_argument("--arm", choices=["w", "u"], required=True)
    p.add_argument("--lock-wait", type=float, default=600)
    sub.add_parser("score")
    args = ap.parse_args()
    return cmd_predict(args) if args.cmd == "predict" else cmd_score(args)


if __name__ == "__main__":
    sys.exit(main())
