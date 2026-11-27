# MR 影子走查落库检查清单（MR Shadow Walkthrough Checklist）

定位：走查当天逐项打勾用。CT 版（`feat/m7-shadow-walkthrough-prep` 分支
`docs/shadow-walkthrough-checklist.md`）的 MR 版；统一只读打开方式与其一致
（worktree 根 `bodydonor.db` 副本，`mode=ro` URI，**绝不写生产库
`~/data/BodyDonor/bodydonor.db`**）。医生人选与走查时间待用户定（不阻塞）。

## C1. human_outcome 补填——决策回流后核对

补填点与 CT 版一致（决策回流端点 `POST /qc/review-tasks/{review_task_id}/decision`
内，按 review_task_id + pipeline_stage='gate_decision' 查全部行补填，幂等不覆盖；
qc_scoring 行恒 null）。

走查后核对 SQL：

```sql
SELECT t.case_id, t.series_id, t.pipeline_stage, t.review_task_id, t.modality,
       json_extract(t.human_outcome, '$.decision') AS decision,
       json_extract(t.human_outcome, '$.decided_at') AS decided_at
FROM decision_traces t WHERE t.modality='MR' ORDER BY t.case_id, t.pipeline_stage;
```

判定（打勾条件）：

- [ ] 每例 `modality='MR'` 全 trace 断言过（N1-4 先例）。
- [ ] 每例 `gate_decision` 行 decision 与医生判定一致（accepted/corrected/
      rejected）；auto 档例外记「不适用」，非不通过。
- [ ] 每例 `qc_scoring` 行 human_outcome 为 null（恒 null，非遗漏）。
- [ ] `decided_at` 落在会话索引 `recording_start`/`recording_end` 窗口内（UTC）。
- [ ] 决策回流后 `config/qc_thresholds.yaml` 的 `calibrated_on` 计数 +1/例；
      核对后 `git checkout -- config/qc_thresholds.yaml` 还原（防误提交）。

## C2. 日志无 ERROR

走查启动命令重定向到 `~/data/BodyDonor/tmp/mri-walkthrough-uvicorn.log`：

```bash
grep -cE "ERROR|Traceback|Exception" ~/data/BodyDonor/tmp/mri-walkthrough-uvicorn.log
```

- [ ] 输出 0（无 ERROR/Traceback/Exception）。
- [ ] 预期错误逐条写明：409（GPU 忙——四例必须串行）、试用限制超限
      （月度 20 例上限，改 run_total 直调路径并记录）、422（模态缺失——
      `--modality MR` 必填）。

## C3. MaskVersion ↔ ReviewTask 对应关系

关联键与 CT 版一致（`review_tasks.qc_report_id` → `qc_reports.mask_version_id`
→ `mask_versions.mask_version_id`）。MR 专项断言：

```sql
SELECT mv.created_by, mv.source, mv.mask_version_id
FROM mask_versions mv WHERE mv.created_at >= '<走查日期>';
```

- [ ] MR 例 MaskVersion `created_by='totalsegmentator-total_mr'`、
      `source='teacher'`（N1-4 先例）。
- [ ] 每例 mask.nii.gz + labels.json 落盘（50 类）。
- [ ] labels.json 50 条 index→totalseg_class；mask.nii.gz 为 uint8 索引图
      （1..N 投影，勿按类名直接索引）。

## C4. MR 专项核对（本清单新增）

- [ ] 每例 DecisionTrace `modality='MR'`（缺模态 fail-closed 语义，
      S3P2 R1a）。
- [ ] QC HU 规则 skipped 留记录：`rule_scores['hu_distribution'] ==
      {"skipped": "modality unsupported"}`（N1-4 实测口径）。
- [ ] 四例 case 文件 sha256 与走查记录一致（amos_0575 参照
      `7a86ff92f4c30a2ce7b9456e2855d95787dd76b917914a140e9920588ecbb8b6`）。
- [ ] 门禁对照参照 `eval/mri_consistency_baseline.json`（amos_0575 期望
      0.8404、amos_0553 期望 0.6175、amos_0507 期望 0.7786——走查当天如跑
      Dice 对照则核对；不跑则记录来源）。
- [ ] CHAOS 例（chaos_10_T1DUAL）预期四器官可用但低于 AMOS（N1-F2 修复后
      T1DUAL mean ≈0.72 量级，chaos_summary.json；旧 ≈0.002 已作废——转换
      几何 bug 已修）——走查记录里如实写「泛化层例，非模型缺陷」。
