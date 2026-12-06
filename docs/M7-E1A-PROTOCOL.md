# M7-E1A-PROTOCOL — e1a 权重 manifest 协议（冻结）

> **状态**：e1a 结项文档（2026-12-06）。作为 e1b（训练器接线）与 e1c（全训）的输入。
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
- **实测值（2026-12-06，calib 25 例全部 n=25 ≥ 10，无 unknown）**：liver 0.9578 / kidney_left 0.9410 / kidney_right 0.9391 / spleen 0.9286 / aorta 0.9046 / stomach 0.8993 / inferior_vena_cava 0.8291 / gallbladder 0.8012 / esophagus 0.7967 / urinary_bladder 0.7931 / pancreas 0.7761 / adrenal_gland_left 0.6895 / duodenum 0.6819 / adrenal_gland_right 0.6617 / prostate 0.5731。最低 3 类（prostate / adrenal_gland_right / adrenal_gland_left）与 hold-out 教师评估的已知弱点一致（prostate 0.5914、双侧肾上腺 ~0.79），交叉印证 calib 估计合理。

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

## 6. 损失消费定义（e1b 接线前的冻结定义）[工程定义，e1b 须照此实现]

nnU-Net 复合损失 = `DeepSupervisionWrapper(DC_and_CE_loss)`。sample×class 权重 `W[s,c]`（manifest 的 `weights`，`"unknown"` 位置 W=1 即不加权）按如下方式消费；**先得 batch 标量 loss 再乘平均权重不接受** [用户已定 D2]。

设 batch 有 B 个样本、C 个类别（含背景 C=16；权重只定义在前景 15 类，背景恒 1）。深监督第 d 层输出 `net_output_d ∈ R^{B×C×H_d×W_d×D_d}`，one-hot 目标 `y_d`。

**CE 部分（逐体素加权）**：
- 逐体素 CE：`ce_vox[b,c,v] = -y_d[b,c,v] · log softmax(net_output_d)[b,c,v]`。
- 逐体素权重：`ω[b,v] = W[s_b, c*(v)]`，`c*(v) = argmax_c y_d[b,c,v]`（该体素的 GT 类）。
- 加权 CE = `Σ_v ω[b,v] · Σ_c ce_vox[b,c,v] / Σ_v ω[b,v]`（权重归一化在逐样本内：加权均值，不改变量纲）。

**Dice 部分（按类加权平均）**：
- 逐类软 Dice：`dc_d[b,c]` 按 nnU-Net `SoftDiceLoss` 的 `get_tp_fp_fn_tn` 逐类计算（`batch_dice=False`，逐样本口径）。
- 加权 Dice = `Σ_c W[s_b,c] · dc_d[b,c] / Σ_c W[s_b,c]`（前景 15 类内归一化；`"unknown"` 位置 W=1）。

**复合**：`loss_d[b] = weight_ce · CE_d[b] + weight_dice · Dice_d[b]`（nnU-Net 默认 `weight_ce=weight_dice=1`）。

**深监督**：`L = Σ_d factor_d · Σ_b loss_d[b]`，`factor_d` 沿用 nnU-Net plans 的深监督权重（e1a 不改）。

**手算示例（2 样本 × 3 类，供 e1b 对照）**：

设 3 个前景类 A/B/C（背景略），样本 s1 权重 `W[s1] = {A: 0.9, B: 0.1, C: "unknown"}`，s2 权重 `W[s2] = {A: 0.5, B: 0.5, C: 0.8}`。`"unknown"` 位置按 W=1 消费，即 s1 的 C 类权重为 1。

Dice 层（单样本单层，soft Dice 逐类值为 `dc[s1] = {A: 0.8, B: 0.6, C: 0.4}`，`dc[s2] = {A: 0.7, B: 0.5, C: 0.9}`）：
- s1：加权和 = `0.9·0.8 + 0.1·0.6 + 1.0·0.4 = 0.72 + 0.06 + 0.4 = 1.18`；权重和 = `0.9+0.1+1.0 = 2.0`；加权 Dice = `1.18/2.0 = 0.59`（未加权重均值 = 0.60，权重改变了类贡献比例）。
- s2：`(0.5·0.7 + 0.5·0.5 + 0.8·0.9) / (0.5+0.5+0.8) = (0.35+0.25+0.72)/1.8 = 1.32/1.8 ≈ 0.7333`。

CE 层（单样本，GT 类逐体素权重均值）：设 s1 中 GT=A 的体素权重 0.9、GT=B 的 0.1、GT=C 的 1.0（unknown→1）；逐体素 CE 均值按权重加权：
- 若 s1 的体素分布为 A 60%、B 30%、C 10%，加权 CE 均值 = `(0.6·0.9·ce_A + 0.3·0.1·ce_B + 0.1·1.0·ce_C) / (0.6·0.9 + 0.3·0.1 + 0.1·1.0)`。
- 对照：不加权 CE = `0.6·ce_A + 0.3·ce_B + 0.1·ce_C`。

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
- **manifest**：`eval/e1a_weight_manifest.json`，525 个权重位置（35 case × 15 类），全部数值 ∈ [0,1]，0 unknown（15 类 n=25 全 ≥ min_support 10），3 个位置触发零权重保护下限 0.1（prostate/agreement=0 类）。`manifest_sha256=2f6d5a9d…272f5`。重建两次字节级一致（sha256sum -c OK）。
- **raw agreement**：`eval/e1a_raw_agreement.json`（raw_dice 与实际权重分开保存，D2）。
- **12 个倾斜 series**（D10）：CHAOS MRI series，不在本轮 CT train/calib/gate 任何一集（三集构成全部为 CT，已核实），无影响。
