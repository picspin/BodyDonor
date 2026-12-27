#!/usr/bin/env python3
"""M4 阶段 2b：nnU-Net 训练包装（预处理 / 短训 / 正式训练三阶段，全程持 GPU 锁）。

- GPU 锁：包装进程持有（gpu_lock.acquire batch 模式，任务名 nnunet），子进程
  （nnUNetv2_*）结束即释放；nohup 后台运行时锁同样由本进程全程持有——
  文件锁按 pid 存活判定，包装进程活着锁就有效。
- 显存实测（复用 M2-align 3.6 口径）：nvidia-smi 全局轮询峰值 − 启动前基线
  （交叉核对口径，segmentation.gpu_peak_memory_mi_b）；子进程内的 torch
  分配器口径不可从包装进程读，训练内主值以 nnU-Net 自身日志为准（本包装
  只记 nvidia-smi 口径，两个口径不混写）。
- nnUNet 环境变量：无既有 shell profile 约定（实测 ~/.bashrc 等 grep 无
  nnUNet_*），按 stage2b 指令设 ~/data/BodyDonor/nnUNet_{raw,preprocessed,
  results}，**先设变量再 import nnunetv2**（paths 是模块级常量，import 时读）。
- 训练输入只用 Dataset501（TS total 教师 mask + 纯人工修正，许可门禁在
  distill_data.prepare_dataset 预检强制）；学生输出不回灌（本脚本只训，
  不做推理回写）。
- 训练期间绝不同时跑 TotalSegmentator 推理（GPU 锁互斥保证：本包装持锁
  期间 TS worker acquire 会排队/失败）。

用法：
    uv run python scripts/run_nnunet_stage2b.py preprocess   # 3d_lowres 预处理
    uv run python scripts/run_nnunet_stage2b.py short-train  # 5 epochs 短训
    uv run python scripts/run_nnunet_stage2b.py train --epochs N  # 正式训练
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

# nnUNet 环境变量（先设再 import nnunetv2 相关模块——包装脚本本身不 import
# nnunetv2，但 CLI 子进程读取；这里显式设并由本脚本传给子进程）
NNUNET_ENV = {
    "nnUNet_raw": str(Path.home() / "data" / "BodyDonor" / "nnUNet_raw"),
    "nnUNet_preprocessed": str(Path.home() / "data" / "BodyDonor" / "nnUNet_preprocessed"),
    "nnUNet_results": str(Path.home() / "data" / "BodyDonor" / "nnUNet_results"),
    # 禁用 torch.compile（nnU-Net 文档化开关 nnUNet_compile）：本机无系统 C
    # 编译器（gcc/cc/clang 实测均缺失，dpkg 无 root 装不了），inductor/Triton
    # 编译失败实测（"Failed to find C compiler"）。eager 模式等价训练（仅速度
    # 差异），fp16 AMP autocast 不受影响。
    "nnUNet_compile": "false",
    # 限制默认进程数（nnU-Net 文档化开关 nnUNet_def_n_proc）：默认 8——短训第
    # 三次实测 validation 导出池 spawn 8 worker 全灭（"Some background workers
    # are no longer alive"）。=2 也不够（第四次实测）：Pool(2) 两 worker 并行
    # 对最大例（amos_0050/0067）做 16 类概率图全分辨率重采样，dmesg 13:49:39
    # OOM 击杀 40367（RSS 7.3GB），两 worker 各 ~7GB 同时在跑 + 主进程 >
    # WSL2 15.8GB。=1 串行导出（单 worker 峰值 ~7GB + 主进程 ~2GB ≈ 10GB），
    # 7 例 validation 仅慢 1-2 分钟；导出 torch.set_num_threads 同步降为 1。
    "nnUNet_def_n_proc": "1",
}

NNUNET_PY = Path.home() / "work" / "BodyDonor" / ".venv-nnunet" / "bin" / "python"
NNUNET_BIN = NNUNET_PY.parent
DATASET = "501"
GPU_LOCK_PATH = Path.home() / "data" / "BodyDonor" / ".gpu.lock"
MEASURE_DIR = Path.home() / "m4-logs"

# e1c 双臂隔离：臂 → trainer 类名（nnU-Net 输出目录按类名建，两臂目录天然分离）
ARM_TRAINERS = {
    "w": {"short-train": "nnUNetTrainer_BDWeighted5epochs", "train": "nnUNetTrainer_BDWeighted"},
    "u": {"short-train": "nnUNetTrainer_BDIdentity5epochs", "train": "nnUNetTrainer_BDIdentity"},
}


def arm_trainer(arm: str, mode: str) -> str:
    """臂 + 子命令 → trainer 类名（未知臂即 KeyError，不回落）。"""
    return ARM_TRAINERS[arm][mode]


def _missing_results_root_msg() -> str:
    return ("缺 --results-root：训练输出根必须显式指定，拒绝启动（否则会落回旧目录 "
            f"{NNUNET_ENV['nnUNet_results']}）")


def arm_output_dir(trainer: str, configuration: str = "3d_lowres",
                   results_root: Path | None = None) -> Path:
    """nnU-Net get_output_folder 同款：<results>/Dataset501_…/<trainer>__nnUNetPlans__<cfg>。
    results_root 必给（e1c U2：不再静默回落旧 nnUNet_results，用户决定 5 用新空目录）。"""
    if not results_root:
        raise ValueError(_missing_results_root_msg())
    return (Path(results_root) / "Dataset501_BodyDonorDistill"
            / f"{trainer}__nnUNetPlans__{configuration}")


FROZEN_CFG = PROJECT_ROOT / "config" / "e1c_frozen_config.yaml"


def _mismatch(item: str, want, got) -> str:
    return f"{item}: 期望 {want} 实际 {got}"


def frozen_mismatches(args: argparse.Namespace, cfg_path: Path = FROZEN_CFG) -> list[str]:
    """e1c U1：train 参数 + 真实输入文件 vs 冻结配置，返回不一致项（空 = 一致）。

    核对：配置文件 sha ∈ E1C_CONFIG_SHA256_ALLOWLIST（冻结原件 + 种子对变体）、种子、
    初始化、预算、train/calib/gate 的 n+case_ids_hash
    （从真实文件重算）、本臂 manifest 文件/内容哈希、results-root 推导的输出目录。
    """
    import yaml

    from bodydonor.e1b_trainer import E1C_CONFIG_SHA256_ALLOWLIST, manifest_content_sha256
    from bodydonor.holdout import case_ids_hash, load_holdout

    bad: list[str] = []
    cfg_sha = _cfg_sha(cfg_path)
    if cfg_sha not in E1C_CONFIG_SHA256_ALLOWLIST:
        bad.append(_mismatch("frozen_config_sha256",
                             "∈ {" + ", ".join(sorted(s[:16] + "…"
                                                      for s in E1C_CONFIG_SHA256_ALLOWLIST)) + "}",
                             cfg_sha))
    c = yaml.safe_load(Path(cfg_path).read_text(encoding="utf-8"))

    if args.seed != c["initialization"]["seed"]:
        bad.append(_mismatch("seed", c["initialization"]["seed"], args.seed))
    # 本入口只做同种子随机初始化（从不传 -pretrained_weights）
    if c["initialization"]["mode"] != "random_same_seed":
        bad.append(_mismatch("initialization", "random_same_seed", c["initialization"]["mode"]))
    # trainer 类固定 1000 epoch；配置与命令行都须等于它
    if c["budget"]["epochs"] != 1000 or args.epochs != c["budget"]["epochs"]:
        bad.append(_mismatch("budget.epochs", 1000,
                             f"config={c['budget']['epochs']} --epochs={args.epochs}"))

    sp = c["splits"]
    preproc = Path(NNUNET_ENV["nnUNet_preprocessed"]) / sp["train"]["dataset"]
    fold = json.loads((preproc / "splits_final.json").read_text())[sp["train"]["nnunet_fold"]]
    ids = {
        "train": fold["train"] + fold["val"],
        "calib": json.loads((PROJECT_ROOT / sp["calib"]["file"]).read_text())["case_ids"],
        "gate": [e.case_id for e in load_holdout(PROJECT_ROOT / sp["gate"]["file"])],
    }
    for k, v in ids.items():
        want = (sp[k]["n"], sp[k]["case_ids_hash"])
        got = (len(v), case_ids_hash(v))
        if got != want:
            bad.append(_mismatch(f"splits.{k}", f"n={want[0]} hash={want[1]}",
                                 f"n={got[0]} hash={got[1]}"))

    a = c["arms"][args.arm]
    if args.weight_manifest is None:
        bad.append(_mismatch("weight_manifest", a["manifest"], None))
    else:
        mp = Path(args.weight_manifest)
        file_sha = hashlib.sha256(mp.read_bytes()).hexdigest() if mp.exists() else "(缺失)"
        if file_sha != a["file_sha256"]:
            bad.append(_mismatch(f"arms.{args.arm}.file_sha256", a["file_sha256"], file_sha))
        try:
            content = manifest_content_sha256(json.loads(mp.read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            content = f"(不可读 {type(e).__name__})"
        if content != a["manifest_sha256"]:
            bad.append(_mismatch(f"arms.{args.arm}.manifest_sha256", a["manifest_sha256"],
                                 content))
    want_out = Path(a["output_dir"]).expanduser()
    try:
        got_out = arm_output_dir(arm_trainer(args.arm, "train"), results_root=args.results_root)
    except ValueError as e:
        got_out = str(e)
    if got_out != want_out:
        bad.append(_mismatch(f"arms.{args.arm}.output_dir", want_out, got_out))
    return bad


def _cfg_sha(cfg_path: Path = FROZEN_CFG) -> str:
    """所选冻结配置文件的实际 sha256（train 时已由 frozen_mismatches 核对 ∈ allowlist）。"""
    return hashlib.sha256(Path(cfg_path).read_bytes()).hexdigest()


def _prelaunch_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "e1c_prelaunch_check_stage2b", PROJECT_ROOT / "scripts" / "e1c_prelaunch_check.py"
    )
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def prelaunch_failures(arm: str | None = None, cfg_path: Path = FROZEN_CFG,
                       resume: bool = False) -> list[str]:
    """e1c U1：跑 scripts/e1c_prelaunch_check.checks（与其 main 同一份检查），返回 FAIL 项名。
    cfg_path=所选冻结配置；resume=续跑 arm 臂（仅该臂空目录检查改为"已有 checkpoint"）。"""
    import yaml

    m = _prelaunch_module()
    res = m.checks(yaml.safe_load(Path(cfg_path).read_text(encoding="utf-8")), arm=arm,
                   resume=resume)
    for name, ok, ev in res:
        print(f"[prelaunch] {'PASS' if ok else 'FAIL'}  {name}  {ev}", flush=True)
    return [name for name, ok, _ in res if not ok]


def _weighted_env(manifest: Path, arm: str, seed: int | None) -> dict:
    """加权 trainer 子进程环境：manifest 路径 + 外部 trainer 发现 + 可选种子。"""
    _require_manifest(manifest, arm)
    env = {
        "BD_WEIGHT_MANIFEST": str(manifest),
        "nnUNet_extTrainer": str(PROJECT_ROOT / "scripts"),
    }
    if seed is not None:
        env["BD_SEED"] = str(seed)
    return env


def _arm_record(rec: dict, manifest: Path, arm: str, trainer: str, seed: int | None,
                results_root: Path | None = None) -> dict:
    out = dict(rec)
    out.update({
        "arm": arm,
        "trainer": trainer,
        "output_dir": str(arm_output_dir(trainer, results_root=results_root)),
        "weight_manifest": str(manifest),
        "weight_manifest_sha256": _manifest_sha256(manifest),
        "seed": seed,
    })
    return out


def nvidia_smi_used_mb() -> float | None:
    """nvidia-smi 实测全局显存（MiB）。WSL2 口径与 segmentation.gpu_peak_memory_mi_b
    同源（--query-gpu=memory.used 全局值，取数字部分）。不可用返回 None。"""
    exe = "/usr/lib/wsl/lib/nvidia-smi"
    if not Path(exe).exists():
        return None
    try:
        out = subprocess.run(
            [exe, "--query-gpu=memory.used", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=5,
        )
        if out.returncode != 0:
            return None
        return float(out.stdout.strip().splitlines()[0].split()[0])
    except (subprocess.TimeoutExpired, OSError, ValueError, IndexError):
        return None


class SmiPoller:
    """后台线程轮询 nvidia-smi（1s 间隔），峰值 = max(samples) - baseline。"""

    def __init__(self) -> None:
        self.baseline = nvidia_smi_used_mb()
        self.samples: list[float] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.wait(1.0):
            v = nvidia_smi_used_mb()
            if v is not None:
                self.samples.append(v)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> float | None:
        """返回峰值（MiB，减基线后的净增量）；无样本返回 None（不猜）。"""
        self._stop.set()
        self._thread.join(timeout=5)
        if not self.samples:
            return None
        peak = max(self.samples) - (self.baseline or 0.0)
        return peak if peak > 0 else None


def subprocess_run(cmd: list[str], log_prefix: str,
                   env_extra: dict | None = None) -> dict:
    """跑子进程，全程显存轮询；返回实测记录。stdout/stderr 直接透传终端
    （nohup 时进日志文件）。env_extra：额外环境变量（BD_WEIGHT_MANIFEST 等）。"""
    env = os.environ.copy()
    env.update(NNUNET_ENV)
    if env_extra:
        env.update(env_extra)
    env["PATH"] = str(NNUNET_BIN) + os.pathsep + env.get("PATH", "")
    poller = SmiPoller()
    poller.start()
    t0 = time.monotonic()
    proc = subprocess.run(cmd, env=env)
    elapsed = time.monotonic() - t0
    peak = poller.stop()
    record = {
        "cmd": cmd,
        "exit_code": proc.returncode,
        "elapsed_s": round(elapsed, 1),
        "peak_vram_smi_net_mb": peak,
        "smi_baseline_mb": poller.baseline,
        "n_smi_samples": len(poller.samples),
    }
    print(f"[{log_prefix}] exit={proc.returncode} elapsed={elapsed:.1f}s "
          f"peak_smi_net={peak}MB (baseline={poller.baseline}MB, "
          f"samples={len(poller.samples)})", flush=True)
    return record


def require_lock() -> None:
    """抢 GPU 锁（batch 模式，任务名 nnunet）。失败即中止（不排队硬等——
    本脚本由上游按 GPU 空闲窗口启动）。

    锁持有方式：包装进程全程持有（nohup 下进程活着锁即有效）；命令跑完
    在 release_lock() 显式释放（atexit 兜底——不靠 stale 回收清理自己的锁）。
    """
    from bodydonor.gpu_lock import acquire
    job_id = f"nnunet-stage2b-{os.getpid()}"
    lock = acquire(GPU_LOCK_PATH, reason="batch", task="nnunet",
                   job_id=job_id, wait=30)
    if lock is None:
        print("[stage2b] GPU 锁被占（batch 排队超时 30s），中止。"
              "训练期间绝不同时跑 TotalSegmentator 推理。", file=sys.stderr)
        sys.exit(3)
    globals()["_stage2b_lock"] = lock
    print(f"[stage2b] GPU 锁已持有：pid={os.getpid()} task=nnunet job={job_id} "
          f"（包装进程存活期间锁有效，命令结束显式释放）", flush=True)


def release_lock() -> None:
    """显式释放 GPU 锁（atexit 兜底；异常退出时进程死亡由 stale 回收兜底）。"""
    lock = globals().get("_stage2b_lock")
    if lock is not None:
        lock.release()
        globals()["_stage2b_lock"] = None


def _register_atexit() -> None:
    import atexit
    atexit.register(release_lock)


_register_atexit()


def write_measure(name: str, record: dict) -> Path:
    MEASURE_DIR.mkdir(parents=True, exist_ok=True)
    out = MEASURE_DIR / name
    out.write_text(json.dumps(record, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print(f"[stage2b] 实测记录 -> {out}", flush=True)
    return out


def cmd_preprocess(args: argparse.Namespace) -> int:
    require_lock()
    configs = args.configs.split(",")
    cmd = [str(NNUNET_PY), "-m", "nnunetv2.experiment_planning.plan_and_preprocess_entrypoints",
           "-d", DATASET, "-c", *configs]
    if args.np:
        cmd += ["-np", str(args.np)]
    print(f"[stage2b] 预处理命令：{' '.join(cmd)}", flush=True)
    rec = subprocess_run(cmd, "preprocess")
    write_measure("stage2b-preprocess.json", rec)

    # plans 关键参数实测落盘
    plans_path = (
        Path(NNUNET_ENV["nnUNet_preprocessed"])
        / "Dataset501_BodyDonorDistill" / "nnUNetPlans.json"
    )
    if plans_path.exists():
        plans = json.loads(plans_path.read_text(encoding="utf-8"))
        cfg = plans["configurations"].get("3d_lowres", {})
        key = {
            "plans_file": str(plans_path),
            "configurations_available": sorted(plans["configurations"].keys()),
            "3d_lowres": {
                "patch_size": cfg.get("patch_size"),
                "batch_size": cfg.get("batch_size"),
                "spacing": cfg.get("spacing"),
                "batch_dice": cfg.get("batch_dice"),
                "arch_class_name": cfg.get("architecture", {}).get("arch_class_name"),
            },
            "preprocess_exit_code": rec["exit_code"],
            "preprocess_elapsed_s": rec["elapsed_s"],
            "preprocess_peak_smi_net_mb": rec["peak_vram_smi_net_mb"],
        }
        write_measure("stage2b-plans-keyparams.json", key)
    return 0 if rec["exit_code"] == 0 else 1


def run_manifest_path(output_dir: Path) -> Path:
    return Path(output_dir) / "run_manifest.json"


def write_launch_run_manifest(
    args: argparse.Namespace, trainer: str, resume: bool
) -> Path | None:
    """训练开始前落不可变 run manifest（<output_dir>/run_manifest.json）。

    - 新启动：写 run_id/arm_id/trainer/weight manifest 与其 sha256（批次级证据
      的持久事实源，DecisionTrace 断链的接线点）。
    - 续跑：manifest 不可变——已存在则核对身份后复用（不重写）；本接线之前
      启动、从未写过 manifest 的 run 不回填、不伪造身份（返回 None）。
    """
    from bodydonor.e1b_trainer import file_sha256, write_run_manifest

    path = run_manifest_path(arm_output_dir(trainer, results_root=args.results_root))
    if resume:
        if not path.exists():
            print(f"[stage2b] 续跑：{path} 无 run manifest（本接线前启动），不回填、不伪造",
                  flush=True)
            return None
        doc = json.loads(path.read_text(encoding="utf-8"))
        if (doc.get("arm_id") != args.arm
                or doc.get("weight_manifest_sha256") != file_sha256(args.weight_manifest)):
            raise SystemExit(
                f"[stage2b] 续跑 run manifest 身份不符（arm_id/manifest sha256）：{path}"
                "，拒绝启动（不原地改写既有 manifest）"
            )
        print(f"[stage2b] 续跑复用 run manifest：{doc.get('run_id')} -> {path}", flush=True)
        return path
    run_id = (
        f"e1c-{args.arm}-seed{args.seed}-"
        f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
    )
    write_run_manifest(
        path, run_id=run_id, weight_manifest_path=args.weight_manifest,
        arm_id=args.arm, trainer=trainer,
    )
    print(f"[stage2b] run manifest -> {path}（run_id={run_id}）", flush=True)
    return path


def _require_results_root(args: argparse.Namespace) -> None:
    if not args.results_root:
        raise SystemExit(f"[stage2b] {_missing_results_root_msg()}")


def cmd_short_train(args: argparse.Namespace) -> int:
    _require_results_root(args)
    require_lock()
    cmd = [str(NNUNET_PY), "-m", "nnunetv2.run.run_training",
           "Dataset501_BodyDonorDistill", "3d_lowres", "0"]
    env_extra = {}
    if args.weight_manifest:
        # --weight-manifest：-tr <臂 trainer> + 环境变量传 manifest 路径
        # （nnUNet_extTrainer 指向 scripts/，nnU-Net 外部 trainer 发现机制
        # 递归子包 scripts/nnunet_trainers/——独立目录，不混 scripts/ 全部脚本）
        trainer = arm_trainer(args.arm, "short-train")
        env_extra = _weighted_env(args.weight_manifest, args.arm, args.seed)
        cmd += ["-tr", trainer]
    else:
        cmd += ["-tr", "nnUNetTrainer_5epochs"]
    env_extra["nnUNet_results"] = str(args.results_root)
    # 专用通道：trainer 侧断言输出在此根下（防 nnUNet_results 被导入副作用改写）
    env_extra["BD_E1C_EXPECTED_RESULTS_ROOT"] = str(args.results_root)
    print(f"[stage2b] 短训命令：{' '.join(cmd)}", flush=True)
    rec = subprocess_run(cmd, "short-train", env_extra=env_extra)
    rec_out = dict(rec)
    name = "stage2b-short-train.json"
    if args.weight_manifest:
        rec_out = _arm_record(rec, args.weight_manifest, args.arm, trainer, args.seed,
                              args.results_root)
        name = f"stage2b-short-train-{args.arm}.json"
    write_measure(name, rec_out)
    return 0 if rec["exit_code"] == 0 else 1


def cmd_train(args: argparse.Namespace) -> int:
    _require_results_root(args)
    epochs = args.epochs
    # 标准 1000-epoch trainer 的类名就是 nnUNetTrainer（num_epochs=1000 默认）；
    # nnUNetTrainer_Nepochs 变体只有 5epochs 等短训版（1000epochs 类不存在，
    # recursive_find_trainer_class_by_name 实测 RuntimeError）。--epochs 只用于
    # 文档/推算，实际 epoch 数由 trainer 类决定（nnUNetTrainer = 1000）。
    if epochs != 1000:
        raise SystemExit(
            f"--epochs {epochs} 不受支持：标准 trainer 类名 nnUNetTrainer 固定 "
            "1000 epochs（短训用 short-train 子命令的 nnUNetTrainer_5epochs）"
        )
    # e1c U1：冻结配置核对 + prelaunch check，任一不过拒绝启动（抢锁前）
    cfg_path = getattr(args, "config", FROZEN_CFG)
    resume = getattr(args, "resume", False)
    print(f"[stage2b] 冻结配置：{cfg_path} sha256={_cfg_sha(cfg_path)}", flush=True)
    if resume:
        print(f"[stage2b] 续跑声明：--continue，臂 {args.arm} 从输出目录已有 checkpoint 续训"
              "（nnunetv2 --c）；该臂空目录检查改为 checkpoint 在场检查，其余检查照跑", flush=True)
    bad = frozen_mismatches(args, cfg_path)
    if bad:
        raise SystemExit("[stage2b] e1c 冻结配置核对不通过，拒绝启动：\n  - "
                         + "\n  - ".join(bad))
    failed = prelaunch_failures(args.arm, cfg_path, resume)
    if failed:
        raise SystemExit(f"[stage2b] e1c prelaunch check 未通过（FAIL: {', '.join(failed)}），"
                         "拒绝启动")
    require_lock()
    cmd = [str(NNUNET_PY), "-m", "nnunetv2.run.run_training",
           "Dataset501_BodyDonorDistill", "3d_lowres", "0"]
    env_extra = {}
    trainer_name = "nnUNetTrainer"
    if args.weight_manifest:
        # --weight-manifest：-tr <臂 trainer> + 环境变量传 manifest 路径
        trainer_name = arm_trainer(args.arm, "train")
        env_extra = _weighted_env(args.weight_manifest, args.arm, args.seed)
    env_extra["BD_E1C_FROZEN_CHECKED"] = _cfg_sha(cfg_path)
    cmd += ["-tr", trainer_name]
    if resume:
        cmd += ["--c"]
    env_extra["nnUNet_results"] = str(args.results_root)
    # 专用通道：trainer 侧断言输出在此根下（防 nnUNet_results 被导入副作用改写）
    env_extra["BD_E1C_EXPECTED_RESULTS_ROOT"] = str(args.results_root)
    # 训练开始即写 run manifest（批次级证据；trainer 构造时 output_dir 已由
    # 本包装建出，后续 nnUNet 写日志不影响 manifest 不可变语义）
    write_launch_run_manifest(args, trainer_name, resume)
    print(f"[stage2b] 正式训练命令：{' '.join(cmd)}", flush=True)
    print(f"[stage2b] 启动时间：{time.strftime('%Y-%m-%d %H:%M:%S %z')}", flush=True)
    rec = subprocess_run(cmd, "train", env_extra=env_extra)
    rec_out = dict(rec)
    name = "stage2b-train.json"
    if args.weight_manifest:
        rec_out = _arm_record(rec, args.weight_manifest, args.arm, trainer_name, args.seed,
                              args.results_root)
        name = f"stage2b-train-{args.arm}.json"
    if args.seed is not None and args.seed != 12345:
        # 种子对：原种子文件名不变，其余种子加后缀防四臂互相覆盖
        name = name.replace(".json", f"-seed{args.seed}.json")
    write_measure(name, rec_out)
    return 0 if rec["exit_code"] == 0 else 1


def _require_manifest(path: Path, arm: str = "w") -> None:
    """manifest 在场 + 哈希自校验 + 臂语义校验（缺/不符即失败，不回落成不加权）。"""
    import sys as _sys

    if str(PROJECT_ROOT / "src") not in _sys.path:
        _sys.path.insert(0, str(PROJECT_ROOT / "src"))
    from bodydonor.e1b_trainer import check_arm_manifest, load_manifest_checked

    check_arm_manifest(load_manifest_checked(Path(path)), arm)


def _manifest_sha256(path: Path) -> str | None:
    """manifest 文档内落盘的 manifest_sha256（measure JSON 记录用）。"""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")).get("manifest_sha256")
    except (OSError, ValueError):
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_prep = sub.add_parser("preprocess", help="nnUNetv2_plan_and_preprocess -d 501")
    p_prep.add_argument("--configs", default="3d_lowres",
                        help="逗号分隔的配置列表（默认 3d_lowres）")
    p_prep.add_argument("--np", type=int, default=0,
                        help="预处理进程数（默认 nnU-Net 自定；OOM 时降为 1-2）")
    sub.add_parser("short-train", help="nnUNetTrainer_5epochs 端到端验证")
    p_train = sub.add_parser("train", help="正式训练（-tr nnUNetTrainer，标准 1000 epochs）")
    p_train.add_argument("--epochs", type=int, default=1000)
    p_train.add_argument("--config", type=Path, default=FROZEN_CFG,
                         help="冻结配置（默认 config/e1c_frozen_config.yaml；种子对用 "
                              "config/e1c_seedpair_<seed>.yaml，sha 须 ∈ allowlist）")
    p_train.add_argument("--continue", dest="resume", action="store_true",
                         help="续跑：透传 nnunetv2 --c，从该臂输出目录 checkpoint 续训")
    for p in (sub._name_parser_map["short-train"], p_train):
        p.add_argument(
            "--weight-manifest", type=Path, default=None,
            help="weight manifest 路径（给了即 -tr nnUNetTrainer_BDWeighted；缺失或"
                 "哈希不符直接失败，不回落成不加权）",
        )
        p.add_argument(
            "--arm", choices=sorted(ARM_TRAINERS), default="w",
            help="e1c 臂：w=nnUNetTrainer_BDWeighted*（加权）/ u=nnUNetTrainer_BDIdentity*"
                 "（全 1 manifest 对照）；两臂 trainer 类名不同→输出目录不同",
        )
        p.add_argument("--seed", type=int, default=None,
                       help="BD_SEED：trainer.initialize 前固定种子（W/U 同种子）")
        p.add_argument("--results-root", type=Path, default=None,
                       help="必传：子进程 nnUNet_results（e1c 正式运行指向新空目录）；缺即拒绝，"
                            "不回落旧 nnUNet_results")
    args = ap.parse_args()

    if args.cmd == "preprocess":
        return cmd_preprocess(args)
    if args.cmd == "short-train":
        return cmd_short_train(args)
    return cmd_train(args)


if __name__ == "__main__":
    sys.exit(main())
