#!/usr/bin/env python3
"""e1a 推理（M7-NEXT-PLAN §1.3 第 3/4 步）：calib 教师推理 + train S0 学生推理。

两个子命令，均 GPU 锁全程持锁（bodydonor.gpu_lock）：

- calib-teacher：对冻结 calib 集跑 TS total（教师 mask，供 reliability 推导）。
  输出落 ~/data/BodyDonor/calib/amos22_ct/{case}/ts_out/（每类一个 NIfTI，
  与训练池 ts_out 目录布局一致）；逐 case 写 source.json（attestation=asserted，
  evidence=run_output，distill_data.write_teacher_source_json 同源）。
- train-student：对冻结 train 池跑 S0 学生推理（checkpoint 固定为 DB 中
  gate_status=passed 的最新 ModelVersion 的 weights_key）。输出落
  ~/data/BodyDonor/student_train/pred/{case}.nii.gz（单标签体 1-15，与
  student_holdout/pred 同格式）。

教师-学生 raw Dice 的计算（freeze 与 manifest 步骤）不在本脚本。

用法：
    .venv-nnunet/bin/python scripts/run_e1a_inference.py calib-teacher
    .venv-nnunet/bin/python scripts/run_e1a_inference.py train-student
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from scripts.run_nnunet_stage2b import (  # noqa: E402
    NNUNET_BIN,
    NNUNET_ENV,
)

from bodydonor.config import load_settings  # noqa: E402
from bodydonor.distill_data import (  # noqa: E402
    write_teacher_source_json,
)

CALIB_ROOT = Path.home() / "data/BodyDonor/calib/amos22_ct"
STUDENT_TRAIN_DIR = Path.home() / "data/BodyDonor/student_train"
STUDENT_TRAIN_PRED = STUDENT_TRAIN_DIR / "pred"
STUDENT_TRAIN_INPUT = STUDENT_TRAIN_DIR / "input"
SPLIT_PATH = PROJECT_ROOT / "eval" / "e1a_calib_split.json"
SUMMARY_DIR = Path.home() / "data/BodyDonor/calib"


def _require_calib_split() -> list[str]:
    if not SPLIT_PATH.exists():
        print(f"calib_split.json 缺失：{SPLIT_PATH}（先跑 build_e1a_calib_split.py --freeze）")
        sys.exit(1)
    doc = json.loads(SPLIT_PATH.read_text(encoding="utf-8"))
    return list(doc["case_ids"])


def calib_teacher() -> int:
    """对 calib 集跑 TS total（GPU 锁全程持锁，JSON 契约 runner）。"""
    from bodydonor.research_eval import load_research_eval, log_run_line
    from bodydonor.segmentation import run_total

    case_ids = _require_calib_split()
    settings = load_settings()
    # 直调 run_total 独立入口（diff-trigger-checklist D6）：接研究入口运行
    # 配置校验 + 结构化日志行审计（默认关时不动；校验失败 raise fail-closed）
    research_cfg = load_research_eval()
    if research_cfg.get("enabled"):
        log_run_line("scripts", "e1a-calib-teacher", research_cfg["dataset_name"],
                     research_cfg["operator"], n_cases=len(case_ids))
    n_done, n_fail = 0, 0
    failures: list[dict] = []
    for cid in case_ids:
        image_path = CALIB_ROOT / cid / f"{cid}.nii.gz"
        out_dir = CALIB_ROOT / cid / "ts_out"
        if not image_path.exists():
            failures.append({"case_id": cid, "reason": "image 缺失"})
            print(f"FAIL {cid}（image 缺失）")
            continue
        if out_dir.exists() and any(out_dir.glob("*.nii.gz")):
            n_done += 1
            continue
        try:
            lock_path = settings.resolved_data_dir / ".gpu.lock"
            from bodydonor.gpu_lock import acquire

            with acquire(lock_path, reason="batch", task="total",
                         job_id=f"e1a-calib-{cid}", wait=1800):
                run_total(image_path, out_dir, task="total", device="gpu",
                          settings=settings, job_id=f"e1a-calib-{cid}", modality="CT")
            # 逐 case 来源清单（attestation=asserted，evidence=run_output）
            write_teacher_source_json(out_dir, cid)
            n_done += 1
            print(f"[e1a-calib-teacher] {cid} 完成 -> {out_dir}")
        except Exception as exc:  # noqa: BLE001 — 失败 case 如实记录，不静默
            n_fail += 1
            failures.append({"case_id": cid, "reason": str(exc)[:500]})
            print(f"FAIL {cid}: {str(exc)[:200]}")
    summary = {
        "n_cases": len(case_ids), "n_done": n_done, "n_failures": n_fail,
        "failures": failures,
        "teacher": "totalsegmentator", "task": "total", "modality": "ct",
        "calib_case_ids_hash": json.loads(
            SPLIT_PATH.read_text(encoding="utf-8")
        )["calib_case_ids_hash"],
    }
    SUMMARY_DIR.mkdir(parents=True, exist_ok=True)
    out = SUMMARY_DIR / "e1a_calib_teacher_inference.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[e1a-calib-teacher] {n_done}/{len(case_ids)} 完成，{n_fail} 失败 -> {out}")
    return 1 if n_fail else 0


def _s0_checkpoint(settings) -> Path:
    """S0 checkpoint（DB 中 gate_status=passed 的最新 ModelVersion weights_key）。"""
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from bodydonor import db
    from bodydonor.models import ModelVersion

    engine = db._engine(settings.database.url)
    try:
        with engine.connect() as conn:
            s = Session(conn)
            try:
                mv = (
                    s.execute(
                        select(ModelVersion)
                        .where(ModelVersion.gate_status == "passed")
                        .order_by(ModelVersion.created_at.desc())
                        .limit(1)
                    )
                    .scalars()
                    .first()
                )
            finally:
                s.close()
    finally:
        engine.dispose()
    if mv is None or not mv.weights_key:
        raise RuntimeError("无 gate_status=passed 的学生 ModelVersion（S0 无法定位）")
    ckpt = Path(mv.weights_key)
    if not ckpt.exists():
        raise RuntimeError(f"S0 checkpoint 不存在：{ckpt}")
    return ckpt


def train_student() -> int:
    """对训练池跑 S0 学生推理（nnUNetv2_predict，GPU 锁全程持锁）。"""
    from bodydonor.distill_data import build_train_pool
    from bodydonor.gpu_lock import acquire

    pool = build_train_pool()
    settings = load_settings()
    ckpt = _s0_checkpoint(settings)
    print(f"[e1a-train-student] S0 checkpoint: {ckpt}")
    env = os.environ.copy()
    env.update(NNUNET_ENV)
    env["PATH"] = str(NNUNET_BIN) + os.pathsep + env.get("PATH", "")
    n_done, n_fail = 0, 0
    failures: list[dict] = []
    for c in pool:
        out_path = STUDENT_TRAIN_PRED / f"{c.case_id}.nii.gz"
        if out_path.exists():
            n_done += 1
            continue
        if not c.image_path.exists():
            failures.append({"case_id": c.case_id, "reason": "image 缺失"})
            continue
        try:
            STUDENT_TRAIN_INPUT.mkdir(parents=True, exist_ok=True)
            STUDENT_TRAIN_PRED.mkdir(parents=True, exist_ok=True)
            for stale in STUDENT_TRAIN_INPUT.glob("*"):
                stale.unlink()
            link = STUDENT_TRAIN_INPUT / f"{c.case_id}_0000.nii.gz"
            link.symlink_to(c.image_path.resolve())
            lock_path = settings.resolved_data_dir / ".gpu.lock"
            with acquire(lock_path, reason="batch", task="student",
                         job_id=f"e1a-train-{c.case_id}", wait=1800):
                cmd = [
                    str(NNUNET_BIN / "nnUNetv2_predict"),
                    "-i", str(STUDENT_TRAIN_INPUT), "-o", str(STUDENT_TRAIN_PRED),
                    "-d", "501", "-c", "3d_lowres", "-f", "0", "-tr", "nnUNetTrainer",
                    "-npp", "1", "-nps", "1", "-device", "cuda",
                    "--disable_progress_bar",
                ]
                proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
            if proc.returncode != 0:
                raise RuntimeError(
                    f"nnUNetv2_predict exit={proc.returncode}\nstderr tail: {proc.stderr[-2000:]}"
                )
            if not out_path.exists():
                raise RuntimeError(f"predict exit 0 但输出缺失：{out_path}")
            n_done += 1
            print(f"[e1a-train-student] {c.case_id} 完成")
        except Exception as exc:  # noqa: BLE001 — 失败 case 如实记录，不静默
            n_fail += 1
            failures.append({"case_id": c.case_id, "reason": str(exc)[:500]})
            print(f"FAIL {c.case_id}: {str(exc)[:200]}")
    import hashlib

    ckpt_sha = hashlib.sha256(ckpt.read_bytes()).hexdigest()
    summary = {
        "n_cases": len(pool), "n_done": n_done, "n_failures": n_fail,
        "failures": failures,
        "s0_checkpoint": str(ckpt),
        "s0_checkpoint_sha256": ckpt_sha,
        "model_version_id": "student-nnunet-v2-distill-20261109T062920Z",
    }
    STUDENT_TRAIN_DIR.mkdir(parents=True, exist_ok=True)
    out = STUDENT_TRAIN_DIR / "e1a_train_student_inference.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[e1a-train-student] {n_done}/{len(pool)} 完成，{n_fail} 失败 -> {out}")
    return 1 if n_fail else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("calib-teacher", help="calib 集教师推理（TS total）")
    sub.add_parser("train-student", help="train 池 S0 学生推理")
    args = ap.parse_args()
    if args.cmd == "calib-teacher":
        return calib_teacher()
    return train_student()


if __name__ == "__main__":
    sys.exit(main())
