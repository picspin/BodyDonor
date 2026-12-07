# M7-e e1c 前置轮实施日志（重派轮，feat/m7-e1c-prep2 off cbee9f3）

环境：主 venv `~/work/BodyDonor/.venv` + `PYTHONPATH=src`；trainer 测试 `.venv-nnunet` + `PYTHONPATH=src:scripts`。

## 流水

- 2026-12-07 22:20 task1 代码：`nnUNetTrainer_BDIdentity`/`…5epochs`（U 臂，W 子类，同损失/train_step，仅类名+BD_ARM 不同）；`run_nnunet_stage2b.py` 加 `--arm w|u`、`--seed`（BD_SEED→trainer.initialize 前 seed_everything）、`ARM_TRAINERS`/`arm_output_dir`、测量记录 `stage2b-{short-train,train}-<arm>.json` 含 arm/trainer/output_dir/manifest 哈希/seed；`e1b_trainer.check_arm_manifest`（u：arm_id=u 且全 1；w：非全 1）。
- 22:25 task1 测试 `tests/test_e1c_arm_isolation.py` 13 项：基线 cbee9f3 上 12 failed（红，1 skip 主 venv）；本分支主 venv 12 passed 1 skipped，nnunet venv 含 e1b trainer 15 项共 27 passed。
- 决定：W 臂不校验 arm_id——v2 冻结时 arm_id 记为 "u"（已进 manifest_sha256，不可改），W 改由"非全 1"+ 冻结配置钉 v2 文件哈希；U 臂校验 arm_id="u"+全 1。名义 arm_id 与臂不一致是 v2 的历史遗留，写入未决。
