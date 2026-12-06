# M7-E1B-IMPL-LOG — e1b 训练器接线实施日志（worktree 内）

> 分支 `feat/m7-e1b-trainer-wiring`，HEAD 起点为 `32dc32b`（e1a 冻结）。
> 只做 e1b（接线），不做 e1c（全训与效果判断）。

## 进度

### Phase 0 — 三项收尾

**0.2 前置证据实测（2026-12-06，本机亲跑）**：

- calib 25 例逐例探测 GT label 15 vs 教师 ts_out/prostate.nii.gz：
  - 18 例教师前列腺检出（dice 0.5366–0.8682），GT label 15 质心在膀胱（label 14）
    **下方**（z 差 −2.6 ～ −8.0 个体素）——前列腺在膀胱后下方，标注语义 = prostate。
  - 6 例（amos_0076/0083/0086/0094/0097/0109）教师前列腺为空、GT label 15 质心在
    膀胱**上方**（z 差 +1.8 ～ +5.6）——子宫在膀胱上方，标注语义 = uterus。
    证据呈双峰分布、无边界例。
  - amos_0104 GT 完全不含 label 15 → 该例无第 15 类 GT，不纳入 prostate 可靠性。
- 语义修正后 reliability[prostate] = 0.7405（n=18 ≥ min_support 10，数值有效，
  无 unknown）；v1 的 0.5731（n=25，含 6 例 uterus GT 错误计入）作废另存。
- 影响：全部 35 个 train case 的 prostate 权重按 0.7405/0.5731 ≈ 1.29 上浮；
  3 个零权重保护下限位置不变（raw agreement=0）。

**0.1 等价性探针实测（nnunet venv 2.8.1 + torch 2.5.1，CPU）**：

- 原生 `DeepSupervisionWrapper(DC_and_CE_loss)`（plans 3d_lowres，batch=2、
  batch_dice=False、深监督 5 层 factor [0.533, 0.267, 0.133, 0.067, 0]）与
  全 1 权重逐样本逐类加权实现：5 组随机 batch 上 loss 差 ≤ 2.4e-7（float32
  累积，F.cross_entropy 与 log_softmax+gather 归约顺序不同）、梯度逐元素差
  ≤ 9.1e-13。容差定 loss ≤ 1e-5、grad ≤ 1e-4（覆盖量级两个数量级余量）。
- batch['keys'] = 数据集 identifiers（case_id 字符串，排序后）；权重按
  case_id 查 manifest，与 batch 位置无关。

## Phase 0 交付（commit fb20d02 / 89038a6）

- 协议修订 v2（§6 损失公式 + §3 label-15 语义 + §10 修订记录）；
- 三份冻结 JSON 入仓（eval/.gitignore 白名单）；
- manifest v2（`eval/e1b_weight_manifest_v2.json`，manifest_sha256
  `98ff4d5c46a5a38b549593039cac8adbbfec6ae7760342319c03a00ab19f0f4f`，
  35 case × 15 类，arm_id="u"，双重哈希自校验通过）；
- 测试：test_e1b_trainer.py 15 项（nnunet venv）+ test_e1b_eval_cache.py
  9 项（主 venv）全绿。

## Phase 1 接线记录

### 1.1/1.2 trainer + 评估缓存隔离（89038a6）

- `scripts/nnunet_trainer_bd_weighted.py`：BDWeightedDCandCELoss（协议 §6 v2
  逐样本逐类）+ BDWeightedDeepSupervisionWrapper（Σ factor_d · mean_b）+
  nnUNetTrainer_BDWeighted（train_step 按 batch['keys'] 查 manifest 替换 W；
  batch_dice=True / 缺 BD_WEIGHT_MANIFEST 即失败不回落）+ 5epochs 变体。
- `src/bodydonor/e1b_trainer.py`：weights_for_batch（(B,16)，背景恒 1，
  "unknown"→1，缺 case/缺类 raise）+ load_manifest_checked（文件 sha256 +
  manifest_sha256 双重校验）+ write_run_manifest（不可变）。
- `scripts/run_nnunet_stage2b.py`：--weight-manifest 接线（short-train /
  train），measure JSON 记录 manifest 哈希。
- `src/bodydonor/e1b_eval_cache.py` + `eval/evaluate_student_holdout.py`：
  student_predict_isolated 缓存键含 checkpoint/输入/预处理哈希 + arm_id；
  命中先校验，不符重算（用户探针：换 checkpoint 后不返旧预测、推理调用 > 0）。
- D8 接线说明：student_pred 选最新 gate_status=passed 的逻辑本轮不改——
  实验权重不注册 gate_status=passed（register_student_model.py 默认 pending，
  e1c 才写门禁结果），实验模型不进可用选择集合（回退判定 §1.5 的隔离由
  注册纪律保证，非 student_pred 改动）。

### 1.3 trace 接线（D6/D13）

- `src/bodydonor/qc_trace.py`：record_distill_weighting_trace（新
  pipeline_stage 取值 `distill_weighting`，String(32) 无表变更——D13）。
- series_id / mask_version_id 非空列不伪造：给空即 ValueError，批次级证据
  （run_id、manifest 哈希、arm_id、data_source）进 input_refs.run_manifest。
- `write_run_manifest`：不可变 run manifest（已存在即 raise，不同 run 不同
  路径）。
- 测试：test_e1b_trace_wiring.py 4 项（scratch 库真实写/查/回溯、不伪造
  标识、String(32) 长度、manifest 不可变）全绿。

### 1.4 settings 持久化

- 模板：`config/e1b_settings.yaml.template`（入仓，占位符 <DATA_DIR>/<DB_URL>）。
- 本地持久：`~/.config/bodydonor/e1b_settings.yaml`（不入仓——机器路径）；
  load_settings 显式传 path 验证通过（deployment_mode/data_dir/db url 全对）。
- 本轮不改全项目 load_settings 路径解析（prompt 明确不顺带改）。

### 1.5 amos_0069 事后补录核查（2026-12-06 亲查）

- `~/data/BodyDonor/calib/amos22_ct/amos_0069/source.json`：attestation=asserted，
  evidence=run_output（run_distill_teacher_inference.py 产物）；
- 教师 mask 在场（ts_out/prostate.nii.gz 等 117 类），image mtime 08:26、
  mask 08:35（同窗口实测）；
- 推理 summary：calib 25/25 完成 0 失败（e1a_calib_teacher_inference.json）。
- **结论：证据足够，接受补录标记，不重跑该例。**

### 1.6 5 epoch 冒烟（真跑记录）

- 命令：`.venv/bin/python scripts/run_nnunet_stage2b.py short-train
  --weight-manifest eval/e1b_weight_manifest_v2.json`（GPU 锁全程持锁）。
- trainer：nnUNetTrainer_BDWeighted5epochs（真加权，非恒等 manifest 走旧
  trainer——D1 验收）。结果见 `~/m4-logs/stage2b-short-train.json` 与
  `~/m4-logs/e1b-smoke-verify.log`。

**冒烟失败与修复记录（2026-12-06 亲跑，3 轮修复）**：

1. **第 1 次（8.1s 崩）**：nnU-Net 外部 trainer 发现机制逐个 import
   `nnUNet_extTrainer` 目录下全部模块——trainer 放 scripts/ 与 14 个无关
   脚本混放，`bench_browser_frames.py` 顶层 `import websocket` 在 nnunet
   venv 缺包即崩整个发现过程（ModuleNotFoundError raise 于平铺层循环，
   永远到不了 trainer 模块）。
   修复：trainer 移专属子包 `scripts/nnunet_trainers/`（`__init__.py` +
   trainer 模块），`_weighted_loss_cls`/测试同改子包导入。
2. **第 2 次（6.4s 崩）**：同一根因——bench_niivue_full / bench_review_combined
   也顶层 `import websocket`。修复：三脚本 websocket 改 main() 内懒导入
   （顶层 import 会崩 nnU-Net 发现机制，注释写明）。
3. **第 3 次（26.0s，真实训练启动后崩）**：trainer 被发现（"Found class in
   nnunet_trainers.nnunet_trainer_bd_weighted"），Epoch 0 启动（VRAM 6.7GB），
   `gather(): Expected dtype int64 for index`——nnU-Net DataLoader 产
   **float** segment_targets（RobustCrossEntropyLoss 同款 `target.long()`）。
   修复：BDWeightedDCandCELoss.forward 加 `tb.long()`（CE gather + W index +
   Dice 入参，与原生 `gt.long()` 同款）；测试 `_make_batch` target 改
   float 同款。
4. **第 4 次（真跑完成）**：trainer 发现正常，28 训练 + 7 验证 case。
   - 5 epochs 全部跑完（Epoch 0-4，epoch time 118–132s）；
   - **checkpoint 身份实测**：`trainer_name = nnUNetTrainer_BDWeighted5epochs`
     （checkpoint_best.pth 实读，D1 验收——真加权 trainer，非恒等 manifest
     走旧 trainer）；
   - **非恒等权重 loss 曲线与恒等不同**：EMA pseudo dice 加权
     [0, 0.0046, 0.0089, 0.0133, 0.0172]（5 epochs）vs 历史 native trainer
     （恒等）[0, 0.0003, 0.0036, 0.0085, 0.0129, …]（前 5 epochs）——两条曲线
     不同（加权通路生效，验收 3 真跑证据）；
   - manifest 哈希实测出现在 measure JSON（`weight_manifest_sha256`
     `98ff4d5c…19f0f4f`，与 v2 manifest 一致）；
   - validation 导出 nnUNet_def_n_proc=1 串行（历史实测 OOM 降档），7 例完整；
   - **端到端 exit 0**（1845.0s，peak VRAM 10045 MiB）：Mean Validation Dice
     0.0511（5 epochs 冒烟量级，非效果判断——e1c 全训才报效果）。

### 交接点状态（D12/D14/D15/D17/D18）

- **D12**（scratch 环境 trace 三步验证）：test_e1b_trace_wiring.py 4 项全绿
  （scratch 临时库真实写入 → SQL 查询 → input_refs.run_manifest 来源回溯）。
  正式人工走查放 e1c 后（用户已定）。
- **D14**（MCF_T1_0021）：继续排除，本轮无 MRI 几何改动（e1b 全部为 CT 链路
  接线），不阻塞；该 case 在 main checkout/本 worktree 均无引用，原因记录
  在 N1 轮次文档（M7-NEXT-PLAN 决策清单），不重复落仓。
- **D15**（nni 历史回填）：推迟，本轮零依赖（e1b trainer 不读 nni 产物）。
- **D17/D18**：run manifest 独立 `data_source` 已记录
  （write_run_manifest + record_distill_weighting_trace 双处：e1a_frozen_train_pool
  (Dataset501_BodyDonorDistill)）；D17 文档项在协议 §10 修订记录内。

**e1c 交接点（本轮不做，留给 e1c）**：

1. 1000-epoch W/U 成对全训（GPU 算力须用户批准）。
2. W/U 训练输出目录隔离：nnU-Net 按 trainer 类名建目录，两臂同 trainer 类
   + 恒等/冻结 manifest 会写同一目录——e1c 须用两个 trainer 名变体（如
   BDWeighted 与 BDWeightedIdentity）或不同 nnUNet_results 子目录，否则
   checkpoint 相互覆盖。
3. 效果判断（0.8014 硬门 + W−U 对比）与回退判定（D8）。
4. `persist_gate_result` 写门禁字段（实验权重保持 pending，不进
   gate_status=passed 选择集合——D8 隔离由注册纪律保证）。
5. amos_0069 补录标记随 e1a 终报走（本日志 §1.5 已核查接受）。

（后续按阶段追加）
