#!/usr/bin/env python3
"""M7-e1c 门禁评估统计复核（只读）：从逐格原始计数独立聚合，不调用 summary 现成结论。

    PYTHONPATH=src:. ~/work/BodyDonor/.venv/bin/python eval/e1c_stats_recheck.py

输入：eval/e1c_gate_eval_per_cell{,_best}.json（逐格计数）；summary{,_best}.json 只用于对账。
输出：eval/e1c_stats_recheck.json（全精度）。参数全部写死在下方并打印。
口径（与 eval/e1c_gate_eval.py 同）：
  主口径 = 只计 GT 出现格（gt_voxels>0），逐类均值（分母=该类 GT 出现例数）→ 15 类等权；
  v2 = 450 格全计分（双空 1.0、单边空 0.0），逐类分母 30 → 15 类等权；
  逐例值 = 该例 GT 出现 in-scope 类 Dice 均值；配对差 = W − U。
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import numpy as np
from scipy import stats as st

ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = Path.home() / "data/BodyDonor"
AMOS_META = DATA_ROOT / "amos22_meta/labeled_data_meta_0000_0599.csv"
GATE_REPORT = ROOT / "M7-E1C-GATE-EVAL-IMPL-REPORT.md"
OUT = ROOT / "eval/e1c_stats_recheck.json"

PARAMS = {
    "alpha": 0.05,
    "bootstrap_B": 20000,
    "bootstrap_seed": 20261216,
    "bootstrap_rng": "numpy.random.default_rng",
    "bootstrap_unit": "case (paired: W/U diff resampled as one unit)",
    "bootstrap_ci": "percentile, np.percentile linear interpolation at 2.5/97.5",
    "sd_ddof": 1,
    "tol_full_precision": 1e-9,
    "drop_case": "s0209",
    "loo_top_k": 2,
    "loo_report_top": 5,
}
# 任务书 / 门禁报告给出的四舍五入值（6 位）
BRIEF_6DP = {
    ("final", "primary"): (0.802950, 0.803209, -0.000260),
    ("final", "v2"): (0.809003, 0.813880, -0.004878),
    ("best", "primary"): (0.802351, 0.803302, -0.000951),
}
BRIEF_PAIRED = {"mean": -0.0009, "sd": 0.0094, "wins": 15, "losses": 15}


def dice(r: dict) -> float | None:
    g, p, i = r["gt_voxels"], r["pred_voxels"], r["intersection_voxels"]
    return None if g + p == 0 else 2.0 * i / (g + p)


def load_cells(ckpt: str) -> dict:
    suf = "" if ckpt == "final" else f"_{ckpt}"
    d = json.loads((ROOT / f"eval/e1c_gate_eval_per_cell{suf}.json").read_text(encoding="utf-8"))
    s = json.loads((ROOT / f"eval/e1c_gate_eval_summary{suf}.json").read_text(encoding="utf-8"))
    assert len(d["cells"]) == 900 and len(d["classes"]) == 15
    t = {}  # (arm, case, class) -> cell
    for r in d["cells"]:
        assert r["checkpoint"] == ckpt
        key = (r["arm"], r["case_id"], r["class_name"])
        assert key not in t
        t[key] = r
    cases = sorted({k[1] for k in t})
    assert len(cases) == 30 and len(t) == 900
    # 两臂 GT 计数逐格一致（同一 GT）
    for c in cases:
        for k in d["classes"]:
            assert t[("w", c, k)]["gt_voxels"] == t[("u", c, k)]["gt_voxels"], (c, k)
    return {
        "classes": d["classes"],
        "cases": cases,
        "t": t,
        "summary": s,
        "gt_in_scope": d["gt_classes_per_case_in_scope"],
    }


def aggregate(cd: dict, arm: str, rule: str, cases: list[str]) -> dict:
    per_class, n = {}, {}
    for k in cd["classes"]:
        vals = []
        for c in cases:
            r = cd["t"][(arm, c, k)]
            v = dice(r)
            if rule == "primary":
                if r["gt_voxels"] > 0:
                    vals.append(v)
            else:
                vals.append(1.0 if v is None else v)
        if vals:
            per_class[k], n[k] = sum(vals) / len(vals), len(vals)
    return {"mean": sum(per_class.values()) / len(per_class), "per_class": per_class, "n": n}


def per_case(cd: dict, arm: str) -> dict:
    out = {}
    for c in cd["cases"]:
        ks = [k for k in cd["classes"] if cd["t"][(arm, c, k)]["gt_voxels"] > 0]
        out[c] = sum(dice(cd["t"][(arm, c, k)]) for k in ks) / len(ks)
    return out


def paired_stats(diff: np.ndarray, with_tests: bool = True) -> dict:
    n = len(diff)
    m, sd = float(diff.mean()), float(diff.std(ddof=PARAMS["sd_ddof"]))
    se = sd / np.sqrt(n)
    tq = float(st.t.ppf(1 - PARAMS["alpha"] / 2, n - 1))
    res = {
        "n": n,
        "mean": m,
        "median": float(np.median(diff)),
        "sd_ddof1": sd,
        "se": se,
        "wins_w": int((diff > 0).sum()),
        "losses_w": int((diff < 0).sum()),
        "ties": int((diff == 0).sum()),
        "t_ci95": [m - tq * se, m + tq * se],
        "t_quantile": tq,
        "df": n - 1,
    }
    if not with_tests:
        return res
    rng = np.random.default_rng(PARAMS["bootstrap_seed"])
    idx = rng.integers(0, n, size=(PARAMS["bootstrap_B"], n))
    boot = diff[idx].mean(axis=1)
    res["bootstrap_ci95"] = [float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5))]
    res["bootstrap_mean_of_means"] = float(boot.mean())
    nz = res["wins_w"] + res["losses_w"]
    res["sign_test"] = {
        "n_nonzero": nz,
        "k_wins_w": res["wins_w"],
        "p_two_sided_exact": float(st.binomtest(res["wins_w"], nz, 0.5).pvalue),
        "assumption": "配对差独立、零差剔除；H0: P(W>U)=0.5（只看方向不看大小）",
    }
    absd = np.abs(diff[diff != 0])
    has_ties = len(np.unique(absd)) < len(absd)
    method = "exact" if (res["ties"] == 0 and not has_ties) else "approx"
    w = st.wilcoxon(diff, zero_method="wilcox", alternative="two-sided", method=method)
    res["wilcoxon"] = {
        "statistic": float(w.statistic),
        "p_two_sided": float(w.pvalue),
        "zero_method": "wilcox（零差剔除）",
        "n_zero_diff": res["ties"],
        "abs_diff_ties": bool(has_ties),
        "method": method,
        "assumption": "配对差独立且关于中位数对称；H0: 差分布关于 0 对称",
    }
    return res


def class_equal_diff(cd, cases):
    w, u = aggregate(cd, "w", "primary", cases), aggregate(cd, "u", "primary", cases)
    return {"w": w["mean"], "u": u["mean"], "w_minus_u": w["mean"] - u["mean"]}


def parse_report_tables() -> dict:
    """门禁报告 markdown 中主口径/v2 逐类表（4 位）+ 总表（4 位与 6 位括号值）。"""
    txt = GATE_REPORT.read_text(encoding="utf-8")
    sec_p = txt.split("## 主口径逐类表（final）")[1].split("##")[0]
    sec_v = txt.split("## 附报 1：v2")[1].split("##")[0]
    prim = {
        k: (int(m[1]), float(m[2]), float(m[3]), float(m[4]))
        for k, m in (
            (m[0], m)
            for m in re.findall(
                r"^\| (\w+) \| (\d+) \| ([\d.]+) \| ([\d.]+) \| ([+-][\d.]+) \|$", sec_p, re.M
            )
        )
    }
    v2 = {
        m[0]: tuple(map(float, m[1:]))
        for m in re.findall(r"^\| (\w+) \| ([\d.]+) \| ([\d.]+) \| ([+-][\d.]+) \|$", sec_v, re.M)
    }
    sec_b = txt.split("## 附报 3：checkpoint_best")[1].split("##")[0]
    best = {}
    for lab in ("W best", "U best", "W−U"):
        m = re.search(rf"^\| {lab} \| ([+−\-\d.]+) \| ([+−\-\d.]+) \|$", sec_b, re.M)
        best[lab] = tuple(float(x.replace("−", "-")) for x in m.groups())
    return {"primary_final": prim, "v2_final": v2, "best": best}


def sex_map() -> dict:
    with open(AMOS_META, encoding="utf-8") as f:
        return {
            f"amos_{int(r['amos_id']):04d}": r["Patient's Sex"].strip() for r in csv.DictReader(f)
        }


def class_equal_bootstrap(cd: dict, rule: str) -> dict:
    """类等权 W−U 的配对病例 bootstrap：同一组重抽病例同时用于 W 与 U。
    rng 与逐例 bootstrap 同种子同调用 → 抽到的病例索引矩阵完全相同。
    主口径：重抽样后某类 GT 支持数为 0 则该类不计（与原口径一致）；v2：双空记 1.0。"""
    cases, classes = cd["cases"], cd["classes"]
    n = len(cases)
    present = np.array([[cd["t"][("w", c, k)]["gt_voxels"] > 0 for k in classes] for c in cases])
    val = {}
    for a in ("w", "u"):
        m = np.zeros((n, len(classes)))
        for i, c in enumerate(cases):
            for j, k in enumerate(classes):
                v = dice(cd["t"][(a, c, k)])
                m[i, j] = 1.0 if v is None else v  # None 仅双空格（主口径被 mask）
        val[a] = m
    mask = present if rule == "primary" else np.ones_like(present)
    rng = np.random.default_rng(PARAMS["bootstrap_seed"])
    idx = rng.integers(0, n, size=(PARAMS["bootstrap_B"], n))
    sup = mask[idx].sum(axis=1)  # (B, classes)
    ok = sup > 0
    res = {}
    for a in ("w", "u"):
        s = (val[a] * mask)[idx].sum(axis=1)
        pc = np.where(ok, s / np.where(ok, sup, 1), 0.0)
        res[a] = pc.sum(axis=1) / ok.sum(axis=1)
    d = res["w"] - res["u"]
    full = aggregate(cd, "w", rule, cases)["mean"] - aggregate(cd, "u", rule, cases)["mean"]
    return {
        "rule": rule,
        "point": full,
        "bootstrap_ci95": [float(np.percentile(d, 2.5)), float(np.percentile(d, 97.5))],
        "bootstrap_mean": float(d.mean()),
        "bootstrap_sd": float(d.std(ddof=1)),
        "frac_resamples_w_gt_u": float((d > 0).mean()),
        "resamples_with_dropped_class": int((~ok).any(axis=1).sum()),
    }


SOURCES = {"ts_public": "s", "amos": "amos_"}  # 前缀；与 eval/holdout.txt 第二列核对


def source_of(case_id: str) -> str:
    return "amos" if case_id.startswith("amos_") else "ts_public"


def per_source(cd: dict, pw: dict, pu: dict) -> dict:
    holdout = dict(
        line.split("\t")
        for line in (ROOT / "eval/holdout.txt").read_text(encoding="utf-8").splitlines()
        if line.strip()
    )
    out = {}
    for src in SOURCES:
        cs = [c for c in cd["cases"] if source_of(c) == src]
        assert all(holdout[c] == src for c in cs) and len(cs) == 15, src
        res = {"cases": cs, "n": len(cs)}
        for rule in ("primary", "v2"):
            w, u = aggregate(cd, "w", rule, cs), aggregate(cd, "u", rule, cs)
            res[rule] = {
                "w": w["mean"],
                "u": u["mean"],
                "w_minus_u": w["mean"] - u["mean"],
                "n_classes_scored": len(w["per_class"]),
                "per_class_w_minus_u": {
                    k: {"w_minus_u": w["per_class"][k] - u["per_class"][k], "support": w["n"][k]}
                    for k in w["per_class"]
                },
            }
        d = np.array([pw[c] - pu[c] for c in cs])
        res["paired_primary"] = paired_stats(d)
        out[src] = res
    return out


def voxel_ml(cases: list[str]) -> dict:
    """GT 与 W/U 预测 NIfTI 头 zooms 乘积 → 每体素 mL；三者 shape/zooms 必须一致。"""
    import nibabel as nib

    summ = json.loads((ROOT / "eval/e1c_gate_eval_summary.json").read_text(encoding="utf-8"))
    gt_paths = summ["provenance"]["gt_paths"]
    out = {}
    for c in cases:
        hs = [nib.load(gt_paths[c]).header] + [
            nib.load(str(DATA_ROOT / f"e1c_gate_eval/{a}/pred_final/{c}.nii.gz")).header
            for a in ("w", "u")
        ]
        z = [np.asarray(h.get_zooms()[:3], dtype=float) for h in hs]
        assert all(h.get_data_shape() == hs[0].get_data_shape() for h in hs), c
        assert all(np.allclose(zz, z[0], atol=1e-4) for zz in z), c
        out[c] = float(np.prod(z[0])) / 1000.0
    return out


def fp_analysis(cd: dict, ml: dict | None) -> dict:
    """GT 缺席格（gt_voxels==0）上的预测：发生率分母 = 该类 GT 缺席格数。"""
    per_class = {}
    for k in cd["classes"]:
        absent = [c for c in cd["cases"] if cd["t"][("w", c, k)]["gt_voxels"] == 0]
        row = {"gt_absent_cells": len(absent), "gt_absent_cases": absent}
        for a in ("w", "u"):
            fp = {c: cd["t"][(a, c, k)]["pred_voxels"] for c in absent}
            fp = {c: v for c, v in fp.items() if v > 0}
            vals = list(fp.values())
            row[a] = {
                "fp_cases": len(fp),
                "fp_rate": (len(fp) / len(absent)) if absent else None,
                "fp_voxels_total": int(sum(vals)),
                "fp_voxels_median_over_fp_cases": float(np.median(vals)) if vals else None,
                "fp_voxels_max": int(max(vals)) if vals else None,
                "fp_by_case_voxels": fp,
            }
            if ml is not None:
                mls = {c: v * ml[c] for c, v in fp.items()}
                row[a]["fp_ml_by_case"] = mls
                row[a]["fp_ml_total"] = float(sum(mls.values()))
                row[a]["fp_ml_median"] = float(np.median(list(mls.values()))) if mls else None
                row[a]["fp_ml_max"] = float(max(mls.values())) if mls else None
        per_class[k] = row
    tot = {
        a: {
            "fp_cells": sum(r[a]["fp_cases"] for r in per_class.values()),
            "fp_voxels_total": sum(r[a]["fp_voxels_total"] for r in per_class.values()),
        }
        for a in ("w", "u")
    }
    tot["gt_absent_cells"] = sum(r["gt_absent_cells"] for r in per_class.values())
    return {"per_class": per_class, "totals": tot}


def main() -> int:
    print("PARAMS", json.dumps(PARAMS, ensure_ascii=False))
    out: dict = {"params": PARAMS, "reconcile": {}, "inputs": {}}
    cdata = {ck: load_cells(ck) for ck in ("final", "best")}
    report = parse_report_tables()
    maxdiff = 0.0
    problems = []

    for ck, cd in cdata.items():
        summ = cd["summary"]
        agg = {
            (arm, rule): aggregate(cd, arm, rule, cd["cases"])
            for arm in ("w", "u")
            for rule in ("primary", "v2")
        }
        rec = {}
        for rule in ("primary", "v2"):
            w, u = agg[("w", rule)], agg[("u", rule)]
            if rule == "primary":
                sw, su, sd = (
                    summ["primary"]["w"]["mean_dice"],
                    summ["primary"]["u"]["mean_dice"],
                    summ["primary"]["w_minus_u"],
                )
                swc, suc = (
                    summ["primary"]["w"]["per_class_dice"],
                    summ["primary"]["u"]["per_class_dice"],
                )
                snc = summ["primary"]["w"]["per_class_cases"]
            else:
                v = summ["secondary_v2_empty_empty_eq_1"]
                sw, su, sd = v["w"]["mean_dice"], v["u"]["mean_dice"], v["w_minus_u"]
                swc, suc = v["w"]["per_class_dice"], v["u"]["per_class_dice"]
                snc = v["w"]["n_per_class"]
            diffs = {
                "w": abs(w["mean"] - sw),
                "u": abs(u["mean"] - su),
                "w_minus_u": abs((w["mean"] - u["mean"]) - sd),
            }
            table = []
            for k in cd["classes"]:
                row = {
                    "class": k,
                    "support": w["n"][k],
                    "w": w["per_class"][k],
                    "u": u["per_class"][k],
                    "w_minus_u": w["per_class"][k] - u["per_class"][k],
                }
                row["absdiff_vs_summary"] = max(abs(row["w"] - swc[k]), abs(row["u"] - suc[k]))
                if row["support"] != snc[k]:
                    problems.append(f"{ck}/{rule}/{k} support {row['support']} != {snc[k]}")
                diffs[f"class:{k}"] = row["absdiff_vs_summary"]
                table.append(row)
            m = max(diffs.values())
            maxdiff = max(maxdiff, m)
            if m > PARAMS["tol_full_precision"]:
                problems.append(f"{ck}/{rule} full-precision max diff {m}")
            # 6 位四舍五入值对账
            exp6 = BRIEF_6DP.get((ck, rule))
            r6 = None
            if exp6:
                got = (round(w["mean"], 6), round(u["mean"], 6), round(w["mean"] - u["mean"], 6))
                r6 = {
                    "expected": exp6,
                    "got": got,
                    "ok": all(abs(a - b) < 5e-13 for a, b in zip(got, exp6, strict=True)),
                }
                if not r6["ok"]:
                    problems.append(f"{ck}/{rule} 6dp mismatch {got} vs {exp6}")
            rec[rule] = {
                "w": w["mean"],
                "u": u["mean"],
                "w_minus_u": w["mean"] - u["mean"],
                "per_class": table,
                "max_absdiff_vs_summary": m,
                "rounded_6dp": r6,
            }
        # 报告 4 位表对账
        r4 = []
        if ck == "final":
            for k in cd["classes"]:
                t = next(x for x in rec["primary"]["per_class"] if x["class"] == k)
                sup, rw, ru, rd = report["primary_final"][k]
                ok = (
                    sup == t["support"]
                    and round(t["w"], 4) == rw
                    and round(t["u"], 4) == ru
                    and round(t["w_minus_u"], 4) == rd
                )
                t2 = next(x for x in rec["v2"]["per_class"] if x["class"] == k)
                vw, vu, vd = report["v2_final"][k]
                ok2 = (
                    round(t2["w"], 4) == vw
                    and round(t2["u"], 4) == vu
                    and round(t2["w_minus_u"], 4) == vd
                )
                r4.append({"class": k, "primary_ok": ok, "v2_ok": ok2})
                if not (ok and ok2):
                    problems.append(f"final report 4dp mismatch {k} primary={ok} v2={ok2}")
        else:
            p, v = rec["primary"], rec["v2"]
            got = {
                "W best": (round(p["w"], 4), round(v["w"], 4)),
                "U best": (round(p["u"], 4), round(v["u"], 4)),
                "W−U": (round(p["w_minus_u"], 4), round(v["w_minus_u"], 4)),
            }
            for lab, val in got.items():
                ok = val == report["best"][lab]
                r4.append({"row": lab, "got": val, "report": report["best"][lab], "ok": ok})
                if not ok:
                    problems.append(
                        f"best report 4dp mismatch {lab} {val} vs {report['best'][lab]}"
                    )
        rec["report_4dp_check"] = r4
        # gt_classes_per_case_in_scope 与 gt_voxels>0 一致
        for c in cd["cases"]:
            ks = sorted(k for k in cd["classes"] if cd["t"][("w", c, k)]["gt_voxels"] > 0)
            if ks != sorted(cd["gt_in_scope"][c]):
                problems.append(f"{ck} gt_in_scope mismatch {c}")
        out["reconcile"][ck] = rec

    # 逐例值对账（final / best）
    pcs = {}
    for ck, cd in cdata.items():
        pw, pu = per_case(cd, "w"), per_case(cd, "u")
        summ = cd["summary"]["primary"]["per_case_mean"]
        m = max(max(abs(pw[c] - summ["w"][c]), abs(pu[c] - summ["u"][c])) for c in cd["cases"])
        out["reconcile"][ck]["per_case_max_absdiff_vs_summary"] = m
        maxdiff = max(maxdiff, m)
        if m > PARAMS["tol_full_precision"]:
            problems.append(f"{ck} per-case max diff {m}")
        pcs[ck] = (pw, pu)
    out["reconcile_max_absdiff"] = maxdiff
    out["reconcile_problems"] = problems
    print(f"reconcile max absdiff = {maxdiff:.3e}; problems = {problems}")

    # ---- 2. 逐例配对差（final，主口径）
    cd = cdata["final"]
    cases = cd["cases"]
    pw, pu = pcs["final"]
    diff = np.array([pw[c] - pu[c] for c in cases])
    ps = paired_stats(diff)
    ps["per_case"] = {c: {"w": pw[c], "u": pu[c], "diff": pw[c] - pu[c]} for c in cases}
    ps["vs_brief"] = {
        "mean_4dp": round(ps["mean"], 4) == BRIEF_PAIRED["mean"],
        "sd_4dp": round(ps["sd_ddof1"], 4) == BRIEF_PAIRED["sd"],
        "wins_losses": (ps["wins_w"], ps["losses_w"])
        == (BRIEF_PAIRED["wins"], BRIEF_PAIRED["losses"]),
    }
    out["paired_final_primary"] = ps
    print(
        f"paired: mean={ps['mean']:.6f} sd={ps['sd_ddof1']:.6f} t={ps['t_ci95']} "
        f"boot={ps['bootstrap_ci95']} sign p={ps['sign_test']['p_two_sided_exact']:.6f} "
        f"wilcoxon p={ps['wilcoxon']['p_two_sided']:.6f}"
    )

    # ---- 3. 敏感性
    sens = {}
    keep = [c for c in cases if c != PARAMS["drop_case"]]
    d1 = np.array([pw[c] - pu[c] for c in keep])
    sens["drop_s0209"] = {
        "paired": paired_stats(d1, with_tests=False),
        "class_equal_primary": class_equal_diff(cd, keep),
        "class_equal_v2": {a: aggregate(cd, a, "v2", keep)["mean"] for a in ("w", "u")},
    }
    sens["drop_s0209"]["class_equal_v2"]["w_minus_u"] = (
        sens["drop_s0209"]["class_equal_v2"]["w"] - sens["drop_s0209"]["class_equal_v2"]["u"]
    )
    full_mean = float(diff.mean())
    loo = sorted(
        (
            {
                "case": c,
                "loo_mean": float(np.delete(diff, i).mean()),
                "abs_change": abs(float(np.delete(diff, i).mean()) - full_mean),
                "diff": float(diff[i]),
            }
            for i, c in enumerate(cases)
        ),
        key=lambda x: -x["abs_change"],
    )
    top = [x["case"] for x in loo[: PARAMS["loo_top_k"]]]
    keep2 = [c for c in cases if c not in top]
    d2 = np.array([pw[c] - pu[c] for c in keep2])
    sens["loo_ranking"] = loo
    sens["drop_top2_loo"] = {
        "dropped": top,
        "paired": paired_stats(d2, with_tests=False),
        "class_equal_primary": class_equal_diff(cd, keep2),
    }

    # prostate 拆解
    pr = {}
    for rule in ("primary", "v2"):
        t = {x["class"]: x for x in out["reconcile"]["final"][rule]["per_class"]}
        tot = out["reconcile"]["final"][rule]["w_minus_u"]
        contrib = t["prostate"]["w_minus_u"] / 15
        pr[rule] = {
            "prostate_w": t["prostate"]["w"],
            "prostate_u": t["prostate"]["u"],
            "prostate_w_minus_u": t["prostate"]["w_minus_u"],
            "contribution_to_total": contrib,
            "total_w_minus_u": tot,
            "total_without_prostate_contrib": tot - contrib,
            "mean_over_14_other_classes_w_minus_u": sum(
                x["w_minus_u"] for k, x in t.items() if k != "prostate"
            )
            / 14,
        }
    absent = {a: [] for a in ("w", "u")}
    fp_all = {a: [] for a in ("w", "u")}
    for c in cases:
        for k in cd["classes"]:
            for a in ("w", "u"):
                r = cd["t"][(a, c, k)]
                if r["gt_voxels"] == 0 and r["pred_voxels"] > 0:
                    fp_all[a].append({"case": c, "class": k, "pred_voxels": r["pred_voxels"]})
                    if k == "prostate":
                        absent[a].append(c)
    n_abs = sum(1 for c in cases for k in cd["classes"] if cd["t"][("w", c, k)]["gt_voxels"] == 0)
    n_abs_pr = sum(1 for c in cases if cd["t"][("w", c, "prostate")]["gt_voxels"] == 0)
    sexes = sex_map()
    males = [
        c
        for c in cases
        if c.startswith("amos_")
        and sexes.get(c) == "M"
        and cd["t"][("w", c, "prostate")]["gt_voxels"] > 0
    ]
    females15 = [
        c
        for c in cases
        if c.startswith("amos_")
        and sexes.get(c) == "F"
        and cd["t"][("w", c, "prostate")]["gt_voxels"] > 0
    ]
    ms = {a: float(np.mean([dice(cd["t"][(a, c, "prostate")]) for c in males])) for a in ("w", "u")}
    sm = cd["summary"]["secondary_prostate_male"]
    pr["gt_absent_cells_total"] = n_abs
    pr["gt_absent_prostate_cells"] = n_abs_pr
    pr["prostate_fp_in_gt_absent"] = {a: absent[a] for a in ("w", "u")}
    pr["all_fp_in_gt_absent"] = fp_all
    pr["male_subset"] = {
        "cases": males,
        "n": len(males),
        "w": ms["w"],
        "u": ms["u"],
        "w_minus_u": ms["w"] - ms["u"],
        "cases_match_summary": males == sm["cases"],
        "absdiff_vs_summary": max(abs(ms["w"] - sm["w"]["mean"]), abs(ms["u"] - sm["u"]["mean"])),
    }
    pr["female_uterus_label15_cases"] = {
        "cases": females15,
        "w": {c: dice(cd["t"][("w", c, "prostate")]) for c in females15},
        "u": {c: dice(cd["t"][("u", c, "prostate")]) for c in females15},
    }
    sens["prostate"] = pr
    sens["best"] = {
        r: {k: out["reconcile"]["best"][r][k] for k in ("w", "u", "w_minus_u")}
        for r in ("primary", "v2")
    }
    pbw, pbu = pcs["best"]
    sens["best"]["paired_primary"] = paired_stats(
        np.array([pbw[c] - pbu[c] for c in cases]), with_tests=False
    )
    out["sensitivity"] = sens
    out["class_equal_bootstrap"] = {
        ck: {r: class_equal_bootstrap(cdata[ck], r) for r in ("primary", "v2")}
        for ck in ("final", "best")
    }
    for ck in ("final", "best"):
        for r in ("primary", "v2"):
            x = out["class_equal_bootstrap"][ck][r]
            assert abs(x["point"] - out["reconcile"][ck][r]["w_minus_u"]) < 1e-12
            print(f"class-equal boot {ck}/{r}: point={x['point']:+.6f} ci={x['bootstrap_ci95']}")
    out["per_source_final"] = per_source(cd, pw, pu)
    out["per_source_best"] = per_source(cdata["best"], pbw, pbu)
    try:
        ml = voxel_ml(cases)
        out["voxel_ml_by_case"] = ml
        out["voxel_ml_method"] = (
            "GT 与 W/U pred_final NIfTI 头 zooms 乘积 /1000（三者 shape/zooms 断言一致）；"
            "best 预测同网格，沿用同一换算"
        )
    except Exception as e:  # 读不到就只报体素
        ml = None
        out["voxel_ml_error"] = repr(e)
    out["fp_final"] = fp_analysis(cd, ml)
    out["fp_best"] = fp_analysis(cdata["best"], ml)
    out["inputs"] = {
        "per_cell": ["eval/e1c_gate_eval_per_cell.json", "eval/e1c_gate_eval_per_cell_best.json"],
        "summary": ["eval/e1c_gate_eval_summary.json", "eval/e1c_gate_eval_summary_best.json"],
        "amos_meta": str(AMOS_META),
        "gate_report": GATE_REPORT.name,
        "numpy": np.__version__,
        "scipy": __import__("scipy").__version__,
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"-> {OUT}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
