# M7 切片 2 终报：MR 几何修复与独立校准

分支 `feat/m7-slice2-mr-geometry`（基线 origin/main 3bf1a56 = PR #14 合并点），
worktree `~/work/BodyDonor-slice2`。依据 `docs/M7-SLICE2-DISPATCH-PLAN.md`
（用户 2026-12-30 审查修订版）；本切片未发现方案与派工 prompt 的实质冲突
（唯一出入：方案写「终报落 worktree 并同步 VM `~/workspace/bodydonor/`」，本机
无 `~/workspace`，故只落 worktree 根目录）。

阶段 A（几何修复，可独立验收）与阶段 B（有效校准清单与描述性报告）分开写。

---

## 阶段 A：几何修复

### A0 源 DICOM/GT 对应审计

**源 DICOM 在盘核实（先决条件）**：`~/data/BodyDonor/downloads/n1/chaos/CHAOS_Train_Sets.zip`
在盘，849.5 MB，`zipfile.testzip()` 返回 None（无损坏成员）；sha256
`535f7d3417a0e0f0d9133fb3d962423d2a9cf3f103e4f09a3d8a1daf87d5d2fc`。
解压到独立目录 `~/data/BodyDonor/downloads/n1/chaos_src/`（不动既有产物）。
20 例 × {T1DUAL, T2SPIR} = 40 series，DICOM 层与 Ground PNG 数逐 series 相等
（合计 1270 层 / 1270 张 GT PNG）。几何快照 `chaos_dicom_geometry.json` 未用作
验收证据。

**可审计映射**（逐 series 一份，共 40 份）：
`~/data/BodyDonor/downloads/n1/chaos_nii_v2/v2_mr_geometry/audit/chaos_<case>_<seq>.json`。
每份含逐层 `k → source_file / SOPInstanceUID / InstanceNumber / IPP(LPS) → GT PNG`，
以及 `in_plane_ops = pixels[k].T -> NIfTI[:,:,k]`、
`slice_order = IPP 在 IOP 叉积法向上的投影升序（k=0 = 投影最小层）`、
`mapping_rule = gt_png_same_stem`。

**Phase 选取**：T1DUAL 一律取 **InPhase**（与既有转换/评分口径一致），GT 文件名
茎与 InPhase 层名逐一相等、与 OutPhase 不相等——GT 与源 DICOM 的逐层对应先证后
用，且 InPhase/OutPhase 不会混成同一体数据（`load_series_from_zip` 对 T1DUAL
phase 缺失直接拒收，测试 `test_audit_t1dual_phase_explicit` 覆盖）。

**两个转换入口分别定位**：本切片只改 CHAOS 侧（新入口
`scripts/rebuild_chaos_mr_geometry.py` + 新模块 `src/bodydonor/chaos_mr_geometry.py`）；
院内入口 `materialize_series_nifti` 本就调用 `_expected_affine`、nibabel 直构，
**未改动**。

### A2 能否由单一 affine 表示（修复前判定）

对全部 40 series（不只 12 个倾斜）：IOP 逐层唯一、PixelSpacing 逐层唯一、
无重复 IPP（无同位置多帧）、层间最大面内位移 ≤ 1.7e-6 mm、IPP 步进相对均值最大
偏差 ≤ 2.4e-5 mm（`plan_series` 阈值 IOP 1e-5 / 面内 1e-3 mm / 步进 1e-2 mm）。
结论：全部可由单一 affine 精确表示，**不需要重采样**；没有面内位移或间距不规则
被压掉的病例。

合成测试覆盖四类拒收并全部生效：IOP 逐层不一致、重复层（相同 IPP）、面内位移
（0.4 mm 平移）、缺层（删一层）。`geometry_check` 的法向投影重建**未**被当作
通用重建器使用。

### A1 新修复入口与版本化

`scripts/rebuild_chaos_mr_geometry.py`（不沿用 `fix_chaos_nii_transpose.py` 的
axcodes-skip / 倾斜 skip 断言）：

- 产物独立目录 `~/data/BodyDonor/downloads/n1/chaos_nii_v2/v2_mr_geometry/`，
  旧 `chaos_nii/` 零改动（测试用 sentinel 文件断言未被触碰）。
- `version.json`：`conversion_version=v2_mr_geometry`、zip sha256（同上）、
  n_series=40、residual_max_mm、residual_threshold_mm=1e-3、source_dicom_dir、
  `code_sha256`、`geometry_module_sha256`。
- 幂等：重跑逐字节比对 NIfTI，内容不变不重写；实测 `second_run_identical=True`
  （80 个 NIfTI 与 `convert_report.json` sha256 不变，mtime 停在首轮 07:42）。

### A3 验收

判定公式按方案 A3，逐层直接用原始标头（独立于生产 `_expected_affine`）：

```
P_LPS = IPP[k] + i × PixelSpacing[1] × IOP[:3] + j × PixelSpacing[0] × IOP[3:]
P_RAS = diag(-1,-1,1) × P_LPS
```

每层四角点，取未四舍五入的最大物理残差。

**12 个倾斜 series 修复前后**（残差单位 mm；"修复前"=旧 NIfTI affine 的逐层四角点
残差，"修复后"=修复版 affine；两者用同一判定公式）：

| series | 层数 | 倾角 row/col (°) | 历史残差 | 修复前 | 修复后 | 写盘重读后 |
|---|---|---|---|---|---|---|
| chaos_2_T1DUAL | 26 | 0.274 / 0.000 | 2.249 | 2.2466 | 1.986504e-05 | 1.986504e-05 |
| chaos_2_T2SPIR | 26 | 0.274 / 0.000 | 2.334 | 2.3313 | 1.720984e-05 | 1.720984e-05 |
| chaos_21_T1DUAL | 34 | 1.338 / 0.541 | 10.828 | 12.1405 | 2.144919e-05 | 2.144919e-05 |
| chaos_21_T2SPIR | 31 | 1.338 / 0.541 | 9.894 | 11.0837 | 2.642600e-05 | 2.642600e-05 |
| chaos_22_T1DUAL | 35 | 0.445 / 0.977 | 13.787 | 13.7496 | 4.454524e-05 | 4.454524e-05 |
| chaos_22_T2SPIR | 33 | 0.445 / 0.977 | 11.944 | 11.9101 | 4.576540e-05 | 4.576540e-05 |
| chaos_31_T1DUAL | 30 | 0.000 / 0.372 | 3.281 | 3.2766 | 1.816104e-04 | 1.816104e-04 |
| chaos_31_T2SPIR | 29 | 0.000 / 0.372 | 3.141 | 3.1360 | 1.858584e-04 | 1.858584e-04 |
| chaos_33_T1DUAL | 33 | 0.099 / 0.646 | 6.397 | 6.4139 | 1.748417e-05 | 1.748417e-05 |
| chaos_33_T2SPIR | 29 | 0.099 / 0.646 | 6.219 | 6.2341 | 1.092216e-05 | 1.092216e-05 |
| chaos_39_T1DUAL | 26 | 2.417 / 2.415 | 25.579 | 25.8358 | 2.205993e-05 | 2.205993e-05 |
| chaos_39_T2SPIR | 26 | 2.417 / 2.415 | 23.798 | 24.0540 | 2.831289e-05 | 2.831289e-05 |

- 修复后**全部 40 series** 未四舍五入最大残差 **1.859e-04 mm**（= chaos_31_T2SPIR），
  写盘重读后同一数值。
- 阈值 1e-3 mm 的依据：残差底噪来自 DICOM DS 文本（IPP/PS 以 15 位有效数字存储）
  与 NIfTI float32 affine 存储；实测底噪 1e-4 mm 量级，1e-3 mm 留 5 倍余量，且远小于
  像素尺度（1.8 mm）。该阈值在实测之后冻结，非先验拍定。
- 修复前残差（12 个倾斜）2.2466–25.8358 mm 与隔离记录历史值（2.249–25.579）同量级
  但不完全相同：历史值取 0.001 mm 四舍五入，且口径记录为「affine 角点残差」，本次
  按方案公式逐层四角点重算，二者不互相替代（历史值在隔离记录中原文保留）。

**28 个轴位零变化回归**：重建 affine 与旧 NIfTI affine 最大元素差 **9.54e-07**，
体素逐字节相同、形状相同（28/28）；同理旧 affine 的逐层四角点残差 ≤ 1.55e-05 mm。
12 个倾斜 series 的**体素与 label 也逐字节相同**（只换 affine，无插值），affine
元素差 0.043–0.171（= 被修正的倾斜量）。

**像素 / GT / 层序另行核验**（不由角点通过代替）：40 series 全部
`pixel_layer_check=True`（每层 `NIfTI[:,:,k] == pixel_array.T`）、
`gt_layer_check=True`（每层 `label[:,:,k] == PNG.T`）、`labels ⊆ {63,126,189,252}`、
image/label affine 相同。独立复算抽查：chaos_22_T1DUAL 35/35 层像素与 GT 逐字节
对应、chaos_39_T2SPIR 与 chaos_31_T1DUAL 首/中/末层四角点独立复算残差
2.5283e-05 / 1.8160e-04 mm，与脚本报告一致。

**教师实际读取路径**：`.venv-totalseg` 的 SimpleITK 读修复版 chaos_21_T1DUAL：
size (256,256,34)、spacing (1.8164,1.8164,8.0)、direction 含 x/y 倾斜分量
（0.999727, −0.009425, 0.021367 / 0.009428, 0.999956, −0.000022 / …），与源
IOP 一致；origin (−252.335, −231.796, −187.720) 与首层 IPP×diag(−1,−1,1) 一致。
**全套 40 例重推理见阶段 B**——推理本身就是在教师读取/预处理路径上跑的。

### A5 称呼订正（限定范围）

- 当前生效代码 `scripts/rerun_chaos_gate_f2.py`：文件头注明「CHAOS gate」不是门禁、
  正式 MR gate 是 AMOS 30 例；输出键 `gate_notes` → `notes`（此前无消费者）。
- 当前生效文档 `tests/test_selector_guard.py` docstring 同步订正；
  `eval/oblique_series_quarantine.json` 增加 `chaos_gate_note_correction`（历史字段名
  与历史数值原样保留，不改旧哈希）。
- 历史冻结产物（`mri_gate/chaos_summary.json` 等，均在仓外）未批量替换。

---

## 阶段 B：有效校准清单与描述性报告

（待推理链完成后填写）
