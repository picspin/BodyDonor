#!/usr/bin/env python3
"""切片 2 / B1+B2：有效校准清单 + 描述性校准报告（只读结果，不跑推理）。

输入（`scripts/run_slice2_mr_calib.py` 产物 + 重建产物）：
- `slice2_eval/{chaos_old,chaos_new,amos_calib}_results.json`
- `chaos_nii_v2/v2_mr_geometry/convert_report.json`、`version.json`
- `eval/oblique_series_quarantine.json`（历史残差，保留）

输出（`--out-dir`）：
- `valid_calib.json`：逐例几何状态 / 推理资格 / 评分资格 / 跳过原因；有效清单与
  有效样本数（不预设 50）。
- `descriptive.md`：描述性校准报告（AMOS 与 CHAOS 分开；四器官跨集对照）。

纪律（方案 B1/B2）：
- 几何通过不等于进入校准：仍须过 MIN_SLICES（<30 层照旧排除）。
- 冻结名单 `eval/mri_calib.txt` 只读，不删 ID。
- AMOS 30 例门禁不参与阈值调整，只作描述性报告。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
N1_DATA = Path.home() / "data/BodyDonor/downloads/n1"
CALIB_LIST = PROJECT_ROOT / "eval/mri_calib.txt"
MIN_SLICES = 30
COMMON4 = ("liver", "kidney_right", "kidney_left", "spleen")


def _load(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _calib_ids() -> list[tuple[str, str]]:
    out = []
    for raw in CALIB_LIST.read_text(encoding="utf-8").splitlines():
        if raw.strip() and not raw.startswith("#"):
            cid, src = raw.split("\t")[:2]
            out.append((cid, src))
    return out


def _dist(values: list[float]) -> dict:
    vals = sorted(values)
    if not vals:
        return {"n": 0}
    return {
        "n": len(vals),
        "mean": statistics.fmean(vals),
        "median": statistics.median(vals),
        "min": vals[0],
        "max": vals[-1],
        "sd": statistics.stdev(vals) if len(vals) > 1 else 0.0,
    }


def _pct(vals: list[float], p: float) -> float | None:
    """线性插值分位数（与 N1-7 基线同法）；n<2 返回 None（不硬算）。"""
    if len(vals) < 2:
        return None
    s = sorted(vals)
    k = (len(s) - 1) * p
    f = int(k)
    return s[f] + (s[min(f + 1, len(s) - 1)] - s[f]) * (k - f)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--slice2-dir", type=Path, default=N1_DATA / "slice2_eval")
    ap.add_argument("--v2-dir", type=Path, default=N1_DATA / "chaos_nii_v2/v2_mr_geometry")
    args = ap.parse_args()
    out_dir = args.slice2_dir

    old = _load(out_dir / "chaos_old_results.json").get("results", {})
    new = _load(out_dir / "chaos_new_results.json").get("results", {})
    amos = _load(out_dir / "amos_calib_results.json").get("results", {})
    conv = _load(args.v2_dir / "convert_report.json")
    ver = _load(args.v2_dir / "version.json")
    quarantine = _load(PROJECT_ROOT / "eval/oblique_series_quarantine.json")
    old_residual = {s["case_id"]: s["max_residual_mm"] for s in quarantine.get("series", [])}
    geo = {f"{case}_{seq}": e for case, seqs in conv.items() for seq, e in seqs.items()}
    from bodydonor.chaos_mr_geometry import (
        ChaosSourceError,
        check_version_threshold,
        series_acceptance_failures,
    )

    try:  # 阈值以冻结常量为准；version.json 被改动即拒绝整份报告
        check_version_threshold(ver)
    except ChaosSourceError as exc:
        print(f"[report] 拒绝：{exc}", file=sys.stderr)
        return 1

    def geometry_status(cid: str) -> tuple[str, str | None, float | None]:
        """返回 (状态, 原因, 修复后残差)；missing 与 failed 同样 fail-closed。"""
        if not cid.startswith("chaos_"):
            return "not_applicable", "AMOS MRI：本切片未改动其转换入口（几何沿用既有路径）", None
        key = cid.removeprefix("chaos_")
        e = geo.get(key)
        if e is None:
            return "missing", "修复版产物缺失（convert_report 无该例）", None
        r = e.get("residual_after_mm")
        bad = series_acceptance_failures(e)
        if not bad:
            return "passed", None, r
        return "failed", "验收未通过：" + "；".join(bad), r

    def fingerprint_status(cid: str, rec: dict | None) -> tuple[str, str | None]:
        """结果 input/gt 指纹 vs convert_report image/label 指纹（仅 CHAOS）。

        判定与 `chaos_record_eligibility`（build/supplement 共用）同源 fail-closed：
        指纹记录齐全且一致才 matched；缺失或任一不一致 → mismatch 排除
        （gt_unrecorded 准入路径已退役；正式结果 2027-01-02 刷新后 90 例全部带
        gt_sha256）。
        """
        if not cid.startswith("chaos_") or rec is None:
            return "not_applicable", None
        e = geo.get(cid.removeprefix("chaos_")) or {}
        img, gt = rec.get("input_sha256"), rec.get("gt_sha256")
        if not img or img != e.get("image_sha256"):
            return "mismatch", "结果 input_sha256 与 convert_report image_sha256 不一致或缺失"
        if not gt:
            return "mismatch", "结果未记录 gt_sha256（不可核验，与不一致同级排除）"
        if gt != e.get("label_sha256"):
            return "mismatch", "结果 gt_sha256 与 convert_report label_sha256 不一致"
        return "matched", None

    def slices_mismatch(cid: str, n: int) -> str | None:
        """N1：CHAOS 记录层数须与 convert_report 已验收 n_slices 一致（AMOS not_applicable）。"""
        if not cid.startswith("chaos_"):
            return None
        conv_n = (geo.get(cid.removeprefix("chaos_")) or {}).get("n_slices")
        if conv_n != n:
            return f"记录层数 {n} 与 convert_report 已验收层数 {conv_n} 不一致（不可核验，排除）"
        return None

    def has_score(rec: dict) -> bool:
        m = rec.get("mean")
        return isinstance(m, (int, float)) and math.isfinite(m)

    per_case: dict[str, dict] = {}
    for cid, src in _calib_ids():
        g_status, g_reason, g_res = geometry_status(cid)
        # 推理资格：需要结果记录且非 error
        rec = amos.get(cid) if src == "amos_mri" else new.get(cid)
        if rec is None:
            i_status, i_reason = "not_run", "推理结果缺失（本轮未跑）"
            n_slices = None
        elif "error" in rec:
            i_status, i_reason = "failed", rec["error"][:300]
            n_slices = rec.get("n_slices")
        else:
            n_slices = rec.get("n_slices")
            i_status, i_reason = "passed", None
        f_status, f_reason = fingerprint_status(cid, rec)
        # 评分资格：MIN_SLICES（<30 排除）、几何状态、输入指纹、可核验层数与有效分数
        if i_status != "passed":
            s_status, s_reason = "not_eligible", "推理未完成"
        elif n_slices is None:
            s_status, s_reason = "excluded", "层数不可核验（记录无 n_slices）"
        elif slices_mismatch(cid, n_slices):
            s_status, s_reason = "excluded", slices_mismatch(cid, n_slices)
        elif n_slices < MIN_SLICES:
            s_status, s_reason = (
                "excluded",
                f"层数 {n_slices} < MIN_SLICES={MIN_SLICES}（几何通过不绕过层数门禁）",
            )
        elif g_status in ("failed", "missing"):
            s_status, s_reason = "excluded", f"几何未通过（{g_status}）"
        elif f_status == "mismatch":
            s_status, s_reason = "excluded", f"输入指纹不一致：{f_reason}"
        elif not has_score(rec):
            s_status, s_reason = "excluded", "有效分数缺失（记录无 mean 或非有限值）"
        else:
            s_status, s_reason = "scored", None
        per_case[cid] = {
            "source": src,
            "n_slices": n_slices,
            "geometry": {
                "status": g_status,
                "reason": g_reason,
                "residual_after_mm": g_res,
                "residual_before_mm": old_residual.get(cid),
            },
            "inference": {"status": i_status, "reason": i_reason},
            "score": {"status": s_status, "reason": s_reason},
            "fingerprint": {"status": f_status, "reason": f_reason},
            "mean_dice": rec.get("mean") if rec and "mean" in rec else None,
            "per_class": rec.get("per_class") if rec else None,
            "input_sha256": rec.get("input_sha256") if rec else None,
        }

    valid = [c for c, v in per_case.items() if v["score"]["status"] == "scored"]
    dup = {
        "amos_mri": [c for c in valid if c.startswith("amos_")],
        "chaos_mri": [c for c in valid if c.startswith("chaos_")],
    }
    # 观察集（不是校准）：修复版 CHAOS 中不在冻结名单的 series（如 T2SPIR、
    # 未进 calib 的 T1DUAL）。只作配对跨序列观察，不进有效校准清单。
    observation: dict[str, dict] = {}
    for cid, rec in new.items():
        if cid in per_case or "mean" not in rec:
            continue
        g_status, g_reason, g_res = geometry_status(cid)
        f_status, f_reason = fingerprint_status(cid, rec)
        n = rec.get("n_slices")
        if n is None:
            observation[cid] = {
                "status": "excluded",
                "reason": "层数不可核验（记录无 n_slices）",
                "mean_dice": None,
                "n_slices": None,
                "geometry": g_status,
            }
        elif slices_mismatch(cid, n):
            observation[cid] = {
                "status": "excluded",
                "reason": slices_mismatch(cid, n),
                "mean_dice": None,
                "n_slices": n,
                "geometry": g_status,
            }
        elif not has_score(rec):
            observation[cid] = {
                "status": "excluded",
                "reason": "有效分数非有限值",
                "mean_dice": None,
                "n_slices": n,
                "geometry": g_status,
            }
        elif n < MIN_SLICES:
            observation[cid] = {
                "status": "excluded",
                "reason": f"层数 {n} < MIN_SLICES={MIN_SLICES}",
                "mean_dice": None,
                "n_slices": n,
                "geometry": g_status,
            }
        elif g_status in ("failed", "missing") or f_status == "mismatch":
            observation[cid] = {
                "status": "excluded",
                "reason": f"几何未通过（{g_status}）"
                if g_status in ("failed", "missing")
                else f"输入指纹不一致：{f_reason}",
                "mean_dice": None,
                "n_slices": n,
                "geometry": g_status,
            }
        else:
            observation[cid] = {
                "status": "observed",
                "reason": None,
                "mean_dice": rec["mean"],
                "per_class": rec.get("per_class"),
                "n_slices": n,
                "geometry": g_status,
                "residual_after_mm": g_res,
                "fingerprint": f_status,
            }

    # N8：注记计数按本次输入动态生成（不硬编码）
    def _fp_tally(statuses: list[str]) -> dict[str, int]:
        return {k: statuses.count(k) for k in ("matched", "mismatch")}

    all_recs = [r for grp in (old, new, amos) for r in grp.values() if isinstance(r, dict)]
    fp_counts = {
        "frozen_chaos": _fp_tally(
            [
                v["fingerprint"]["status"]
                for c, v in per_case.items()
                if c.startswith("chaos_") and v["fingerprint"]["status"] != "not_applicable"
            ]
        ),
        "observation": _fp_tally([fingerprint_status(c, new[c])[0] for c in observation]),
        "results_with_gt_sha256": sum(1 for r in all_recs if r.get("gt_sha256")),
        "results_total": len(all_recs),
    }

    # 版本记录（A4）：内容哈希 + 转换版本 + 教师权重 + 推理配置
    version_record = {
        "calibration_version": "v2_mr_geometry_calib（切片 2）",
        "frozen_list": {
            "path": "eval/mri_calib.txt",
            "ids": len(per_case),
            "note": "冻结名单保留、未删 ID；有效清单由几何+准入规则生成",
        },
        "conversion": ver,
        "inputs": {c: v["input_sha256"] for c, v in per_case.items() if v["input_sha256"]},
        "teacher": "TotalSegmentator 2.10.0 total_mr",
        "inference_config": "run_total(task=total_mr, device=gpu, modality=MR)；逐例 GPU 锁串行",
        "valid_calib_ids": valid,
        "valid_calib_hash": hashlib.sha256("\n".join(valid).encode()).hexdigest()[:16],
        "n_valid": len(valid),
        "gt_fingerprint_note": "指纹准入 fail-closed：input_sha256/gt_sha256 缺失或任一与 "
        "convert_report 不一致一律 mismatch 排除（gt_unrecorded 准入路径已退役）。本次输入："
        f"结果记录带 gt_sha256 {fp_counts['results_with_gt_sha256']}/{fp_counts['results_total']}；"
        f"冻结名单 CHAOS matched {fp_counts['frozen_chaos']['matched']}/"
        f"{sum(fp_counts['frozen_chaos'].values())}；观察集 matched "
        f"{fp_counts['observation']['matched']}/{sum(fp_counts['observation'].values())}"
        "（计数按本次输入动态生成，逐例状态见 cases/observation_cases）。",
        "gt_fingerprint_counts": fp_counts,
        "n_frozen": len(per_case),
        "observation_cases": observation,
        "observation_note": "观察集不进有效校准清单：CHAOS T2SPIR 与未进冻结名单的 T1DUAL，"
        "只作同一患者配对跨序列观察，不是独立外部验证。",
    }
    (out_dir / "valid_calib.json").write_text(
        json.dumps(
            {"version_record": version_record, "cases": per_case}, ensure_ascii=False, indent=1
        ),
        encoding="utf-8",
    )

    # ---- 描述性报告 ----
    lines: list[str] = []
    lines.append("# 切片 2 描述性校准报告（B2，先于任何三档数值）\n")
    lines.append(f"生成：`scripts/build_slice2_calib_report.py`；输入目录 `{out_dir}`。")
    lines.append("本报告只描述现状，**不启用任何新阈值、不改冻结清单、不调 gate**。\n")
    lines.append("## 1. 有效校准清单（B1）\n")
    lines.append("| 来源 | 冻结名单 | 几何通过 | 推理完成 | 评分有效 |")
    lines.append("|---|---|---|---|---|")
    for src in ("amos_mri", "chaos_mri"):
        ids = [c for c, v in per_case.items() if v["source"] == src]
        g = sum(1 for c in ids if per_case[c]["geometry"]["status"] in ("passed", "not_applicable"))
        i = sum(1 for c in ids if per_case[c]["inference"]["status"] == "passed")
        s = sum(1 for c in ids if per_case[c]["score"]["status"] == "scored")
        lines.append(f"| {src} | {len(ids)} | {g} | {i} | {s} |")
    lines.append(
        f"\n有效校准样本 **{len(valid)}** 例（不预设 50）：AMOS {len(dup['amos_mri'])} + "
        f"CHAOS T1DUAL {len(dup['chaos_mri'])}。跳过原因逐例见 `valid_calib.json`。\n"
    )
    skip_rows = [
        (c, v["score"]["reason"]) for c, v in per_case.items() if v["score"]["status"] != "scored"
    ]
    if skip_rows:
        lines.append("| 跳过病例 | 原因 |")
        lines.append("|---|---|")
        for c, r in skip_rows:
            lines.append(f"| {c} | {r} |")
        lines.append("")

    def _means(ids: list[str]) -> list[float]:
        return [per_case[c]["mean_dice"] for c in ids if per_case[c]["mean_dice"] is not None]

    amos_ids = [c for c in valid if c.startswith("amos_")]
    chaos_t1 = [c for c in valid if c.endswith("_T1DUAL")]
    obs_t2 = [
        c for c, v in observation.items() if v["status"] == "observed" and c.endswith("_T2SPIR")
    ]
    chaos_t2 = obs_t2
    lines.append("## 2. 描述性统计（按来源/序列分开，不混成单一分数）\n")
    lines.append("| 集合 | n | mean | median | min | max | sd | p10 | p25 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")

    def _means_obs(ids: list[str]) -> list[float]:
        return [observation[c]["mean_dice"] for c in ids if observation[c]["mean_dice"] is not None]

    for name, ids, mean_fn in (
        ("AMOS MRI calib（14 器官）", amos_ids, _means),
        ("CHAOS T1DUAL（4 器官，校准）", chaos_t1, _means),
        ("CHAOS T2SPIR（4 器官，观察）", chaos_t2, _means_obs),
    ):
        m = mean_fn(ids)
        d = _dist(m)
        if d["n"]:
            p10, p25 = _pct(m, 0.10), _pct(m, 0.25)
            lines.append(
                f"| {name} | {d['n']} | {d['mean']:.4f} | {d['median']:.4f} | "
                f"{d['min']:.4f} | {d['max']:.4f} | {d['sd']:.4f} | "
                f"{'-' if p10 is None else f'{p10:.4f}'} | "
                f"{'-' if p25 is None else f'{p25:.4f}'} |"
            )
        else:
            lines.append(f"| {name} | 0 | - | - | - | - | - | - | - |")
    lines.append("")

    def _per_class(ids: list[str], classes: tuple[str, ...]) -> dict[str, dict]:
        out = {}
        for cls in classes:
            vals = [
                per_case[c]["per_class"][cls]
                for c in ids
                if per_case[c]["per_class"] and cls in per_case[c]["per_class"]
            ]
            if vals:
                out[cls] = {"n": len(vals), "mean": statistics.fmean(vals)}
        return out

    amos_classes = sorted({k for c in amos_ids for k in (per_case[c]["per_class"] or {})})
    lines.append("### 2.1 逐类（AMOS 14 器官）\n")
    lines.append("| 类 | n | mean Dice |")
    lines.append("|---|---|---|")
    for cls, v in sorted(
        _per_class(amos_ids, tuple(amos_classes)).items(), key=lambda kv: kv[1]["mean"]
    ):
        lines.append(f"| {cls} | {v['n']} | {v['mean']:.4f} |")
    lines.append("")
    lines.append("### 2.2 共同四器官跨数据集对照（AMOS / CHAOS T1DUAL / CHAOS T2SPIR）\n")
    lines.append(
        "| 类 | AMOS n | AMOS mean | CHAOS T1 n | CHAOS T1 mean | CHAOS T2 n | CHAOS T2 mean |"
    )
    lines.append("|---|---|---|---|---|---|---|")

    def _per_class_obs(ids: list[str], classes: tuple[str, ...]) -> dict[str, dict]:
        out = {}
        for cls in classes:
            vals = [
                observation[c].get("per_class", {}).get(cls)
                for c in ids
                if observation[c].get("per_class") and cls in observation[c]["per_class"]
            ]
            vals = [v for v in vals if v is not None]
            if vals:
                out[cls] = {"n": len(vals), "mean": statistics.fmean(vals)}
        return out

    a4, t14 = _per_class(amos_ids, COMMON4), _per_class(chaos_t1, COMMON4)
    t24 = _per_class_obs(chaos_t2, COMMON4)
    for cls in COMMON4:
        a, b, c = a4.get(cls), t14.get(cls), t24.get(cls)
        lines.append(
            "| {} | {} | {} | {} | {} | {} | {} |".format(
                cls,
                a["n"] if a else 0,
                f"{a['mean']:.4f}" if a else "-",
                b["n"] if b else 0,
                f"{b['mean']:.4f}" if b else "-",
                c["n"] if c else 0,
                f"{c['mean']:.4f}" if c else "-",
            )
        )
    lines.append("")
    lines.append(
        "说明：CHAOS 与 AMOS 的类名对齐仅限四器官；CHAOS T1DUAL/T2SPIR 是同一批"
        "患者的两个序列，T2SPIR 只作配对跨序列观察，**不构成患者独立外部验证**。"
        "AMOS 30 例门禁（eval/mri_gate.txt）不参与本报告的任何阈值调整。\n"
    )

    # 修复前后对照（仅 T1DUAL，同一序列）。资格判定与 per_case/observation 同源
    # （几何 + 指纹）：几何失败/指纹不匹配的新结果不进差值；短序列（<MIN_SLICES）
    # 有意保留在本附报（不进有效校准清单）。
    def pair_eligible(cid: str, n_rec: dict) -> tuple[bool, str | None]:
        if cid in per_case:
            v = per_case[cid]
            if v["geometry"]["status"] in ("failed", "missing"):
                return False, f"几何未通过（{v['geometry']['status']}）"
            if v["fingerprint"]["status"] == "mismatch":
                return False, f"输入指纹不一致：{v['fingerprint']['reason']}"
            if "error" in (n_rec or {}):
                return False, "新结果为 error 记录"
            return True, None
        g_status, _, _ = geometry_status(cid)
        f_status, f_reason = fingerprint_status(cid, n_rec or None)
        if g_status in ("failed", "missing"):
            return False, f"几何未通过（{g_status}）"
        if f_status == "mismatch":
            return False, f"输入指纹不一致：{f_reason}"
        if "error" in (n_rec or {}):
            return False, "新结果为 error 记录"
        return True, None

    pairs = []
    n_pair_ineligible: list[tuple[str, str]] = []
    for cid in sorted(old, key=lambda c: (int(c.removeprefix("chaos_").split("_")[0]), c)):
        o = old.get(cid) or {}
        n = new.get(cid) or {}
        if "mean" in o and "mean" in n:
            ok, why = pair_eligible(cid, n)
            if not ok:
                n_pair_ineligible.append((cid, why or "不合格"))
                continue
            pairs.append((cid, o["mean"], n["mean"], n["mean"] - o["mean"]))
    if pairs:
        lines.append("## 3. 几何修复前后的模型表现（独立结论，不作几何通过判据）\n")
        lines.append("| 病例 | 旧转换 mean | 修复版 mean | 差 |")
        lines.append("|---|---|---|---|")
        for cid, a, b, d in pairs:
            lines.append(f"| {cid} | {a:.4f} | {b:.4f} | {d:+.4f} |")
        deltas = [d for *_, d in pairs]
        lines.append(
            f"\n配对 n={len(pairs)}，差值 mean {statistics.fmean(deltas):+.4f}、"
            f"median {statistics.median(deltas):+.4f}、范围 "
            f"{min(deltas):+.4f}…{max(deltas):+.4f}。\n"
        )
        if n_pair_ineligible:
            lines.append("不合格未进差值（几何/指纹资格判定同 per_case）：\n")
            lines.append("| 病例 | 原因 |")
            lines.append("|---|---|")
            for cid, why in n_pair_ineligible:
                lines.append(f"| {cid} | {why} |")
            lines.append("")
        lines.append(
            "残差已修复到 < 1e-3 mm 的 series 上，Dice 变化方向与量级如上；"
            "这是教师模型在新几何上的表现结论，几何通过与否由 A3 残差独立判定。\n"
        )

    (out_dir / "descriptive.md").write_text("\n".join(lines), encoding="utf-8")
    print(
        f"[report] valid={len(valid)} (amos={len(dup['amos_mri'])}, chaos={len(dup['chaos_mri'])}) "
        f"-> {out_dir / 'valid_calib.json'}, {out_dir / 'descriptive.md'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
