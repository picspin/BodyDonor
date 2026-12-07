#!/usr/bin/env python3
# ruff: noqa: SIM112 — nnU-Net 环境变量名就是小驼峰（nnUNet_raw 等）
"""e1c 前置任务 4(a) 训练级复现检查：真实加权 trainer + 真实 Dataset501 数据，
同 manifest 同种子跑两次 N 步 train_step，比较损失轨迹（GPU，持 GPU 锁）。

- 输出目录指向临时 nnUNet_results（不碰真实结果目录）。
- nnUNet_n_proc_DA=0 → SingleThreadedAugmenter（多进程增强的 worker 种子不可控）。
- 用法（.venv-nnunet）：
    PYTHONPATH=src:scripts python scripts/e1c_determinism_check.py --steps 50 --out <json>
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = Path.home() / "data/BodyDonor"
os.environ["nnUNet_raw"] = str(DATA / "nnUNet_raw")
os.environ["nnUNet_preprocessed"] = str(DATA / "nnUNet_preprocessed")
os.environ["nnUNet_results"] = tempfile.mkdtemp(prefix="e1c-det-")
os.environ["nnUNet_compile"] = "false"
os.environ["nnUNet_n_proc_DA"] = "0"
for p in (ROOT / "src", ROOT / "scripts"):
    sys.path.insert(0, str(p))

import torch  # noqa: E402
from batchgenerators.utilities.file_and_folder_operations import load_json  # noqa: E402
from nnunet_trainers.nnunet_trainer_bd_weighted import nnUNetTrainer_BDWeighted  # noqa: E402

from bodydonor.e1b_trainer import seed_everything  # noqa: E402
from bodydonor.gpu_lock import acquire  # noqa: E402

PRE = DATA / "nnUNet_preprocessed/Dataset501_BodyDonorDistill"


def run_once(manifest: Path, seed: int, steps: int) -> list[float]:
    os.environ["BD_WEIGHT_MANIFEST"] = str(manifest)
    os.environ["BD_SEED"] = str(seed)
    plans = load_json(str(PRE / "nnUNetPlans.json"))
    plans["continue_training"] = False  # nnUNetTrainer.__init__ 会 pop 此键
    tr = nnUNetTrainer_BDWeighted(plans, "3d_lowres", 0, load_json(str(PRE / "dataset.json")),
                                  torch.device("cuda"))
    tr.initialize()  # BD_SEED → seed_everything 在建网络前
    seed_everything(seed)  # 数据加载/增强前再固定一次（建网络消耗的 RNG 两次相同，冗余但无害）
    tr.dataloader_train, _ = tr.get_dataloaders()
    tr.network.train()
    losses = [float(tr.train_step(next(tr.dataloader_train))["loss"]) for _ in range(steps)]
    del tr
    torch.cuda.empty_cache()
    return losses


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", type=Path, default=ROOT / "eval/e1b_weight_manifest_v2.json")
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--steps", type=int, default=50)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    lock = acquire(DATA / ".gpu.lock", reason="batch", task="nnunet",
                   job_id=f"e1c-det-{os.getpid()}", wait=30)
    if lock is None:
        print("GPU 锁被占，中止", file=sys.stderr)
        return 3
    try:
        t0 = time.monotonic()
        a = run_once(args.manifest, args.seed, args.steps)
        b = run_once(args.manifest, args.seed, args.steps)
        diff = [abs(x - y) for x, y in zip(a, b, strict=True)]
        rec = {"manifest": str(args.manifest), "seed": args.seed, "steps": args.steps,
               "run_a": a, "run_b": b, "max_abs_diff": max(diff),
               "first_diff_step": next((i for i, d in enumerate(diff) if d > 0), None),
               "elapsed_s": round(time.monotonic() - t0, 1)}
        args.out.write_text(json.dumps(rec, indent=1), encoding="utf-8")
        print(f"max_abs_diff={rec['max_abs_diff']} first_diff_step={rec['first_diff_step']} "
              f"elapsed={rec['elapsed_s']}s")
    finally:
        lock.release()
    return 0


if __name__ == "__main__":
    sys.exit(main())
