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
- 22:18–23:19 task1(d) 两臂 5 epoch 冒烟（`~/m4-logs/e1c-prep2/smoke.sh`，串行各持 GPU 锁，seed 12345；跑前备份 e1b 冒烟目录为 `nnUNetTrainer_BDWeighted5epochs__…-e1b-backup`，其 checkpoint sha256 `3255e05a…`）：
  - U：exit 0，1826.9s，峰值 9607 MiB，Mean Val Dice 0.0523；目录 `nnUNetTrainer_BDIdentity5epochs__nnUNetPlans__3d_lowres`；checkpoint sha256 `5214fc99…51aff`，`trainer_name=nnUNetTrainer_BDIdentity5epochs`，train_losses 0.4775/0.2762/0.2427/0.2141/0.2098；manifest_sha256 b894cb32…。
  - W：exit 0，1774.4s，峰值 9607 MiB，Mean Val Dice 0.0546；目录 `nnUNetTrainer_BDWeighted5epochs__…`；checkpoint sha256 `89993…85bb5`，`trainer_name=nnUNetTrainer_BDWeighted5epochs`，train_losses 0.4426/0.2521/0.1932/0.1617/0.1443；manifest_sha256 98ff4d5c…。
  - **不互覆**：U checkpoint sha256 在 W 跑前/跑后一致（`u_ckpt_after_u.sha` == `u_ckpt_after_w.sha` = 5214fc99…）。测量记录 `~/m4-logs/stage2b-short-train-{u,w}.json`（含 arm/trainer/output_dir/manifest 哈希/seed）。
- 22:52 task3(a) 元数据：Zenodo record 7262581 的 `labeled_data_meta_0000_0599.csv` 是**独立 record 文件**（非仅在 zip 内），API 直接下载 35206 B，sha256 `cdb3ba1a…e143`，存 `~/data/BodyDonor/amos22_meta/`。列 `Patient's Sex`。25 例逐例对照：18 例 M = 先前 18 prostate；6 例 F = 先前 6 uterus（0076/0083/0086/0094/0097/0109）；amos_0104 为 F 且 GT 无 label 15。**完全一致，0 例冲突**。
- 23:00 task3(b) 第二量度（世界坐标 RAS mm，独立重算）：label-15 体积 prostate 组 10.2–31.3 mL vs uterus 组 33.0–129.7 mL（不重叠）；S-I 差 prostate −39.8～−13.2 mm / uterus +9.2～+28.0 mm（与 e1b 体素 z 差同号，一致）；A-P 差两组均为负（都在膀胱后方，不区分组，如实记录）。教师 Dice 重算 prostate 0.5366–0.8682、uterus 全 0。
- 23:05 task3(c)(d)：`scripts/build_label15_evidence.py`（不调用 judge_label15，主判据=元数据性别）→ `eval/label15_semantics_evidence.json`（入仓）；prostate reliability 从制品推导 mean=0.740475/n=18 = v2 值。`--verify` 凭原始数据重算与制品比对：OK（约 1m45s）。测试 `tests/test_e1c_label15_evidence.py` 4 passed。
- 2026-12-08 00:35 task5 实验评估落库隔离（命名空间方案）：
  - **机制**：实验 ModelVersion 的 `model_version_id` 必须以 `holdout.EXPERIMENT_MV_PREFIX = "exp-"` 开头（建议 `exp-e1c-w-seed12345` / `exp-e1c-u-seed12345`）。
  - **写**：`persist_gate_result` 对 `exp-` 行 gate_status **恒 pending**（门禁通过也不写 passed、失败也不写 failed），判据结果进 `gate_metrics.experiment=True / experiment_passed=<bool>`，其余 gate_metrics 字段与生产一致。非 `exp-` 行行为不变。
  - **读**：`student_pred.load_student_prediction` 选择 = `gate_status=passed` **且** id 不以 `exp-` 开头（双保险：手工把实验行改成 passed 也选不到）。
  - 生产库核对（只读）：model_versions 共 1 行 `student-nnunet-v2-distill-20261109T062920Z`（passed），无 `exp-` 行，新过滤对现状零影响。
  - 测试 `tests/test_e1c_experiment_isolation.py` 6 项：实现前 ImportError（红）；实现后连同既有 test_holdout/test_student_pred 共 34 passed。
  - 未覆盖：前缀约定靠调用方遵守——e1c 注册 W/U ModelVersion 时须用 `exp-` 前缀（`scripts/register_student_model.py` 未改；冻结配置里写明 ID）。
- 00:45 frozen config 提案 `config/e1c_frozen_config.yaml`（status: proposal，代码不读取）：S0 ID+sha256、三集哈希+文件哈希、plans/splits 哈希、1000 epoch、seed 12345、两臂 trainer/输出目录/manifest 两种哈希/exp- MV ID、验收门。哈希均本轮 sha256sum 实测。**未启动全训。** 待用户确认：初始化方式（同种子随机 vs 从 S0 起训）。
- 01:15 全量（主 venv，JUnit `~/m4-logs/e1c-prep2/full-verify.xml`）：tests=1148 failures=4 errors=0 skipped=8。4 failed 都缺 gitignored 评估产物（`eval/student_holdout_results.json`、`eval/holdout_results.json`）：在基线 cbee9f3 的临时 worktree 上同样 4 failed；从 `~/work/BodyDonor-e1b/eval/` 复制这两份文件（gitignored，不入仓）后，这 4 项 4 passed。不是本轮回归。nnunet venv：e1b trainer 15 + e1c 15 = 30 passed。`ruff check .` 全绿。
- 01:20 终报 `M7-E1C-PREP-IMPL-REPORT.md`。
