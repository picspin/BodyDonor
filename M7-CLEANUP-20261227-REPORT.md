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

## 用户裁决（2026-12-28）

本轮按「清理与决策准备完成」结项。下一轮优先做 MR 几何修复和真实影子走查，完成独立 MR 校准后，再按具体用途引入新教师。目前最需要补的是数据空间正确性和人工使用闭环。七项决策落定如下。

### 1. 倾斜 series 要修，作为一个独立切片实施

倾斜采集本身可以正常处理，但目前已测出的 2.249–25.579 mm 几何残差需要解决，尤其已有病例参与 MR calib 和 CHAOS 历史评分。

修复应从源 DICOM 的 IOP、IPP、像素间距和切片顺序重建，验收覆盖逐层物理坐标及图像—GT 对齐。仅让 image 与 label 的 affine 相同还不够，过去已经出现过二者共同错误、相互校验通过的情况。

保留旧数据及结果，修复版记录新的输入哈希和转换版本。受影响病例重新推理、计分，既有层数门禁继续按原规则执行。

### 2. 六个倾斜 T1DUAL 暂时退出有效校准计算，保留原冻结名单

不直接删除这六个 ID。更合适的方式是：

- 历史冻结清单保留。
- 当前有效校准清单通过几何检查生成，六例记为几何待修，明确列出跳过原因。
- 修复通过后纳入新版本校准，记录新输入哈希和有效样本数。

这样不会因删除困难病例而悄悄改变数据分布。

还需要修正文档中的「CHAOS gate」称呼。冻结文件中，CHAOS T1DUAL 属于 calib，正式 MR gate 是 AMOS 30 例。用于定档的 CHAOS 病例，后续评分应作为校准或泛化附报解释。

### 3. 采用三档结构，先修几何，再跑 MR calib

三档对应的研究处置动作可以先定下来，例如需修正、需复核、进入研究候选。数值阈值应在运行前确定选择方法，依据校准结果填入。

不直接用分位数等分。相对排名不能保证绝对质量。AMOS 多器官均值和 CHAOS 四器官均值也不能混成一个分数后切档，应按可评器官、序列和来源报告，共同四器官用于跨数据集比较。

另外，0.60 是有 GT 的研究评估观察线。院内无 GT 病例的逐例分档，需要依靠可观测的 QC 信号及人工反馈。此次 calib 先产出报告和阈值提案，再决定生效动作。

### 4. 采纳 Alembic 最小纪律，近期安排一次独立维护窗口

三条纪律可以采用，但「迁移只增不改」应明确为已发布迁移文件不回写，后续 schema 变化新增 revision。文档中的「e1b 前置」也应更新为后续迁移的执行纪律。

本次落后的迁移新增 research_eval_runs 表。实现遇到已有表会直接返回，因此升级前除了核对 revision，还应核对实际表和索引结构。建议流程为：

生产库备份并验证可恢复 → 在真实库副本上演练相邻版本升级 → 低负载暂停写入窗口升级 → 核对旧数据、审计表和业务冒烟。

往返迁移测试放在临时库和副本。生产 revision 检查适合作为显式运维检查，普通 CI 应保持独立于生产库状态。

### 5. 采纳 MCF_T1_0021 独立排除记录，原因写「几何对齐待核实」

保留现有 66 条推理 manifest 的计数。

LPS/RAS 方向代码不同、affine 元素不同，尚不足以单独证明标签错误。应将两者连同体素数组正确重排到统一方向，比较物理视野和解剖位置，再决定是否需要修复或联系上游。排除记录保留源文件哈希、检查结果和恢复条件，后续可以审计恢复。

### 6. CrossPan 跨仓入口收敛到本仓脚本

本仓维护唯一实现，旧 n1-scripts/verify_downloads.py 归档后改成调用它的薄封装，保留原有调用入口。

还要明确聚合哈希覆盖的内容。路径与尺寸清单的哈希能证明清单身份，实际文件内容完整性则需要校验和支持。期望清单应来自独立、冻结的上游快照，避免从当前目录同时生成期望值和实测值。

### 7. nni 回填先在生产副本完成 dry-run，再安排独立写入步骤

回填清单应逐行给出目标记录、旧值、新值和证据。教师身份沿基线 MaskVersion 关系解析，无法证明的字段保留未知，人工结论继续等待真实反馈。

安排在同一维护期内、schema 升级验收后的独立步骤，分别记录备份和核对结果。验收重点是首次修改数量与 dry-run 一致，第二次执行修改数为零，既有人工结果及高可信来源记录得到保留。
