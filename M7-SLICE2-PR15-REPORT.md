# 切片 2 PR15 前六项收尾终报（2026-12-31）

范围：切片 2 阶段 A/B 验收后用户提出的六项收尾（P1-1 / P1-2 / P1-3 / P1-4 /
P2-5 / P2-6）与五项裁决记录面。全部只读已有产物，未重跑任何推理、未动生产库、
默认配方、实验权重隔离、CT 冻结配置与既有评估证据。阶段 A/B 原终报仍为
`M7-SLICE2-REPORT.md`（本文件为实现轮终报，文中「终报」指该文件；对它的勘误
已就地修订并在 `M7-SLICE2-RUNLOG.md` §5 记录）。

## P1-1 坐标关系核实（SimpleITK LPS / Nibabel RAS / DICOM IPP）

**结论：原终报表述错误，已修订；用户指出的关系成立。**

以倾斜 series `chaos_21_T1DUAL` 为例三值并列（单位 mm）：

| 量 | 值 | 说明 |
|---|---|---|
| DICOM 首层 IPP | (−252.33491616416, −231.79599002609, −187.71973003575) | DICOM 标签，LPS |
| SimpleITK `GetOrigin()` | (−252.3349151611328, −231.79598999023438, −187.7197265625) | **与 IPP 直接相等**（同 LPS），差 3.47e-6 |
| Nibabel `affine[:3, 3]` | (252.3349151611328, 231.79598999023438, −187.7197265625) | **= diag(−1,−1,1) @ IPP**（LPS→RAS），差 3.47e-6 |

`chaos_21_T2SPIR` 同样：IPP (−230.62380753178, −211.60847029322, −147.32070715266)，
SITK 差 4.44e-6，Nibabel 差 4.44e-6。全部 12 个倾斜 series 逐例比对（断言容差
1e-3 mm）：SITK origin≈IPP、Nibabel 平移≈diag(−1,−1,1)@IPP，最大偏差
**7.4e-6 mm**；方向矩阵 SITK direction = diag(−1,−1,1) @ 归一化 Nibabel 列
（差 <1e-3），spacing 差 <1e-3。

- 自动断言：`tests/test_slice2_pr15_coords.py::TestCoordinateConventions`（遍历
  `eval/oblique_series_quarantine.json` 的 12 个倾斜 series；真实数据路径缺失时
  `pytest.skip` 并注明）；同文件 `test_report_and_runlog_record_three_values_and_erratum`
  固化终报与 RUNLOG 已含订正。
- 终报修订：`M7-SLICE2-REPORT.md`「教师实际读取路径」段原句「SimpleITK origin
  … 与首层 IPP×diag(−1,−1,1) 一致」已改为「与 DICOM 首层 IPP（LPS）直接相等（不是
  IPP×diag(−1,−1,1)；Nibabel affine 平移列才是 LPS→RAS @ IPP）」；勘误记于
  `M7-SLICE2-RUNLOG.md` §5（「勘误」标记）。

## P1-2 隔离状态机器可读记录 + 默认消费路径

**`eval/oblique_series_quarantine.json`**（`scripts/update_slice2_quarantine_status.py`
重生成，`--check` 幂等）：12 个倾斜 series 每条新增 7 字段，历史字段与历史数值
原样保留（文件内无对自身的哈希引用；`valid_calib_hash` 是有效清单的哈希，非本
文件哈希，无需改）。字段样例（`chaos_21_T1DUAL` / 26 层例）：

```json
{"case_id": "chaos_21_T1DUAL", "n_slices": 34,
 "legacy_geometry_status": "quarantined", "current_geometry_status": "repaired",
 "conversion_version": "v2_mr_geometry", "geometry_passed": true,
 "inference_eligible": true, "score_eligible": true, "score_exclusion_reason": null}
```

| case_id | n_slices | legacy | current | version | geometry_passed | inference_eligible | score_eligible | reason |
|---|---|---|---|---|---|---|---|---|
| chaos_21_T1DUAL | 34 | quarantined | repaired | v2_mr_geometry | true | true | true | null |
| chaos_21_T2SPIR | 31 | quarantined | repaired | v2_mr_geometry | true | true | true | null |
| chaos_22_T1DUAL | 35 | quarantined | repaired | v2_mr_geometry | true | true | true | null |
| chaos_22_T2SPIR | 33 | quarantined | repaired | v2_mr_geometry | true | true | true | null |
| chaos_2_T1DUAL | 26 | quarantined | repaired | v2_mr_geometry | true | true | **false** | insufficient_slices |
| chaos_2_T2SPIR | 26 | quarantined | repaired | v2_mr_geometry | true | true | **false** | insufficient_slices |
| chaos_31_T1DUAL | 30 | quarantined | repaired | v2_mr_geometry | true | true | true | null |
| chaos_31_T2SPIR | 29 | quarantined | repaired | v2_mr_geometry | true | true | **false** | insufficient_slices |
| chaos_33_T1DUAL | 33 | quarantined | repaired | v2_mr_geometry | true | true | true | null |
| chaos_33_T2SPIR | 29 | quarantined | repaired | v2_mr_geometry | true | true | **false** | insufficient_slices |
| chaos_39_T1DUAL | 26 | quarantined | repaired | v2_mr_geometry | true | true | **false** | insufficient_slices |
| chaos_39_T2SPIR | 26 | quarantined | repaired | v2_mr_geometry | true | true | **false** | insufficient_slices |

（`score_eligible` 按 `MIN_SLICES=30`（`src/bodydonor/series_selector.py`）逐例判定，
6 个 <30 层 series 为 false + reason=insufficient_slices；12/12 均为
legacy=quarantined、current=repaired、version=v2_mr_geometry、geometry_passed=true、
inference_eligible=true。）

**默认消费路径核查**：
- `src/bodydonor/chaos_mr_geometry.py` 新增 `CONVERSION_VERSION = "v2_mr_geometry"`、
  `default_chaos_nifti_dir()`（默认 `~/data/BodyDonor/downloads/n1/chaos_nii_v2/v2_mr_geometry`）、
  `resolve_chaos_nifti_dir()`：目录缺 `version.json`（legacy 目录即如此）或
  `conversion_version` 不符即 `raise ChaosSourceError`，**legacy 不会被误放行**。
- `scripts/run_slice2_mr_calib.py` 的 `CHAOS_NEW` 改经 `resolve_chaos_nifti_dir`
  解析；`_chaos_new_ids()` 只从 v2 版本目录取 id（40 例）。`CHAOS_OLD` 仍指向
  legacy 路径，只用于显式对照。
- 历史入口 `scripts/rerun_chaos_gate_f2.py` 与 `scripts/run_chaos_gate.sh` 读
  legacy 须显式 `CHAOS_ALLOW_LEGACY=1`（先写失败测试后加守卫；默认拒绝 exit 2）。
- 固化测试：`tests/test_slice2_pr15_quarantine.py`（`TestQuarantineMachineReadable`、
  `TestDefaultConsumptionPath`）。

**缓存身份（输入内容指纹）**：新旧转换 40/40 image sha256 不同、40/40 label
sha256 不同；v2 `convert_report.json` 的 `rebuilt_input_sha256` 与磁盘一致。
记录于清单顶层 `legacy_archive.input_content_comparison` 与测试
`TestDefaultConsumptionPath`，旧预测不能按名单哈希复用。

**legacy 只读归档标注**：`~/data/BodyDonor/downloads/n1/chaos_nii/LEGACY_README.md`
与 `~/data/BodyDonor/downloads/n1/mri_gate/LEGACY_README.md` 新建（只加说明文件，
不改文件内容）：写明 legacy 只读归档、历史复现用途、新研究默认 v2_mr_geometry，
并记旧 `convert_report.json` / `chaos_summary.json` / 旧 gate summary 的 sha256。
Git 侧只留指纹与轻量证据：`eval/oblique_series_quarantine.json::legacy_archive`
（旧 chaos_nii convert_report sha 3ae11827…、v2 version.json sha 93fe745c…、v2
convert_report sha ad627be5…、历史 chaos_summary sha f2cd22bc…、历史
chaos_results sha 3aad3720…、历史 gate summary sha c9cb1a2b…）。

## P1-3 全量 pytest + ruff

见文末「全量测试结果」一节（JUnit 落盘 `/tmp/pr15-junit/junit-pr15.xml` 与
`~/work/bodydonor-plans/logs/pr15-junit.xml`，文件名带 `pr15`；**不是 CI 结果，
不写 CI 全绿**）。

## P1-4 预测掩膜回写原始物理网格验证

**脚本**：`scripts/verify_slice2_mask_writeback.py`（只读、可复跑）。对
`slice2_eval/ts_out/new/<cid>/*.nii.gz`（chaos_new 40 例 × 50 类 = **2000** 个预测
mask）比对 `chaos_nii_v2/v2_mr_geometry/<cid>_image.nii.gz`：shape、affine 元素级差、
origin、归一化 direction 列、spacing；层序用有 GT 的四类（liver / kidney_right /
kidney_left / spleen）原生 Dice 必须高于沿 k 轴翻转后的 Dice。

**结果**（全 40 例含全部 12 个倾斜 series）：

| 指标 | 最大偏差 |
|---|---|
| affine 元素 max abs diff | **0.000e+00** |
| origin max abs diff (mm) | **0.000e+00** |
| direction（归一化列）max abs diff | **0.000e+00** |
| spacing max abs diff (mm) | **0.000e+00** |
| shape 一致 | 2000/2000 |
| 层序（原生 > 翻转） | 全部通过 |

测试：`tests/test_slice2_pr15_writeback.py::TestMaskWriteback`（子进程跑脚本，
chaos_21_T1DUAL / chaos_21_T2SPIR / chaos_1_T1DUAL 共 150 mask，偏差 <1e-6、
shape/层序通过）。结论：预测掩膜与 v2 修复版原图同一物理网格、层序未反，可直接
回写/导出。

## P2-5 配对统计 + 短序列附报 + 双肾登记

**脚本与产物**：`scripts/slice2_pr15_supplement.py` →
`~/data/BodyDonor/downloads/n1/slice2_eval/pr15_supplement.json`（只读已有
`chaos_new_results.json`）。同患者 14 对（两序列均 ≥ `MIN_SLICES=30`）：患者
1, 3, 5, 8, 10, 13, 19, 21, 22, 32, 34, 36, 37, 38。差值 = T2SPIR − T1DUAL；
置信区间方法 = **配对 t 分布 95% CI**（`scipy.stats.t.ppf(0.975, n−1)`）；符号
检验 = **精确二项检验**（p=0.5）。配对样本为同一患者，仅描述性观察，不构成
患者独立外部验证；正式组 16/14 与 `MIN_SLICES=30` 不变。

**逐例差值（T2SPIR − T1DUAL）**：

| 患者 | T1DUAL mean | T2SPIR mean | liver | kidney_right | kidney_left | spleen | 例均值差 |
|---|---|---|---|---|---|---|---|
| 1 | 0.8820 | 0.9110 | +0.0046 | +0.0590 | +0.0604 | −0.0079 | +0.0290 |
| 3 | 0.8394 | 0.8850 | +0.0074 | +0.0556 | +0.0802 | +0.0390 | +0.0455 |
| 5 | 0.7964 | 0.8566 | −0.0145 | +0.1142 | +0.1903 | −0.0492 | +0.0602 |
| 8 | 0.8191 | 0.8668 | +0.0308 | +0.0772 | +0.0515 | +0.0317 | +0.0478 |
| 10 | 0.8400 | 0.9059 | +0.0116 | +0.0809 | +0.0926 | +0.0785 | +0.0659 |
| 13 | 0.8362 | 0.8649 | +0.0183 | +0.0519 | +0.0655 | −0.0207 | +0.0287 |
| 19 | 0.8189 | 0.8683 | −0.0049 | +0.1128 | +0.0929 | −0.0030 | +0.0495 |
| 21 | 0.8483 | 0.8985 | −0.0111 | +0.1092 | +0.0814 | +0.0212 | +0.0502 |
| 22 | 0.8369 | 0.8907 | +0.0074 | +0.1135 | +0.0738 | +0.0204 | +0.0538 |
| 32 | 0.8307 | 0.9208 | +0.0197 | +0.1676 | +0.1396 | +0.0335 | +0.0901 |
| 34 | 0.8641 | 0.9157 | +0.0117 | +0.0726 | +0.0947 | +0.0277 | +0.0517 |
| 36 | 0.7922 | 0.9032 | +0.0259 | +0.1765 | +0.1886 | +0.0530 | +0.1110 |
| 37 | 0.8325 | 0.9012 | −0.0126 | +0.1282 | +0.1339 | +0.0254 | +0.0687 |
| 38 | 0.8204 | 0.9157 | +0.0235 | +0.1564 | +0.0847 | +0.1166 | +0.0953 |

**逐器官汇总**：

| 器官 | T1 均值 | T2 均值 | 差值均值 | SD | 配对 t 95% CI | 符号检验 (+/−) | p 值 | 差最小例 | 差最大例 |
|---|---|---|---|---|---|---|---|---|---|
| liver | 0.9105 | 0.9189 | +0.0084 | 0.0147 | [−0.0001, +0.0169] | 10/4 | 0.1796 | chaos_5 (−0.0145) | chaos_8 (+0.0308) |
| kidney_right | 0.7947 | 0.9001 | +0.1054 | 0.0414 | [+0.0815, +0.1293] | 14/0 | 0.000122 | chaos_13 (+0.0519) | chaos_36 (+0.1765) |
| kidney_left | 0.7739 | 0.8761 | +0.1021 | 0.0443 | [+0.0765, +0.1278] | 14/0 | 0.000122 | chaos_8 (+0.0515) | chaos_5 (+0.1903) |
| spleen | 0.8515 | 0.8776 | +0.0262 | 0.0410 | [+0.0025, +0.0498] | 10/4 | 0.1796 | chaos_5 (−0.0492) | chaos_38 (+0.1166) |
| 例均值 | — | — | +0.0605 | 0.0240 | [+0.0467, +0.0744] | 14/0 | 0.0001 | chaos_13 (+0.0287) | chaos_36 (+0.1110) |

**失败病例点名（差为负/最小）**：
- liver 4 例为负：chaos_5 (−0.0145，0.8904→0.8758)、chaos_19 (−0.0049)、
  chaos_21 (−0.0111)、chaos_37 (−0.0126)。
- spleen 4 例为负：chaos_1 (−0.0079)、chaos_5 (−0.0492，0.8297→0.7806)、
  chaos_13 (−0.0207)、chaos_19 (−0.0030)。
- 左右肾各自 14/14 全正，无负例；最小分别为 kidney_right chaos_13 (+0.0519)、
  kidney_left chaos_8 (+0.0515)。

**短序列探索性附报（MIN_SLICES=30 排除，单列，不进正式组）**：T1DUAL 4 例 +
T2SPIR 6 例 = 10 例。层厚均为 8.0 mm、层间距 9.0 mm（步进实测 9.0 mm）；
面内间距逐例见下表（PixelSpacing 各例 1.36–1.74 mm）。

| case_id | 序列 | 层数 | 物理覆盖 (mm) | 层厚 (mm) | 层间距 (mm) | 面内 (mm) | mean Dice |
|---|---|---|---|---|---|---|---|
| chaos_2_T1DUAL | T1DUAL | 26 | 225.0 | 8.0 | 9.0 | 1.4410 | 0.8705 |
| chaos_15_T1DUAL | T1DUAL | 26 | 225.0 | 8.0 | 9.0 | 1.6992 | 0.8230 |
| chaos_20_T1DUAL | T1DUAL | 26 | 225.0 | 8.0 | 9.0 | 1.4410 | 0.8187 |
| chaos_39_T1DUAL | T1DUAL | 26 | 225.0 | 8.0 | 9.0 | 1.6992 | 0.8291 |
| chaos_2_T2SPIR | T2SPIR | 26 | 225.0 | 8.0 | 9.0 | 1.3594 | 0.8796 |
| chaos_15_T2SPIR | T2SPIR | 26 | 225.0 | 8.0 | 9.0 | 1.5820 | 0.7749 |
| chaos_20_T2SPIR | T2SPIR | 26 | 225.0 | 8.0 | 9.0 | 1.3594 | 0.8526 |
| chaos_31_T2SPIR | T2SPIR | 29 | 252.0 | 8.0 | 9.0 | 1.6211 | 0.9051 |
| chaos_33_T2SPIR | T2SPIR | 29 | 252.0 | 8.0 | 9.0 | 1.7383 | 0.9203 |
| chaos_39_T2SPIR | T2SPIR | 26 | 225.0 | 8.0 | 9.0 | 1.5820 | 0.8971 |

**双肾登记**：`eval/mri_sequence_sensitive.json::sequence_sensitive_candidates`
新增 `kidney_left`、`kidney_right` 各一条：
`evidence = {dataset: CHAOS, comparison: T1DUAL_InPhase_vs_T2SPIR, paired_patients: 14, status: candidate}`；
**只登记 candidate，不升正式**——`sequence_sensitive_classes` 仍为 `["pancreas"]`，
`support_grid` 未动。测试 `tests/test_slice2_pr15_supplement.py::test_kidney_candidates_registered_not_promoted`。

## P2-6 教师机制表述修订 + AMOS 空类双轨附报 + amos_0510 标注

**表述修订**：删除「教师在切片内按像素工作」类结论，`M7-SLICE2-REPORT.md` 改为
「当前推理链（TotalSegmentator 2.10.0 total_mr、当前 CHAOS 数据与配置）对这组
几何变化 Dice 不敏感……不能据此推断教师只利用切片内信息」，并区分两种历史缺陷：
① 面内转置 / 坐标约定错误（N1-F1/F2，破坏像素-标签对应，会改变 Dice）；② 倾斜
信息缺失（本切片修复，只丢 affine，Dice 不变，损在下游空间使用）。

**amos_0510 标注**：`amos_0510` 属正式 MR gate 30 例（`eval/mri_gate.txt`，含
amos_0510）、**不是 calib 样本**（`eval/mri_calib.txt` 30 例中无 amos_0510，
`amos_calib_results.json` 30 例也无）；终报相应句已改为「仅作独立回归检查」。

**AMOS 空类双轨附报**（`pr15_supplement.json::amos_dual_track`，**主评分不变**）：
对 AMOS calib 30 例 14 类给出三组新读数——`positive_case_dice`（仅
`labeled_present` 病例）、`confirmed_absent_fp_rate` / `confirmed_absent_fp_volume_ml_mean_over_fp_cases`（仅 FP 病例均值）/
`confirmed_absent_pred_volume_ml_mean_over_all_absent`（全体 absent 均值，预测空记 0）
（pr15-fix Minor5 由原 `confirmed_absent_fp_volume_ml` 拆名双报）。GT 状态五分类：
`labeled_present`（GT 有该类 → 正常 Dice，预测空记 0）、`confirmed_absent`（解剖/
性别语义确认不存在 → 假阳性率 + 体积 / 正确阴性）、`unlabeled`（盆腔覆盖充分但
GT 无该类标注 → 不参与该类质量判定，单列）、`coverage_uncertain`（无盆腔覆盖
证据 → 单列）、`not_applicable`（无教师输出通道/标注语义不适用 → 单列）。

判定依据（逐类）：
- **prostate**：AMOS label 15 在男性为前列腺、女性为子宫（metadata CSV
  `labeled_data_meta_0000_0599.csv` 的 `Patient's Sex`；amos_0600 不在 CSV 内，
  sex 未知 → 按覆盖不确定口径）。女性（11 例）→ `confirmed_absent`；男性无 GT 标注
  → 盆腔覆盖充分记 `unlabeled`，否则 `coverage_uncertain`。
- **uterus**：total_mr 输出只有 `prostate.nii.gz`、无 uterus 通道 → 单列
  `uterus` 块（11 例女性，0 例 label 15 标注），不参与预测质量判定。
- **urinary_bladder**：无性别语义，GT 无 label 14 → 盆腔覆盖充分记 `unlabeled`，
  否则 `coverage_uncertain`。
- 盆腔覆盖规则：教师 `hip_left/right`、`sacrum`、`gluteus_maximus/medius_left/right`、
  `femur_left/right` 标志体素合计 ≥ 1000。
- 其余器官：GT 空标签按 `unlabeled` 单列（不凭空标签断言缺席；不要求盆腔覆盖，`gt_state_definitions` 文字已对齐，pr15-fix Minor5）。

**数值**（30 例）：

| 类 | labeled_present | confirmed_absent | unlabeled | coverage_uncertain | not_applicable | positive_case_dice (n) | confirmed_absent fp_rate / 全体 absent 预测体积均值 ml（FP 病例均值）(n) |
|---|---|---|---|---|---|---|---|
| prostate | 1 | 11 | 6 | 12 | 0 | 0.0 (1, amos_0596 预测空) | 0.0 / 0.0 ml（FP 病例无 → null）(11, 全正确阴性) |
| urinary_bladder | 1 | 0 | 10 | 19 | 0 | 0.0 (1, amos_0596 预测 55 vox) | null（无 confirmed_absent） |
| uterus（单列，无教师通道） | 0/11 女 | — | — | — | — | — | — |
| 其余 12 类 | 29–30 | 0 | 0–1 | 0 | 0 | 与原 per-class mean 相同（如 liver 0.9323、spleen 0.9041 n=29、pancreas 0.7627、kidney_right 0.9357、kidney_left 0.9221） | null |

`unlabeled` / `coverage_uncertain` 中预测非空（只单列、不判质量）：urinary_bladder
amos_0514（unlabeled，6.140 ml）、amos_0541（coverage_uncertain，0.080 ml）；
spleen amos_0541（unlabeled，0.855 ml，202 vox）；其余无。`amos_0596`（男）是唯一
GT 标注 label 14/15 的病例：prostate GT 666 vox、预测空 → Dice 0；bladder GT
41563 vox、预测 55 vox → Dice 0（原口径同样记 0）。

测试：`tests/test_slice2_pr15_supplement.py`（统计公式、配对筛选、五分类、
candidate 登记、真实产物一致性 `local_artifacts`）。

## 五项裁决记录面

`docs/M7-SLICE2-PR15-DECISIONS.md` 记录：
1. **MCF_T1_0021**：继续隔离、不翻转标签、不以 image affine 覆盖 label、
   manifest/计数不变；后续取上游原始几何元数据与左右侧解剖标志复核。
2. **三档不赋值**：`config/qc_thresholds.yaml` 未改；**0.60 保留为有 GT 研究
   观察线**；不用 AMOS p10=0.6459 替换；三档业务语义（Needs repair / Needs
   review / Research candidate）保留记录。
3. **残差阈值 1e-3 mm 冻结**：代码常量 `FROZEN_RESIDUAL_THRESHOLD_MM = 1e-3`
   （`src/bodydonor/chaos_mr_geometry.py`）与 `RESIDUAL_MAX_MM = 1e-3`
   （`scripts/rebuild_chaos_mr_geometry.py`）注释写明 2026-12-31 裁决；后续直接
   用冻结值，不按病例结果动态放宽。
4. **几何验收机制通用能力**：文档表格列后续 MRI/CBCT/院内 DICOM 接入与
   nnInteractive 掩膜回写复用点（逐层映射审计 `audit_series`、affine 可表示性
   `plan_series`、四角点残差 `layer_residuals_mm`、版本化产物、机器可读状态、
   默认消费/缓存身份、掩膜回写验证 `verify_slice2_mask_writeback`、院内
   `_expected_affine`）；不做大重构。
5. **两类历史缺陷区分**（见 P2-6）。

## 全量测试结果（P1-3）

**全量 tests/（2026-12-31 21:47–22:10，主 venv + `PYTHONPATH=$PWD/src`，JUnit
`/tmp/pr15-junit/junit-pr15.xml`，副本 `~/work/bodydonor-plans/logs/pr15-junit.xml`）**：

| tests | passed | failed | skipped | errors | 耗时 | exit |
|---|---|---|---|---|---|---|
| **1327** | **1305** | **13** | **9** | **0** | 1204.4 s | 1 |

（13 failed + 9 skipped = 22 个非通过；skipped = 3 个模块级 collection skip：
`test_e1b_trainer`、`test_e1c_determinism`、`test_e1c_scripts_import_hygiene` + 6 个
用例级 skip：`test_consistency_baseline::test_baseline_matches_source_product`、
`test_e1c_arm_isolation::TestTrainerClasses::test_identity_trainer_shares_loss_but_distinct_name`（无 torch）、
`test_m6c_priority::test_ranking_consistency_30_holdout_top20`、
`test_m6d_gating::test_gating_three_tiers_30_holdout`、
`test_m6e_wiring::test_regression_419_pairs_flag_baseline`、
`test_m6f_trace::test_real_holdout_trace_back_30_cases`。
PR15 新增 4 个测试文件 14 个用例全部 passed。）

**13 个失败逐项判定：全部为既有基线失败，本分支引入 0 个。** 对照方法：在
detached worktree `~/work/BodyDonor-main-base`（origin/main 3bf1a56，即本分支基线）
用同一 venv 跑同 6 个失败测试文件 → 154 tests / 13 failed / 0 error，**失败集合逐
条完全一致**（`/tmp/pr15-junit/junit-pr15-mainbase.xml`）：

| 失败用例 | 原因 | 基线 |
|---|---|---|
| test_e1c_prelaunch_check::test_all_checks_pass_on_real_environment | 真实环境 `arms.new_dirs_exist_empty` 非空（本地全训目录状态） | 同样失败 |
| test_evaluate_student_holdout::test_holdout_results_json_scope_numbers | 缺 gitignored `eval/student_holdout_results.json` | 同样失败 |
| test_interaction_metrics::TestTeacherReliability::test_teacher_eval_product_loads_117_classes | 缺真实教师产物（None） | 同样失败 |
| test_interaction_metrics::TestSubmitNniPersistence::test_submit_nni_persists_interaction_metrics | 断言 `'high' == 'low'` | 同样失败 |
| test_interaction_metrics::TestCorrectSubmitE2E::test_correct_to_submit_full_path_interaction_metrics | nnInteractive 模型元数据缺失（`~/data/BodyDonor/nninteractive-models/.../v2.0/inference_info.json`） | 同样失败 |
| test_interaction_metrics::TestCorrectSubmitE2E::test_abandon_flow_via_endpoint_increments | 422（同上依赖 nni_runner） | 同样失败 |
| test_interaction_metrics::TestCorrectSubmitE2E::test_abandon_survives_tracker_reset | 同上 | 同样失败 |
| test_nninteractive_backend::TestRunnerContractCpu::test_cpu_small_input_real_run | 同上 | 同样失败 |
| test_nninteractive_backend::TestRunnerContractCpu::test_session_id_unique_per_run | 同上 | 同样失败 |
| test_nninteractive_backend::TestBboxScribbleRealRun::test_bbox_prompt_real_run_cpu | 同上 | 同样失败 |
| test_nninteractive_backend::TestBboxScribbleRealRun::test_scribble_prompt_real_run_cpu | 同上 | 同样失败 |
| test_qc_interaction_e2e::TestReplayRealPath::test_replay_full_path_process_rules | 同上 | 同样失败 |
| test_review_api::TestReviewRiskQueue::test_risk_queue_order | 503（服务依赖同 nni 环境） | 同样失败 |

本切片相关测试（`test_slice2_pr15_*`、`test_chaos_mr_geometry`、
`test_oblique_series_quarantine`、`test_slice2_docs_and_guards`、
`test_slice2_calib_report`、`test_slice2_mcf_geometry`、
`test_rebuild_chaos_mr_geometry`、`test_mri_sequence_sensitive`、
`test_selector_guard`）在受影响集定向跑中全部 passed，全量里亦无失败。

**ruff（0.17.4，本分支全部新增/修改 Python 文件）**：`ruff check` → All checks
passed；`ruff format --check` → 11 files already formatted（含拆分后的 4 个
`tests/test_slice2_pr15_*.py` 与 7 个脚本/模块）。本地结果，**不是 CI 结果**，
不代表 CI 全绿。


## 提交清单

本地分段提交（未推送、未开 PR、未 merge；未提交工作区里的
`SLICE2-PR15-PROMPT.md` / `slice2-20261231.DONE` / `slice2-pr15-impl.log`）：

| 提交 | 内容 |
|---|---|
| `ee9501a` fix(slice2-pr15): 默认消费路径解析 v2 版本目录并守卫 legacy 历史入口（P1-2） | chaos_mr_geometry 版本解析、隔离清单七字段+legacy_archive、run_slice2_mr_calib、legacy 入口守卫、test_slice2_pr15_quarantine |
| `079e574` fix(slice2-pr15): 补充统计脚本与双肾 candidate 登记（P2-5） | slice2_pr15_supplement.py、mri_sequence_sensitive.json candidates、test_slice2_pr15_supplement |
| `a9ed74a` fix(slice2-pr15): 预测掩膜回写原始物理网格验证脚本（P1-4） | verify_slice2_mask_writeback.py、test_slice2_pr15_writeback |
| `ea63bad` docs(slice2-pr15): 坐标约定订正、教师机制表述与五项裁决记录（P1-1/P2-6） | M7-SLICE2-REPORT.md 订正、RUNLOG §5、DECISIONS.md、test_slice2_pr15_coords、RESIDUAL_MAX_MM 冻结注释 |
| 本文件提交 docs(slice2-pr15): PR15 前六项收尾终报 | M7-SLICE2-PR15-REPORT.md |


## 仍待裁决事项

1. MCF_T1_0021：上游原始几何元数据与左右侧解剖标志复核前继续隔离（本切片不改）。
2. AMOS 空类口径：现主评分对 GT 空类但预测非空记 0 分（影响 amos_0541 / amos_0514
   两例）；双轨附报已给出 `positive_case_dice` / `confirmed_absent_fp_*`，是否切换
   主评分口径待定。
3. 三档阈值数值与 0.60 观察线是否启用（本切片不赋值）。
4. 26 层短序列是否纳入正式组（本切片仍排除，仅附报）。
5. legacy `chaos_nii/` / `mri_gate/` 只读归档是否长期保留（已加 LEGACY_README）。

## 证据位置

- 坐标断言：`tests/test_slice2_pr15_coords.py`（真数据路径 `~/data/BodyDonor/downloads/n1/`）
- 隔离清单：`eval/oblique_series_quarantine.json`
- 默认消费：`src/bodydonor/chaos_mr_geometry.py::resolve_chaos_nifti_dir`、
  `scripts/run_slice2_mr_calib.py`、`scripts/rerun_chaos_gate_f2.py`、
  `scripts/run_chaos_gate.sh`
- 回写验证：`scripts/verify_slice2_mask_writeback.py`（`--json-out` 可落逐例 JSON）
- 补充统计：`scripts/slice2_pr15_supplement.py`、
  `~/data/BodyDonor/downloads/n1/slice2_eval/pr15_supplement.json`
- 双肾登记：`eval/mri_sequence_sensitive.json`（`sequence_sensitive_candidates`）
- 裁决记录：`docs/M7-SLICE2-PR15-DECISIONS.md`
- 全量测试：JUnit `~/work/bodydonor-plans/logs/pr15-junit.xml`
- 过程日志：`M7-SLICE2-RUNLOG.md` §5

```findings
1. P1-1 原终报把 SimpleITK origin 写成 IPP×diag(-1,-1,1) 是错的：SITK 内部 LPS
   读 NIfTI 得 origin≈DICOM IPP（实测 max 7.4e-6 mm），Nibabel affine 平移列才是
   LPS→RAS @ IPP。终报已订正、RUNLOG 记勘误、12 例倾斜 series 自动断言固化。
2. P1-2 清单 12 series 七字段齐全（legacy=quarantined / current=repaired /
   v2_mr_geometry / geometry_passed=true / inference_eligible=true；6 个 <30 层
   score_eligible=false + insufficient_slices）；默认入口 resolve_chaos_nifti_dir
   拒绝 legacy，历史入口读 legacy 须 CHAOS_ALLOW_LEGACY=1；40/40 输入内容 sha
   不同，旧预测不可复用；legacy 目录加只读 LEGACY_README。
3. P1-4 2000 个预测 mask 对照 v2 原图：affine/origin/direction/spacing 最大偏差
   均 0.0，shape 全一致，层序全通过（含 12 倾斜 series）。
4. P2-5 同患者 14 对 T2−T1：双肾各 +0.1054 / +0.1021（14/14 正，p=0.00012），
   spleen +0.0262、liver +0.0084（各 10/4，p=0.18）；短序列 10 例单列；
   双肾仅登记 sequence_sensitive_candidates（candidate），正式名单仍只有 pancreas。
5. P2-6 教师机制表述已修订为「当前推理链对这组几何变化 Dice 不敏感，不能据此
   推断教师只利用切片内信息」；两类历史缺陷分列；amos_0510 标注为正式 MR gate
   独立回归检查而非 calib；AMOS 双轨附报主评分不变。
6. 五项裁决落于 docs/M7-SLICE2-PR15-DECISIONS.md，代码常量 1e-3 mm 冻结并注明。
```
