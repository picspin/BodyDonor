# M7-E1A-PROTOCOL — e1a 权重 manifest 协议（冻结，e1b 修订版 v2）

> **状态**：e1a 结项文档（2026-12-06），e1b 修订（2026-12-06）。作为 e1b（训练器接线）与 e1c（全训）的训练契约。
> **协议版本**：v2（修订记录见文末 §10）。e1b 训练器按本版 §6 实现。
> 基线 origin/main `5b0cd503`；计划 M7-NEXT-PLAN.md（md5 91e74006…）。
> 每项标注 **[用户已定]**（2026-12-05 审查）或 **[工程初值/提议]**（本切片决定，待校验）。

## 1. 范围

- e1a = 冻结划分 + 数值 reliability + agreement 定义 + 权重 manifest（**[用户已定] D1**：e1a 对应原 e1）。
- e1b（训练器接线）/ e1c（全训）不在本协议；本协议只定义数据与公式契约。
- 单教师 TS `total`、CT、Dataset501 的 15 类、3d_lowres 配置；`sequence` 维度在 CT 上取固定值 `n/a`，schema 保留该维度。

## 2. 冻结划分（三集两两不相交）[用户已定 D5]

| 集 | 构成 | case 数 | 哈希来源 |
|---|---|---|---|
| train | Dataset501 训练池（AMOS22 非 holdout 25 + CT-Lite 非 holdout 10），`distill_data.build_train_pool` 同源 | 35 | `eval/e1a_weight_manifest.json` 的 `train_case_ids_hash` |
| calib | AMOS22 CT `amos_0069..amos_0410` 段未进 train/gate 的 25 例（Zenodo record 7262581 Range 提取），`eval/e1a_calib_split.json` 冻结 | 25 | `calib_case_ids_hash` |
| gate | `eval/holdout.txt` 30 例（ts_public 15 + amos 15），历史回归集不重定义 | 30 | `gate_case_ids_hash` |

- 哈希格式 = `holdout.case_ids_hash`（sha256，排序后 `\n` 连接的 utf-8 摘要，16 hex）。
- 不相交断言：calib∩gate 走 `holdout.check_derived_source`（LeakError 非空即中止）；calib∩train 与 train∩gate 走 `holdout.check_leak` 同语义。断言在 `build_e1a_calib_split.py --freeze` 与 `e1a_weighting.build_manifest` 两处强制。
- **患者排重**：AMOS22 每 case 一患者（case_id 即患者标识）；三集内无重复 case_id，三集两两不相交即患者级排重。
- **calib GT 性质**：AMOS22 labelsTr 人工标注，**独立于 TS 教师**（非 TS 派生）——reliability 估计不被教师-真值同源偏置污染。类别映射 = AMOS 官方 1-15 编码 = Dataset501 的 15 类（`DISTILL_CLASSES` / `evaluate_holdout.AMOS_LABEL_MAP` 同源），零映射成本，映射哈希写进 `e1a_calib_split.json` 的 `label_encoding`。
- **12 个倾斜 series**（D10）：是 CHAOS MRI series（`~/data/BodyDonor/downloads/n1/chaos*`），只用于 MR 链路回归检查；不在本轮 CT train / calib / gate 任何一集里，无影响（已核实：三集构成全部为 CT）。
- calib 影像数据不进仓（`~/data/BodyDonor/calib/amos22_ct/`）；冻结清单（case 列表 + 哈希 + 来源）进仓（`eval/e1a_calib_split.json`）。

## 3. 数值 reliability_score [用户已定，2026-12-05]

- **定义**：`reliability_score[c] = mean(Dice(teacher_total_c, GT_c))`，在 **calib 集**上对**人工 GT**逐样本逐类 Dice 的均值。
- **维度**：`(teacher, task, modality, sequence, class)` = `(totalsegmentator, total, ct, n/a, class)`。e1 单教师，归一化退化为恒等，schema 保留该字段。
- **每类附**：支持数 `n`（calib 上该类有 GT 标注的病例数）、估计方法 `method`（`mean_dice_on_calib_teacher_vs_gt`）、来源哈希 `source_hash`（calib_split + 教师推理 summary 的 sha256 截断）。
- **min_support = 10** [用户已定 D4：每类 10 独立患者作工程起点]。`n < 10` → `reliability_score = "unknown"`，**不伪造可靠性、不补 0 或 1**。
- **禁令** [用户已定]：不许把 high 映射为 1、low 映射为 0；不许静默回退 `eval/holdout_results.json`（现有 `interaction_metrics.teacher_reliability` 返回三值分类、默认输入来自 hold-out，**不能直接参与权重乘法**，e1a 另生成数值 reliability）；不许用 gate（hold-out 30 例）参与推导。
- 位置：manifest 的 `reliability_score` 字段。
- **实测值（2026-12-06，calib 25 例全部 n=25 ≥ 10，无 unknown）**：liver 0.9578 / kidney_left 0.9410 / kidney_right 0.9391 / spleen 0.9286 / aorta 0.9046 / stomach 0.8993 / inferior_vena_cava 0.8291 / gallbladder 0.8012 / esophagus 0.7967 / urinary_bladder 0.7931 / pancreas 0.7761 / adrenal_gland_left 0.6895 / duodenum 0.6819 / adrenal_gland_right 0.6617 / prostate 0.5731。
  - **0.2 语义修正（v2，2026-12-06）**：prostate 0.5731/n=25 含 6 例 uterus GT 错误计入（AMOS label 15 = prostate/uterus；逐例判定见 §10）。修正后 **prostate = 0.7405/n=18**（仅教师检出+质心在膀胱下方的明确 prostate GT）；6 例 uterus GT 不纳入、amos_0104 无 label 15 不纳入。其余 14 类不变。修正后最低 3 类 = **右肾上腺 (0.6617)、duodenum (0.6819)、左肾上腺 (0.6895)**——prostate 上浮至 0.7405 后退出最低三类。
  - 历史 0.8014 暂时保留原回归口径（tests/test_evaluate_student_holdout.py 锁定数字不变）；语义修正后的 prostate 指标另列（REAL_V2_PROSTATE），不改统计口径后误报提升。

## 4. agreement [用户已定 D2]

- **定义**：冻结学生 **S0** 与教师逐样本、逐类 Dice，作为**待验证的加权代理**（候选 (a)）。
- **S0 checkpoint 标识**：DB 中 `gate_status=passed` 的最新 `ModelVersion`（单一候选，无歧义）：
  - `model_version_id` = `student-nnunet-v2-distill-20261109T062920Z`
  - `weights_key` = `~/data/BodyDonor/nnUNet_results/Dataset501_BodyDonorDistill/nnUNetTrainer__nnUNetPlans__3d_lowres/fold_0/checkpoint_final.pth`
  - sha256 记录在 manifest 的 `s0_checkpoint_sha256`；hold-out mean Dice 0.8014（历史线，e1c 硬门）。
- **raw_dice**：`raw_dice[s,c] = 2|T∩S| / (|T|+|S|)`，T = 教师 mask（ts_out 每类 NIfTI），S = S0 预测按类拆分。逐样本逐类原始 Dice **与实际权重分开保存**（`eval/e1a_raw_agreement.json` 只存 raw；实际权重在 manifest 的 `weights`）。
- **空类规则** [工程初值]：教师与学生在该 (case, class) 均无前景体素 → `raw_dice = 1.0`（无差异；与 `interaction_metrics.dice_binary` 同语义）。单边空 → 0.0。该规则值写进 manifest 的 `rule_config.empty_class_rule`（`empty_empty_eq_1`）。
- **禁动态更新权重** [用户已定]：权重在 e1a 冻结生成；训练期间不重算、不更新。

## 5. 权重公式与 manifest [用户已定 §1.4 第 1 项]

- **公式** [用户已定]：`w[s,c] = reliability[c] × agreement[s,c]`。
- **零权重保护** [工程初值]：乘积 < **0.1** 时取 0.1（正下限）。理由（D2）：教师对、学生漏时 Dice 可能为 0，直接相乘会让学生失去最需要学习的监督。**0.1 是工程初值、待 calib/短训检查，不看最终 gate 后调整**。
- **unknown 策略** [用户已定 D4]：reliability unknown 的位置，权重记字面 `"unknown"`（`unweighted_unknown` 策略），不补数值；该 sample×class 不进加权，按单教师未加权保留（e1b 消费）。
- **manifest schema**（sidecar JSON，`eval/e1a_weight_manifest.json`）：

```json
{
  "manifest_version": 1,
  "schema_version": "1",
  "teacher_id": "totalsegmentator",
  "task": "total",
  "modality": "ct",
  "sequence": "n/a",
  "registry_version": "v1",
  "rule_config_hash": "<sha256-16 of rule_config canonical JSON>",
  "rule_config": {"min_support": 10, "weight_floor": 0.1,
                   "empty_class_rule": "empty_empty_eq_1",
                   "agreement": "s0_vs_teacher_per_case_per_class_dice",
                   "reliability": "mean_dice_on_calib_teacher_vs_gt",
                   "arm_id": "u"},
  "calib_case_ids_hash": "<16 hex>",
  "train_case_ids_hash": "<16 hex>",
  "gate_case_ids_hash": "<16 hex>",
  "reliability_score": {"<class>": {"reliability_score": 0.93, "n": 25,
                                     "method": "mean_dice_on_calib_teacher_vs_gt",
                                     "source_hash": "<16 hex>"}},
  "min_support": 10,
  "weight_floor": 0.1,
  "s0_checkpoint": "<path>",
  "s0_checkpoint_sha256": "<64 hex>",
  "weights": {"<case_id>": {"<class>": 0.87 | "unknown"}},
  "cache_isolation": {"arm_id": "u", "weights_sha256": "<16 hex>"},
  "manifest_sha256": "<64 hex of canonical JSON of all other fields>"
}
```

- **哈希确定性** [用户已定 v3 §9.2]：同一输入同一 `manifest_sha256`；`rule_config` 任一变化 → `rule_config_hash` 与 `manifest_sha256` 均变。
- **per-arm 缓存隔离** [用户已定 §1.4 第 5 项，实现在 e1b]：`arm_id`（W/U 两臂取不同值）进 `rule_config` → 进 `manifest_sha256`；`cache_isolation.weights_sha256` 是 per-arm 权重哈希。e1b 的评估缓存键须含 arm_id + checkpoint 哈希 + 输入哈希。
- **缺项/泄漏/错位拦截**（`build_manifest` 强制）[用户已定]：
  - 必填字段缺一 → `ManifestError`；
  - calib∩gate 非空 → `LeakError`（不落盘）；calib∩train 非空 → `LeakError`；
  - agreement 缺类 / 多出 reliability 未覆盖的类 → `ManifestError`（类别错位）；
  - train case 缺 agreement 条目 → `ManifestError`（case 不全）；
  - 权重值域：float ∈ [0,1] 或字面 `"unknown"`，其他值非法。

## 6. 损失消费定义（e1b 接线前的冻结定义，e1b 修订 v2）[工程定义，e1b 须照此实现]

nnU-Net 复合损失 = `DeepSupervisionWrapper(DC_and_CE_loss)`。sample×class 权重 `W[s,c]`（manifest 的 `weights`，`"unknown"` 位置 W=1 即不加权）按如下方式消费；**先得 batch 标量 loss 再乘平均权重不接受** [用户已定 D2]。

> **e1b 修订（v2，2026-12-06）**：v1 手算把 Dice 写成"逐类正项相加"，
> 按 v1 复合公式最小化会推动 Dice **下降**（nnU-SoftDiceLoss 返回负 Dice）；
> 且 v1 的 `Σ_b` 会把 batch=2 的损失与梯度整体放大两倍（plans 记录
> `batch_dice=false`、`batch_size=2`）。v2 改为 `mean_b`、Dice 取正分数后
> 在 loss 中取负。

设 batch 有 B 个样本、C 个类别（含背景 C=16；权重只定义在前景 15 类，背景恒 1）。深监督第 d 层输出 `net_output_d ∈ R^{B×C×H_d×W_d×D_d}`，one-hot 目标 `y_d`。

**CE 部分（逐体素加权）**：
- 逐体素 CE：`ce_vox[b,c,v] = -y_d[b,c,v] · log softmax(net_output_d)[b,c,v]`。
- 逐体素权重：`ω[b,v] = W[s_b, c*(v)]`，`c*(v) = argmax_c y_d[b,c,v]`（该体素的 GT 类）。
- 加权 CE = `Σ_v ω[b,v] · Σ_c ce_vox[b,c,v] / Σ_v ω[b,v]`（权重归一化在逐样本内：加权均值，不改变量纲）。

**Dice 部分（按类加权平均，正分数）**：
- 逐类软 Dice **正分数**：`DiceScore_d[b,c]` 按 nnU-Net `SoftDiceLoss` 的 `get_tp_fp_fn_tn` 逐类计算（`batch_dice=False`，逐样本口径）。
- 加权 DiceScore = `Σ_c W[s_b,c] · DiceScore_d[b,c] / Σ_c W[s_b,c]`（前景 15 类内归一化；`"unknown"` 位置 W=1）。

**复合**：`loss_d[b] = weight_ce · CE_d[b] − weight_dice · DiceScore_d[b]`（nnU-Net 默认 `weight_ce=weight_dice=1`）。

**深监督**：`L = Σ_d factor_d · mean_b(loss_d[b])`，`factor_d` 沿用 nnU-Net plans 的深监督权重（e1a 不改）。

**核心验收（e1b 必须做）**：权重全 1 时，与实际安装版本的原生 nnU-Net 损失及 logits 梯度在容差内一致，覆盖 batch=2 和深监督。仅核对手算分数不够（nnU-Net 实现、float32 累积、归约顺序都以实测为准）。容差与理由写进测试（tests/test_e1b_trainer.py：loss ≤ 1e-5、grad ≤ 1e-4，实测 5 组随机 batch loss 差 ≤ 2.4e-7、梯度逐元素差 ≤ 9.1e-13，取上限两个数量级余量）。

**手算示例（2 样本 × 3 类，供 e1b 对照，v2 口径）**：

设 3 个前景类 A/B/C（背景略），样本 s1 权重 `W[s1] = {A: 0.9, B: 0.1, C: "unknown"}`，s2 权重 `W[s2] = {A: 0.5, B: 0.5, C: 0.8}`。`"unknown"` 位置按 W=1 消费，即 s1 的 C 类权重为 1。

Dice 层（单样本单层，soft Dice **正分数**逐类值为 `dc[s1] = {A: 0.8, B: 0.6, C: 0.4}`，`dc[s2] = {A: 0.7, B: 0.5, C: 0.9}`）：
- s1：加权和 = `0.9·0.8 + 0.1·0.6 + 1.0·0.4 = 0.72 + 0.06 + 0.4 = 1.18`；权重和 = `0.9+0.1+1.0 = 2.0`；加权 DiceScore = `1.18/2.0 = 0.59`；Dice 损失 = `−0.59`。
- s2：`(0.5·0.7 + 0.5·0.5 + 0.8·0.9) / (0.5+0.5+0.8) = (0.35+0.25+0.72)/1.8 = 1.32/1.8 ≈ 0.7333`；Dice 损失 = `−0.7333`。
- 对照（不加权，未改类贡献）：s1 未加权均值 0.60，加权后 0.59——权重改变了类贡献比例。

CE 层（单样本，GT 类逐体素权重均值）：设 s1 中 GT=A 的体素权重 0.9、GT=B 的 0.1、GT=C 的 1.0（unknown→1）；逐体素 CE 均值按权重加权：
- 若 s1 的体素分布为 A 60%、B 30%、C 10%，加权 CE 均值 = `(0.6·0.9·ce_A + 0.3·0.1·ce_B + 0.1·1.0·ce_C) / (0.6·0.9 + 0.3·0.1 + 0.1·1.0)`。
- 对照：不加权 CE = `0.6·ce_A + 0.3·ce_B + 0.1·ce_C`。

**复合**：`loss[s1] = 1.0·CE[s1] − 1.0·0.59`（Dice 正分数、loss 取负——最小化 loss 即最大化 Dice）。

**零权重保护在损失里的体现**：`W[s,c] = 0.1`（下限）意味着该类仍贡献 0.1/(ΣW) 的监督，不是 0——学生漏检类不会被完全排除在梯度外。

## 7. e1b 输入清单（本协议的交付物）

| 产物 | 位置 | 用途 |
|---|---|---|
| 权重 manifest | `eval/e1a_weight_manifest.json` | e1b 训练器读入（`--weight-manifest`） |
| raw agreement sidecar | `eval/e1a_raw_agreement.json` | raw_dice 审计（与实际权重分开） |
| 冻结 calib 清单 | `eval/e1a_calib_split.json` | reliability 来源审计 |
| 冻结划分断言 | `e1a_weighting.assert_calib_disjoint` + `holdout.check_leak/check_derived_source` | e1b/e1c 数据入口复用 |
| 损失消费定义 | 本协议 §6 | e1b `nnUNetTrainer_BDWeighted` 实现 |
| manifest 模块 | `src/bodydonor/e1a_weighting.py` | e1b 校验（缺项/哈希/类别） |

## 8. 决策标注汇总

- **[用户已定]**（2026-12-05，M7-NEXT-PLAN 决策清单）：D1（e1a 范围）、D2（agreement=冻结 S0 vs 教师逐样本逐类 Dice；零权重保护；损失定义前置）、D4（min_support=10；unweighted_unknown）、D5（calib=未进 train/gate 的公开 CT，20-30 例；按患者排重；固定类别映射与哈希）、D6（trace 用 `distill_weighting`——e1b 写入时使用）。
- **[工程初值/提议]**（本切片决定，待 calib/短训检查）：正下限 0.1 的数值；空类规则 `empty_empty_eq_1`（双空=1.0）；`registry_version="v1"`；manifest 落 `eval/`；calib 集 25 例（区间 20-30 内）。
- **验证**：`tests/test_e1a_weighting.py`（25 项：三集不相交、unknown 不补值、哈希确定性、缺项/泄漏/类别错位拦截、Hypothesis 属性测试哈希/unknown/权重∈[0,1]/calib∩gate=∅）。

## 9. e1a 实测记录（2026-12-06 结项）

- **冻结划分**：train 35（Dataset501）/ calib 25（amos_0069..amos_0110 段）/ gate 30（holdout.txt），三集两两不相交断言通过。哈希：train `b6f90c1fe6ccc16c`、calib `ad8f5b06739ced68`、gate `218a663e218d4ce7`。
- **推理**：calib 教师 TS total 25/25 完成 0 失败（GPU 锁全程持锁）；train S0 学生（checkpoint sha256 `36e8e53b…`）35/35 完成 0 失败。教师推理 summary `~/data/BodyDonor/calib/e1a_calib_teacher_inference.json`；学生推理 summary `~/data/BodyDonor/student_train/e1a_train_student_inference.json`。
- **manifest**：`eval/e1a_weight_manifest.json`，525 个权重位置（35 case × 15 类），全部数值 ∈ [0,1]，0 unknown（15 类 n=25 全 ≥ min_support 10），3 个位置触发零权重保护下限 0.1（`amos_0045/prostate`、`s0899/gallbladder`、`s1049/stomach`——与 manifest 实测一致，raw agreement 均为 0.0）。`manifest_sha256=2f6d5a9d…272f5`。重建两次字节级一致（sha256sum -c OK）。
- **raw agreement**：`eval/e1a_raw_agreement.json`（raw_dice 与实际权重分开保存，D2）。
- **12 个倾斜 series**（D10）：CHAOS MRI series，不在本轮 CT train/calib/gate 任何一集（三集构成全部为 CT，已核实），无影响。

## 10. e1b 修订记录（v2，2026-12-06）

**修订内容**：

1. **§6 损失公式修正**：v1 手算把 Dice 写成逐类正项相加、复合公式按正项相加——按字面最小化会推动 Dice 下降（nnU-Net SoftDiceLoss 返回负 Dice）。v2 改为 `DiceScore` 为正分数、loss 中 `−weight_dice·DiceScore`；`Σ_b` 改 `mean_b`（plans 记录 batch=2、batch_dice=false，v1 会把损失及梯度整体放大两倍）。核心验收（新增）：权重全 1 时与实际安装版本的原生 nnU-Net 损失及 logits 梯度容差内一致，覆盖 batch=2 与深监督（tests/test_e1b_trainer.py，容差 loss ≤ 1e-5、grad ≤ 1e-4，实测 loss 差 ≤ 2.4e-7、梯度逐元素差 ≤ 9.1e-13——float32 累积误差量级，F.cross_entropy 与 log_softmax+gather 归约顺序不同所致）。
2. **§3 第 15 类语义修正**：AMOS label 15 = **prostate（男）/uterus（女）**，项目输出类为 prostate。reliability 推导前逐例判定：

   | 判定 | 例数 | 证据 |
   |---|---|---|
   | prostate | 18（amos_0069/0071/0072/0075/0077/0078/0079/0081/0084/0088/0089/0092/0098/0099/0102/0103/0105/0110） | 教师前列腺检出（dice 0.5366–0.8682）且 GT label 15 质心在膀胱（label 14）下方（z 差 −2.6～−8.0 个体素） |
   | uterus（不纳入） | 6（amos_0076/0083/0086/0094/0097/0109） | 教师前列腺未检出（dice=0.0）且质心在膀胱上方（z 差 +1.8～+5.6） |
   | 无 label 15（不纳入） | 1（amos_0104） | GT 完全不含 label 15 |

   证据呈双峰、无边界例（prostate 组 z 差 ∈ [−8.0, −2.6]，uterus 组 ∈ [+1.8, +5.6]），无 unknown 歧义例。来源：eval/evaluate_holdout.py L56 + 本机 calib 25 例质心探测（2026-12-06 亲跑）。
3. **修正后指标**：reliability[prostate] v1 0.5731/n=25 → **v2 0.7405/n=18**（≥ min_support 10，数值有效，无 unknown）；35 个 train case 的 prostate 权重按 0.7405/0.5731 ≈ 1.29 上浮，3 个零权重保护下限位置不变（raw agreement=0）。最低三类变为 prostate 不再入选：右肾上腺 0.6617、duodenum 0.6819、左肾上腺 0.6895。
4. **manifest 版本**：v1 保留不覆盖（文件 sha256 `a75623da…`，manifest_sha256 `2f6d5a9d…272f5`）；新版本 **manifest_version=2** 落 `eval/e1b_weight_manifest_v2.json`（manifest_sha256 `98ff4d5c…19f0f4f`，arm_id "u"，35 case × 15 类权重全部数值 ∈ [0,1]）。e1b 训练器默认消费指定版本 **v2** 并双重哈希校验（manifest_sha256 自校验 + 文件 sha256，任一不符即失败、不回落）。
5. **三份冻结 JSON 入仓（0.3）**：`e1a_calib_split.json`、`e1a_weight_manifest.json`、`e1a_raw_agreement.json` 加入 `eval/.gitignore` 白名单（其余运行产物仍排除）；`e1b_weight_manifest_v2.json` 一并入仓。
6. **重建为显式操作**：固定 S0 ID `student-nnunet-v2-distill-20261109T062920Z`、checkpoint `fold_0/checkpoint_final.pth`（sha256 前缀 `36e8e53b`）；不重新查询"最新 passed 模型"（后续注册模型不改变重建输入）。
