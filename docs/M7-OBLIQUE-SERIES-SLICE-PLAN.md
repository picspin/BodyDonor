# M7 §4#1 倾斜 series 修复切片方案（仅方案，未实施）

> 依据：M7-NEXT-PLAN §4#1 + D10（2026-12-05 用户已定方向：e1 期先隔离并记录原因，
> 完整修复单独作切片，排在 e1 之后、步骤④之前）。本文件只写切片方案；
> 修复是否实施、何时实施由用户定。**本轮未改任何转换代码、未改 NIfTI 产物。**

## 1. 现状（已核实，2026-12-28）

- 受影响的 12 个 series 是 **CHAOS MRI**（T1DUAL/T2SPIR），不是 CT。清单与实测残差
  见 `eval/oblique_series_quarantine.json`（本仓内）。
- 残差定义：NIfTI affine 与 DICOM IOP/IPP 独立重算 affine（LPS→RAS `diag(-1,-1,1)`）
  在 5 个体素角点的世界坐标最大欧氏距离。实测 2.249–25.579 mm；其余 28 个轴位
  series 残差 0.000 mm。
- 原因：`institution_session.materialize_series_nifti`（及 N1 的 CHAOS 转换脚本）
  对斜扫 series 保留原始像素与理想轴位 affine，未按 DICOM 标头 IOP/IPP 重算
  斜扫 affine。即几何误差来自 **affine 近似**，不是像素转置错误（A-prime 已修像素层）。
- 影响面：本轮 e1c **CT** train/calib/gate 全为 AMOS22 CT + CT-Lite，零 CHAOS
  （`tests/test_oblique_series_quarantine.py` 断言）。CHAOS 只在 MR calib
  （`eval/mri_calib.txt`，6 个倾斜）与 CHAOS 泛化层跑分（40 series 中 4 个进 mean、
  2 个被 `<30 层` 排除）出现。

## 2. 为什么排在 e1 之后、步骤④之前

- e1 是 CT 学生训练，不消费 CHAOS；修复不影响已冻结的 e1c 结果。
- 步骤④新增教师会大量引入 MR 斜扫数据；不修复则斜扫准入无法保证几何一致。

## 3. 切片范围（提议；预计 1 个 worktree / 1 个 PR）

1. **转换层**：`institution_session.materialize_series_nifti` 与 CHAOS 转换入口
   改为从 DICOM IOP/IPP 直构斜扫 affine（复用 `geometry_check` 已正确的
   `_expected_affine` 口径，不新写约定）。像素层不动（A-prime 已验证像素正确）。
2. **重转重建**：对 40 个 CHAOS series 重转 NIfTI；仅 12 个倾斜应变化，
   28 个轴位**逐字节不变**（差分测试：轴位产物 sha256 前后一致）。
3. **红绿锚**：以现有
   `tests/test_geometry_check.py::TestDicomToRasConvention::test_oblique_correct_conversion_passes_all_three`
   为绿锚；新增"转换产物 vs DICOM 重算 affine 残差 < 1e-3 mm"的产物级测试
   （当前 12 个倾斜会红，重转后全绿）。
4. **下游重算（如用户要求）**：CHAOS 泛化层评分与 MR calib 若已跑过，修复后
   数值差异要重算并单独报告（本轮冻结的 CT 结果不受影响）。
5. **验收**：轴位零差分 + 12 个倾斜残差达标 + 现有 CHAOS 几何测试全绿 +
   full pytest 全绿；不改默认配方、不注册权重。

## 4. 替代路线（用户可能选择"接受"而非修复）

- 若接受：把 `eval/oblique_series_quarantine.json` 的排除标记**接入** MR calib /
  CHAOS 跑分清单（当前仅记录、未从冻结清单剔除，以免改动既有评估产物）。
  步骤④的 MR 斜扫准入则须另设几何门（残差阈值），不得默认放行。

## 5. 未决（留用户定）

- 是否实施修复、何时实施。
- 是否把隔离标记从"记录"提升为"从 `eval/mri_calib.txt` 剔除 6 个倾斜 T1DUAL"
  （会改冻结清单与 `mri_consistency_baseline` 哈希，须同步）。
- CHAOS 泛化层 4 个进 mean 的倾斜例是否在报告中单列。
