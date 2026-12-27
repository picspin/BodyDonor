# M7-CLEANUP-20261228 RUNLOG

- 起点 HEAD 6f030c3，分支 feat/m7-e1c-fulltrain-fix。计划依据 ~/work/bodydonor-plans/M7-NEXT-PLAN.md §4（已读 §4 表 + 决策 D10/D11/D14）。
- 已核实的基础事实：
  - 12 个倾斜 series = CHAOS MRI 40 个 series 中的 12 个（DICOM 几何快照重算，NIfTI affine vs DICOM IOP/IPP 角点残差 2.249–25.579 mm，与"N1-CODEX §3 的 2.2–25.8"一致）。
  - 本轮 CT train（Dataset501 35 例，AMOS/CT-Lite）、CT calib（AMOS22 CT 25 例）、CT gate（eval/holdout.txt 30 例）里零 CHAOS case → CT 三路不受影响。
  - CHAOS 只出现在 MR calib（eval/mri_calib.txt 20 个 T1DUAL，其中 6 个倾斜）与 CHAOS 泛化层跑分（40 series，5 个倾斜进 mean）；CHAOS 无隔离原因记录（chaos_summary gate_notes 只记层数<30 排除）→ 需新增记录。
  - alembic 单 head = d2e6a8f4b1c7；生产库只读到 f8a3b9c2d1e4（落后一个迁移，只读核实，未升级）。
  - CrossPan 实际 1336 例（463/737/136 ×2 文件），数据字节 9680036828（tree 9680039322 减 .gitattributes 2461 + README 33）；verify_downloads.py 期望值仍写 9680039322。
  - CrossPan manifest 66 例无 MCF*；MCF_T1_0021 在 T1/train 数据里但未进推理。
  - e1a 属性测试 3/4 已在 32dc32b（哈希确定性=case_ids_hash、unknown 不补值、权重∈[0,1]、calib∩gate=∅ 都在）；缺"manifest 哈希确定性"属性 → 补。

## 进度（全部落盘，本地提交未推）
- 200c506 cleanup#1 倾斜 series：eval/oblique_series_quarantine.json（12 条实测残差）+ docs/M7-OBLIQUE-SERIES-SLICE-PLAN.md + tests/test_oblique_series_quarantine.py（3 passed，含本机残差复证）
- ac1c518 cleanup#2 MR 分档提案：docs/M7-MR-CALIBRATION-TIER-PROPOSAL.md（文档 only，未改生效阈值）
- fe62471 cleanup#4 alembic 纪律：docs/M7-ALEMBIC-MINIMAL-DISCIPLINE.md + tests/test_alembic_chain.py（5 passed；head d2e6a8f4b1c7，生产库 f8a3b9c2d1e4 落后，只读）
- d64822d cleanup#5 MCF_T1_0021：eval/crosspan_exclusions.json + docs/M7-MCF-T1-0021-EXCLUSION.md + tests/test_crosspan_exclusions.py（3 passed；manifest 仍 66 条）
- f8dd1bc cleanup#6 CrossPan 预期值：scripts/verify_walkthrough_downloads.py + tests/test_verify_walkthrough_downloads.py（4 passed；实跑 PASS）
- 27b39c4 cleanup#8 gate_decision e2e：tests/test_gate_decision_e2e.py（1 passed）
- c7c9701 cleanup#9 Hypothesis：test_e1a_weighting.py 追加 manifest 哈希确定性属性（26 passed）
- 影响面合并回归：153 passed / 1 skipped（真实产物缺失 skip，非失败）
- 坑：本文件 HEAD 前 `tests/test_e1a_weighting.py` 与多个既有文件 ruff format 未通过（既有基线），对整文件跑 `ruff format` 会把无关格式改动带进 diff；发现后回退并只追加新测试（52 行）。
