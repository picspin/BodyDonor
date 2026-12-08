# M7-E1C-FREEZE 实施日志

分支 `feat/m7-e1c-freeze` off `58321a8`；worktree `~/work/BodyDonor-e1c-freeze`。环境：主 `.venv` + `PYTHONPATH=src`。

- 2026-12-08 task1(a) 哈希核对：W v2 文件 153b00a2…/manifest 98ff4d5c…、U 文件 867a183c…/manifest b894cb32…、S0 ckpt 36e8e53b…、splits_final c7629018…、plans b7e0b1f0…、calib 162acd3f…、holdout cbce6f5e… **全部与提案一致**；case_ids_hash：train 35（fold0 train28+val7）b6f90c1fe6ccc16c、calib 25 ad8f5b06739ced68、gate 30 218a663e218d4ce7 一致。label-15 证据提案未 pin，新增 pin：evidence 379365a9…、builder c6f7990e…。
- 2026-12-08 task1(b) `config/e1c_frozen_config.yaml` status→frozen；加 user_decisions(d1–d5)、reproducibility、label15_evidence；两臂 output_dir 改新目录 `~/data/BodyDonor/nnUNet_results_e1c/{w,u}/…`（旧目录记 legacy_output_dir）；launch 加 `--results-root`（task4 实现）。
- 2026-12-08 task1(c) 决定：不把冻结配置接进训练入口（未决项 U1）。W pin 由代码常量承担（task2），一致性由测试/启动前检查断言。
- 2026-12-08 task1(d) 新增 `tests/test_e1c_frozen_config.py` 5 passed（注：配置文件是数据非逻辑，测试与配置同步写成，未单独演示红）。
- 2026-12-08 task2(a) 现状：check_arm_manifest(arm="w") 仅查非全 1；docstring 声称的 `run_nnunet_stage2b.ARM_MANIFESTS` 哈希钉死**并不存在**（grep 零命中）→ W 原本无 pin。
- 2026-12-08 task2(c) 先红：tests/test_e1c_w_pin.py 7 项中 3 失败（常量缺失 ImportError + 篡改自洽副本 / 伪造字段 2 项 DID NOT RAISE）。
- 2026-12-08 task2(b) 实现：e1b_trainer 加 `E1C_W_MANIFEST_SHA256` 常量 + `manifest_content_sha256()`（按内容重算，不信文档自带字段；load_manifest_checked 自校验复用之）；check_arm_manifest(w) 加 pin 校验，不符 raise 不回落；不看 arm_id。所有 W 入口（run_nnunet_stage2b._require_manifest、trainer.load_weight_manifest）都经 check_arm_manifest，一处生效。
- 2026-12-08 task2(d) 主 venv e1b/e1c 6 文件 exit 0；nnunet venv test_e1b_trainer/arm_isolation/determinism/w_pin exit 0；ruff 绿。
- 2026-12-08 task2 ruff check 发现 2 处（E501/SIM300，新测试文件）已修 + 新测试 ruff format，amend 进 task2 提交。e1b_trainer.py format 不净为基线 58321a8 既有（只报不改）。
- 2026-12-08 task3(a) 现状：register_student_model.py 只有 main()，mv_id 硬编码 `student-nnunet-v2-distill-<UTC>`，gate_status 硬编码 pending；无法传入 exp- id，故 e1c 实验行原本无注册路径（只能手工建行）。persist_gate_result 对 exp- 恒 pending；student_pred 选择排除 exp-。
- 2026-12-08 task3(c) 先红：tests/test_e1c_register_exp_guard.py 6 项全红（register_model_version / default_model_version_id 不存在）。
- 2026-12-08 task3(b) 实现（二选一选"拒绝"）：抽出 `register_model_version(settings, *, model_version_id, gate_status="pending", manifest_path)`；exp- 且 gate_status≠pending → RuntimeError 不建行（不静默改写）；exp- 行 gate_metrics.experiment=True。main() 加 `--model-version-id`（默认仍为生产时间戳 id，行为不变）。选择侧兜底（exp- 被事后误标 passed 仍不选）由测试覆盖。
- 2026-12-08 task3(d) test_e1c_register_exp_guard + test_e1c_experiment_isolation exit 0；ruff check 绿。register_student_model.py format 不净为基线既有（只报不改）。
- 2026-12-08 task4(a) 盘点（只读，未删未改）：旧 W 目录 `~/data/BodyDonor/nnUNet_results/Dataset501_BodyDonorDistill/nnUNetTrainer_BDWeighted__nnUNetPlans__3d_lowres/fold_0` 28 个文件，全部是 training_log_*.txt（合计 39996 B，404/1616/2020 B 三种大小，mtime 2026-12-06 22:33 → 2026-12-08 11:27），**无 checkpoint**。旧 U 目录 `nnUNetTrainer_BDIdentity__…` **不存在**。记录在 `eval/w_training_log_inventory.json`（含 size/mtime/sha256；eval/.gitignore 已加白名单）+ 生成/核对脚本 `scripts/e1c_inventory_w_logs.py [--check]`。发现：nnunet venv 的 test_e1b_trainer 实例化 W trainer 时**会往旧 W 目录追加 training_log**（11:27 那份就是本轮 task2 跑测试产生的）；--check 只对"已盘点文件缺失或变化"判失败，新增文件报 drift。
- 2026-12-08 task4(b) run_nnunet_stage2b 原本**没有**输出目录覆盖（目录由 nnUNet_results + trainer 名决定）→ 加最小机制 `--results-root`（short-train/train 两个子命令）：子进程的 nnUNet_results 覆盖成该值，arm_output_dir/_arm_record 同步；默认行为不变。新建空目录 `~/data/BodyDonor/nnUNet_results_e1c/{w,u}/Dataset501_BodyDonorDistill/<trainer>__nnUNetPlans__3d_lowres`（0 文件），路径已写进冻结配置 arms.*.output_dir 与 launch。nnUNet_preprocessed/raw 不变，所以两臂读同一份预处理数据。
- 2026-12-08 task4(c) 先红：tests/test_e1c_results_root.py 3 项失败（不支持 results_root 参数 / CLI 退出码 2 / 新目录尚不存在）→ 实现 + 建目录后与 arm_isolation、frozen_config 一起 exit 0；ruff check 绿；inventory --check exit 0。run_nnunet_stage2b.py 的 format 不合规在基线就存在（只报不改）。
