# M7 切片 2 实施 RUNLOG（MR 几何修复与独立校准）

依据：`docs/M7-SLICE2-DISPATCH-PLAN.md`（用户 2026-12-30 审查修订版）。分支
`feat/m7-slice2-mr-geometry`，基线 origin/main 3bf1a56（PR #14 合并点）。

## 0. 前置核实（2026-12-31）

- **源 DICOM 完整性：通过**。`~/data/BodyDonor/downloads/n1/chaos/CHAOS_Train_Sets.zip`
  （849.5 MB，`zipfile.testzip()` 返回 None）内含 `Train_Sets/MR/` 20 例 ×
  T1DUAL+T2SPIR，共 3368 个 MR 成员（DICOM + Ground PNG）。已解压至独立目录
  `~/data/BodyDonor/downloads/n1/chaos_src/`（280 MB），不覆盖任何既有产物。
- **40 series 标头齐全**：每个 series 的 DICOM 层数与 Ground PNG 数逐一相等
  （26–50 层；T1DUAL 的 Ground 与 InPhase 文件名逐一对应，与 OutPhase 不对应）。
- **A2 可表示性初测**（40 series，全部）：IOP 逐层唯一（每 series 1 个值）、
  PixelSpacing 逐层唯一、无重复 IPP（无同位置多帧）、层间最大面内位移
  ≤ 1.7e-6 mm、IPP 步进相对均值的最大偏差 ≤ 2.4e-5 mm。结论：全部 40 series
  可由**单一 affine** 精确表示，不需要重采样。
- 环境：主 .venv（pydicom 3.0.2 / nibabel 5.4.2）跑本体与测试；
  `.venv-totalseg` 跑教师推理。GPU：Quadro RTX 5000 空闲（707/16384 MiB），
  无训练进程。

下一步：A0 源 DICOM/GT 对应审计（逐 series 审计文件）。
