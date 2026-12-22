# M7-e1c 种子对 重启恢复（s12346-u 续跑 1/2）实施报告

日期 2026-12-22；worktree `~/work/BodyDonor-e1c-fulltrain-fix`，分支 feat/m7-e1c-fulltrain-fix，启动时 HEAD 289bca9。

## 1. 续跑前核实
| 项 | 结果 |
|---|---|
| s12346-u checkpoint_latest.pth（venv torch.load, map_location=cpu） | 加载成功，`current_epoch=500`（区间 400–506 内）；mtime 2026-12-19 23:17:08 |
| s12346-u checkpoint_best.pth | `current_epoch=187`，在场 |
| s12346-w checkpoint_final.pth（只读） | sha256 `31bec516bbcbde3dcd9f7ee391421d7d38cb0880de6e649ffd53ca4a518f7925`，247637488 B，mtime 2026-12-19 04:48:55 |
| config/e1c_seedpair_12346.yaml | `d03d1146dc7f24c054ed6e7f8c67918ccf59ef1007a52f3cc8ac2d3f8536f007` ✔ |
| config/e1c_seedpair_12347.yaml | `eab21b9768cc929a03fa9a0cb77ec7535ed8eb93ddb9bc5b3fe245c8f2d9ae16` ✔ |
| git status | 无已跟踪文件改动（仅既有 untracked） |
| GPU 锁 | `.gpu.lock` 内 pid 1739026，`ps` 核实不存在；未手动删锁 |
| s12347 w/u 目录 | 仅空 trainer 目录（无 fold） |

## 2. 恢复 runner
`run_e1c_seedpairs_resume.sh`：由原 `run_e1c_seedpairs.sh` sed 派生，差异仅：序列改三臂 `12346 u UM --continue` → `12347 w WM` → `12347 u UM`；`run_arm` 增可选第 4 参透传 `--continue`；启动时额外 log 续跑计数声明。任一臂 exit≠0 后续不启动；日志路径沿用 `logs/seedpairs-s<seed>-<arm>.log/.err.log` 与 `logs/seedpairs-runner.log`（追加）。`bash -n` 通过。

启动：`setsid nohup bash run_e1c_seedpairs_resume.sh >> logs/seedpairs-runner.log 2>&1 < /dev/null &`，2026-12-22 14:12:56。runner 内部 log 走 stdout→runner.log，臂输出走 tsp→臂日志，无重复。

## 3. 启动后健康证据（首个完整 epoch 后，14:17）
- 进程：runner bash pid **1786** → 包装 `run_nnunet_stage2b.py` pid **1802** → nnUNet `nnunetv2.run.run_training ... -tr nnUNetTrainer_BDIdentity --c` pid **1976**。
- 守卫：stage2b 打印冻结配置 sha d03d1146… 与续跑声明（空目录检查改 checkpoint 在场检查），prelaunch 通过。
- 新日志 `fold_0/training_log_2026_12_22_14_14_42.txt`；首个 Epoch **500**（非 0），LR **0.00536**（epoch 501: 0.00535，与中断前 epoch 506 的 0.00529 连续）。
- Epoch 500 完成：train_loss −0.7879，val_loss −0.705，Epoch time 145.17 s（中断前末段 train −0.7799 / val −0.7046，量级一致）。
- DA：pid 1976 下 python 子进程 **12** 个。
- GPU（/usr/lib/wsl/lib/nvidia-smi）：**10445 MiB，99 %**。
- environ（/proc/1976）：`BD_SEED=12346`，`nnUNet_results` = `BD_E1C_EXPECTED_RESULTS_ROOT` = `~/data/BodyDonor/nnUNet_results_e1c_seedpairs/s12346/u`，无 `nnUNet_n_proc_DA`。
- 锁：err log `14:14:29 [gpu_lock] 回收 stale 锁：持有者 pid=1739026 已死` + `获得：pid=1802`；锁文件 pid=1802 = 包装进程。
- 日志在 worktree `logs/`，/tmp 无相关输出。

## 4. 续跑计数
s12346-u：resume **1/2**（预注册每臂最多 2 次）。

## 5. 预计时间线（估算）
- s12346-u 剩 ~500 epoch × ~2.1–2.4 min ≈ 17.5–20 h → 约 2026-12-23 08:00–10:00 结束。
- s12347-w、s12347-u 各 ~36.5 h（按 s12346-w 实测 16:32→05:08 ≈ 36.6 h）→ 全部完成约 2026-12-26 中午前后。

## 6. 异常
无。首 epoch 145 s 略高于稳态 ~126 s（首 epoch 含预热，属预期，后续可复核）。
