# M7-e e1c 前置轮实施日志（重派轮，feat/m7-e1c-prep2 off cbee9f3）

环境：主 venv `~/work/BodyDonor/.venv` + `PYTHONPATH=src`；trainer 测试 `.venv-nnunet` + `PYTHONPATH=src:scripts`。

## 流水

- 2026-12-07 22:20 task1 代码：`nnUNetTrainer_BDIdentity`/`…5epochs`（U 臂，W 子类，同损失/train_step，仅类名+BD_ARM 不同）；`run_nnunet_stage2b.py` 加 `--arm w|u`、`--seed`（BD_SEED→trainer.initialize 前 seed_everything）、`ARM_TRAINERS`/`arm_output_dir`、测量记录 `stage2b-{short-train,train}-<arm>.json` 含 arm/trainer/output_dir/manifest 哈希/seed；`e1b_trainer.check_arm_manifest`（u：arm_id=u 且全 1；w：非全 1）。
- 22:25 task1 测试 `tests/test_e1c_arm_isolation.py` 13 项：基线 cbee9f3 上 12 failed（红，1 skip 主 venv）；本分支主 venv 12 passed 1 skipped，nnunet venv 含 e1b trainer 15 项共 27 passed。
- 决定：W 臂不校验 arm_id——v2 冻结时 arm_id 记为 "u"（已进 manifest_sha256，不可改），W 改由"非全 1"+ 冻结配置钉 v2 文件哈希；U 臂校验 arm_id="u"+全 1。名义 arm_id 与臂不一致是 v2 的历史遗留，写入未决。
- 22:35 task2：`scripts/build_e1c_u_manifest.py`（固定 S0 ID `student-nnunet-v2-distill-20261109T062920Z` + checkpoint sha256 `36e8e53b…6f41` + W v2 manifest_sha256 常量，不符即失败）→ `eval/e1c_u_weight_manifest.json`（入仓，gitignore 白名单）：**manifest_sha256 `b894cb32301a9e60ad1583a544d6fac2d8d6d0c0663dd785b2c7f059f0c31da8`，文件 sha256 `867a183c35a9c62ed48e4dd07a6a074555b63dd2cbfc6f5c040fd2397a199fbe`**，35×15 全 1.0，arm_id=u。测试 `tests/test_e1c_u_manifest.py` 6 项（文件不存在时全红；构建后 + task1 共 17 passed 1 skipped），含"重建 == 入仓文件"复现断言。

### manifest 版本表

| 文件 | 臂 | manifest_sha256 | 说明 |
|---|---|---|---|
| eval/e1a_weight_manifest.json | （v1，作废） | 2f6d5a9d…272f5 | prostate 0.5731/n=25 含 uterus |
| eval/e1b_weight_manifest_v2.json | W | 98ff4d5c…19f0f4f | prostate 0.7405/n=18 |
| eval/e1c_u_weight_manifest.json | U | b894cb32…c31da8 | 全 1.0，derived_from v2 |
