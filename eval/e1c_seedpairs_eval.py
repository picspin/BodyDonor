#!/usr/bin/env python3
"""M7-e1c 种子对（12346/12347）统一评估：218 队列主口径 + 门禁 30 附报。

口径唯一依据：M7-E1C-SEED-PAIRS-PREREG.md §3/§4（sha256 见 PREREG_SHA256）；
218 队列计分规则 = M7-E1C-EXPANDED-EVAL-FROZEN.md。代码链全部复用：
  218：e1c_expanded_eval.{case_ids,predict_cmd,predict_env,score_arm,build_cd,meta_rows,
       label15_subset}；门禁 30：e1c_gate_eval.{model_input,score_arm}；
  统计：e1c_stats_recheck.{PARAMS,aggregate,per_case,paired_stats,class_equal_bootstrap,
       fp_analysis}（B=20000，种子 20261216）。
原种子 12345 的 W−U 引用 eval/e1c_expanded_summary.json，不重算。

    PYTHONPATH=src:. ~/work/BodyDonor/.venv/bin/python eval/e1c_seedpairs_eval.py check
    ... predict-all      # 4 臂 × (218 + 门禁 30) 串行，每次持 GPU 锁
    ... score
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import numpy as np  # noqa: E402

DATA_ROOT = Path.home() / "data/BodyDonor"
SP_ROOT = DATA_ROOT / "e1c_seedpairs_eval"
RESULTS_ROOT = DATA_ROOT / "nnUNet_results_e1c_seedpairs"
PREREG = PROJECT_ROOT / "M7-E1C-SEED-PAIRS-PREREG.md"
PREREG_SHA256 = "54554f897f6dad5d2c62f348a2b4e5910d1ccb147833aa4fcfea587fa479cb50"
PROGRESS_LOG = PROJECT_ROOT / "e1c-seedpairs-eval-progress.log"
EXPANDED_SUMMARY = PROJECT_ROOT / "eval/e1c_expanded_summary.json"
EXPANDED_CELLS = PROJECT_ROOT / "eval/e1c_expanded_per_cell.json"
SEEDS = (12346, 12347)
ARMS = ("w", "u")
SETS = {"pred218": 218, "pred_gate30": 30}
# 开工核对时实测（2026-12-26，训练全部结束后），全程不得变化
CKPT_SHA256 = {
    (12346, "w"): "31bec516bbcbde3dcd9f7ee391421d7d38cb0880de6e649ffd53ca4a518f7925",
    (12346, "u"): "7c84aba20fe05b43529478ad6ab151fce5249642b9b23c248fa32a032313e8ef",
    (12347, "w"): "d28a7201ee075673bc5ddbf85fa39313d31953cd98312c9385ff48c38d715a43",
    (12347, "u"): "ca60fb34e3c1af073cd4f0489b0a5732e5d2524503991b2f15b290905698a1a0",
}
SEED12345_CITED = 0.001622  # 扩集报告值（6 位）；全精度从 EXPANDED_SUMMARY 读出并核对
HARM_LINE = -0.001  # 预注册 §4
OUT_CELLS = PROJECT_ROOT / "eval/e1c_seedpairs_per_cell.json"
OUT_SUMMARY = PROJECT_ROOT / "eval/e1c_seedpairs_summary.json"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def log(msg: str) -> None:
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def progress(msg: str) -> None:
    log(msg)
    with open(PROGRESS_LOG, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} {msg}\n")


def ckpt_path(seed: int, arm: str) -> Path:
    from eval.e1c_gate_eval import TRAINERS

    return (
        RESULTS_ROOT / f"s{seed}" / arm / "Dataset501_BodyDonorDistill"
        / f"{TRAINERS[arm]}__nnUNetPlans__3d_lowres/fold_0/checkpoint_final.pth"
    )  # fmt: skip


def check_ckpt(seed: int, arm: str) -> str:
    h = sha256(ckpt_path(seed, arm))
    if h != CKPT_SHA256[(seed, arm)]:
        raise SystemExit(f"s{seed}-{arm} checkpoint sha256 变化：{h}")
    return h


def check_static() -> dict:
    from eval.e1c_expanded_eval import case_ids, check_frozen_doc

    h = sha256(PREREG)
    if h != PREREG_SHA256:
        raise SystemExit(f"预注册 sha256 不符：{h}")
    ids = case_ids()  # 盘点 sha + 名单哈希 445ffb02… + 218 唯一
    return {"prereg_sha256": h, "frozen_doc_sha256": check_frozen_doc(), "n_cases_218": len(ids)}


def gate_ids() -> list[str]:
    from bodydonor.holdout import load_holdout

    ids = [e.case_id for e in load_holdout()]
    assert len(ids) == len(set(ids)) == 30
    return ids


def set_inputs(kind: str) -> dict[str, Path]:
    """case → nnU-Net 实际读的图（218：扩集 images；门禁：orthofix 规则同 e1c_gate_eval）。"""
    from eval.e1c_expanded_eval import case_ids, image_path
    from eval.e1c_gate_eval import model_input

    if kind == "pred218":
        return {c: image_path(c).resolve() for c in case_ids()}
    return {c: model_input(c).resolve() for c in gate_ids()}


def sdir(seed: int, arm: str, sub: str) -> Path:
    return SP_ROOT / f"s{seed}" / arm / sub


def input_dir(seed: int, arm: str, kind: str) -> Path:
    return sdir(seed, arm, f"input_{kind.removeprefix('pred')}")


# ---------------------------------------------------------------- predict
def predict_one(seed: int, arm: str, kind: str, lock_wait: float) -> dict:
    from eval.e1c_expanded_eval import predict_cmd, predict_env

    from bodydonor.gpu_lock import acquire

    pdir, inp = sdir(seed, arm, kind), input_dir(seed, arm, kind)
    if pdir.exists() and any(pdir.iterdir()):
        raise SystemExit(f"预测目录非空，拒绝覆盖/复用：{pdir}")
    if inp.exists() and any(inp.iterdir()):
        raise SystemExit(f"输入目录非空，拒绝复用：{inp}")
    srcs = set_inputs(kind)
    inp.mkdir(parents=True)
    for c, src in srcs.items():
        (inp / f"{c}_0000.nii.gz").symlink_to(src)
    pdir.mkdir(parents=True, exist_ok=True)
    env, extra = predict_env(arm)
    env["nnUNet_results"] = extra["nnUNet_results"] = str(RESULTS_ROOT / f"s{seed}" / arm)
    ck_before = check_ckpt(seed, arm)
    job = f"e1c-seedpairs-eval-s{seed}-{arm}-{kind}"
    lock = acquire(DATA_ROOT / ".gpu.lock", reason="batch", task="student", job_id=job,
                   wait=lock_wait)  # fmt: skip
    runs, t_start = [], time.time()
    try:
        cmd = predict_cmd(arm, inp, pdir)
        progress(f"START s{seed}-{arm} {kind} n_in={len(srcs)} cmd={' '.join(cmd)}")
        t0 = time.time()
        rc = subprocess.run(cmd, env=env).returncode
        runs.append({"kind": "main", "cmd": cmd, "exit_code": rc, "t0": t0, "t1": time.time()})
        # 冻结 §8 同规则：缺失单例重试 1 次（单例输入目录，同一预测目录）
        for c in [c for c in srcs if not (pdir / f"{c}.nii.gz").is_file()]:
            rdir = sdir(seed, arm, f"retry_{kind}") / c
            rdir.mkdir(parents=True, exist_ok=True)
            (rdir / f"{c}_0000.nii.gz").symlink_to(srcs[c])
            cmd_r = predict_cmd(arm, rdir, pdir)
            progress(f"RETRY s{seed}-{arm} {kind} {c}")
            t0 = time.time()
            rc_r = subprocess.run(cmd_r, env=env).returncode
            runs.append({"kind": "retry", "case": c, "cmd": cmd_r, "exit_code": rc_r,
                         "t0": t0, "t1": time.time()})  # fmt: skip
    finally:
        lock.release()
    t_end = time.time()
    ck_after = check_ckpt(seed, arm)
    files = sorted(pdir.glob("*.nii.gz"))
    missing = [c for c in srcs if not (pdir / f"{c}.nii.gz").is_file()]
    rec = {
        "seed": seed, "arm": arm, "set": kind,
        "checkpoint_path": str(ckpt_path(seed, arm)),
        "checkpoint_sha256_before": ck_before, "checkpoint_sha256_after": ck_after,
        "env": extra, "runs": runs, "t_start": t_start, "t_end": t_end,
        "inputs": {c: str(p) for c, p in srcs.items()},
        "pred_dir": str(pdir), "n_pred": len(files), "missing": missing,
        "pred_mtimes": {f.name: f.stat().st_mtime for f in files},
    }  # fmt: skip
    sdir(seed, arm, f"predict_{kind}.json").write_text(
        json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    progress(
        f"END s{seed}-{arm} {kind} exit={rc} n_pred={len(files)}/{SETS[kind]} "
        f"missing={missing} elapsed={t_end - t_start:.0f}s ckpt_same={ck_before == ck_after}"
    )
    return rec


def cmd_check(_args) -> int:
    st = check_static()
    for s in SEEDS:
        for a in ARMS:
            st[f"s{s}-{a}"] = check_ckpt(s, a)
    log(json.dumps(st, ensure_ascii=False))
    return 0


def cmd_predict_all(args) -> int:
    st = check_static()
    for k in CKPT_SHA256:
        check_ckpt(*k)
    progress(f"BEGIN predict-all {st} ckpts=ok")
    for s in SEEDS:
        for a in ARMS:
            for kind in SETS:
                if (sdir(s, a, f"predict_{kind}.json")).exists():
                    progress(f"SKIP s{s}-{a} {kind}（predict 记录已存在，score 时逐项核对）")
                    continue
                rec = predict_one(s, a, kind, args.lock_wait)
                if rec["missing"] or rec["runs"][0]["exit_code"] != 0:
                    progress(f"STOP s{s}-{a} {kind}：missing={rec['missing']} 不带病继续")
                    return 1
    progress("ALL-PREDICT-DONE")
    return 0


# ---------------------------------------------------------------- score
def load_rec(seed: int, arm: str, kind: str, ids: list[str]) -> dict:
    rec = json.loads(sdir(seed, arm, f"predict_{kind}.json").read_text(encoding="utf-8"))
    assert rec["checkpoint_sha256_before"] == rec["checkpoint_sha256_after"]
    assert rec["checkpoint_sha256_before"] == CKPT_SHA256[(seed, arm)]
    assert rec["runs"][0]["exit_code"] == 0 and not rec["missing"], (seed, arm, kind)
    pdir = sdir(seed, arm, kind)
    files = sorted(pdir.glob("*.nii.gz"))
    assert [f.name for f in files] == sorted(f"{c}.nii.gz" for c in ids), "预测文件集合 ≠ 名单"
    mt = [f.stat().st_mtime for f in files]
    assert rec["t_start"] <= min(mt) and max(mt) <= rec["t_end"], "预测 mtime 越窗"
    rec["pred_sha256"] = {c: sha256(pdir / f"{c}.nii.gz") for c in ids}
    return rec


def tag(cells: list[dict], seed: int) -> list[dict]:
    for r in cells:
        r["seed"] = seed
    return cells


def per_class_table(agg: dict, classes: list[str]) -> list[dict]:
    return [
        {
            "class_name": k,
            "support": agg["w"]["n"].get(k, 0),
            "w": agg["w"]["per_class"].get(k),
            "u": agg["u"]["per_class"].get(k),
            "w_minus_u": agg["w"]["per_class"][k] - agg["u"]["per_class"][k]
            if k in agg["w"]["per_class"]
            else None,
        }
        for k in classes
    ]


def score_seed_218(seed: int, labels: dict, classes: list[str], ref_gt: dict) -> tuple:
    from eval.e1c_expanded_eval import build_cd, case_ids, cd_cells, label15_subset, meta_rows
    from eval.e1c_expanded_eval import score_arm as ex_score
    from eval.e1c_stats_recheck import (
        aggregate,
        class_equal_bootstrap,
        fp_analysis,
        paired_stats,
        per_case,
    )

    ids = case_ids()
    recs = {a: load_rec(seed, a, "pred218", ids) for a in ARMS}
    res = {
        a: ex_score(a, ids, labels, pdir=sdir(seed, a, "pred218"),
                    split_root=sdir(seed, a, "split218"))
        for a in ARMS
    }  # fmt: skip
    ml = res["w"]["voxel_ml"]
    assert ml == res["u"]["voxel_ml"]
    cd = build_cd(res["w"]["cells"] + res["u"]["cells"], classes)
    for (_a, c, k), r in cd["t"].items():  # GT 与原种子扩集逐格一致（同一 218 队列）
        assert r["gt_voxels"] == ref_gt[(c, k)], (c, k)
    agg = {a: aggregate(cd, a, "primary", ids) for a in ARMS}
    for a in ARMS:
        assert abs(agg[a]["mean"] - res[a]["gate"].mean_dice) < 1e-9, a
    pw, pu = per_case(cd, "w"), per_case(cd, "u")
    paired = paired_stats(np.array([pw[c] - pu[c] for c in ids]))
    boot = class_equal_bootstrap(cd, "primary")
    fp = fp_analysis(cd, ml)
    for a in ARMS:
        fp["totals"][a]["fp_ml_total"] = sum(r[a]["fp_ml_total"] for r in fp["per_class"].values())
    meta = meta_rows(ids)
    same = [c for c in ids if recs["w"]["pred_sha256"][c] == recs["u"]["pred_sha256"][c]]
    out = {
        "n": len(ids),
        "w": agg["w"]["mean"],
        "u": agg["u"]["mean"],
        "w_minus_u": agg["w"]["mean"] - agg["u"]["mean"],
        "bootstrap_w_minus_u": boot,
        "paired_per_case": {**paired, "w": pw, "u": pu},
        "per_class": per_class_table(agg, classes),
        "gate_failures": {a: res[a]["gate"].failures for a in ARMS},
        "false_positive_gt_absent": fp,
        "label15": {
            "all": label15_subset(cd, ids, ml),
            "male": label15_subset(cd, [c for c in ids if meta[c]["sex"] == "M"], ml),
            "female": label15_subset(cd, [c for c in ids if meta[c]["sex"] == "F"], ml),
        },
        "w_u_same_bytes_cases": same,
        "predict": {a: {k: v for k, v in recs[a].items() if k != "pred_mtimes"} for a in ARMS},
    }
    return out, cd_cells(cd), ml


def score_seed_gate(seed: int, labels: dict, classes: list[str]) -> tuple:
    from eval.e1c_expanded_eval import build_cd, cd_cells
    from eval.e1c_gate_eval import score_arm as gate_score
    from eval.e1c_stats_recheck import aggregate, class_equal_bootstrap, paired_stats, per_case

    from bodydonor.holdout import load_holdout

    entries = load_holdout()
    ids = [e.case_id for e in entries]
    recs = {a: load_rec(seed, a, "pred_gate30", ids) for a in ARMS}
    res = {
        a: gate_score(a, "final", entries, labels, pred_dir=sdir(seed, a, "pred_gate30"),
                      split_root=sdir(seed, a, "split_gate30"))
        for a in ARMS
    }  # fmt: skip
    cd = build_cd(res["w"]["cells"] + res["u"]["cells"], classes)
    agg = {a: aggregate(cd, a, "primary", ids) for a in ARMS}
    for a in ARMS:
        assert abs(agg[a]["mean"] - res[a]["gate"].mean_dice) < 1e-9, a
    pw, pu = per_case(cd, "w"), per_case(cd, "u")
    for a, p in (("w", pw), ("u", pu)):  # 两条逐例口径一致
        for c in ids:
            assert abs(p[c] - res[a]["per_case_mean"][c]) < 1e-9, (a, c)
    out = {
        "n": len(ids),
        "w": agg["w"]["mean"],
        "u": agg["u"]["mean"],
        "w_minus_u": agg["w"]["mean"] - agg["u"]["mean"],
        "bootstrap_w_minus_u": class_equal_bootstrap(cd, "primary"),
        "paired_per_case": {**paired_stats(np.array([pw[c] - pu[c] for c in ids])),
                            "w": pw, "u": pu},
        "per_class": per_class_table(agg, classes),
        "predict": {a: {k: v for k, v in recs[a].items() if k != "pred_mtimes"} for a in ARMS},
    }  # fmt: skip
    return out, cd_cells(cd)


def judge_s4(vals: list[float]) -> str:
    """预注册 §4（3 个种子 W−U）。"""
    m = sum(vals) / len(vals)
    if m <= 0 or any(v < HARM_LINE for v in vals):
        return "not_support"
    if sum(v > 0 for v in vals) >= 2:
        return "support"
    return "insufficient"


def cmd_score(_args) -> int:
    from eval.e1c_gate_eval import dataset_labels
    from eval.e1c_stats_recheck import PARAMS

    st = check_static()
    log("PARAMS " + json.dumps(PARAMS, ensure_ascii=False))
    labels = dataset_labels()
    classes = [labels[k] for k in sorted(labels)]
    ref = json.loads(EXPANDED_CELLS.read_text(encoding="utf-8"))
    ref_gt = {(r["case_id"], r["class_name"]): r["gt_voxels"] for r in ref["cells"]}
    s12345 = json.loads(EXPANDED_SUMMARY.read_text(encoding="utf-8"))["primary"]["w_minus_u"]
    assert round(s12345, 6) == SEED12345_CITED, s12345
    per_seed, cells_out = {}, {}
    for s in SEEDS:
        m218, c218, ml = score_seed_218(s, labels, classes, ref_gt)
        mg, cg = score_seed_gate(s, labels, classes)
        per_seed[str(s)] = {"cohort218_primary": m218, "gate30_secondary": mg}
        cells_out[str(s)] = {"cohort218": tag(c218, s), "gate30": tag(cg, s), "voxel_ml_218": ml}
        log(f"s{s} 218 W={m218['w']:.6f} U={m218['u']:.6f} W-U={m218['w_minus_u']:+.6f} "
            f"CI={m218['bootstrap_w_minus_u']['bootstrap_ci95']} | gate30 W-U="
            f"{mg['w_minus_u']:+.6f}")  # fmt: skip
    vals = {"12345": s12345} | {str(s): per_seed[str(s)]["cohort218_primary"]["w_minus_u"]
                                for s in SEEDS}  # fmt: skip
    v = np.array(list(vals.values()))
    verdict = judge_s4(list(v))
    ck_end = {f"s{s}-{a}": check_ckpt(s, a) for s in SEEDS for a in ARMS}
    summary = {
        "prereg": {"path": PREREG.name, **st},
        "stats_params": PARAMS,
        "rule_primary": "只计 GT 出现格；GT 有预测空=0；GT 无整格排除；逐类均值（分母=该类 GT "
        "出现例数）→ 15 类等权；checkpoint_final；TTA 默认开",
        "seed12345_source": "eval/e1c_expanded_summary.json primary.w_minus_u（扩集评估，不重算）",
        "per_seed": per_seed,
        "three_seeds": {
            "w_minus_u": vals,
            "mean": float(v.mean()),
            "sd_ddof1": float(v.std(ddof=1)),
            "n_positive": int((v > 0).sum()),
            "n_negative": int((v < 0).sum()),
            "any_below_minus_0_001": bool((v < HARM_LINE).any()),
            "prereg_s4": verdict,
            "note": "按预注册 §4 机械判读；最终裁决留用户，W 默认配方不改",
        },
        "checkpoint_sha256": {
            "expected_pre_run": {f"s{s}-{a}": h for (s, a), h in CKPT_SHA256.items()},
            "at_score_end": ck_end,
            "all_equal": ck_end == {f"s{s}-{a}": h for (s, a), h in CKPT_SHA256.items()},
        },
    }
    OUT_CELLS.write_text(
        json.dumps({"classes": classes, "seeds": cells_out}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    OUT_SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"3 seeds W-U={vals} mean={v.mean():+.6f} sd={v.std(ddof=1):.6f} §4={verdict}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    p = sub.add_parser("predict-all")
    p.add_argument("--lock-wait", type=float, default=600)
    sub.add_parser("score")
    args = ap.parse_args()
    return {"check": cmd_check, "predict-all": cmd_predict_all, "score": cmd_score}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
