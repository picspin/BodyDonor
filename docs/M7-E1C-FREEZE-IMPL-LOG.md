# M7-E1C-FREEZE 实施日志

分支 `feat/m7-e1c-freeze` off `58321a8`；worktree `~/work/BodyDonor-e1c-freeze`。环境：主 `.venv` + `PYTHONPATH=src`。

- 2026-12-08 task1(a) 哈希核对：W v2 文件 153b00a2…/manifest 98ff4d5c…、U 文件 867a183c…/manifest b894cb32…、S0 ckpt 36e8e53b…、splits_final c7629018…、plans b7e0b1f0…、calib 162acd3f…、holdout cbce6f5e… **全部与提案一致**；case_ids_hash：train 35（fold0 train28+val7）b6f90c1fe6ccc16c、calib 25 ad8f5b06739ced68、gate 30 218a663e218d4ce7 一致。label-15 证据提案未 pin，新增 pin：evidence 379365a9…、builder c6f7990e…。
- 2026-12-08 task1(b) `config/e1c_frozen_config.yaml` status→frozen；加 user_decisions(d1–d5)、reproducibility、label15_evidence；两臂 output_dir 改新目录 `~/data/BodyDonor/nnUNet_results_e1c/{w,u}/…`（旧目录记 legacy_output_dir）；launch 加 `--results-root`（task4 实现）。
- 2026-12-08 task1(c) 决定：不把冻结配置接进训练入口（未决项 U1）。W pin 由代码常量承担（task2），一致性由测试/启动前检查断言。
- 2026-12-08 task1(d) 新增 `tests/test_e1c_frozen_config.py` 5 passed（注：配置文件是数据非逻辑，测试与配置同步写成，未单独演示红）。
