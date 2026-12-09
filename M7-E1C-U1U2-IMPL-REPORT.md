# M7-E1C U1+U2 实施报告

分支 `feat/m7-e1c-u1u2`（off `ea482b3`，本地未推）：`72212a6` e1c-u1、`5901404` e1c-u2、收尾提交（本报告 + 日志）。过程见 `docs/M7-E1C-U1U2-IMPL-LOG.md`。

## U1 训练入口接线冻结配置
- `scripts/run_nnunet_stage2b.py train`：在**抢 GPU 锁前**调用 `frozen_mismatches(args)`，核对冻结配置文件 sha pin（`e1b_trainer.E1C_FROZEN_CONFIG_SHA256`）、种子、初始化 `random_same_seed`（入口从不传 `-pretrained_weights`）、预算 1000、train/calib/gate 的 n + case_ids_hash（从 splits_final.json / calib 文件 / holdout.txt 现算）、本臂 manifest 文件 sha + 内容 manifest_sha256、`--results-root` 推导的 output_dir。任一项不一致就 SystemExit，按行列出 `项: 期望 X 实际 Y`。
- 接着 `prelaunch_failures()` 跑 `e1c_prelaunch_check.checks`（和其 main 用同一份检查），有 FAIL 就拒绝并列出项名。
- trainer 侧：`require_frozen_launch(num_epochs, env)`，在 BD trainer 的 `initialize()` 里调用。1000-epoch 必须有包装设置的 `BD_E1C_FROZEN_CHECKED`（值为冻结 sha），直接跑 `nnUNetv2_train` 绕过包装会被拒绝；5epochs 冒烟变体不受限。
- 冻结配置**未改**（sha 仍 `0ae1c711…6315`）。没有需要新增的字段，所以没建启动时覆盖文件。
- 行为变化：`train` 不带 `--weight-manifest`（旧 M4 裸 nnUNetTrainer 全训）现在会因 `weight_manifest` 不一致被拒。冻结后这条路径没有合法用途。

## U2 `--results-root` 强制
- `cmd_short_train` / `cmd_train` 开头缺 `--results-root` 就 SystemExit：「缺 --results-root：…会落回旧目录 ~/data/BodyDonor/nnUNet_results」。`arm_output_dir` 没有根时 raise ValueError，同一报错文本，不再静默回落。子进程的 nnUNet_results 一律取该参数。
- 调用方：只有测试依赖 None 默认（已改为传 tmp_path，并删除语义已反转的 `test_default_output_dir_unchanged`）。`run_e1a_inference` / `evaluate_student_holdout` 只 import `NNUNET_ENV`，不受影响。`preprocess` 不要求该参数。

## 验证（实测）
| 项 | 结果 |
|---|---|
| 全量主 venv | 1201 tests：1189 passed / 4 failed / 0 errors / 8 skipped，804.5s；4 失败 = 基线缺产物，补产物后 4/4 passed |
| ruff@0.17.4 check src tests scripts | All checks passed |
| nnunet venv（nnUNet_results=/tmp 临时目录）e1b_trainer+determinism+arm_isolation+launch_guard+results_root | 63 passed |
| 冻结配置 sha | 0ae1c711…6315 未变 |
| 旧 W 目录 | 28 文件，inventory --check exit 0 |
| 两臂冒烟 / 全训 | 未跑（按指令） |
