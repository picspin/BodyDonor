# M7-e e1c 全训修复轮 实施报告

分支 `feat/m7-e1c-fulltrain-fix`，off `ef50335`。提交：`d5273ab`（导入副作用）、`6850683`（trainer 输出根断言 + 测试）、本报告提交。未推、未合、未启动训练、冻结配置未改、生产库未动。

## 1. 消除 e1c_determinism_check 顶层副作用（d5273ab）

`scripts/e1c_determinism_check.py`
- 原 L24–31 顶层 5 个 environ 赋值 + 2 个 `sys.path.insert` → 移入 `_setup_env()`（L27–36），只由 `main()` 在 `parse_args()` 之后调用（L76 起）。
- 原顶层 `import torch` / `load_json` / `nnUNetTrainer_BDWeighted` / `seed_everything` / `acquire` → 移入 `run_once()` / `main()` 懒导入。原因两条：nnU-Net 环境变量须在 import nnunetv2 之前设好；trainer 类不应出现在本模块命名空间，否则发现机制会在这里"找到"它（按字母序 `e1c_determinism_check` 排在 `nnunet_trainers` 子包之前）。
- trainer 改用 `nnUNetTrainer_BDWeighted5epochs`：loss 与 train_step 和全训类同一实现，只差 num_epochs。原 1000-epoch 类在 U1 之后 `initialize()` 要求包装设置 `BD_E1C_FROZEN_CHECKED`，确定性检查不该伪造这个标记。**影响**：本脚本此前的确定性结论是在 1000-epoch 类上得到的，两类损失路径相同，但没有重跑 100 步全量检查。
- 保留的顶层动作：`ROOT`/`DATA`/`PRE` 只是 Path 常量计算，没有 I/O。

## 2. scripts/ 全量排查

方法：AST 扫描每个模块的顶层语句；逐个模块 `import` 前后比较 environ 与 sys.path（.venv-nnunet，cwd=/tmp）；再跑真实 `recursive_find_trainer_class_by_name`，比较 nnUNet_*/BD_* 变化与 sys.path 增量。

| 模块 | 顶层副作用 | 处理 |
|---|---|---|
| e1c_determinism_check | 改写 5 个 nnUNet_* environ + mkdtemp 建临时目录 + sys.path 插 src/scripts + 顶层 import trainer 类 | **已修**（见 §1） |
| rerun_chaos_gate_f2 | `sys.path.insert(0, ~/work/BodyDonor-total-mr/src)`（外仓 src 插到最前，训练进程后续 import 的 bodydonor 可能解析到别的 worktree） | **已修**：放进 `if __name__ == "__main__"` 守卫 |
| build_e1a_weight_manifest / build_e1b_manifest_v2 / run_e1a_inference | 往 sys.path 插本仓根 | 保留：只插本仓路径，不改 environ，也不影响 bodydonor 解析 |
| backfill_source_json, build_e1a_calib_split, build_e1c_u_manifest, finalize_student_model, gpu_probe, prepare_distill_dataset, register_student_model, replay_m6a_metrics, e1c_prelaunch_check, run_distill_teacher_inference, run_nnunet_stage2b | 往 sys.path 插本仓 src（同一路径，PYTHONPATH 已含） | 保留：同一份 src，无害 |
| check_review_fresh | 往 sys.path 插 scripts/ | 保留：发现机制本身也会插这个路径 |
| run_nnunet_stage2b | 顶层 `atexit.register(release_lock)`（导入时只注册回调，锁未持有时为空操作） | 保留：无 I/O、无 environ |
| gpu_probe | `shutil.which("nvidia-smi")`（只读查找 PATH） | 保留 |
| bench_* ×4 | 无（websocket 已在 main() 内懒导入，未回退） | — |
| backfill_teacher_id, build_label15_evidence, dl_ct_lite, e1c_inventory_w_logs, fix_chaos_nii_transpose, qc_coldstart, review_report_validate | 只有常量 | — |
| nnunet_trainers/nnunet_trainer_bd_weighted | 本仓 src 不在 sys.path 时插入；`torch.device("cuda")` 常量 | 保留：trainer 必须能用 |

所有模块都没有导入时的文件写、网络或重计算（e1c_determinism_check 的 mkdtemp 已移走）。实测发现路径会依次 import 的模块：`backfill_source_json` … `e1c_determinism_check`，原来在这里截胡。修复后 28 个顶层模块全部会被导入，最后在 `nnunet_trainers` 子包里找到 trainer 类。

另：torch 自身（`torch/distributed/nn/jit/instantiator.py`）导入时会往 sys.path 加一个 mkdtemp 目录，这是第三方行为，测试里放行。

## 3. trainer 输出根断言（6850683）

- `src/bodydonor/e1b_trainer.py` L240–266：新增 `E1C_RESULTS_ROOT_ENV = "BD_E1C_EXPECTED_RESULTS_ROOT"` 与 `require_expected_results_root(output_folder, env, num_epochs=None)`。实际路径（resolve 后）不在期望根之下 → RuntimeError，报错写明期望/实际，并提示排查 scripts/ 导入副作用。期望根未设时：≥1000 epoch 拒绝，冒烟或直接实例化放行。
- `scripts/run_nnunet_stage2b.py` L401–402、L448–449：short-train 与 train 都把 `--results-root` 写进 `BD_E1C_EXPECTED_RESULTS_ROOT`。期望值来源：`--results-root` 本身在 train 路径上已由 U1 `frozen_mismatches` 与冻结配置 `arms.*.output_dir` 核对过，没有新硬编码。这个专用变量只由包装设置，scripts/ 里没有任何模块会写它，排查和测试都已覆盖。
- `scripts/nnunet_trainers/nnunet_trainer_bd_weighted.py`
  - L124–125：`__init__` 在 `super().__init__` 之前核对 `nnUNet_results`，这样写错位置时不会建目录、写日志。
  - L154：`initialize()` 再核对一次 `self.output_folder`，并带上 num_epochs，用于"全训必须有期望根"的规则。
- 5-epoch 冒烟：也做同样断言（通过包装运行时同样有专用变量）。不经包装直接实例化（单元测试、确定性检查）时没有这个变量，按设计放行，现有冒烟测试和 e1b_trainer 测试不受影响。

## 4. 验证（全部亲跑，2026-12-13）

- 先红后绿：
  - 新测试 `tests/test_e1c_scripts_import_hygiene.py` 在修复前跑出 5 failed（发现路径 env 被改 ×2、确定性脚本 import 改 env、helper 不存在、trainer 未拒绝）。修复 environ 后，sys.path 外仓检查又抓到 rerun_chaos_gate_f2（2 failed），修复后 6 passed。
  - `test_e1c_results_root.py` 的两条新断言：临时撤掉包装改动时 2 failed，恢复后通过。
- 相关 11 个测试文件（launch_guard, results_root, arm_isolation, determinism, e1b_trainer, scripts_import_hygiene, prelaunch_check, frozen_config, w_pin, u_manifest, experiment_isolation）：
  - 主 venv `PYTHONPATH=src`：**70 passed, 4 skipped**（4 个 skip 都是缺 torch/nnunetv2 的整模块 skip），250s。
  - .venv-nnunet `PYTHONPATH=src:scripts nnUNet_results=/tmp/e1cfix-res`：**95 passed, 0 skipped**，295s。
  - 旧 W 目录 training_log 跑前 28 条、跑后 28 条；新目录 `~/data/BodyDonor/nnUNet_results_e1c` 文件数 0。
- ruff：`uvx ruff@0.17.4 check src tests scripts` → All checks passed。新测试文件已 format。另外 4 个改动文件在基线 HEAD 上就不符合 `ruff format`，本轮没有格式化，避免产生无关 diff。
- prelaunch：`PYTHONPATH=src .venv/bin/python scripts/e1c_prelaunch_check.py` → **20/20 PASS**，exit 0，其中 `arms.new_dirs_exist_empty` 为 PASS。
- 冻结配置 sha256：`0ae1c71109bda98f266c27e79abd9f963f2e747f56213a38542a86571ce36315`，未变。
- 确定性脚本：import 零副作用（测试覆盖）；`--help` 正常；不带 `--out` 时在参数解析处报 required 退出，说明能走到主流程入口。**没有跑** GPU 短版或全量确定性检查。

## 5. 未决

1. 确定性检查脚本的 trainer 从 1000-epoch 类换成了 5epochs 变体（理由见 §1）。若协调方要求留存同类证据，需要重跑一次短版。
2. 本轮没有做 short-train 冒烟（会占 GPU 并写盘）。专用变量从包装到真实 nnU-Net 子进程这条链路，目前只由单元测试（包装 env_extra）加 trainer 实例化测试分别覆盖，还没有端到端实跑。建议重启全训前先跑一次 `short-train --results-root <tmp>`，看到 trainer 放行再启动。
3. 重启前另需注意：/tmp 下有 14 个 `e1c-det-*` 残留目录，其中包含 12-10 那次 W 臂的 3 epoch 产物。本轮没有清理。
