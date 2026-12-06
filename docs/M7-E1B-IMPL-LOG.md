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

（后续按阶段追加）
