# 切片 2 PR15 裁决记录与几何验收通用能力

用户裁决 2026-12-31：阶段 A 通过验收，阶段 B 接受描述性校准结论，暂不启用三档
阈值；允许整理提交、推送并开 PR #15。本文件记录五项裁决的落点（记录面），
并沉淀几何验收机制为通用基础能力（不做大重构）。

## 1. MCF_T1_0021（CrossPan，共用工具链、结论独立）

**裁决：继续隔离，不翻转标签、不以 image affine 覆盖 label、manifest/计数不变。**

- 事实（`tests/test_slice2_mcf_geometry.py` 固化）：标签 affine ==
  `diag(-1,-1,1) @ 图像 affine`（max|元素差| 2.1875，原点相同）；数据对照
  as-is 掩膜内/外强度比 2.647 > 翻转后 1.770，亮组织重合率 as-is 亦更高 →
  翻转标签会与图像内容失配。
- 落点：`eval/crosspan_exclusions.json` 原文未动（`status=excluded_not_in_inference`,
  `manifest_present=false`）；CrossPan 推理构成 66 条与 T1/train 324 标签计数不变；
  `eval/mri_sequence_sensitive.json` 与 `tests/test_mri_sequence_sensitive.py`
  的 66 条断言不变。
- 后续（待上游）：取上游原始几何元数据（DICOM/NIfTI 方向约定源头）与左右侧
  解剖标志复核（脾/肝左叶等侧别证据），再决定采信哪一侧约定；在此之前保持隔离。

## 2. 三档阈值：不赋值

- **三档不赋值**；`config/qc_thresholds.yaml` 未改，评审/门禁行为未变。
- **0.60 保留为有 GT 研究观察线**（有 GT 研究的参考线，不是分档边界）；
  **不用 AMOS p10=0.6459 替换**。
- 三档业务语义保留记录（`docs/M7-SLICE2-TIER-SELECTION-RULES.md` §3）：
  - Needs repair / 需修正：已知可定位的质量问题 → 拦截修正后重跑；
  - Needs review / 需复核：质量可疑但无确定错误证据 → 人工复核队列；
  - Research candidate / 进入研究候选：无已知质量问题且满足准入 → 继续流转。
- 规则与缺口清单见 `docs/M7-SLICE2-TIER-SELECTION-RULES.md`；旧 p10/p25 提案
  `docs/M7-MR-CALIBRATION-TIER-PROPOSAL.md` 已标注「已被替代」。

## 3. 残差阈值 1e-3 mm 冻结

- 代码常量：`src/bodydonor/chaos_mr_geometry.py::FROZEN_RESIDUAL_THRESHOLD_MM = 1e-3`
  与 `scripts/rebuild_chaos_mr_geometry.py::RESIDUAL_MAX_MM = 1e-3`（注释写明
  2026-12-31 用户裁决冻结）。`version.json` 记 `residual_threshold_mm=1e-3`。
- 依据：实测 40 series 最大残差 1.859e-4 mm（DICOM DS 15 位有效数字 + NIfTI
  float32 affine 存储底噪），1e-3 mm 留约 5 倍余量、远小于像素尺度（1.36–1.89 mm）。
- 纪律：后续新数据（MRI/CBCT/院内 DICOM）直接用冻结值，**不按病例结果动态放宽**；
  超阈值即拒收/隔离并记录原因，不以个别病例「看起来还行」绕过。

## 4. 几何验收机制：通用基础能力与复用点

本切片新增的机制不是 CHAOS 专用脚本，后续 MRI/CBCT/院内 DICOM 接入与
nnInteractive 掩膜回写按同一口径复用（不新写约定、不做大重构）：

| 能力 | 现有实现（复用点） | 后续接入怎么用 |
|---|---|---|
| 逐层映射审计 | `chaos_mr_geometry.audit_series()`（NIfTI 层 → SOPInstanceUID/IPP → GT PNG → 转置/层序操作，`mapping_rule`、`phase` 显式） | 新数据集转换入口产同结构 JSON：每层一行、层序规则为 IPP 在 IOP 叉积法向投影升序；GT 无 affine 时先证逐层对应再赋值几何 |
| affine 可表示性判定 | `chaos_mr_geometry.plan_series()`（IOP/PS 逐层唯一、无重复 IPP、面内位移 ≤1e-3 mm、步进偏差 ≤1e-2 mm；拒收不静默压成规则体） | 新序列先跑判定：可表示 → 单 affine 直构不插值；不可表示 → 显式重采样或继续隔离 |
| 四角点残差验收 | `chaos_mr_geometry.layer_residuals_mm()`（逐层四角点、未四舍五入最大残差、独立于生产 `_expected_affine`；阈值冻结 1e-3 mm）；`geometry_check` 提供院内路径的 `check_affine_vs_dicom` | 验收不得只调用生产转换函数自证；逐层原始标头独立公式；像素/GT/层序另行核验 |
| 版本化产物 | `scripts/rebuild_chaos_mr_geometry.py`（独立版本目录 `<out>/<conversion_version>/`、`version.json` 记 zip sha、代码/几何模块 sha、阈值、残差；幂等，不覆盖旧产物） | 新接入写独立版本目录 + 版本记录；缓存身份按输入内容 sha256，不按名单哈希复用旧预测 |
| 机器可读状态 | `eval/oblique_series_quarantine.json`（每 series `legacy_geometry_status` / `current_geometry_status` / `conversion_version` / `geometry_passed` / `inference_eligible` / `score_eligible` / `score_exclusion_reason`；顶层 `legacy_archive` 只读指纹） | 新数据隔离/放行状态同七字段落地；默认消费入口 `resolve_chaos_nifti_dir()` 拒绝无版本记录的 legacy 目录 |
| 默认消费与缓存身份 | `chaos_mr_geometry.default_chaos_nifti_dir()` / `resolve_chaos_nifti_dir()`；`scripts/run_slice2_mr_calib.py` 经其解析；历史入口 `rerun_chaos_gate_f2.py` / `run_chaos_gate.sh` 读 legacy 须显式 `CHAOS_ALLOW_LEGACY=1` | 新研究默认 v2 路径；legacy 仅显式历史复现放行 |
| 预测掩膜回写 | `scripts/verify_slice2_mask_writeback.py`（预测 mask vs v2 原图：affine/origin/direction/spacing/shape 偏差 + 层序原生 vs k 轴翻转 Dice 对照）；写入路径守卫 `nifti_geom.assert_affine_match` | nnInteractive 交互修正后的掩膜回写、导出 SEG/DICOM 前跑同一验证：mask 必须与 image 同 affine/shape/层序，否则拒收不静默重采样 |
| 院内 DICOM 入口 | `institution_session.materialize_series_nifti` 已走 `_expected_affine`（本切片未改）；`geometry_check.record_geometry_trace` 记 trace | 院内接入沿用 `_expected_affine` + geometry_check 三检查；不沿用旧 CHAOS 脚本的 axcodes-skip 断言 |

## 5. 历史缺陷两类区分（文档口径）

- **面内转置 / 坐标约定错误**（N1-F1/F2 已修）：体数据 (row,col) 面内转置写入、
  affine 按未转置排布，图像与 GT 同向损坏互洽；破坏像素与标签对应，会改变 Dice。
- **倾斜信息缺失**（本切片修复）：像素、层序、标签对应正确，仅 affine 丢失 IOP
  倾斜（残差 2.249–25.579 mm）；Dice 不变，损在物理定位（配准/对齐/导出坐标）。

## 6. Slice 3B 换教师前置门（Copilot C20，本 PR 不实施）

`scripts/run_slice2_mr_calib.py` 的预测/分数缓存键目前只含 image 与 GT 内容指纹
（`input_fingerprint.json` + jsonl `input_sha256`/`gt_sha256`/`ts_dir`），**不含教师
身份、权重 checkpoint、推理配置**。本切片教师固定为 TotalSegmentator 2.10.0
`total_mr`，该缺口不影响现有结论。

**前置门**：Slice 3B 换教师（或改权重/推理配置）之前，必须先把教师身份 + 权重
sha + 推理配置写入指纹文件与缓存判定，否则旧教师预测会被当作新教师结果复用。
未完成前，换教师须使用全新 `--out-dir`。
