# M7 PR #15 审核修复终报（pr15-fix）

分支 `feat/m7-slice2-mr-geometry`，起点 6fa7f71，本轮 7 个修复提交（另加本终报 1 个），均在本地，**未 push、未 merge、未发 PR 评论**。
验证环境：主 checkout `~/work/BodyDonor/.venv` + `PYTHONPATH=<worktree>/src:<worktree>`。
红→绿方法：新测试先写好，把被修文件临时换回 `git show HEAD:<file>`（旧版）跑一遍看红，再换回新版看绿。

| 条目 | 提交 |
|---|---|
| M1 | e95649e |
| M2 | 840fc6d |
| Minor1 + Minor2 + Nit（rebuild 死代码） | b636121 |
| Minor1（测试侧）+ Minor3 + Minor4 | deb43af |
| Minor5 | d38c7f1 |
| Minor6 | 8bfc7e0 |
| Codex | 52ebbf4 |

## M1 `scripts/verify_slice2_mask_writeback.py` 退出码 fail-closed

- 四项几何最大偏差（affine/origin/direction/spacing）须 `< GEOM_TOL = 1e-6`，否则进 errors，exit 1。
- 层序：`layer_order_classes_checked` 须等于该例 GT 中实际出现的四类数且 > 0；native Dice 须**严格**大于翻转 Dice（相等判失败）。
- 每例 mask 数须为 `EXPECTED_MASKS = 50`；GT 四类任一类无预测文件报错（`missing_classes`）。
- 每例输出 `errors` / `ok`，summary 加 `failed_cases`，有失败例即 exit 1；无病例也是 exit 1。
- Nit：`_dice` 加注释，写明只在 pred 与 GT 均非空时调用，空-空返回 0.0 不代表一致。
- 测试 `tests/test_slice2_pr15_writeback.py::TestWritebackFailClosed`（合成数据）共 5 个：
  - 红（旧版）：错位 affine、mask 49 个、缺 spleen 三例都 exit 0，断言失败；`test_clean_synthetic_passes` 因读不到新字段也失败。
  - 绿（新版）：6 passed（含已有的真实 3 例测试）。
- 真实全量重跑 `verify_slice2_mask_writeback.py`（40 例 / 2000 mask）：四项偏差全 0.000e+00，shape/order True，**exit 0**。

## M2 `scripts/fix_chaos_nii_transpose.py` legacy 写入口守卫

- 选择：**同口径守卫**，不废弃。理由：脚本是 F1/F2 历史复现链的一环（`verify` 子命令仍有只读价值），守卫口径与 `rerun_chaos_gate_f2.py` / `run_chaos_gate.sh` 一致（`CHAOS_ALLOW_LEGACY=1`）。
- `fix()` 入口调 `_require_legacy_opt_in()`，没有这个环境变量就 `SystemExit`，报错里指向 v2 目录；`verify` 只读，不加守卫。
- 测试 `tests/test_fix_chaos_nii_legacy_guard.py`：把 `CHAOS_NII` monkeypatch 到临时目录，不触真实数据。
  - 红（旧版）：`test_fix_refused_without_env` 失败，旧版无 env 时照样改写。
  - 绿：2 passed（无 env 拒绝且文件字节不变；有 env 放行且临时文件被改为 LPS）。

## Minor1 冻结阈值单点

- `FROZEN_RESIDUAL_THRESHOLD_MM`（`src/bodydonor/chaos_mr_geometry.py`）是唯一定义。
- `scripts/rebuild_chaos_mr_geometry.py` 改为 `import ... as RESIDUAL_MAX_MM`，`CONVERSION_VERSION` 也改为从模块导入，不再本地重复定义。
- `tests/test_chaos_mr_geometry.py` 里的 `RESIDUAL_MAX_MM = FROZEN_RESIDUAL_THRESHOLD_MM`。
- 守卫测试 `test_threshold_single_source`：红（旧版）→ 绿。

## Minor2 rebuild `--audit-only` 与门控

- `--audit-only`：不 mkdir、不写 NIfTI、convert_report、version、audit，只打印结果；任一失败 exit 1。
- 数学残差 `r_math >= RESIDUAL_MAX_MM` 进 failures（原来只门控写盘重读残差）。
- GT 缺层：`gt_covers_all_layers = len(gt_names) == n`，缺层即失败。原先的 `gt_cov_ok` 第二个子句因 `_finish` 已保证 GT 是 DICOM 层的子集而恒真，已删除，报告字段从 `gt_names_subset_of_dcm` 改名为 `gt_covers_all_layers`；全仓没有其它读取方。
- 真实数据：v2 的 convert_report 显示 40 例每层都有 GT，新规则不误伤。
- 测试 `TestAuditOnlyAndGates`：
  - `test_audit_only_writes_nothing`：out_root 不存在。
  - `test_gt_missing_layer_fails`：合成数据中 T2SPIR 缺 1 层 GT。
  - `test_audit_only_math_residual_gated`：用 sitecustomize 把阈值压到 0，模拟超限。
  - 红（旧版）：全部失败 → 绿：全部通过。

## Minor3 `plan_series` 判定

- IOP：`max|iops - iop_ref| > IOP_TOL` 才拒，不再 `round(v/IOP_TOL)` 分桶。
- 重复层：层已按法向投影排序，相邻 IPP 欧氏距离 `<= DUP_IPP_TOL_MM = 1e-9` 才判重复，不再把 IPP round 到 3 位再 unique。真正的缺层、步进不规则仍由 `STEP_TOL_MM` 步进判定兜底。
- 新测试：
  - 跨桶边界（4.999e-6 vs 5.001e-6）不假拒：旧版红 → 绿。
  - 亚微米步进 0.0004 mm 不误判重复：旧版红 → 绿。
  - 真 IOP 不一致仍拒：新旧都绿。
  - 既有 `test_duplicate_slice_rejected`、`test_inconsistent_iop_rejected` 仍绿。

## Minor4 `resolve_chaos_nifti_dir` 加强

- 在原有 version.json 版本号检查之外，新增以下核验：
  - `convert_report.json` 存在。
  - report 条目数与 `version.json::n_series` 均为 `EXPECTED_SERIES = 40`。
  - 每个 series 的 image/label 文件在盘。
  - 默认 `verify_hashes=True`，逐文件 sha256 对 convert_report 的 `image_sha256` / `label_sha256`。
- 既有 `test_default_dir_and_legacy_rejected` 的“只有 version.json 就放行”分支改为用 `_forge_v2` 造一个完整伪目录。
- 新测试 `TestResolveForgedDirs`：
  - 四种伪造目录被拒：只有 version.json、缺文件、38 series、内容被篡改。
  - 红（旧版）：4 个全部失败 → 绿。
  - 真实 v2 完整核验 passed。

## Minor5 `scripts/slice2_pr15_supplement.py` 口径

- `confirmed_absent_fp_volume_ml` 改名双报：
  - `confirmed_absent_fp_volume_ml_mean_over_fp_cases`：仅 FP 病例均值，无 FP 时为 null。
  - `confirmed_absent_pred_volume_ml_mean_over_all_absent`：全体 absent 病例均值，预测空记 0。
  - 另加 `confirmed_absent_fp_n`。
- AMOS GT 缺失：`_amos_gt_path` 抛 `FileNotFoundError`，不再 continue（主循环和 uterus 循环两处都改）。
- `MIN_SLICES` 改为 `from bodydonor.series_selector import MIN_SLICES`。
- “其余器官 GT 空”记 unlabeled：**保留代码行为，改定义文字**。unlabeled 定义写明“其余器官 GT 空即记此”，coverage_uncertain 标明仅适用于三个盆腔类。理由：其余器官没有覆盖证据源，改代码会引入新口径。
- 真实产物重跑（旧版备份在 `slice2_eval/pr15_supplement.pre-pr15fix.json`）：
  - paired、short_series、cells 与旧版逐项相等，30 例全部进入 cells。
  - 只有字段名变化，prostate：absent n=11、FP n=0、全体均值 0.0、FP 均值 null。
- `M7-SLICE2-PR15-REPORT.md` 两处字段名和表头同步更新。
- 测试：4 个新测试（MIN_SLICES 单源、GT 缺失报错、两种分母数值、定义文字对齐），旧版红 → 绿；真实产物测试同步改为断言新字段和 30 例。

## Minor6 坐标测试 skip 位置

- `tests/test_slice2_pr15_coords.py`：先收集 12 个倾斜 series 的缺失清单，v2 目录在盘时只要有缺失就 assert 失败并列出缺哪些；只有 SRC/V2 整体不在本机时才 skip。
- 红→绿探针：符号链接复制 v2 后删掉 `chaos_2_T2SPIR`，旧版 `SKIP 缺失 ...`（掩盖其余 11 例），新版 `FAIL ... ['chaos_2_T2SPIR']`。
- 真实数据：2 passed、0 skipped。

## Nit

- `rebuild_chaos_mr_geometry.py` 的 `report[case if False else cid]` 改为 `report[cid]`（b636121）。
- `_dice` 空-空注释见 M1。

## Codex：`run_slice2_mr_calib.py` 缓存不校验内容指纹 —— **属实，已修**

- 证据（旧版 6fa7f71）：
  - `_run_group` 开头 `if cid in done and "mean" in done[cid]: continue`，只要 jsonl 里有分数就复用，image/GT 内容变了也不重算。
  - 预测目录 `not any(glob("*.nii.gz"))` 才推理，目录非空就复用旧预测。
  - amos 组的 `mri_gate/ts_out` 历史目录也直接复用。
  - `input_sha256` 只记录，不参与判断。
- 修复：
  - 分数缓存要求 `prev.input_sha256 == sha(image)` 且 `prev.gt_sha256 == sha(GT)`，新记录写 `gt` / `gt_sha256`。
  - 预测复用由 `_pred_matches` 判断：`input_fingerprint.json` 的 `image_sha256` 一致；没有指纹文件时退回上次 jsonl 的 `input_sha256`；两者都没有就不信任。
  - 不匹配时清掉旧 `*.nii.gz` 重推，推理后写指纹文件。
  - amos 历史目录无法证明同输入时，改用 `out_dir/ts_out/<cid>`。
- 测试 `tests/test_slice2_calib_cache_fingerprint.py`（fake `_infer`，无 GPU）：
  - 测试项：输入不变复用、GT 变只重算分（0.5）、image 变重推、无指纹目录不信任。
  - 红（旧版）：后 3 个失败；`test_unchanged_inputs_reuse_cache` 在旧版是绿的，不计入红证据。
  - 新版第一版在 chaos 分支漏了 `ts_meta` 初始化（UnboundLocalError），修正后 4 passed。

## 测试计数

- 受影响面 + 新增测试（各步骤）：writeback 6、legacy guard 2、几何/rebuild/quarantine/coords 42、supplement + docs 13、calib 缓存/报告/quarantine 19，全部 passed、0 skipped（含 local_artifacts 真实数据）。
- **全量 pytest**（2027-01-01，主 venv，exit 1，JUnit `~/work/bodydonor-plans/pr15fix/full.xml`，日志 `full.log`）：

| tests | passed | failed | skipped | errors | 耗时 |
|---|---|---|---|---|---|
| 1354 | 1332 | 13 | 9 | 0 | 1192.7 s |

- 失败集合与上轮 PR15 JUnit（`~/work/bodydonor-plans/logs/pr15-junit.xml`）逐条比对：**新增 0、消失 0**，13 条仍是上轮已判定的 main 基线既有失败。**本分支引入失败 0。**
- 测试总数较上轮 1327 多 27 个，为本轮新增测试。
- ruff：本轮改动文件 `ruff check` 与 `ruff format --check` 全部通过。

## 未做 / 风险

- 未 push、未更新 PR，由协调方核实后操作。
- 未重跑 GPU 推理；M1 只重跑已有产物。`run_slice2_mr_calib.py` 修复后没有做真实运行。
- 已有 jsonl 记录没有 `gt_sha256`，下次真实运行会全部重新计分，但不会重推：预测目录没有指纹文件时回退比对上次 jsonl 的 image 指纹，能对上就复用。
- amos 组复用的 `mri_gate/ts_out` 目录没有指纹文件，本组 jsonl 记录对得上时可以复用，否则会重推，耗 GPU。
- `resolve_chaos_nifti_dir` 默认每次对约 91M 数据算 sha256（实测 `_chaos_new_ids` 与逐例调用都会触发），批量调用变慢；需要时传 `verify_hashes=False`。
- 真实数据上的 `pr15_supplement.json` 已用新字段名重写，旧版备份在 `pr15_supplement.pre-pr15fix.json`。
- 历史冻结证据、院内入口、`config/qc_thresholds.yaml`、`eval/mri_calib.txt`、生产库均未触碰。

```findings
M1 fixed e95649e — writeback 几何/层序/mask 数门控，合成红→绿，真实 2000 mask exit 0
M2 fixed 840fc6d — fix 入口 CHAOS_ALLOW_LEGACY=1 守卫（同口径），红→绿
Minor1 fixed b636121/deb43af — 冻结阈值单点 import
Minor2 fixed b636121 — audit-only 不写盘 + r_math 门控 + GT 缺层失败 + 恒真子句删
Minor3 fixed deb43af — IOP 容差比较 + 相邻 IPP 精确重复判定，边界测试红→绿
Minor4 fixed deb43af — resolve 核 40 series 清单/convert_report/sha256，伪造目录红→绿
Minor5 fixed d38c7f1 — FP 体积双报改名、GT 缺失报错、MIN_SLICES 单源、unlabeled 定义文字对齐
Minor6 fixed 8bfc7e0 — 坐标测试缺失清单先收集，缺例 fail 不 skip
Nit fixed b636121/e95649e — 死代码删除 + _dice 前提注释
Codex confirmed+fixed 52ebbf4 — 缓存复用校验 image/GT 指纹，3 红→4 绿
Full pytest 1354/1332 passed/13 failed(=基线同集合)/9 skipped/0 error；本分支引入 0
```
