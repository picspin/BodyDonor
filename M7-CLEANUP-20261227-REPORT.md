# M7-CLEANUP-20261228 终报

依据 VM 计划 `~/work/bodydonor-plans/M7-NEXT-PLAN.md` §4 表，清理其中可执行的部分。
worktree：`~/work/BodyDonor-e1c-fulltrain-fix`，分支 `feat/m7-e1c-fulltrain-fix`，
起点 HEAD `6f030c3`。**全部本地提交，未推、未合、未开 PR。** 生产库只读核实、未迁移。

范围限定：§4 第 1、2、4、5、6、8、9 项。未做：nni 回填（§4#7，等用户）、影子走查
（§4#3/#10）、§4#11（仅注记无动作）、改默认配方。

---

## 1. 倾斜 series（12 个，2.2–25.8 mm）— D10

**做了什么**
- 从本机 DICOM 几何快照（`chaos_dicom_geometry.json`）与 NIfTI affine 独立重算，
  核实受影响的 12 个 series 全部是 **CHAOS MRI**（T1DUAL/T2SPIR），不是 CT。
  实测残差 2.249–25.579 mm，与"N1-CODEX §3 的 2.2–25.8 mm"一致。
- 核实**不影响本轮 CT train/calib/gate**：CT train（Dataset501 35 例 AMOS/CT-Lite）、
  CT calib（`e1a_calib_split.json` 25 例 AMOS22 CT）、CT gate（`holdout.txt` 30 例）、
  扩容 218 例，全部零 CHAOS。
- 隔离标记与原因记录落到仓内 `eval/oblique_series_quarantine.json`（12 条逐例：
  倾角、残差、是否在 MR calib、CHAOS gate 状态）。
- 完整修复（IOP/IPP 重算 affine）**只写切片方案**：
  `docs/M7-OBLIQUE-SERIES-SLICE-PLAN.md`（未实施）。

**证据 / 测试**
- `tests/test_oblique_series_quarantine.py`：3 passed——记录完整性、CT 四集与隔离清单
  零交集、本机重算残差复证（±0.01 mm）。
- 归属澄清（如实）：这 12 个虽分布在 CHAOS 的 T1DUAL/T2SPIR 两序列，但 N1 的
  MR calib 只收 20 个 T1DUAL，其中 **6 个倾斜**（21/22/31/33/39_T1DUAL 等）；
  CHAOS 泛化层跑分中 **4 个倾斜进 mean**、若干因 `<30 层` 被既有门禁排除。

**仍待用户定**
- 是否实施修复切片（文档已给范围/红绿锚/验收）；接受 vs 修复的最终决定。
- 是否把隔离标记从"记录"提升为"从 `eval/mri_calib.txt` 剔除 6 个倾斜 T1DUAL"
  （会改冻结清单哈希）。

**提交**：`200c506`

---

## 2. 0.60 线 MR 独立校准分档提案 — D11

**做了什么**
- 写 `docs/M7-MR-CALIBRATION-TIER-PROPOSAL.md`：独立 MR calib 流程（calib 定档、
  gate 只观察不回改）、3 档结构占位（阈值待 calib 产出后填，不手填）、逐类报告要求、
  倾斜 6 例处理、与 CT e1 calib 的硬隔离。
- **未改任何阈值生效值**：`config/qc_thresholds.yaml`、任何 gate 阈值、任何评估产物均未动。
  0.60 观察线保持原样。

**证据**
- 文档 only（git 未出现 config/eval 数值改动）。0.60 的"预先设定、非事后"来源已在
  N1-PHASE2B-CORRECTION-REPORT / n1-fix-stageF5 §3 核实，文档内引用。
- MR calib 尚未跑（如实），故档位阈值为占位，不产生"假生效值"。

**仍待用户定**
- 是否分档、档数（2/3 档）、分位数规则、是否物理剔除 calib 中倾斜例、calib 何时跑（需 GPU）。

**提交**：`ac1c518`

---

## 4. Alembic 纪律 — §4#4

**做了什么**
- 起草 `docs/M7-ALEMBIC-MINIMAL-DISCIPLINE.md`：三条最小纪律
  （D-A 每个迁移带 upgrade/downgrade 往返测试；D-B 生产库先备份再迁移；
  D-C 迁移只增不改）+ 现有迁移链核实。
- 核实迁移链（按 revision 图，不按文件名）：`3c17→e7f3→b8e2→a4f9→f8a3→d2e6`，
  唯一 head = **`d2e6a8f4b1c7`**。
- 生产库只读核实（`mode=ro`）：`alembic_version = f8a3b9c2d1e4`，**落后 head 一个迁移**，
  如实记录、**未升级**。

**证据 / 测试**
- `tests/test_alembic_chain.py`：5 passed——revision 图自洽（无悬空父/无分叉）、单 head、
  每迁移有 upgrade+downgrade、临时库 upgrade→downgrade base→upgrade 往返、
  生产库版本与文档一致（落后须已在文档标"落后"）。
- `alembic heads` 实跑：`d2e6a8f4b1c7 (head)`。

**仍待用户定**
- 是否批准纪律文本作为 e1b 前置；生产库升级窗口（须先备份）。

**提交**：`fe62471`

---

## 5. MCF_T1_0021 — D14

**做了什么**
- 核实现状：`T1/train`，图像 LPS（axcodes `L,P,S`）、标签 RAS（`R,A,S`），
  `max|affine diff|=2.1875`；**未进推理**——`crosspan_gate/manifest.json` 66 条全 `ok`、
  零 MCF 条目。
- 排除注明方案落到 `docs/M7-MCF-T1-0021-EXCLUSION.md`（独立记录文件，不改 manifest 计数口径）；
  排除记录落 `eval/crosspan_exclusions.json`。

**证据 / 测试**
- `tests/test_crosspan_exclusions.py`：3 passed——记录完整性、manifest 仍 66 条且无 MCF、
  本机 affine LPS vs RAS 复证。
- **未改 manifest、未改 66 条计数口径、未改 `mri_sequence_sensitive` 断言。**

**仍待用户定**
- 是否采纳独立排除记录文件方案；标签是否向上游核对/修（另立 MRI 几何切片）。

**提交**：`d64822d`

---

## 6. CrossPan 预期值 — §4#6

**做了什么**
- 原 `n1-scripts/verify_downloads.py`（不在本仓、无 git）CrossPan 期望写死数据字节
  `9680039322`，把根目录 2 个非数据文件（`.gitattributes` 2461 + `README` 33）算进了数据字节，
  实际数据 `9680036828` → 预期值失配。
- 在本仓新增 `scripts/verify_walkthrough_downloads.py`：从下载清单（tree 快照）**派生**
  计数 + 每条文件尺寸 + 数据字节合计 + 清单聚合 sha256，不再手填单一常数。
  实际：1336 例（T1 463 / T2 737 / OOP 136，各 images+labels）、2672 文件、9680036828 字节。
- 未改 n1-scripts 原件（不在本仓、无 git）；以本仓脚本为准替代。

**证据 / 测试**
- 实跑 `PASS ... n_files=2672 data_bytes=9680036828 manifest_sha256=39945a53…`，exit 0。
- `tests/test_verify_walkthrough_downloads.py`：4 passed——计数/hash 属性（确定性、内容敏感）、
  与既有 `2672`/`9680036828` 口径一致不漂移、真实入口 PASS。

**仍待用户定**
- 是否也用本仓脚本替换/收敛 n1-scripts 原件（跨仓动作，本轮未做）。

**提交**：`f8dd1bc`

---

## 8. gate_decision 端到端接线测试 — §4#8

**做了什么**
- 新增合成数据一条端到端（无 GPU）：教师基线 MaskVersion v1 → `/review/{sid}/submit-nni`
  产出 nninteractive_guided v2（基线版本解析为 1）→ `qc_series` 落 qc_scoring trace →
  `generate_review_tasks` 落 gate_decision trace → 决策端点补填 human_outcome。

**证据 / 测试**
- `tests/test_gate_decision_e2e.py`：1 passed。断言两阶段 trace 同 mask/教师
  （`totalsegmentator:total_mr`）/模态一致、基线 mask 指向 v1、tier 合法、
  human_outcome 可经 trace 查询。

**仍待用户定**
- 无（测试项，属 §3.3 第 3 条"评估通过/启用"两步拆分的前置；拆分本身仍待用户）。

**提交**：`27b39c4`

---

## 9. Hypothesis 属性测试 — §4#9

**做了什么**
- 核对：四项要求中 **三项已在 `32dc32b` 存在**（`case_ids_hash` 确定性、unknown 不补值、
  权重 ∈ [0,1]、calib ∩ gate = ∅）；缺的是"**manifest 哈希**确定性"（build_manifest 输出，
  非仅 `case_ids_hash`）。
- 补 `test_manifest_hash_deterministic_property`：任意 agreement 取值，同输入两次 build
  哈希相同、改动即变、权重 ∈ [0,1] ∪ "unknown"。

**证据 / 测试**
- `tests/test_e1a_weighting.py`：26 passed（0F/0E/0S，JUnit）。

**仍待用户定**
- 无。

**提交**：`c7c9701`（最小 52 行追加）

---

## 影响面合并回归

`tests/{test_alembic_chain, test_crosspan_exclusions, test_gate_decision_e2e,
test_oblique_series_quarantine, test_verify_walkthrough_downloads, test_e1a_weighting,
test_m6f_trace, test_db, test_mri_gate_calib, test_mri_sequence_sensitive,
test_mri_baseline_n1_7, test_v3_diff_trigger_guards, test_geometry_check, test_m5e}`：
**153 passed, 1 skipped**（skip = `test_real_holdout_trace_back_30_cases`，真实产物缺失，
既有 skip 非本轮失败；exit 0）。

纪律遵守：未动生产库（只读）、未注册权重、实验模型隔离未变、W 默认未改、
未改冻结配置与既有评估产物、未推/合/PR。长测试前台 + 长时限跑，计数以 exit code + JUnit 为准。

## 本轮如实说明（坑）

- 多个既有测试文件（含 `tests/test_e1a_weighting.py`）在本轮起点 HEAD 即
  `ruff format --check` 不通过（既有基线）。对整文件跑 `ruff format` 会把无关格式改动
  带进 diff——本轮对 `test_e1a_weighting.py` 发现后**回退并只追加新测试**（52 行），
  其余新文件均已 format。
- `eval/.gitignore` 默认忽略 `eval/*`，本轮为两份新记录（隔离 / 排除）显式加 whitelist。

```findings
- 第1项倾斜 series：12 个全为 CHAOS MRI，本轮 CT train/calib/gate/扩容 218 例零 CHAOS，确认不受影响；隔离记录 eval/oblique_series_quarantine.json 在位；修复只出方案 docs/M7-OBLIQUE-SERIES-SLICE-PLAN.md，未实施。待用户定：是否修复、是否把 6 个倾斜 T1DUAL 从 MR calib 物理剔除。
- 第2项 0.60 线：docs/M7-MR-CALIBRATION-TIER-PROPOSAL.md 给出独立 MR 校准分档流程（calib 定档、gate 只观察），未改任何生效阈值；MR calib 未跑，档位阈值为占位。待用户定：是否分档/档数/分位规则/calib 何时跑。
- 第4项 alembic：docs/M7-ALEMBIC-MINIMAL-DISCIPLINE.md 三条纪律 + tests/test_alembic_chain.py（5 passed）；head=d2e6a8f4b1c7，生产库只读核实=f8a3b9c2d1e4（落后一个），未升级。待用户定：纪律批准、生产库升级窗口。
- 第5项 MCF_T1_0021：图像 LPS/标签 RAS（max|diff|=2.1875），未进 66 条推理；eval/crosspan_exclusions.json + docs/M7-MCF-T1-0021-EXCLUSION.md + tests/test_crosspan_exclusions.py（3 passed），manifest 计数口径未改。待用户定：是否采纳独立记录方案、是否上游核对标签。
- 第6项 CrossPan 预期值：现仓脚本 scripts/verify_walkthrough_downloads.py 从清单派生（1336 例/2672 文件/9680036828 字节/聚合 sha256），实跑 PASS；tests/test_verify_walkthrough_downloads.py（4 passed）。原 n1-scripts/verify_downloads.py 的 9680039322 失配已定位为非数据文件计入。待用户定：是否跨仓替换原件。
- 第8项 gate_decision 端到端：tests/test_gate_decision_e2e.py（1 passed）合成数据跑通 nni→QC→gate_decision→可查询→human_outcome 补填。
- 第9项 Hypothesis：缺口=manifest 哈希确定性，已在 test_e1a_weighting.py 补（52 行），e1a 26 passed；其余三条 32dc32b 已有。
- 回归：影响面 153 passed / 1 skipped（真实产物缺失，既有 skip，exit 0）。7 项本地提交 200c506/ac1c518/fe62471/d64822d/f8dd1bc/27b39c4/c7c9701，未推；未动生产库/权重/冻结配置/评估产物。
- 风险：既有测试文件 ruff format 基线未过（本轮前即如此），后续整文件 format 会混入无关 diff；新文件均已 format。
```
