# M7-E1C-U1U2 实施日志

分支 `feat/m7-e1c-u1u2` off `ea482b3`；worktree `~/work/BodyDonor-e1c-u1u2`。环境：主 `.venv` + `PYTHONPATH=src`。

- 2026-12-09 起点：冻结配置 sha256 `0ae1c711…6315`（实测一致）。
- 2026-12-09 U1 决定：
  - 接线点 = `run_nnunet_stage2b.py train`（e1c 正式全训唯一入口）。`train` 一律走冻结配置核对（无 `--weight-manifest` 的旧 M4 裸 nnUNetTrainer 全训因此被拒——冻结后不再有合法用途）；`short-train`（5 epoch 冒烟）预算本就不是 1000，不套冻结配置。
  - 核对项：冻结配置文件 sha pin、arm、seed、初始化（random_same_seed、无 -pretrained_weights）、epochs、manifest 文件 sha + manifest_sha256、train/calib/gate 的 n + case_ids_hash（从真实文件算实际值）、results-root→output_dir；任一不符 SystemExit，逐项列 `项: 期望 … 实际 …`。之后跑 `e1c_prelaunch_check.checks(cfg)`，任一 FAIL 拒绝。
  - trainer 侧（e1b_trainer 相关启动路径）：1000-epoch 的 BD trainer `initialize()` 要求环境变量 `BD_E1C_FROZEN_CHECKED` == 冻结配置 sha（仅由通过核对的包装设），防绕过包装直跑 `nnUNetv2_train`；5epochs 冒烟变体不受限。
  - 不需新增字段 → 未建启动时覆盖文件。
- 2026-12-09 U1 先红：`tests/test_e1c_launch_guard.py` 22 失败（frozen_mismatches/prelaunch_failures/E1C_FROZEN_CONFIG_SHA256/require_frozen_launch 不存在）。
- 2026-12-09 U1 实现：`e1b_trainer.E1C_FROZEN_CONFIG_SHA256` + `require_frozen_launch(num_epochs, env)`；trainer `initialize()` 调用它；`run_nnunet_stage2b.frozen_mismatches/prelaunch_failures`，`cmd_train` 在**抢 GPU 锁前**核对，失败 SystemExit 列出 `项: 期望 … 实际 …`；通过后子进程 env 设 `BD_E1C_FROZEN_CHECKED`。首版核对放在 require_lock 之后，测试 `lock not in seen` 抓到 → 移到锁前。
- 2026-12-09 U1 既有测试改动：`test_e1c_results_root::test_results_root_overrides_output_dir_and_env` 用 tmp 根（≠冻结 output_dir）会被新核对拒绝 → stub frozen_mismatches/prelaunch_failures（冻结核对由新测试覆盖）。
- 2026-12-09 U1 验证：主 venv 5 文件 49 tests 0F/0E/1S（torch skip）249s；nnunet venv（nnUNet_results=/tmp/u1u2-nnres-verify）e1b_trainer+determinism+arm_isolation+launch_guard 53 passed；ruff check 绿；冻结配置 sha 仍 0ae1c711…6315。
