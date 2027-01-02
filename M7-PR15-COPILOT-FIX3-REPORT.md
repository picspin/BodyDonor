# PR #15 Copilot 再审分诊②档 Fix3 终报（3 批次，7 条）

分支 `feat/m7-slice2-mr-geometry`，起点 d8ab8e2，**新 head `3af79cd`**，3 个本地提交，**未 push / merge / approve / 评论 / resolve**。
红证据：新测试拷到 d8ab8e2 临时 worktree（`/tmp/wt-d8ab8e2`，主 .venv，PYTHONPATH 指向临时 worktree src）跑，完整失败名单在 `b*-red.txt`，原始输出在 `b*-red-full.log`。临时 worktree 已移除。

| 批次 | 提交 | 条目 |
|---|---|---|
| A 路径守卫 | 01042a0 | N2 N3 N4 |
| B 准入/计分 fail-closed | af7a79a | N1 N6 N7 + 相邻 Fix2 Minor 3 项 |
| C 审计注记 | 3af79cd | N8 |

## 批次 A：共享冻结守卫（N2/N3/N4）

**共享设计**：新增 `src/bodydonor/frozen_paths.py`，只依赖标准库。
- `FROZEN_SUBPATHS` 是唯一的冻结名单：`mri_gate`、`chaos_nii`、`chaos_nii_v2/v2_mr_geometry`。
- `frozen_roots(n1)`、`frozen_hit(path)`、`assert_not_frozen(path, what=)` 用于判定：先 resolve（跟随已存在的符号链接，不存在的叶子按字面拼接），再检查是否等于冻结根或位于其内。
- CLI：`python frozen_paths.py [--n1 DIR] PATH...`，任一路径命中就 exit 2。

**各入口接线**：
- **N2** `rebuild_chaos_mr_geometry.py`：在任何 mkdir、暂存、发布之前，先校验 `--out-root` 和发布目录 `out_root/v2_mr_geometry`。冻结根本身、子目录、嵌套路径、指向冻结树的 out-root 符号链接都会被拒绝，且零写入（测试断言目录项集合不变，没有暂存残留）。合法新 out-root 会被放行。
- **N3** `rerun_chaos_gate_f2.py` 和 `run_chaos_gate.sh`：守卫名单改为共享名单（Python 入口再额外保留本脚本的 `MRI_GATE_ARCHIVE`/`CHAOS_DIR` 常量），补上了之前漏掉的 `v2_mr_geometry`。
- **N4**：三个入口都对具体写入或删除目标做解析后校验，且都在写盘之前：
  - calib：`results.json`、`cases.jsonl`、`ts_out` 在 mkdir 前校验；`ts_out/<cid>` 在清理旧预测和重推前校验。
  - rerun_f2：root、`run_data`、`ts_out_f2`、results、summary、cases_jsonl 在写盘前校验；`ts_out_f2/<cid>` 在 mkdir 前校验。
  - shell：在 heredoc 之前，用 CLI 一次性校验 OUT、`run_data`、`chaos.db`、`storage`、`chaos_gate_results.json`。
  - 预置符号链接指向冻结树时拒绝，零删除、零写入（测试用 sha 树比对加目录项比对）。
  - mri_gate 历史预测的只读复用没有受影响：复用分支不经过 `_check_target`。测试 `test_n4_calib_mri_gate_readonly_reuse_kept` 实跑 amos_calib 复用 `mri_gate/ts_out`，确认得分正常、归档逐字节不变。

**防漂移**：
- Python 入口直接 import 共享模块；rerun_f2 的 sys.path 指向 total-mr worktree，所以按文件路径加载本仓的 `frozen_paths.py`。
- shell 入口用 `python3` 调 CLI，不再在 shell 里自带名单。
- `test_shared_module_single_source_list` 把名单钉死；shell 侧的 v2 测试和内层符号链接测试经 CLI 走同一份判定。

**红→绿**：25 failed / 4 passed（通过的 4 条是合法路径放行和只读复用，旧代码本来就该通过）→ 修复后新测试加 5 个相关旧文件 67 passed。

## 批次 B（N1/N6/N7）

- **N1** build：CHAOS 记录的 `n_slices` 必须与 convert_report 已验收的 `n_slices` 一致。不一致或 convert 缺该字段时排除，原因写明"与 convert_report 已验收层数不一致"。冻结名单和观察集用同一口径；AMOS 走 not_applicable，不受影响。
  - 场景：一致 → scored；35/40/29 不一致 → excluded；convert 缺字段 → excluded；AMOS → scored；观察集不一致 → excluded。
  - 既有 fixture 调整：`test_slice2_calib_report._entry` 增加 n 参数，让 convert 层数与记录一致（26/31）。原断言不变。
- **N6** `_score_teacher_dir` 第五参改传原图 `ref`，并增加 GT vs 原图的 `assert_affine_match`（原来只做了 shape 比对）。
  - 走 `_run_group(\"amos_calib\")` 的真实调用路径测试：GT/预测同网格但原图平移 5mm → error，rc=1，记录和 jsonl 都没有 mean（不进缓存）；shape 错配同样拒绝；合格网格 mean=1.0。
  - **当前 AMOS 30 例实测**（`n6-amos30-real.txt`）：用新代码和正式 ts_dir 重新计分，identical=30、diff=0、err=0，GT-vs-ref affine 最大差 1.259e-05，小于容差 1e-4。
- **N7** writeback：ref 或任一预测的 affine 含 NaN/Inf 时，errors 写"affine 含非有限值"，ok=false，rc≠0；非有限的 mask 不进入偏差累计。
  - NaN、+Inf、-Inf × ref/pred 共 6 个场景全部拒绝；有限 affine 路径输出不变。

**红→绿**：18 failed / 5 passed → 相关文件 108 passed。

## 批次 C（N8）

- 删掉注记中硬编码的 90/20/14 和日期。计数改为按本次输入动态生成，并新增结构化字段 `gt_fingerprint_counts`。
- 测试覆盖：换输入、mismatch 重跑、缺 gt_sha256 三种情况，注记与实际计数一致。红 2 failed → 绿。
  - 红跑之后修正过一处测试自身的期望值（results_total 3→7），该断言位于硬编码断言之后，不影响红判定。
- **预期的文本变化**。正式输入下新注记为：结果带 gt_sha256 90/90、冻结名单 CHAOS matched 20/20、**观察集 matched 20/20**。
  - 旧注记写"观察 14 例"，只数了 observed；观察集实际 20 条，其中 6 条按层数或几何排除，但它们的指纹都是 matched。新计数属实。

## 46 例数字不变（`formal-verify.txt`）

临时目录里放正式 results 的拷贝，`ts_out` 用符号链接指向正式目录，再用 head 代码重跑 build 和 supplement：
- valid **46**，hash **`1a8f0bf68bdf12d8`**，valid_calib_ids 逐项一致；46 例 mean/per_class 差异为 0；cases 和 observation_cases 全字段一致。
- descriptive.md 只有第 3 行"输入目录"路径不同，三组统计行一致：AMOS **0.7389**、T1DUAL **0.8294**、T2SPIR **0.8932**。
- supplement 只有 `meta.inputs` 路径不同，其余顶层键逐字段一致。
- version_record 只有 N8 的两个键变化。
- 正式 slice2_eval 目录本轮零写入，mtime 仍是 Fix2 刷新的 2027-01-02 17:52；没有重推正式预测，也没有改写冻结树。

## 全量 pytest（`full3b.xml` / `full3b.log` / `full3b-compare.txt`）

- 运行方式：主 `.venv`，PYTHONPATH 指向本 worktree 的 src，nohup 跑满不截断。
- 第一次启动被会话后台时限打断，同时一个 pkill 误杀了自身 shell，日志留在 `full3-aborted.log`、不计入结果。随后重跑了完整一遍。
- 结果：**1472 = 1450 passed + 13 failed + 9 skipped + 0 error**。
- 与 pr15copilot2/full.xml（1418 = 1396 + 13F + 9S）逐条比对：**新增失败 0、消失失败 0，13 条失败同集合**，也没有消失的测试。
- **新测试 54 条全部通过**：frozen_paths 29 条，admission 25 条。
- 真实数据断言：N6 的 30 例实测和正式数字核对都是本地脚本，证据在本目录，不进 CI。新增的 pytest 测试全部是合成数据，不依赖本地产物。

## ruff

10 个改动的 .py 文件 `ruff check` 和 `ruff format --check` 全绿；`run_chaos_gate.sh` 过了 `bash -n`。

## Fix2 独立复核 Minor 5 项

1. **NaN mean：已清**（af7a79a）。build 对 scored 和观察集都要求 mean 是有限数值；supplement 的 `eligible_amos_ids` 同样要求。测试：`test_minor_nan_mean_not_scored` 和 `test_minor_amos_empty_record_not_eligible[rec3]`，先红后绿。
2. **pair_cases 聚合死条件 / 空记录放行：已清**（af7a79a）。
   - 原条件 `case not in ok.get(case, {})` 恒为真，导致两个序列都不合格时后处理的 T2 原因覆盖 T1。改为 `case not in excluded`，T1DUAL 的原因优先保留。
   - AMOS 的 None / {} / 无 mean 记录不再放行。
   - 测试：`test_minor_pair_cases_t1_reason_kept`、`test_minor_amos_empty_record_not_eligible` 共 4 个场景，先红后绿。
3. **重复资格实现（build 的 pair_eligible/fingerprint_status 与 chaos_record_eligibility 并存）：未清，留 backlog**。统一需要重构 build 的 per_case 链，超出本轮改动面。N1 的层数核对目前只在 build 一侧；supplement 的 pair_cases 仍以 MIN_SLICES 门禁为准。
4. **历史红证据记录不完整**：按要求只记录、不改。本轮的红证据完整列出了失败名和计数。
5. **quarantine 旧状态语义**：按要求只记录、不改（同 Fix2 遗留 #4）。

## ③档未做

N5、N9、N10 不修、不扩围；C20 教师身份入缓存键（Slice 3B 前置门）本轮未碰。

## diff 触发清单 / 新教训

- 没有新增 lint 规则。写盘入口的守卫名单已由共享模块收口；新写盘入口应 import `bodydonor.frozen_paths`，这由单一来源测试约束。
- 两条执行坑（环境性，不成规则）：
  - 全量 pytest 必须用 nohup/setsid 脱离会话，后台任务 10 分钟时限会杀掉它；
  - `pkill -f` 的模式会匹配到当前命令行自身（同 `pgrep -f` 自杀坑）。

## 遗留待裁决

1. 接上面 Minor 3：build 与 supplement 的资格实现未统一。N1 层数核对是否要下沉到 `chaos_record_eligibility`，由 supplement 配对共用。
2. 沿用 Fix2 遗留 1–4：指纹文件补写、slice2 source.json 与蒸馏约定、convert_report 字段名兼容、quarantine 部分失败语义。
