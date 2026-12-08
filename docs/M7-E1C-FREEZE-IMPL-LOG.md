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
