"""N1-F2：CHAOS 泛化层全部 20 例重跑（T1DUAL + T2SPIR）。

称呼订正（切片 2 / A5）：「CHAOS gate」不是门禁——CHAOS T1DUAL 属 calib，
正式 MR gate 是 AMOS 30 例（eval/mri_gate.txt）。本脚本的输出仅是泛化观察，
不参与任何阈值/准入判定。

与 B1 同口径：run_total 直调（JSON runner，GPU），DB trial counter bypassed
（N1-5 实录：chaos.db 试用月度上限 20 已满，run_gate_rest.sh 先例同路径）。
门禁口径：scan+commit 正常走（selected 为空 = 层数 <30 排除，记 exclusion 不算 0）。
Dice：TS per-class mask vs 修复后 GT（name-aligned，dice_per_class）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# 只在作为脚本运行时指向 total-mr worktree：nnU-Net 外部 trainer 发现会 import
# scripts/ 全部模块，顶层改 sys.path 会让训练进程的 bodydonor 解析到别的 worktree
if __name__ == "__main__":
    sys.path.insert(0, "/home/gogvf/work/BodyDonor-total-mr/src")

import nibabel as nib  # noqa: E402
import numpy as np  # noqa: E402

from bodydonor.config import DatabaseConfig, Settings  # noqa: E402
from bodydonor.gpu_lock import acquire  # noqa: E402
from bodydonor.holdout import dice_per_class  # noqa: E402
from bodydonor.nifti_geom import assert_affine_match  # noqa: E402
from bodydonor.segmentation import run_total  # noqa: E402

CHAOS_DIR = Path("/home/gogvf/data/BodyDonor/downloads/n1/chaos_nii")


def _require_legacy_opt_in(cond: str, dest: str) -> None:
    """历史复现入口只读 legacy chaos_nii/：须显式 CHAOS_ALLOW_LEGACY=1 才放行，
    新研究默认走 bodydonor.chaos_mr_geometry.resolve_chaos_nifti_dir()（v2）。"""
    import os

    if os.environ.get("CHAOS_ALLOW_LEGACY") != "1":
        raise SystemExit(
            f"{cond} 是 legacy 只读归档（{dest}）；历史复现请设 CHAOS_ALLOW_LEGACY=1，"
            "新研究默认用 chaos_nii_v2/v2_mr_geometry/"
        )


N1_DATA = Path("/home/gogvf/data/BodyDonor/downloads/n1")


def _frozen_paths():
    """共享冻结名单/判定（src/bodydonor/frozen_paths.py）：按文件加载——本脚本 sys.path
    指向 total-mr worktree，其 bodydonor 包不含该模块。"""
    import importlib.util

    f = Path(__file__).resolve().parents[1] / "src/bodydonor/frozen_paths.py"
    spec = importlib.util.spec_from_file_location("_bd_frozen_paths", f)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _guard_roots() -> list[Path]:
    """共享名单（含 v2_mr_geometry，N3）+ 本脚本的归档/legacy 常量。"""
    return [*_frozen_paths().frozen_roots(N1_DATA), MRI_GATE_ARCHIVE, CHAOS_DIR]


def _check_target(path: Path, what: str) -> None:
    fp = _frozen_paths()
    g = fp.frozen_hit(path, _guard_roots())
    if g is not None:
        raise SystemExit(f"{what}={Path(path).resolve()} 在冻结输入/只读归档 {g} 内，拒绝")


# mri_gate/ 是历史归档（results/summary/jsonl/DB/storage/ts_out_f2）：只读，本脚本绝不写入
MRI_GATE_ARCHIVE = Path("/home/gogvf/data/BodyDonor/downloads/n1/mri_gate")


def _legacy_out_paths() -> dict[str, Path]:
    """opt-in 后的输出全部落 CHAOS_LEGACY_OUT（独立新目录，不得在归档树或 legacy 输入树内）。"""
    import os

    raw = os.environ.get("CHAOS_LEGACY_OUT")
    if not raw:
        raise SystemExit(
            "历史复现须设 CHAOS_LEGACY_OUT=<独立新目录>；mri_gate/ 归档只作输入、不写回"
        )
    out = Path(raw).expanduser().resolve()
    _check_target(out, "CHAOS_LEGACY_OUT")
    paths = {
        "root": out,
        "data": out / "run_data",
        "ts_out": out / "ts_out_f2",
        "results": out / "chaos_results.json",
        "summary": out / "chaos_summary.json",
        # 逐例增量落盘：断线重跑时跳过已完成例（只读本目录，不读归档 jsonl）
        "cases_jsonl": out / "chaos_rerun_f2_cases.jsonl",
    }
    for k, p in paths.items():  # N4：具体写入目标（含预置符号链接）先于一切写盘核验
        _check_target(p, f"CHAOS_LEGACY_OUT/{k}")
    return paths


# 共享 GPU 锁（与 segment_series 的 run_data 锁不同；批量推理互斥须用同一把）
SHARED_GPU_LOCK = Path("/home/gogvf/data/BodyDonor/.gpu.lock")

C2T = {63: "liver", 126: "kidney_right", 189: "kidney_left", 252: "spleen"}
# per-class TS NIfTI 文件名 -> CHAOS 标签值
T2C = {v: k for k, v in C2T.items()}


def main() -> None:
    _require_legacy_opt_in("CHAOS 泛化观察跑分", str(CHAOS_DIR))
    paths = _legacy_out_paths()
    data_dir, ts_out_root, cases_jsonl = paths["data"], paths["ts_out"], paths["cases_jsonl"]
    data_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(
        data_dir=data_dir, database=DatabaseConfig(url=f"sqlite:///{data_dir}/chaos.db")
    )
    results = {}
    n_run = n_skip = n_err = 0
    done = {}
    if cases_jsonl.exists():
        for line in cases_jsonl.read_text().splitlines():
            rec = json.loads(line)
            done[rec["cid"]] = rec["result"]
        print(f"resume: {len(done)} cases already recorded", flush=True)
    for seq in ("T1DUAL", "T2SPIR"):
        for img in sorted(CHAOS_DIR.glob(f"chaos_*_{seq}_image.nii.gz")):
            cid = img.name.replace("_image.nii.gz", "")
            lab_p = CHAOS_DIR / img.name.replace("_image.nii.gz", "_label.nii.gz")
            if cid in done and "mean" in done[cid]:
                results[cid] = done[cid]
                n_run += 1
                print(f"{cid} RESUMED mean={done[cid]['mean']:.4f}", flush=True)
                continue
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
                out_dir = ts_out_root / cid
                _check_target(out_dir, "ts_out_f2/<cid>")  # N4
                out_dir.mkdir(parents=True, exist_ok=True)
                job_id = f"f2-{cid}"
                lock = acquire(
                    SHARED_GPU_LOCK,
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
            with cases_jsonl.open("a") as fh:  # 逐例增量落盘（断线可续跑）
                fh.write(json.dumps({"cid": cid, "result": results[cid]}) + "\n")

    # 逐序列统计（仅计入跑分例，excluded 不进 mean/min/max）
    summary = {"sequences": {}, "notes": []}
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
    summary["notes"] = [
        "N1 裁决轮重跑（2026-12-04）：A-prime 数据修复（NIfTI 体数据 .T，affine 手性修正）"
        "+ F1/F2 裁决后的评分口径（GT 最近邻重采样到 pred 网格 + affine 守卫），"
        "入口 scripts/run_chaos_gate.sh → rerun_chaos_gate_f2.py。旧 2026-11-27 的 "
        "mean~0.002 结论作废（几何 bug 非模型失效）。excluded 例（层数 <30 被门禁排除）"
        "不计入 mean/min/max。",
    ]
    paths["results"].write_text(json.dumps(results, indent=1))
    paths["summary"].write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(f"F2DONE run={n_run} skipped={n_skip} err={n_err}")


if __name__ == "__main__":
    main()
