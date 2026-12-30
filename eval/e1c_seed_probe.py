#!/usr/bin/env python3
# ruff: noqa: SIM112 — nnU-Net 环境变量名就是小驼峰（nnUNet_raw 等）
"""e1c 种子对：种子接线实证探针——BD_SEED → trainer.initialize() 建网络后
network.state_dict 的 sha256（键排序，tensor 转 cpu bytes，键名一并入哈希）。

- 仿 scripts/e1c_determinism_check.py：5epochs trainer、临时 nnUNet_results、持 GPU 锁、
  env 只在 main 里设（模块顶层零副作用）。不训练、不写真实结果目录。
- 每个种子一个独立子进程（--one），父进程持锁并汇总写 JSON。
- 用法（.venv-nnunet）：
    PYTHONPATH=src:scripts python eval/e1c_seed_probe.py --out eval/e1c_seed_probe.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = Path.home() / "data/BodyDonor"
PRE = DATA / "nnUNet_preprocessed/Dataset501_BodyDonorDistill"
TRAINER = "nnUNetTrainer_BDWeighted5epochs"


def _setup_env(seed: int, manifest: Path) -> None:
    os.environ["nnUNet_raw"] = str(DATA / "nnUNet_raw")
    os.environ["nnUNet_preprocessed"] = str(DATA / "nnUNet_preprocessed")
    os.environ["nnUNet_results"] = tempfile.mkdtemp(prefix="e1c-seedprobe-")
    os.environ["nnUNet_compile"] = "false"
    os.environ["nnUNet_n_proc_DA"] = "0"
    os.environ["BD_WEIGHT_MANIFEST"] = str(manifest)
    os.environ["BD_SEED"] = str(seed)
    for p in (ROOT / "src", ROOT / "scripts"):
        sys.path.insert(0, str(p))


def state_dict_sha256(sd) -> str:
    import hashlib

    h = hashlib.sha256()
    for k in sorted(sd):
        h.update(k.encode())
        h.update(sd[k].detach().cpu().contiguous().numpy().tobytes())
    return h.hexdigest()


def probe_one(seed: int, manifest: Path) -> dict:
    _setup_env(seed, manifest)
    import torch
    from batchgenerators.utilities.file_and_folder_operations import load_json
    from nnunet_trainers.nnunet_trainer_bd_weighted import (
        nnUNetTrainer_BDWeighted5epochs as Trainer,
    )

    plans = load_json(str(PRE / "nnUNetPlans.json"))
    plans["continue_training"] = False
    tr = Trainer(plans, "3d_lowres", 0, load_json(str(PRE / "dataset.json")), torch.device("cuda"))
    tr.initialize()  # BD_SEED → seed_everything 在建网络前
    sd = tr.network.state_dict()
    return {
        "seed": seed,
        "sha256": state_dict_sha256(sd),
        "n_tensors": len(sd),
        "trainer": type(tr).__name__,
        "pid": os.getpid(),
        "time": time.strftime("%Y-%m-%d %H:%M:%S %z"),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", type=Path, default=ROOT / "eval/e1b_weight_manifest_v2.json")
    ap.add_argument("--seeds", type=int, nargs="+", default=[12346, 12346, 12347, 12345])
    ap.add_argument("--out", type=Path, default=ROOT / "eval/e1c_seed_probe.json")
    ap.add_argument("--one", type=int, default=None, help="内部：子进程单种子模式")
    args = ap.parse_args()
    if args.one is not None:
        print("PROBE_RESULT " + json.dumps(probe_one(args.one, args.manifest)), flush=True)
        return 0

    sys.path.insert(0, str(ROOT / "src"))
    from bodydonor.gpu_lock import acquire

    lock = acquire(
        DATA / ".gpu.lock",
        reason="batch",
        task="nnunet",
        job_id=f"e1c-seedprobe-{os.getpid()}",
        wait=30,
    )
    if lock is None:
        print("GPU 锁被占，中止", file=sys.stderr)
        return 3
    runs = []
    try:
        for s in args.seeds:
            r = subprocess.run(
                [sys.executable, __file__, "--one", str(s), "--manifest", str(args.manifest)],
                capture_output=True,
                text=True,
            )
            line = next(
                (ln for ln in r.stdout.splitlines() if ln.startswith("PROBE_RESULT ")), None
            )
            if r.returncode != 0 or line is None:
                print(r.stdout[-2000:], r.stderr[-4000:], file=sys.stderr)
                raise SystemExit(f"seed {s} 子进程失败 exit={r.returncode}")
            runs.append(json.loads(line.split(" ", 1)[1]))
            print(f"seed={s} sha256={runs[-1]['sha256']}", flush=True)
    finally:
        lock.release()
    by = {}
    for r in runs:
        by.setdefault(r["seed"], set()).add(r["sha256"])
    rec = {
        "trainer": TRAINER,
        "manifest": str(args.manifest),
        "runs": runs,
        "same_seed_identical": all(len(v) == 1 for v in by.values()),
        "distinct_seeds_distinct": len({next(iter(v)) for v in by.values()}) == len(by),
    }
    args.out.write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
    print(
        f"same_seed_identical={rec['same_seed_identical']} "
        f"distinct_seeds_distinct={rec['distinct_seeds_distinct']} -> {args.out}"
    )
    return 0 if rec["same_seed_identical"] and rec["distinct_seeds_distinct"] else 1


if __name__ == "__main__":
    sys.exit(main())
