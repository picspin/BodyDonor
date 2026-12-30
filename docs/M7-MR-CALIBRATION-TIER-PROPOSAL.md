# M7 §4#2 MR 独立校准分档提案（D11，未改任何阈值生效值）

> **已被替代（2026-12-31，切片 2 / B3）**：本文件的 p10/p25 等分方案（pass ≥ p10、
> watch ∈ [p10, p25) 区间重叠，且相对排名不保证绝对质量）**不再作为现行提案**。
> 现行规则见 `docs/M7-SLICE2-TIER-SELECTION-RULES.md`（只写选择规则与质量问题，
> 无数值、未启用）。本文件作为历史提案保留原文，不改写。

> 依据：M7-NEXT-PLAN §4#2 + D11（2026-12-05 用户已定方向）：
> - CT e1 calib 与 MR 的 0.60 线**分开处理**；
> - MR 0.60 线继续作开发观察线，用**独立的 MR 校准流程**提分档方案；
> - **不用 gate 调阈值**；仓库已有 MRI calib 清单不能直接充当 CT 权重校准集。
>
> 本文件只给方案与流程，**没有改动 `config/qc_thresholds.yaml`、任何 gate 阈值、
> 任何评估产物**。"是否分档、档数"仍留用户定。

## 1. 事实基线（已核实）

- 0.60 是**预先设定的观察线**（N1-PHASE1-REPORT:164，锚 TS 论文 rare-class
  Dice 0.74 减余量），**不是**看门禁最低值 0.6175 后反推的；calib 未跑，
  收紧动作从未发生（N1-PHASE2B-CORRECTION-REPORT / n1-fix-stageF5-report §3）。
- MR 现有产物：`eval/mri_gate.txt`（30 例核心门禁，AMOS22 MRI 20 Va + 10 Tr）、
  `eval/mri_calib.txt`（50 = AMOS Tr 剩余 30 + CHAOS T1DUAL 20）、
  `eval/mri_consistency_baseline.json`（30 例 mean 0.7616）。
- **MR calib 尚未跑**（无 calib 推理结果落盘）。因此本提案的档位阈值是
  **待定占位**，须由下面的独立流程产出后再填；**不得用 gate 30 例的任何
  分位数反推档位**（D11 明文禁止）。
- CHAOS calib 20 例中 6 个 T1DUAL 是倾斜 series（见
  `eval/oblique_series_quarantine.json`），在 calib 中应标排除/单列，见 §5。

## 2. 独立 MR 校准流程（提议）

目标：用**未参与开发**的 MR calib 数据，产出 case 级均值 Dice 的分档边界，
使 0.60 从"单条观察线"变成"有数据依据的分档"，且与 CT e1 calib 完全解耦。

1. **冻结 calib 输入**：`eval/mri_calib.txt` 50 例（30 AMOS Tr + 20 CHAOS T1DUAL，
   case_ids_hash=ee56d26cbfa484a9）。倾斜 6 例按 §5 处理；其余参与。
2. **推理口径**：与核心门禁同代码同规则（total_mr 教师 vs GT，对称 Dice，
   `dice_per_class`，逐类按类名对齐）。仅换数据集，不换评分代码。
3. **分位数**：在 calib 的 case 级均值 Dice 分布上算 p10/p25/p50/p75/p90，
   并单列**逐类**分位数（小器官边界类是结构性问题，均值掩盖，见 §4）。
4. **档位推导规则**（提议，机械可复算）：
   - **pass 下限** = calib 的 p10（约"最差 10% 之外"），向上取整到 0.01；
   - **watch 带** = [p10, p25)（贴阈值的"需人工看"带，不是硬拒）；
   - **fail 区** = < p10；
   - 逐类：n < 5 的类（如 urinary_bladder）**只报告不设 pass/fail**
     （与 PHASE1 §7「n 小的类不设硬门禁」同规则）。
   - 规则须写死进 `eval/` 下的可复算脚本（新增，输入 calib 结果 JSON，
     输出档位 + sha256），不手填数字。
5. **验收**：档位阈值只在 calib 上定；定完后在 gate 30 例上**只报告落在
   各档的分布**（作外部一致性观察），**不回头改阈值**（防用 gate 调参）。

## 3. 提案结构（占位；阈值待 calib 填）

> 下列所有数值是**机制示例**，不是本次生效值；未跑 calib 前一律不生效。

| 档位 | 判据（待 calib 定） | 语义 | 处置 |
|---|---|---|---|
| pass | case 均值 ≥ calib p10（示例占位 `[待定]`） | 通过 | 正常流转 |
| watch | calib p10 ≤ x < calib p25（示例占位） | 贴阈值 | 报告单列 / 人工抽检优先 |
| fail | case 均值 < calib p10（示例占位） | 不通过 | 拦截 / 需人工 |

- 档数（3 档 vs 2 档）**待用户定**；上表 3 档仅为默认提议。
- 现有 0.60 观察线**保持原样**直到 calib 流程产出并获用户批准；本提案不删不改它。

## 4. 为什么必须逐类看（不只 case 均值）

0.60 是 case 级均值口径；MR 门禁已暴露结构性弱项（仅作背景，不用于定档）：
adrenal_gland_right 0.520、duodenum 0.573、adrenal_gland_left 0.617、
gallbladder 0.651、urinary_bladder 0.367（n=2，统计弱）。这些弱类会被
case 均值 0.7616 掩盖。因此档位判定须同时给"case 均值档"与"逐类报告"，
逐类弱项不得因 case 过档而不报。

## 5. 倾斜 series 的处置（与 §4#1 联动）

- MR calib 的 6 个倾斜 T1DUAL（chaos_21/22/31/33/39_T1DUAL 等，见隔离记录）
  在 calib 流程中**标记排除并单列**，不参与档位分位数计算；理由：affine
  近似（残差 2.2–25.6 mm）会给 calib 引入几何噪声。
- 是否从 `eval/mri_calib.txt` 物理剔除这 6 例（会改冻结清单哈希）**留用户定**；
  本提案默认"记录标记、清单不动"，与 §4#1 记录口径一致。

## 6. 与 CT e1 calib 的隔离（D11 硬约束）

- 本流程**只读 MR 数据**（AMOS MRI + CHAOS），不读任何 CT calib / CT gate。
- CT e1 的权重校准用 `eval/e1a_calib_split.json`（AMOS22 CT 25 例），与 MR
  calib 完全独立；两者阈值/档位互不引用。
- 不得把 MR calib 清单当 CT 权重校准集（D11 明文）。

## 7. 未决（留用户定）

- 是否实施分档；档数（2/3 档）。
- 分位数规则（p10/p25 是否合适）与是否对逐类另设规则。
- 是否物理剔除 calib 中的 6 个倾斜 series。
- MR calib 何时跑（需 GPU；与 e1c 全训串行）。
