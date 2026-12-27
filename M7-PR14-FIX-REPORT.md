# M7 PR #14 修复终报（2026-12-28）

PR #14（分支 `feat/m7-e1c-fulltrain-fix`）合并前四项修复 + run manifest 真实接线。
起点 HEAD `32791a3`，本 worktree 本地提交 5 个，未推、未合、未开新 PR（合并由用户本人做）。

验证环境：主 checkout `.venv`（`PYTHONPATH=src`）跑评估/入口测试；trainer 测试用
`~/work/BodyDonor/.venv-nnunet`（`PYTHONPATH=src:scripts`）。计数以 exit code + JUnit 为准。

## 1. [P1] 缓存失效后旧预测被标记成新模型产物

**复现（修复前红）**：`student_predict` 见 `pred/<case>.nii.gz` 已存在即返回，`main()`
据此写新缓存键——换 checkpoint 后推理 0 次、旧预测获得新键、旧拆分 mask 继续复用。
测试 `TestEvaluateScriptWiring.test_entry_forces_reinference_and_invalidates_split`
（走 `main()`，断言推理计数 > 0、拆分 mask 内容更新、缓存键为新键）在 HEAD 版本
`evaluate_student_holdout.py` 下失败；`test_real_student_predict_does_not_skip_existing_pred`
同样红（旧代码 `subprocess.run` 调用 0 次）。

**修复**（`eval/evaluate_student_holdout.py`）：
- `student_predict` 恒真推理（删除「输出存在即跳过」）；
- `student_predict_isolated`：键符命中后还需复核输入内容指纹一致才返回；写缓存身份
  只在实际推理成功返回后；推理期间源图内容变化 → 抛错、不写缓存身份、不返回；
- `main()` 统一走 `student_predict_isolated`，旧预测被重算覆盖；`split_pred` 用预测
  文件内容戳（mtime+size，sidecar `.pred_stamp`）判复用，换 checkpoint 后旧拆分 mask
  失效重建。
- 失败路径：推理抛错时入口只记 `failed_cases`，旧缓存键原样保留（测试
  `test_failed_inference_does_not_write_cache_identity` 断言 `cachekey` 仍为旧值）。

**测试**：`tests/test_e1b_eval_cache.py` 17 个（含 3 个走 `main()` 的入口级用例）。

## 2. [P2] 输入指纹只含路径，内容改变仍命中缓存

**复现**：原 `_input_dir_fingerprint()` 对 INPUT_DIR 的 symlink 目标路径集做 sha256，
同路径替换内容指纹不变；且 INPUT_DIR 在循环内被清空重建，循环前算的目录指纹无法标识
每个病例。

**修复**：新增 `case_input_sha256(image_path, case_id)`——源文件内容 sha256 + 实际模型
读入文件内容 sha256（含 orthofix 转换版本）合成，逐病例计算进缓存键。
orthofix 副本增加源哈希 sidecar（`.srchash`），源内容变即重建副本；ITK 可读性探测抽为
`_itk_readable`、副本生成抽为 `_ensure_orthofix`，`student_predict` 改为 symlink 到
`_model_input_path()`（原图或副本）。

**测试**（`TestInputContentFingerprint`，4 个）：同路径换内容指纹必变；逐病例指纹互不
串扰（改一例不影响其余）；orthofix 副本内容进指纹（源不变、副本变 → 指纹变）；源变后
副本按内容重建。修复前这 4 个用例因函数不存在而红。

## 3. [P2] W 的验证损失复用上一训练 batch 权重

**复现**：权重只在 `train_step` 更新（`loss_fn.W = weights_for_batch(...)`），继承的
nnU-Net 2.8.1 `validation_step` 直接调同一个 `self.loss` → 验证损失用了上一个训练
batch 的 W。`TestValidationLossNotLeakingTrainWeights` 两个用例在 HEAD trainer 下红。

**修复**（`scripts/nnunet_trainers/nnunet_trainer_bd_weighted.py`）：新增 `_base_loss()`
与 `validation_step` 覆盖——验证时显式把内层 loss 的 W 置全 1，`finally` 恢复训练权重。

**语义选择与理由**：validation loss = **未加权（全 1 权重）DC_and_CE**。全 1 权重的加权
loss 与原生 loss 等价（e1b 验收 1 已证），理由：验证 batch 的 case 权重本不参与
val_loss；W/U 两臂 val_loss 因此同义可比；与 nnU-Net 原生 val_loss 口径一致。

**口径变化（须在评审中注明）**：e1c 既有训练日志中的 `val_loss` 是旧口径（串用了上一
训练 batch 的权重），**不可与新日志直接对比**；两臂旧日志之间同样不可比（各自串用的
W 不同）。

**测试**：交替 batch 两个用例——训练（非全 1 W）→ 验证，验证损失等于全 1 口径且训练
权重未被破坏；验证 → 训练后训练权重仍为各自 W。trainer 测试全集 27 passed
（`.venv-nnunet`，JUnit：tests=27, failures=0, errors=0, skipped=0）。

## 4. [P2] 作者机器绝对路径进入普通测试

**复现**：`test_inventory_records_legacy_dirs` 把归档 JSON 里的 `/home/gogvf/...` 与
`Path.expanduser()` 的 home 比较；`HOME=/home/runner` 下复现
`assert '/home/gogvf/...' == '/home/runner/...'`（与远端 CI 失败同因）。

**修复**（`tests/test_e1c_results_root.py`）：归档 JSON **原样保留**（历史快照证据不删），
改为比较 home 之后的相对路径段；新增 `test_inventory_check_is_home_independent` 以子进程
`HOME=<tmp>/runner-home` 复跑该核对（普通测试不得绑定作者 home）。

**同文件顺带更新（同一失败簇，测试前提已过时而非新逻辑）**：
- `test_new_output_dirs_exist_and_empty` → `test_new_output_dirs_separated_and_nonempty`：
  U 臂 2026-12-22 已续跑完成，"U 目录为空"断言不再成立（本地 `local_artifacts` 失败）；
- `tests/test_e1c_launch_guard.py::test_cmd_train_real_checks_pass`：U 臂已训练，真实
  prelaunch 的 `arms.new_dirs_exist_empty` 不再过；改为按续跑入口（`--continue`）跑真实
  检查（空目录检查换成 checkpoint 在场检查）。

## 5. run manifest 真实接线

**修复**（`scripts/run_nnunet_stage2b.py`）：新增 `run_manifest_path()` 与
`write_launch_run_manifest()`；`cmd_train` 在启动子进程前写
`<output_dir>/run_manifest.json`（复用 `bodydonor.e1b_trainer.write_run_manifest`，不可变）：
- 新启动：写一次，`run_id = e1c-<arm>-seed<seed>-<UTC 时间戳>`，含 arm_id/trainer/
  weight manifest 路径与 sha256；
- 续跑：已存在则核对 arm_id + manifest sha256 后复用；**本接线前启动、从未写过
  manifest 的 run 不回填、不伪造身份**（返回 None 并打印）；身份不符即拒绝启动。
- 不动生产库、不注册权重、不回填历史 trace。

**测试**（`tests/test_e1c_results_root.py`，3 个，修复前红）：真实入口 `cmd_train` 落
manifest 且内容身份与本次启动一致、子进程确实启动；同 output_dir 再次新启动因不可变被
拒且字节不变；续跑无 manifest 不回填、有 manifest 身份不符即拒绝。

**边界**：该接线写入的是「下一次训练开始」时；已在跑的 run 不会凭空得到 manifest。
另外 `tests/test_e1c_launch_guard.py` 与 `tests/test_e1c_seedpairs.py` 的 `cmd_train`
接线测试 args 指向真实输出目录，已 stub `write_launch_run_manifest`（普通测试不得往
生产目录写文件；真实写入由 tmp 根用例覆盖）。本会话中测试曾误写两处真实目录
（`nnUNet_results_e1c/w/...`、`nnUNet_results_e1c_seedpairs/s12346/u/...`）的
`run_manifest.json`，已删除并核实无残留。

## 测试计数

| 范围 | 结果 |
|---|---|
| CI 等价全集（`-m "not local_artifacts"`，最终态） | **1186 tests, 0 failed, 0 errors, 5 skipped**（JUnit；exit 0，12:28） |
| 受影响文件（评估缓存/结果根/launch guard/seedpairs） | **85 passed / 0 failed**（JUnit） |
| `local_artifacts` 单例注意 | `test_holdout_results_json_scope_numbers` 在本 worktree 失败：`eval/student_holdout_results.json` 为 gitignored 产物，worktree 无、主 checkout 有，非本次改动引入 |
| trainer（`.venv-nnunet`） | 27 passed / 0 failed |

ruff：`ruff check src tests` 全绿（CI 只 lint src/tests；eval/ 与 scripts/ 部分文件在 HEAD
即为 format 未清洁状态，本次未做全文件重排以免噪声）。

## 本地提交清单

```
6d90b0a test(pr14): seedpairs 单测 stub run manifest 写入（不写生产目录）
a4a94d5 feat(pr14): 训练入口真实写 run manifest（批次级证据接线）
86e3011 fix(pr14): 普通测试不再绑定作者 home 绝对路径
d931d3d fix(pr14): 验证损失改用全 1 权重（不再串用上一训练 batch 权重）
a028ac5 fix(pr14): 评估缓存失效强制重推理 + 逐病例输入内容指纹
```

## 未做 / 风险

- 第 1 项的真实 GPU 推理未重跑（逻辑用 `main()` 入口级 mock 推理覆盖；实际重算行为
  与旧路径同一 `student_predict`，唯一差异是不再跳过）。如需绝对确认，可在 GPU 空闲
  窗口用 `--limit 1` 实跑一次。
- 第 3 项 validation loss 口径变化只影响日志语义，不改变训练权重与 checkpoint。
- PR #14 的远端 CI 由协调方推送后核；本地已按 CI 命令等价跑过全集。

```findings
[P1-已修] 换 checkpoint 后旧预测被复用并写新缓存键：student_predict 恒真推理 + 命中复核 + 失败不写键（入口级测试）
[P2-已修] 输入指纹只含路径：逐病例源/读入内容哈希（含 orthofix 副本与重建）；split_pred 按预测内容戳失效
[P2-已修] 验证损失串用训练权重：validation_step 显式全 1 并要求日志口径注明（既有 val_loss 不可比）
[P2-已修] 测试硬编码作者 home：归档保留、home 相对段比较、换 HOME 子进程核对；两处过时本地断言同步更新
[已接线] run manifest：训练入口启动前写不可变 manifest，续跑复用/身份不符拒绝/历史不回填，tmp 根测试覆盖
[风险] 测试写生产目录已加 stub 并清除误写文件；真实 GPU 重算未在本轮实跑
```
