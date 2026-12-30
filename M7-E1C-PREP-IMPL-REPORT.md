# M7-e e1c 前置轮 实施终报（feat/m7-e1c-prep2 off cbee9f3，未推未合）

结论：五项前置都已完成并验证，冻结配置提案已写好，**未启动 1000-epoch 全训**。

## 提交（7 个）
| 提交 | 内容 |
|---|---|
| a0d31d1 | task1 双臂训练隔离：U trainer `nnUNetTrainer_BDIdentity`/`…5epochs`，`--arm w\|u`，`--seed`，臂与 manifest 绑定校验 |
| 76cfa6d | task2 U 全 1 manifest |
| e1f1547 | task3 label-15 独立语义证据，附 task1 两臂冒烟记录 |
| bde844d | task4 确定性加权验收 |
| d0c8c0a | task5 实验评估落库隔离（`exp-` 命名空间） |
| 4cbfa3f | frozen config 提案 `[config-change]` |
| （本提交） | impl log 收尾 + 终报 |

## 改动文件
- 生产：`src/bodydonor/e1b_trainer.py`（+`check_arm_manifest`/`manifest_is_identity`/`seed_everything`）、`src/bodydonor/holdout.py`（+`EXPERIMENT_MV_PREFIX`/`is_experiment_model_version`，`persist_gate_result` 遇实验行写 pending）、`src/bodydonor/student_pred.py`（passed 选择排除 `exp-`）、`scripts/nnunet_trainers/nnunet_trainer_bd_weighted.py`（BD_ARM、`initialize` 读 BD_SEED、U trainer 两个类）、`scripts/run_nnunet_stage2b.py`（`ARM_TRAINERS`、`--arm`/`--seed`，测量文件 `stage2b-*-<arm>.json`）。
- 新脚本：`scripts/build_e1c_u_manifest.py`、`scripts/build_label15_evidence.py`（带 `--verify`）、`scripts/e1c_determinism_check.py`。
- 新制品（入仓）：`eval/e1c_u_weight_manifest.json`、`eval/label15_semantics_evidence.json`、`config/e1c_frozen_config.yaml`（提案）；`eval/.gitignore` 白名单 +2。
- 新测试：`tests/test_e1c_arm_isolation.py`(13)、`test_e1c_u_manifest.py`(6)、`test_e1c_label15_evidence.py`(4)、`test_e1c_determinism.py`(3)、`test_e1c_experiment_isolation.py`(6)。**没有改既有测试文件。** 每组都先在基线/实现前确认红。

## 测试
- 主 venv 全量：1148 tests，4 failed，0 errors，8 skipped。这 4 项都缺 gitignored 的评估产物，在基线 cbee9f3 上同样失败；补上这两份文件后 4 passed。不是本轮回归。
- nnunet venv：e1b trainer 15 + e1c 15 = 30 passed。`ruff check .` 全绿。

## Manifest 哈希
| 臂 | 文件 | manifest_sha256 | 文件 sha256 |
|---|---|---|---|
| W | eval/e1b_weight_manifest_v2.json | 98ff4d5c46a5a38b549593039cac8adbbfec6ae7760342319c03a00ab19f0f4f | 153b00a2…5044 |
| U | eval/e1c_u_weight_manifest.json | b894cb32301a9e60ad1583a544d6fac2d8d6d0c0663dd785b2c7f059f0c31da8 | 867a183c…9fbe |

## 验收证据
1. **双臂隔离**：两臂各跑 5 epoch 冒烟，seed 12345，持 GPU 锁。U 1826.9s，Val Dice 0.0523，ckpt `5214fc99…`，trainer_name=BDIdentity5epochs；W 1774.4s，Val Dice 0.0546，ckpt `89993…`，trainer_name=BDWeighted5epochs。W 跑完后 U 的 checkpoint sha256 不变，确认不互覆。证据在 `~/m4-logs/e1c-prep2/`、`~/m4-logs/stage2b-short-train-{u,w}.json`。e1b 冒烟原目录跑前已备份为 `…BDWeighted5epochs__…-e1b-backup`（ckpt `3255e05a…`）。
2. **U manifest**：35×15 全 1.0，arm_id=u。S0 与三集划分哈希和 v2 相同。重建结果与入仓文件相同（有测试断言）。
3. **label-15**：取 AMOS 官方元数据 CSV（Zenodo 7262581 独立文件，sha256 `cdb3ba1a…`）的 sex 列逐例比对：18 M 对应 prostate，6 F 对应 uterus，amos_0104 为 F 且无 label 15，**0 例冲突**。第二量度用 label-15 体积：prostate 10.2–31.3 mL，uterus 33.0–129.7 mL，两组不重叠。世界坐标 S-I 差与 e1b 体素 z 差同号。从制品推导 prostate reliability = 0.740475/n=18，与 v2 一致。`--verify` 凭原始数据重算，结果与制品一致。
4. **确定性**：损失层两次逐位一致。shuffle 后权重跟随 case，逐 case 损失不变。合成小网 40 步轨迹逐位一致，换 U 后轨迹有差异。用真实 trainer、真实数据在 GPU 上跑两次各 100 步，max_abs_diff=0.0（470s）。
5. **落库隔离**：`exp-` 前缀的行由 `persist_gate_result` 一律写 pending（判据结果进 gate_metrics.experiment_passed），`student_pred` 排除 `exp-`。测试覆盖“实验行被手工改成 passed 且最新”的情形。生产库只读核对：没有 `exp-` 行。

## 未决问题（需用户定）
1. **初始化口径**：提案采用“同种子随机初始化”，与 e1b 冒烟一致。如果 D3 的“同一初始化”指从 S0 checkpoint 起训，要改用 `-pretrained_weights` 并补跑冒烟。
2. **全训逐位复现**：nnU-Net `run_training` 强制 `cudnn.benchmark=True`，且增强走多进程，同种子全训也不保证逐位一致。task4 的逐位结论只覆盖损失层，以及单线程增强加确定性 cudnn 的训练级。
3. **v2 名义 arm_id="u"**：这是 e1b 冻结时留下的值，已经进了 manifest_sha256，改不了。W 臂改用“非全 1”校验，再加冻结配置钉住哈希。
4. **`exp-` 前缀靠调用方遵守**：`register_student_model.py` 没改，e1c 注册时要用提案里的 MV ID。
5. W 输出目录 `nnUNetTrainer_BDWeighted__…` 已存在（只有单测遗留的 training_log，没有 checkpoint），全训前要清点。
