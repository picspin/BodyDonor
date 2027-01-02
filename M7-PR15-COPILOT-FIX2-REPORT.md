# PR #15 Copilot 分诊②档 Fix2 终报（3 批次，7 条）

分支 `feat/m7-slice2-mr-geometry`，起点 087130e，**本地提交未 push**（无 push/merge/approve/PR 评论）。
红测试证据：新测试拷到 087130e 临时 worktree（`/tmp/wt-087130e`，主 .venv，PYTHONPATH=worktree src）跑，摘要落本目录 `b*-red.txt`。

| 批次 | 提交 | Copilot 编号 |
|---|---|---|
| 批次 1 build 准入 fail-closed | c3e5934 | [45] [46] [47] |
| 批次 1 supplement 统一资格 | 5dd0451 | [53] |
| 批次 1 quarantine 入口核验 | 92a7076 | [54] |
| 批次 2 计分/附报 shape 守卫 | 871b966 | [50] + C9 |
| 批次 3 out-dir 守卫 | 8cc169a | [51] |
| lint 收口 | cefba97 | — |

## 第 0 步：刷新正式结果（[45] 前置，先于一切代码改动）

顺序按红线执行：**先刷新、后改代码**。

1. **备份**：`formal-backup/`（90 例 jsonl/results + valid_calib + descriptive + supplement），哈希见 `formal-backup/SHA256SUMS.txt`（如 `amos_calib_results.json` = `7f2aff3d…829fa17`）。备份时 90 例记录均无 gt_sha256/ts_dir、无 error。
2. **重算不动正式目录的排练**（/tmp/pr15fix2-refresh-rehearsal，ts_out 符号链接）：三个 group 用 head 代码重跑全部 `run=0 reused=0 missing=0 err=0` → **0 重推**；mean/per_class 与正式**逐位一致**；重算后记录 90/90 带 gt_sha256 与 ts_dir。build/supplement 排练产物与正式逐字段一致。
3. **正式刷新**（当前 head 087130e 代码、正式 out-dir）：
   - amos_calib / chaos_new / chaos_old 三组全部 `run=0 reused=0 missing=0 err=0`——**0 重推、0 错误**；
   - 90 例 mean/per_class 与备份**逐位一致（digit-diffs=0）**；记录全部新带 `gt_sha256`（90/90）与 `ts_dir`（90/90）；
   - build：**valid=46（AMOS 30 + CHAOS T1DUAL 16）、valid_calib_hash `1a8f0bf68bdf12d8` 不变**；50 例 mean_dice 逐位一致；descriptive.md 三组统计行逐字段一致（AMOS 0.7389 / T1DUAL 0.8294 / T2SPIR 0.8932）；
   - **34 例 gt_unrecorded → matched**：冻结名单 CHAOS 20 例 + 观察 14 例全部 `matched`，`gt_fingerprint_unrecorded` 为空列表；观察集 14 observed / 6 excluded 不变；
   - supplement 重跑：paired/short_series/uterus/definitions 逐字段相等；dual_track 仅含上一轮批次 4 已注明的 `pred_missing`/`prediction_missing_n` 新增字段，剥离后逐字段相等。

## 批次 1：准入/证据 fail-closed 一致性

### [45] gt_unrecorded 准入路径退役（c3e5934）

- `build_slice2_calib_report.fingerprint_status`：input_sha256/gt_sha256 **缺失或任一与 convert_report 不一致一律 mismatch 排除**；盘上 label 实测哈希"救不回"的存量口径删除（红测试先行断言）。
- `version_record.gt_fingerprint_unrecorded` 字段移除；`gt_fingerprint_note` 改写：fail-closed 口径 + 正式结果 2027-01-02 刷新后 90 例全部带 gt_sha256。
- 观察集同口径：无 gt_sha256 不进 observed。
- 红→绿：`test_legacy_result_without_gt_sha_checked_against_disk`（重写）+ `test_observation_without_gt_sha_excluded` 旧代码红、新代码绿。

### [46] 有效分数与可核验层数齐备才 scored/observed（c3e5934）

- 评分资格链补两档：`n_slices is None` → excluded（"层数不可核验"）；记录无 mean → excluded（"有效分数缺失"）。
- 观察集：`n_slices is None` → excluded（原样放行）。
- 头条有效数与统计 n 一致性测试：valid 清单内每例必有 mean_dice。
- 红→绿：2 测试旧代码红（AMOS 仅 mean 记录仍 scored、观察缺 n_slices 仍 observed）、新代码绿。

### [47] 修复前后对照复用资格判定（c3e5934）

- §3 配对在"新旧都有 mean"之上增加 `pair_eligible`：几何（failed/missing）+ 指纹（mismatch）+ 无 error，判定与 per_case/observation 同源；不合格不进差值、**逐例列进新增附表**（病例+原因）。
- 合格短序列（<MIN_SLICES 但几何指纹合格）有意保留在本附报（§3 本身就是单独附报），行为不变。
- 红→绿：旧代码指纹不匹配/几何失败例仍进差值表（红）、新代码进附表不进差值（绿）。

### [53] supplement 配对/双轨统一资格（5dd0451）

- `chaos_mr_geometry.chaos_record_eligibility(cid, rec, geo)` 新增（build/supplement 共用）：结果记录存在且非 error + 几何通过（convert_report 逐 series 验收）+ input/gt 指纹齐全一致才 `eligible`；差分枚举 10 场景（valid/缺记录/error/缺 geo/几何失败/指纹三种/AMOS 两态）全数通过。
- `pair_cases(chaos_new, geo)`：不合格病例不进配对，逐对列进 `paired.eligibility_excluded`（patient+reason）；短序列属层数门禁、不计资格不合格（仍留 short_series 附报）。
- `eligible_amos_ids(amos_res)`：error 记录不进双轨统计，逐例列进 `amos_dual_track.eligibility_excluded`；双轨 cells 只含合格例。
- 红→绿：3 测试旧代码红（b53-red.txt）、新代码绿。
- 正式数据重跑：14 对 / 10 短序列 / 15 类逐字段不变，两处 eligibility_excluded 均为空（90 例全合格）。

### [54] quarantine 入口整目录核验（92a7076）

- `update_slice2_quarantine_status` 入口先跑 `resolve_chaos_nifti_dir(args.v2_dir)`：conversion_version + 冻结阈值 + 40 条 + 逐 series 验收 + image/label 文件在盘 + sha256 逐一核验；任一不符 `ChaosSourceError` → 报错退出、**零写入**（不产生 repaired/geometry_passed/inference_eligible=true）。
- 旧"单 series 失败仍写 failed 状态"行为按新指令改为零写入（原 C17 失败路径测试改为零写入断言）。
- 红→绿：3 测试旧代码红（b54-red.txt：版本不核/缺文件不核/哈希不符照写）、新代码绿。
- 真实 v2 目录实测：写路径幂等（重跑后 quarantine 文件逐字节不变）、`--check` = identical。

## 批次 2：计分 shape 守卫（[50] + C9）（871b966）

- **广播乘 Dice 实证**：(8,8,4) 全真预测 × (8,8,1) 全真 GT → g.sum()=64、广播交集 256 → Dice=**1.6**（即分诊报告的 1.6 场景），旧代码照写 mean 且被分数缓存复用。
- **[50]** `run_slice2_mr_calib._score_teacher_dir`：预测 shape 与参考 image 不一致 → ValueError（"拒绝计分，不静默广播"），先于 affine 校验；GT vs image shape 同核；CHAOS 分支统一显式 shape 断言（原 IndexError 无 shape 语义，error 消息现含 "shape"）。
- **C9** `slice2_pr15_supplement.amos_dual_track`：教师标志（pelvis landmarks）与预测文件读体素前核 shape（与 GT 一致）+ `assert_affine_match`，不符显式报错；pmask 读一次复用于体积与 Dice（原Dice 路径二次 load 也受同一守卫覆盖）。
- 差分枚举：4 种广播兼容/不兼容坏 shape（(8,8,1)/(8,1,4)/(1,8,8)/(9,9,4)）必拒；shape 一致合格路径 Dice 输出不变（门控隔离）。
- 红→绿：3 测试旧代码红（b2-red.txt）、新代码绿。

## 批次 3：输出目录守卫（[51]）（8cc169a）

- `_frozen_out_roots()`（N1_DATA 派生）= mri_gate/、chaos_nii/、chaos_nii_v2/v2_mr_geometry/；`_check_out_dir(out)` 在 `_run_group` 一切写盘（含 mkdir）前解析：等于守卫树或其子目录 → SystemExit。
- 端到端红→绿：out-dir 在冻结树内 → 报错且守卫树 rglob 零变化、零写入（b3-red.txt：4 红）。
- 真实路径冒烟：三冻结树（含不存在子目录）拒绝、slice2_eval 放行。
- 与上一轮批次 3 legacy 双守卫同语义（等于或在树内即拒），判定逻辑各自内联（脚本独立、无共享模块可复用，两处测试分别覆盖）。

## 验证纪律落实

- **红→绿**：每条修复先写失败测试，红证据摘要在 `b1-red.txt`/`b53-red.txt`/`b54-red.txt`/`b2-red.txt`（含 b50）/`b3-red.txt`，全部在 087130e 临时 worktree 实跑。
- **属性/差分测试**：`chaos_record_eligibility` 10 场景枚举；shape 守卫 4 坏 shape 必拒 + 合格路径输出不变；本报告起草阶段另在真实环境复跑枚举全过（脚本即测试）。
- **正式结果不变性（最终 head）**：build + supplement 重跑——valid 46 / hash `1a8f0bf68bdf12d8` / valid_calib_ids 逐项一致 / 46 例 mean_dice 逐位一致 / **descriptive.md 与备份逐字节一致** / supplement 三部分逐字段一致（新增字段 `paired.eligibility_excluded`、`amos_dual_track.eligibility_excluded` 均为空列表，已注明）。
- **ruff**：10 个改动文件 `ruff check` 全绿、`ruff format --check` 全绿（另提交 cefba97 收口 F401/I001/E501/format）。

## 全量 pytest

- 主 checkout `.venv`、PYTHONPATH=本 worktree `src`，与上一轮同方式；JUnit=本目录 `full.xml`（权威；pytest 摘要行被缓冲吞掉，与上上轮同坑）、日志 `full.log`。
- 第一次带 `-x` 的全量在基线 13 失败之一 `test_e1c_prelaunch_check::test_all_checks_pass_on_real_environment` 处停下——该失败与 main 同集合、非本分支引入；随即重启去掉 `-x` 完整跑完（~20 min）。
- 结果：**1418 total = 1396 passed + 13 failed + 9 skipped + 0 errors**。
- 与上一轮基线 `~/work/bodydonor-plans/pr15copilot/full.xml`（1398 = 1376 passed + 13F + 9S）**逐条比对：新增失败 0、消失失败 0，13 失败集合与基线完全一致（即 main 同集合）**。
- 测试总数 +20 全部为本轮新增（report +5 / supplement +4 / quarantine +4 / fingerprint +3 / outdir_guard +4）。
- 真实数据断言的 `local_artifacts` 测试在本机真实跑（非 CI skip），证据留本地（full.xml/full.log 与本报告各节数字）。

## 新 head

`cefba97`（087130e 之后 6 个提交：c3e5934 / 5dd0451 / 92a7076 / 871b966 / 8cc169a / cefba97；全部本地，未 push）

## 遗留待裁决

1. （沿上一轮 #2）指纹文件补写策略：回退信任成立时是否顺手写 `input_fingerprint.json`（本轮未动；现有 90 例走记录回退、指纹文件仍为 0）。
2. （沿上一轮 #3）slice2 逐例 source.json 与蒸馏读回约定（`teacher_out.parent`）不一致：仅当有人拿 slice2 目录做蒸馏时需处理。
3. （沿上一轮 #4）convert_report 字段名兼容读取仍在：统一新字段名需重跑 rebuild（原子发布会拒绝同版本异内容，需先人工处置）。
4. （本轮新）[54] 后 quarantine 的失败路径（geometry_status_after_rebuild=failed）仅在 resolve 拒绝时整目录退出、不再写 failed 行——若未来需要"部分失败仍落盘"语义，需另行设计（当前 fail-closed 优先）。
