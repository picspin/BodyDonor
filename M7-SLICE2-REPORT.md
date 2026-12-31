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
IOP 一致；**SimpleITK origin = (−252.335, −231.796, −187.720) 与 DICOM 首层
IPP（LPS）直接相等**（不是 IPP×diag(−1,−1,1)：SimpleITK 与 DICOM 同为 LPS；
Nibabel affine 平移列才是 LPS→RAS @ IPP = (+252.335, +231.796, −187.720)）。
三值实测与断言见 PR15 终报 P1-1（容差 1e-3 mm，实测最大偏差 7.4e-6 mm）。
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

推理链（2026-12-31 07:44–08:51，GPU 锁串行，逐例增量落盘）：

| 组 | 例数 | 结果 |
|---|---|---|
| chaos_old（旧转换 chaos_nii/） | 20 | run=20 reused=0 err=0 |
| chaos_new（修复版 40 series） | 40 | run=39 reused=1 err=0（复用 chaos_1_T1DUAL 冒烟，内容 sha256 与磁盘一致才复用） |
| amos_calib（AMOS Tr 30） | 30 | run=30 reused=0 err=0（与 mri_gate/ts_out 零交集，全部新跑） |

教师：TotalSegmentator 2.10.0 `total_mr`（`run_total(task="total_mr", device="gpu", modality="MR")`
默认配置）。产物在 `~/data/BodyDonor/downloads/n1/slice2_eval/`，历史 summary 未被覆盖。

**推理/计分路径的可信度核对**：旧转换重跑的 chaos_old 组与历史
`mri_gate/chaos_results.json` 的 16 个可比值 4 位小数全部相同、未四舍五入最大差
5.99e-05（GPU 非确定性量级）。`amos_0510` 用同口径独立重算 = 0.7218，与历史
门禁记录 0.7218 相同——该例属于**正式 MR gate 30 例（eval/mri_gate.txt），不是
calib 样本**，此处仅作独立回归检查（见 PR15 终报 P2-6）。

### B1 有效校准清单

`~/data/BodyDonor/downloads/n1/slice2_eval/valid_calib.json`
（`version_record.calibration_version = v2_mr_geometry_calib（切片 2）`，
`valid_calib_hash = 1a8f0bf68bdf12d8`）。

| 来源 | 冻结名单 | 几何通过 | 推理完成 | 评分有效 |
|---|---|---|---|---|
| AMOS MRI（Tr） | 30 | 30（不改转换入口） | 30 | 30 |
| CHAOS T1DUAL | 20 | 20 | 20 | 16 |

**有效校准样本 46 例**（不预设 50）。逐例带三类资格（geometry / inference /
score）与跳过原因；`eval/mri_calib.txt` 保留 50 条，未删 ID。

跳过原因（只此一类）：4 个 26 层 T1DUAL（chaos_2/15/20/39）几何通过、推理完成，
但层数 < MIN_SLICES=30，评分排除——**几何修复不等于进校准**。

观察集（不进有效清单，版本记录里 `observation_cases`）：修复版 CHAOS
T2SPIR 20 例中 14 例可评（chaos_2/15/20/31/33/39 共 6 例 26/29 层排除）。T2SPIR
不在冻结名单内，只作**同一患者配对跨序列观察**，不是患者独立外部验证；不在冻结
名单的 T1DUAL 为 0 例（冻结名单本就含全部 20 个 T1DUAL）。

**版本记录**含：转换版本与 zip sha256、image/GT 内容 sha256（46 例全部）、
教师权重、推理配置、有效清单哈希。缓存身份按内容指纹：新旧转换的输入 sha256
不同（40/40 不同），未按名单哈希复用任何旧预测。

### B2 描述性校准报告（全文 `~/data/BodyDonor/downloads/n1/slice2_eval/descriptive.md`）

| 集合 | n | mean | median | min | max | sd | p10 | p25 |
|---|---|---|---|---|---|---|---|---|
| AMOS MRI calib（14 器官） | 30 | 0.7389 | 0.7568 | 0.4639 | 0.8474 | 0.0849 | 0.6459 | 0.7056 |
| CHAOS T1DUAL（4 器官，校准） | 16 | 0.8294 | 0.8343 | 0.7700 | 0.8820 | 0.0273 | 0.7943 | 0.8190 |
| CHAOS T2SPIR（4 器官，观察） | 14 | 0.8932 | 0.8999 | 0.8566 | 0.9208 | 0.0214 | 0.8655 | 0.8725 |

**共同四器官跨数据集**（不混成单一分数）：

| 类 | AMOS 30 | CHAOS T1 16 | CHAOS T2 14 |
|---|---|---|---|
| liver | 0.9323 | 0.9078 | 0.9189 |
| kidney_right | 0.9357 | 0.7896 | 0.9001 |
| kidney_left | 0.9221 | 0.7691 | 0.8761 |
| spleen | 0.8739 | 0.8513 | 0.8776 |

要点（只描述，不据此设档）：

- AMOS 低分集中在肾上腺（0.4955 / 0.4998）、十二指肠（0.5405）、食管（0.5598）——
  小器官/细长结构，与 CT 侧历史规律一致。
- CHAOS T1DUAL 的短板是双肾（左 0.7691 / 右 0.7896），T2SPIR 上双肾明显更好
  （0.8761 / 0.9001）。
- **配对跨序列**（同一患者 14 对，两序列都 ≥30 层）：T2SPIR − T1DUAL 均值
  **+0.0605**，逐例全为正（+0.0287…+0.1110）。只作观察，不作外部验证。
- **低样本类如实标注**：AMOS 30 例里 GT 只有 1 例有前列腺、1 例有膀胱；
  逐类表里 prostate n=1（0.0000）、urinary_bladder n=3（0.0000，其中 2 例是
  GT 无该类但教师预测非空 → 按现口径记 0）。这两类**只报告不切档**；把这两类
  排除后 AMOS 均值 0.7447（现状口径 0.7389），最低两例 amos_0541 0.4639→0.5412、
  amos_0514 0.5703→0.6142——即现口径对 GT 空类给了「预测了但 GT 没有」的惩罚，
  是否改口径需用户定（本切片不改评分口径）。
- AMOS 30 例门禁（0.7616，另一批 30 例）保持原样，**未用其调参**，与本校准集零交集。

### B3 三档提案

只交规则，不交数值：`docs/M7-SLICE2-TIER-SELECTION-RULES.md`（档位分工 =
GT Dice 档 / 无 GT QC 档分开验证；五条选择规则；三档处置动作；
「现在缺什么」）。旧提案 `docs/M7-MR-CALIBRATION-TIER-PROPOSAL.md` 已在文件头
标注**已被替代**（p10/p25 区间重叠），原文保留不改写。
`config/qc_thresholds.yaml` 未改，未启用任何新阈值。

### 重推理/重计分：旧 vs 新（独立模型表现结论，不作几何判据）

同 20 例 T1DUAL（旧转换 vs 修复版，像素/层序完全相同、只换 affine）：

- 全部 20 对：差值 mean **+0.00000**，中位数 −0.0000，范围 −0.00007…+0.00010。
- 6 个倾斜 series 单独：mean +0.00002，范围 −0.00002…+0.00010；
  14 个轴位 series：mean −0.00001，范围 −0.00007…+0.00005。
- 逐例表见 descriptive.md §3。

结论：**当前推理链（TotalSegmentator 2.10.0 total_mr、当前 CHAOS 数据与配置）
对这组几何变化 Dice 不敏感**。这是观测结论，不能据此推断教师只利用切片内信息。
两种历史缺陷须明确区分（PR15）：① **面内转置 / 坐标约定错误**（旧转换曾把体数据
面内转置、affine 按未转置排布，N1-F1/F2 已修）——它破坏像素与标签的对应，
会改变 Dice；② **倾斜信息缺失**（旧 affine 丢失 IOP 倾斜、残差 2.249–25.579 mm，
本切片修复）——像素、层序、标签对应本来就正确，错的只是物理定位（affine），
Dice 不发生变化。几何修复的价值在于**下游空间使用**（配准、多序列对齐、导出的
SEG/DICOM 坐标、与 CT 混用），以及让这批数据能按真实几何进入研究和导出，
而不是提高切片内 Dice。两者分开报告，互不替代。

---

## MCF_T1_0021（共用工具链，结论独立）

- 标签 affine 恰等于 `diag(-1,-1,1) @ 图像 affine`，原点相同，max|元素差| 2.1875。
- 数据对照（掩膜内/外强度比）：as-is **2.647**；x/y 同时翻转 1.770；只翻 x 1.796、
  只翻 y 1.976。高分位亮组织与掩膜重合率也是 as-is 更高（p80 0.821 vs 0.456，
  p90 0.696 vs 0.285，p95 0.393 vs 0.164）→ **数据不支持翻转标签**，即标签按原
  体素索引与图像内容对齐。
- 结论口径保持「几何对齐待核实」：标签 affine 恰为 `diag(-1,-1,1)` 复合图像
  affine，但哪一侧（图像还是标签）的方向约定适用需上游/用户裁决；数据对照只说明
  「体素内容对得上」，不能单独证明世界坐标约定。不改 manifest、不改计数、不改排除
  记录（`eval/crosspan_exclusions.json` 原文未动，仅测试固化事实）。

---

## 测试（JUnit 实测，2026-12-31）

| 文件 | tests | fail | err | skip |
|---|---|---|---|---|
| tests/test_chaos_mr_geometry.py | 19 | 0 | 0 | 0 |
| tests/test_rebuild_chaos_mr_geometry.py | 3 | 0 | 0 | 0 |
| tests/test_slice2_calib_report.py | 4 | 0 | 0 | 0 |
| tests/test_slice2_docs_and_guards.py | 4 | 0 | 0 | 0 |
| tests/test_slice2_mcf_geometry.py | 3 | 0 | 0 | 0 |

受影响既有测试：`test_oblique_series_quarantine.py` + `test_mri_gate_calib.py` +
`test_mri_baseline_n1_7.py` 合计 14 passed、`test_selector_guard.py` 8 passed、
`test_e1c_scripts_import_hygiene.py` 1 skipped（本机无 nnunetv2，环境性）。
ruff check 与 ruff format --check 对全部新增/修改文件通过。

## 待用户裁决

1. **MCF_T1_0021 方向约定**：标签 affine = `diag(-1,-1,1)` 复合图像 affine，数据对照
   指向「标签体素内容按原索引与图像对齐」（翻转后对比反而变差）。哪一侧方向约定
   应被采信、是否需上游重导，须用户/上游定。
2. **AMOS 评分口径**：GT 空类但教师预测非空时现记 0 分（影响 amos_0541/0514 两例
   与 urinary_bladder 逐类值）。是否改为「GT 空类不参与」属口径决定，本切片未改。
3. **三档边界数值**：规则已交，数值需用户给锚点（外部观察线或错误率预算）。
4. **26 层 series 是否可能入校准**：本切片按 MIN_SLICES=30 排除且几何通过；若用户
   认为几何合格 + 26 层可接受，需另立规则，本切片未预设。
5. **旧转换 chaos_nii/ 与历史 summary 的处置**：保留不动（本切片纪律）；是否归档/
   标注废弃由用户定。

## 证据位置

- 重建产物 + 审计 + 版本：`~/data/BodyDonor/downloads/n1/chaos_nii_v2/v2_mr_geometry/`
- 推理/计分/有效清单/描述性报告：`~/data/BodyDonor/downloads/n1/slice2_eval/`
- 链日志：`~/work/bodydonor-plans/logs/slice2-eval-20261231-0744.log`
- 本切片过程记录：`M7-SLICE2-RUNLOG.md`（含两次操作失误的如实记录与核查）

```findings
1. 40 个 CHAOS MR series 几何全部由源 DICOM IOP/IPP 重建，逐层四角点未四舍五入最大残差
   1.859e-04 mm（阈值 1e-3 mm），写盘重读不变；28 个轴位 affine 最大元素差 9.54e-07、体素
   逐字节不变；12 个倾斜 series 只换 affine、体素与 label 逐字节不变。
2. 可表示性在修复前对 40/40 series 判定通过（IOP/PS 逐层唯一、无重复/缺层、面内位移
   ≤1.7e-6 mm、步进偏差 ≤2.4e-5 mm），无需重采样。
3. A0 审计 40 份逐层映射（NIfTI 层 → SOPInstanceUID/IPP → GT PNG → 转置/层序操作）；
   T1DUAL 一律 InPhase，GT 茎与 InPhase 逐层对应先证后用。
4. 有效校准 46 例（AMOS 30 + CHAOS T1DUAL 16），4 个 26 层 T1DUAL 几何通过但被
   MIN_SLICES 排除；冻结名单 50 条未删。
5. 几何修正对 Dice 无可测影响（20 对 mean +0.00000，倾斜 6 例 mean +0.00002）；
   几何价值在下游空间使用，不在切片内 Dice。
6. CHAOS T1DUAL 双肾是短板（0.7691/0.7896），T2SPIR 明显更好（0.8761/0.9001）；
   同患者 14 对 T2−T1 = +0.0605（全正），仅观察不构成外部验证。
7. AMOS 30 例里前列腺/膀胱各只有 1 例 GT 标注，逐类值只报告不切档；GT 空类记 0 分的
   口径影响两例，是否改口径待用户定。
8. 三档只交规则不交数值；旧 p10/p25 提案已标注替代；未启用任何新阈值。
9. MCF_T1_0021 标签 affine = diag(-1,-1,1) 复合图像 affine；数据对照不支持翻转标签
   （翻转后掩膜对比与亮组织重合率都变差），结论仍「几何对齐待核实」，方向约定待裁决。
10. 两次操作失误（误起重复推理进程、误生成嵌套输出目录）已核查无脏数据并如实记录。
```
