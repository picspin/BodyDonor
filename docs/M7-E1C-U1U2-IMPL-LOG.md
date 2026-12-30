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
- 2026-12-09 U2 先红：test_e1c_results_root 新增 4 项中 3 失败（缺 --results-root 未拒绝 ×2、arm_output_dir 静默回落旧目录）。
- 2026-12-09 U2 实现：`arm_output_dir` results_root 为空 → ValueError（点名 `--results-root` + 旧目录 `~/data/BodyDonor/nnUNet_results`）；`cmd_short_train`/`cmd_train` 开头 `_require_results_root`（抢锁前 SystemExit，同一报错）；子进程 nnUNet_results 恒用 results_root（删掉 `if args.results_root` 分支）。放在 cmd 函数而非 main：直调 cmd_* 也拦。
- 2026-12-09 U2 调用方核查：依赖 None 默认的只有测试——`test_e1c_results_root::test_default_output_dir_unchanged`（语义反转，删除，由 no_silent_fallback 取代）、`test_e1c_arm_isolation` 两处（改传 tmp_path）。`scripts/run_e1a_inference.py`、`eval/evaluate_student_holdout.py` 只 import NNUNET_ENV/NNUNET_BIN（推理读 S0 checkpoint 的旧目录，不经 arm_output_dir），不受影响。`preprocess` 子命令不写 nnUNet_results，不要求该参数。prelaunch `arms.launch_resolves_to_new_dirs` 总是传 results_root，不受影响。
- 2026-12-09 U2 验证：主 venv results_root+arm_isolation 21 passed 1 skipped；nnunet venv（nnUNet_results=/tmp/u1u2-nnres-verify2）e1b_trainer+determinism+arm_isolation+launch_guard+results_root 63 passed；旧 W fold_0 仍 28 文件；ruff 绿。
- 2026-12-09 收尾验证：全量（主 venv，PYTHONPATH=worktree/src）tests=1201 → **1189 passed / 4 failed / 0 errors / 8 skipped**，804.5s（JUnit /tmp/u1u2-full-verify.xml）。4 失败 = 基线同 4 项（缺 gitignored `eval/student_holdout_results.json`、`eval/holdout_results.json`）；临时从主 checkout 拷入两产物重跑 4/4 passed，随即删除。较冻结轮 1163 新增 26 passed（launch_guard 23 + results_root 净 +3），零新增失败。冻结配置 sha 仍 0ae1c711…6315；旧 W fold_0 仍 28 文件，`e1c_inventory_w_logs.py --check` exit 0。未跑两臂冒烟、未启动全训。
