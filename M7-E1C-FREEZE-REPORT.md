# M7-E1C-FREEZE 启动前检查报告

分支 `feat/m7-e1c-freeze` off `58321a8`（本地，未推未合）。**未启动 1000-epoch 全训，也没有重跑冒烟。**

## 1. 冻结配置
`config/e1c_frozen_config.yaml`，status: **frozen**，文件 sha256 `0ae1c71109bda98f266c27e79abd9f963f2e747f56213a38542a86571ce36315`。

| 项 | pin 值 | 实测 |
|---|---|---|
| W manifest v2 | manifest_sha256 `98ff4d5c…0f4f` / 文件 `153b00a2…5044` | 一致；原件未改 |
| U 全 1 manifest | manifest_sha256 `b894cb32…1da8` / 文件 `867a183c…9fbe` | 一致 |
| S0 checkpoint | `36e8e53b…6f41`（student-nnunet-v2-distill-20261109T062920Z） | 一致 |
| label-15 证据 / 构建脚本 | `379365a9…3b4` / `c6f7990e…f22`（本轮新 pin） | 一致；`--verify` OK |
| train 35 | case_ids_hash `b6f90c1fe6ccc16c`，splits_final `c7629018…0cb7` | 一致（fold0 train 28 + val 7） |
| calib 25 | `ad8f5b06739ced68`，文件 `162acd3f…1a` | 一致 |
| gate 30 | `218a663e218d4ce7`，文件 `cbce6f5e…a6c869` | 一致；三集两两不相交 |
| plans | `b7e0b1f0…9865` | 一致 |

初始化方式 random_same_seed，种子 12345；预算 1000 epoch × 250 iter，nnUNet_compile=false，nnUNet_def_n_proc=1；两臂串行约 66h。
新输出目录：W `~/data/BodyDonor/nnUNet_results_e1c/w/Dataset501_BodyDonorDistill/nnUNetTrainer_BDWeighted__nnUNetPlans__3d_lowres`，U `…/nnUNet_results_e1c/u/…/nnUNetTrainer_BDIdentity__nnUNetPlans__3d_lowres`（两个目录都已建好，且为空）。

**复现口径（决定 2）**：loss 层及单线程确定性训练已验证（100 步逐位复现，差 0.0）；完整 nnU-Net 训练不承诺逐位复现。

## 2. 五项决定的落实
1. **初始化**：配置写为 random_same_seed / 12345；launch 中两臂都是 `--seed 12345`，都不带 -pretrained_weights。
2. **复现口径**：写进 `user_decisions.d2_reproducibility` 和 `reproducibility` 段，本报告 §1 也写了。
3. **产物身份 / 运行身份**：v2 原件没动（sha 一致）。`check_arm_manifest(arm="w")` 现在会同时检查两点：权重不能全为 1；按内容重算的 manifest_sha256 必须等于 `E1C_W_MANIFEST_SHA256`（这个常量和冻结配置一致，由测试断言）。它不看 arm_id。重算哈希时不采信文档里自带的字段，所以"改了权重并把自哈希一起重算"的副本也会被拒。另外发现，原 docstring 提到的 `ARM_MANIFESTS` 哈希钉死实际并不存在，也就是说本轮之前 W 臂只有"非全 1"这一道检查。
4. **exp- 注册入口**：`register_student_model.register_model_version`：如果 id 带 exp- 前缀、gate_status 却不是 pending，直接 RuntimeError，不建行（选的是"拒绝"，不会悄悄改写成 pending）；exp- 行的 gate_metrics 会标 experiment=True。CLI 新增 `--model-version-id`，默认 id 不变。测试覆盖了这种情况：exp- 行被人事后手工改成 passed，student_pred 依然不会选它。
5. **旧日志**：旧 W 目录有 28 个 training_log_*.txt（39996 B，无 checkpoint），旧 U 目录不存在；明细写在 `eval/w_training_log_inventory.json`（size/mtime/sha256），没有删任何文件。正式运行通过新增的 `run_nnunet_stage2b.py --results-root` 指到新的空目录。

## 3. 启动前检查（`scripts/e1c_prelaunch_check.py`，只读）——**20/20 PASS**
config.fields；哈希 6 项；splits case_ids_hash + 不相交；两臂同种子/预算/初始化；输出目录 W≠U 且新≠旧；新目录存在且为空；launch 实际解析到新目录；W v2 通过；U 通过（全 1 + arm_id=u）；W 拒绝 U manifest；临时篡改副本被检出（原文件未动）；v2 原件未动；label15 `--verify` OK；生产库只有 S0 一行（passed），exp- 记录 0 条（sqlite 以 `mode=ro` 打开）；旧日志盘点仍成立（0 缺失、0 新增）。

## 4. 测试
- 全量（主 venv）：**1163 passed / 4 failed / 0 errors / 8 skipped**（tests=1175，705.6s）。4 个失败与基线相同，都缺 gitignored 的 `eval/student_holdout_results.json`、`eval/holdout_results.json`；临时补上这两个产物后，这 4 个全部通过（4/4，之后已删）。提示词给的基线口径是 1148/4/0/8；本分支比基线新增 27 个测试（collect 1146→1173），没有新增失败。
- nnunet venv：43 passed（e1b_trainer / arm_isolation / determinism / w_pin / u_manifest）。
- ruff check：全绿。几个被改动的既有文件（e1b_trainer.py、run_nnunet_stage2b.py、register_student_model.py）在基线就 format 不合规，本轮只报告、没有修。
- 两臂 5-epoch 冒烟 Dice：U 0.052347 / W 0.054614，**是从日志读出的结果，本轮没有重跑**。

## 5. 未决项
- **U1 训练代码启动时不读冻结配置。** 本轮刻意没有接线。W 的 pin 是代码常量，与配置的一致性靠测试和启动前检查断言来保证。正式启动的约定：先跑 `e1c_prelaunch_check.py`，得到 20/20 再执行 launch 段的两条命令。要不要把配置接进训练入口，请用户决定。
- **U2 新空目录要靠 CLI 显式传入。** 正式启动必须带 `--results-root ~/data/BodyDonor/nnUNet_results_e1c/{w,u}`（launch 段已写好）。如果漏了这个参数，输出会落回旧目录。脚本没有强制要求，是否改成强制待定。
- **U3 nnunet venv 的 test_e1b_trainer 默认会往旧 W 目录追加 training_log。** 它用的是 `setdefault nnUNet_results`。本轮给它设了临时 nnUNet_results 来规避；盘点里的 11:27 那份日志就是本轮 task2 跑测试时产生的，已收进盘点。修这个测试会改到既有测试文件，按约束没动。
- **U4** 上面提到的三个既有文件 format 不合规（基线就有）。
- **U5 测试数对不上。** 在 58321a8 我 collect 到 1146 个测试，而提示词基线 1148/4/0/8 合计 1160，差 14 个。可能是 collect 环境或口径不同，本轮没有重跑基线全量来核实。
