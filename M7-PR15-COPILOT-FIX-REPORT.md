# PR #15 Copilot 分诊②档修复终报（6 批次，15 条）

分支 `feat/m7-slice2-mr-geometry`，起点 4f84535。只在本地提交：没有 push、merge、approve，也没有发 PR 评论。
红测试证据：把新测试拷到 4f84535 的临时 worktree 里跑，摘要落在 `~/work/bodydonor-plans/pr15copilot/b*-red.txt`。

| 批次 | 提交 | Copilot 编号 |
|---|---|---|
| 1 准入 fail-closed | 8d146f1 | C1 C2 C24 C26 C17 |
| 2 rebuild 原子发布 | d0c36e2 | C4 C18 |
| 3 legacy 只读 | e9d545c | C5 |
| 4 缺失预测不静默（supplement） | 13a1f01 | C10 C14 |
| 4/5/6 calib 缺类、缓存信任、provenance | 29d25b7 | C7 / C19 C21 C22 / C8 |
| 文档 ③档 | 5f8b283 | C20 |

## 批次 1 准入 fail-closed

- `chaos_mr_geometry.series_acceptance_failures(e)` 是共用的验收判定。一个 series 要通过，须满足：
  - `pixel_layer_check` 和 `gt_layer_check` 都是 True；
  - GT 覆盖全部层（见下面的字段名处理）；
  - `residual_after_mm` 和 `residual_reread_mm` 都小于 `FROZEN_RESIDUAL_THRESHOLD_MM`。

  这个判定由 `resolve_chaos_nifti_dir`、`build_slice2_calib_report`、`update_slice2_quarantine_status` 三处共用。
- `check_version_threshold(ver)`：version.json 里的 `residual_threshold_mm` 必须等于冻结常量，否则三处入口都拒绝（build 返回 exit 1 且不写 valid_calib）。
- build 里几何状态为 `missing`（convert_report 里没有该例）时，和 `failed` 一样排除出评分集和观察集。quarantine 脚本遇到缺条目同样记为 failed。
- 指纹准入：CHAOS 结果里的 `input_sha256` 必须等于 convert_report 的 `image_sha256`，`gt_sha256` 必须等于 `label_sha256`。不一致时标 `fingerprint.status=mismatch` 并排除。
  - **存量结果没有 gt_sha256 时的处理**：不静默放行。改用盘上 v2 label 的实测 sha256 去对 convert_report 的 `label_sha256`：
    - 一致：标 `gt_unrecorded`，照常计分，并逐例列进 `version_record.gt_fingerprint_unrecorded`；
    - 不一致或文件缺失：按 mismatch 排除。
  - 用现存结果跑：冻结名单里的 20 个 CHAOS T1DUAL 例（含 4 个层数不足被排除的）加 14 个观察例，共 34 例标 `gt_unrecorded`，结论不变。按新代码重新计分后（见批次 4），结果都带上了 gt_sha256，这 34 例全部变为 `matched`。
- **convert_report 字段名的处理**：选了“兼容读取”，没有重跑 rebuild。
  - 原因：盘上旧字段 `gt_names_subset_of_dcm` 是恒真值（上一轮已确认），不能当作 GT 覆盖的证据。
  - 因此 GT 覆盖一律按 `n_slices_with_gt == n_slices` 判定。如果有新字段 `gt_covers_all_layers`，它也必须为 True。
  - 盘上 40 个 series 全部满足 n_slices_with_gt == n_slices，真实 v2 仍能通过 `resolve_chaos_nifti_dir`。
  - 盘上 NIfTI、convert_report、version.json 都没有改动。
- 测试，旧代码上 22 个红，新代码全绿：
  - build：missing 排除、阈值被篡改时拒绝、6 种标志或残差失败、2 种指纹不一致、存量无 gt_sha 的情况；
  - resolve：阈值被篡改、6 种验收失败、旧字段名下按层数判定覆盖；
  - quarantine：阈值被篡改、标志或残差失败、缺条目。

## 批次 2 rebuild 原子发布

- 产物全部先写进 `<out-root>/.v2_mr_geometry.staging-*`。这个暂存目录和正式目录同父，在同一文件系统上。全部验收（包括写盘重读残差）都在暂存区完成。
- 全部通过后用 `rename` 把暂存目录发布为正式目录。任一项失败就 exit 1，正式目录零改动，暂存区在 `finally` 里清理。
- 同版本目录已存在时：
  - 所有文件逐字节一致：视为幂等，打印“幂等”，不改写（mtime 不变）；
  - 内容不同：打印“拒绝覆盖”，exit 1。
- 删除了 `_save_idempotent`，它原本会就地改写正式文件。
- 测试，旧代码 4 红、新代码绿：失败时不发布、失败时已有目录不动、同版本异内容拒绝、幂等重跑不改写。原有的 7 个合成测试仍通过。

## 批次 3 legacy 只读

- `scripts/rerun_chaos_gate_f2.py` 和 `scripts/run_chaos_gate.sh` 现在除了 `CHAOS_ALLOW_LEGACY=1`，还必须设 `CHAOS_LEGACY_OUT=<独立新目录>`。这个路径解析后只要落在 `mri_gate/` 或 `chaos_nii/` 树内，就直接拒绝。
- results、summary、jsonl、DB（run_data/chaos.db）、storage、ts_out_f2 全部写进新目录。归档只作输入，续跑用的 jsonl 也只读新目录里的那份。
- 没有 opt-in 时照旧拒绝。shell 入口原来的 `CHAOS_GATE_OUT` 写法已去掉，结果固定写到 `$CHAOS_LEGACY_OUT/chaos_gate_results.json`。
- 测试全部在 tmp 目录里用 mock 推理跑，没碰真实归档：opt-in 后归档和 legacy 树的哈希不变、三种归档内子路径被拒、OUT 必填、无 opt-in 拒绝、shell 入口用 HOME=tmp 验证。旧代码上 1 个 FAILED、6 个 ERROR（旧脚本没有归档守卫对象）。

## 批次 4 缺失预测不静默

- `run_slice2_mr_calib._assert_pred_complete`：计分前要求 total_mr 50 类的文件都在，类表来自 `ontology.load_total_mr_classes`。
  - AMOS 分支由 `_score_teacher_dir` 调用；
  - CHAOS 分支在四器官投影之前调用，并去掉了原来的 `if not f.exists(): continue`。
  - 缺文件时该例记 error，不写 mean，不会按空预测计分。真正的空预测是“文件在、体素为 0”，照常计分。
- `slice2_pr15_supplement.py`：
  - 教师有没有某个通道，按 total_mr 类表判断。某类文件缺失时记 `pred_missing=True`：不进 confirmed_absent 分母，不按 0 计 FP，不计 Dice。每类另给 `prediction_missing_n`。
  - `amos_pred_dirs` 按 calib 结果记录里的实际目录读取，优先级是 `ts_dir` > `inference.ts_dir`（mri_gate 复用）> 本地缺省。目录不存在就报错。实际用到的目录写进 `meta.inputs.amos_pred_dirs`。
- **用现存产物重算**（没有推理；`_infer` 被替换成抛异常的桩，全程没有触发）：
  - calib 三组共 90 例，重新计分后 mean 和 per_class 与现存结果**逐位一致**，max|Δmean| 为 0.0。
  - 基于重新计分结果跑 build：**有效 46 例（AMOS 30 + CHAOS T1DUAL 16），valid_calib_hash 为 1a8f0bf68bdf12d8，与修复前相同**。
  - 描述性统计：AMOS mean 0.7389，CHAOS T1DUAL 0.8294，T2SPIR（观察）0.8932，与现结论一致。用现存结果跑时 descriptive.md 只有“输入目录”一行不同。
  - supplement：paired、short_series、amos_dual_track 三部分（cells 和 classes 逐字段比较，不计新增字段）与现存 `pr15_supplement.json` 一致。450 个 cells 里 `pred_voxels` 没有 None，`pred_missing` 为 0，各类 `prediction_missing_n` 都是 0。30 个 AMOS 例的实际预测目录都在 `slice2_eval/ts_out/<cid>`。
  - 重算产物都在 tmp 目录（路径记在 `~/work/bodydonor-plans/pr15copilot/rescore_dir.txt`），**没有覆盖**盘上的 slice2_eval 结果文件。
- 测试，旧代码红：CHAOS 缺类报错、AMOS `_score_teacher_dir` 缺类报错、缺失预测不进分母（3 个 confirmed_absent 里缺 1 个时分母为 2，FP 率 0.5）、附报读取记录里的目录、复用目录可读。

## 批次 5 缓存回退信任

- `_pred_matches(ts_dir, img_sha, prev, local_dir)`：
  - 有指纹文件时只认指纹文件。
  - 没有指纹文件时，以下条件全部满足才回退信任：`ts_dir == local_dir`（本次的本地目录）；上次记录有 `mean` 且没有 `error`（失败记录不作完成证明）；记录的 `ts_dir` 与当前目录相同（存量记录没有这个字段，按本地目录处理）；`input_sha256` 一致。
  - 跨目录的情况（例如 mri_gate 历史目录）一律不靠记录背书，必须有指纹文件，否则回本地目录重推。
- 推理后先检查 50 类是否齐全，齐全才写 `input_fingerprint.json`，所以部分 mask 不会拿到指纹。
- 清旧 mask 时同时 `unlink` 旧的 `input_fingerprint.json`。
- 新记录会带上 `ts_dir` 字段。
- 测试，旧代码红：失败记录不背书且下次重推不复用部分 mask、跨目录不背书（两个方向都测）、mri_gate 复用目录没有指纹时不复用、推理失败后旧指纹已清除。

**现存目录和下次真实运行的范围：**
- 现存 slice2_eval 里的 `input_fingerprint.json` 一共 **0 个**。
- 现存 jsonl（90 行）**没有 error 记录**，每条都有 mean，也都没有 `gt_sha256` 和 `ts_dir` 字段。
- `_existing_worked()` 这次一例也没用上：calib 的 30 个 AMOS 例与 `mri_gate/gate_results.json` 没有交集，而且 90 例的 inference 里都没有 reused origin。
- 下次在正式 out-dir 上运行时：
  - **只重新计分、不重推：90 例全部。** 原因是记录里没有 `gt_sha256`，分数缓存会失效；但预测目录是本地目录、上次记录成功、input_sha256 一致，回退信任仍然成立。重新计分后的数字已经用上面的 tmp 重算验证过，逐位一致。
  - **会重推：0 例。** 前提是输入不变，并且预测目录仍然是完整的 50 类（现存 90 个目录已核对，都是 50 类）。
  - 要注意的是，回退信任成立后会复用预测、重新计分，但**不会补写指纹文件**，因为现有逻辑只在重推后写指纹，这一点我没有改。所以指纹文件数量还是 0，之后仍然走记录回退。要补指纹文件，得另外实现。

## 批次 6 provenance 真实化

- `write_teacher_source_json` 新增关键字参数 `task`、`created_by`、`path`，缺省值和原来一样，蒸馏路径和现有测试都不受影响。
- slice2 调用改成逐例写 `ts_out/<cid>/source.json`，内容是 `task="total_mr"`、`created_by="scripts/run_slice2_mr_calib.py"`，不再写共享的 `ts_out/source.json`。
  - 需要说明：`read_teacher_provenance` 读的是 `teacher_out.parent/source.json`，slice2 的逐例文件不在这个约定路径上。slice2 目录不是蒸馏输入，这里取“逐例文件”语义是为了不互相覆盖。以后如果有蒸馏要消费 slice2 目录，要先统一布局。
- **盘上写错的文件**：`~/data/BodyDonor/downloads/n1/slice2_eval/ts_out/source.json` 原内容是 task=total、case_id=amos_0600，created_by 是蒸馏脚本，sha256 为 `19a8052dbeab9c2144ea7c05d9d6a92fabe8cffe9b3a68914d6984a608d525b8`，171 字节，mtime 2026-12-31 08:50:53。
  - 处理方式：**先备份再删除**。备份在 `~/work/bodydonor-plans/pr15copilot/source_json_backup/ts_out_source.json`，哈希已核对一致。
  - 不“更正”的原因：这个文件挂在 30 例共享的父目录上，内容本来就只能对应一例，没有可以改成的真实值。逐例文件要等下次真实推理才会写出，这次不补写，因为不应伪造 run_output 证据。
  - 仓内没有任何代码或测试引用这个文件。
- 测试，旧代码红：task 和 created_by 写对、两例各写各的文件、共享文件不存在。

## 文档（③档）

- `docs/M7-SLICE2-PR15-DECISIONS.md` §6 记录了 C20：教师身份、权重、推理配置要进缓存键，这是 Slice 3B 换教师之前的前置门，本 PR 不实施。在补上之前，换教师必须用全新的 `--out-dir`。同样的说明也写进了脚本 docstring。

## 全量测试

- 运行方式：主 checkout 的 `.venv`，`PYTHONPATH` 指向本 worktree 的 `src`，前台执行（后台任务时限 2h）。exit 为 1，JUnit 在 `~/work/bodydonor-plans/pr15copilot/full.xml`，日志是同目录的 `full.log`。

| tests | passed | failed | skipped | errors | 耗时 |
|---|---|---|---|---|---|
| 1398 | 1376 | 13 | 9 | 0 | 1198 s |

- 和上一轮的基线 `~/work/bodydonor-plans/pr15fix/full.xml`（1354 个测试，13 failed，9 skipped）逐条比对失败集合：**新增 0，消失 0**。这 13 条就是 main 上已有的同一批失败，**本分支引入的失败为 0**。测试总数多出的 44 条都是本轮新加的测试。
- ruff：本轮改动的 14 个 .py 文件 `ruff check` 全绿，`ruff format --check` 显示已格式化。

## 仍待裁决

1. 现存结果的 `gt_sha256` 缺口：在正式 slice2_eval 上重新计分（不推理）刷新 jsonl 和 results 之后，34 例的 `gt_unrecorded` 会变成 `matched`。这次没有改写正式结果文件，要不要刷新由你决定。
2. 指纹文件的补写策略：回退信任成立时是否顺手写指纹文件（见批次 5 最后一点）。
3. slice2 的逐例 source.json 与蒸馏读回约定（`teacher_out.parent`）不一致：只在有人要拿 slice2 目录做蒸馏时才需要处理。
4. convert_report 字段名目前是兼容读取。如果要统一成新字段名，需要重跑 rebuild。新的原子发布遇到同版本、内容不同（report 字段名变了）会拒绝覆盖，因此得先人工处置旧目录，或者换版本号。
