# M7-e1c 种子对验证——准备阶段实施报告（2026-12-17）

分支 feat/m7-e1c-fulltrain-fix，基 HEAD a11615c。**未启动任何 1000-epoch 训练**；runner 只写未跑。

## 1. 配置变体
| 文件 | sha256 |
|---|---|
| config/e1c_frozen_config.yaml（原件，未动，改完复验） | 0ae1c71109bda98f266c27e79abd9f963f2e747f56213a38542a86571ce36315 |
| config/e1c_seedpair_12346.yaml | d03d1146dc7f24c054ed6e7f8c67918ccf59ef1007a52f3cc8ac2d3f8536f007 |
| config/e1c_seedpair_12347.yaml | eab21b9768cc929a03fa9a0cb77ec7535ed8eb93ddb9bc5b3fe245c8f2d9ae16 |

与原件的差异（`diff` 实测，仅以下）：头注释 4 行→5 行（种子对预注册变体说明）；proposed_at/frozen_at 2026-12-17；branch feat/m7-e1c-fulltrain-fix；
user_decisions.d1_initialization 末尾 seed 数值；initialization.seed；arms.w/u.output_dir →
`~/data/BodyDonor/nnUNet_results_e1c_seedpairs/s<seed>/{w,u}/Dataset501_BodyDonorDistill/<trainer>__nnUNetPlans__3d_lowres`；
model_version_id → exp-e1c-{w,u}-seed<seed>；launch 两行 --seed/--results-root 更新并加 `--config config/e1c_seedpair_<seed>.yaml`。
status 原本就是 frozen，未变。其余（legacy_output_dir、manifest、哈希、splits、budget、acceptance…）逐字相同——
`tests/test_e1c_seedpairs.py::test_variant_differs_only_in_allowed_fields` 抹平允许字段后断言整份 YAML 相等。

## 2. 代码改动
- `src/bodydonor/e1b_trainer.py`：新增 `E1C_CONFIG_SHA256_ALLOWLIST`（原件 + 两变体 sha，frozenset，入 `__all__`）；
  `require_frozen_launch` 改为 env `BD_E1C_FROZEN_CHECKED` ∈ allowlist 才放行，报错列出 allowlist 前缀。
- `scripts/run_nnunet_stage2b.py`：train 加 `--config`（默认 config/e1c_frozen_config.yaml）与 `--continue`（dest=resume，透传 nnunetv2 `--c`）；
  `frozen_mismatches` sha pin 改 ∈ allowlist（seed/output_dir/manifest/splits 核对照旧，读所选配置）；
  `prelaunch_failures(arm, cfg_path, resume)` 读所选配置；`BD_E1C_FROZEN_CHECKED` = 所选配置实际 sha（`_frozen_sha` 改为 `_cfg_sha(cfg_path)`）；
  启动打印配置路径+sha，续跑打印续跑声明；measure JSON 在 seed ≠ 12345 时为 `stage2b-train-<arm>-seed<seed>.json`（原名不变）。
  `cmd_train` 用 `getattr` 取 config/resume，旧调用方 Namespace 行为不变。
- `scripts/e1c_prelaunch_check.py`：`checks(c, arm=None, resume=False)`；resume 须给 arm，否则 ValueError；
  resume 时**只** `arms.new_dirs_exist_empty` 改为"该臂 fold_0 下 checkpoint_latest/final 在场"（防 nnunetv2 `--c` 找不到 checkpoint 静默从头训），其余 19 项照跑。
  CLI 加 `--config`（默认原件）与 `--resume`（须同给 --arm，打印续跑声明）。默认行为逐项不变。
- 测试：新增 `tests/test_e1c_seedpairs.py`；`test_e1c_launch_guard.py` / `test_e1c_results_root.py` 的 mock 签名补新参数（断言不变）。
- `eval/e1c_seed_probe.py`（新，探针）、`run_e1c_seedpairs.sh`（新，runner）。

新测试覆盖：allowlist = 原件+两变体；allowlist 外 sha（空/全 0/随机）被 trainer 守卫拒绝、变体 sha 放行；
变体配置下错 seed（12345/None）、错 results-root（原 e1c 根 / /tmp）、跨种子配置、变体文件多一字节均被 `frozen_mismatches` 拒绝；
两变体×两臂正确参数零 mismatch；cmd_train 变体接线（sha/BD_SEED/prelaunch 参数/measure 文件名）；默认配置路径不变（无 config/resume 字段的旧 Namespace）；
`--continue` → `--c`；CLI 解析；prelaunch resume 只放开续跑臂、无 checkpoint 仍拒、无 arm 拒绝。

## 3. 测试与 ruff
- 主 .venv + PYTHONPATH=worktree/src，7 文件（seedpairs/launch_guard/prelaunch_check/frozen_config/results_root/w_pin/import_hygiene）：
  **80 passed / 3 failed / 1 skipped（922s）**。格式修整后复跑 seedpairs+launch_guard：**52 passed / 1 failed（367s）**。
- 3 个失败**均为既有、非本轮引入**：`test_e1c_launch_guard::test_cmd_train_real_checks_pass`、
  `test_e1c_prelaunch_check::test_all_checks_pass_on_real_environment`、`test_e1c_results_root::test_new_output_dirs_exist_and_empty`——
  都检查原 e1c U 臂输出目录为空，而 U 臂已训完（目录非空；测试注释自己写了"U 完成后此测试需再更新"）。
  在 a11615c 临时 worktree 原样跑这 3 个测试同样 3 failed，已确证。本轮未改这些测试（超出范围，待协调方定）。
- .venv-nnunet + PYTHONPATH=src:scripts + 临时 nnUNet_results，`test_e1b_trainer.py test_e1c_scripts_import_hygiene.py test_e1c_seedpairs.py -k "not local_artifacts"`：**37 passed, 14 deselected（314s）**。
- ruff check（7 个改动/新增 py 文件）：All checks passed。ruff format --check：新文件已格式化；
  3 个既有文件（e1b_trainer.py、run_nnunet_stage2b.py、e1c_prelaunch_check.py）"would reformat"——a11615c 基线上同 3 文件同样 would reformat，属继承，未整文件重排。

## 4. 输出目录与 prelaunch
已建（到 output_dir 层，空）：`~/data/BodyDonor/nnUNet_results_e1c_seedpairs/s{12346,12347}/{w,u}/Dataset501_BodyDonorDistill/<trainer>__nnUNetPlans__3d_lowres`。
`scripts/e1c_prelaunch_check.py --config config/e1c_seedpair_<seed>.yaml --arm <arm>`（主 venv），四组均 **20/20 PASS，exit 0**：

| 检查项 | s12346-w | s12346-u | s12347-w | s12347-u |
|---|---|---|---|---|
| config.fields | PASS | PASS | PASS | PASS |
| hash.s0_checkpoint | PASS | PASS | PASS | PASS |
| hash.splits_final | PASS | PASS | PASS | PASS |
| hash.plans | PASS | PASS | PASS | PASS |
| hash.calib_file | PASS | PASS | PASS | PASS |
| hash.gate_file | PASS | PASS | PASS | PASS |
| hash.label15 | PASS | PASS | PASS | PASS |
| splits.case_ids_hash | PASS | PASS | PASS | PASS |
| arms.same_seed_budget_init | PASS | PASS | PASS | PASS |
| arms.output_dirs_isolated | PASS | PASS | PASS | PASS |
| arms.new_dirs_exist_empty | PASS | PASS | PASS | PASS |
| arms.launch_resolves_to_new_dirs | PASS | PASS | PASS | PASS |
| manifest.w_v2 | PASS | PASS | PASS | PASS |
| manifest.u_all_ones | PASS | PASS | PASS | PASS |
| manifest.w_rejects_u | PASS | PASS | PASS | PASS |
| manifest.tamper_detected | PASS | PASS | PASS | PASS |
| manifest.w_v2_original_untouched | PASS | PASS | PASS | PASS |
| label15.verify | PASS | PASS | PASS | PASS |
| db.prod_only_s0_no_exp | PASS | PASS | PASS | PASS |
| inventory.legacy_logs_intact | PASS | PASS | PASS | PASS |

## 5. 种子接线探针（eval/e1c_seed_probe.json）
nnUNetTrainer_BDWeighted5epochs，initialize() 后 network.state_dict（292 tensor，键排序、键名+cpu bytes）sha256，每次独立子进程，父进程持 GPU 锁，临时 nnUNet_results：

| 种子 | sha256 | 时间 |
|---|---|---|
| 12346 | 4976635791ecb809c24f1121b3516fb0f0de36b1fc4d1b24d339f300fc96b441 | 2026-12-17 16:10:19 +0800 |
| 12346 | 4976635791ecb809c24f1121b3516fb0f0de36b1fc4d1b24d339f300fc96b441 | 2026-12-17 16:10:29 +0800 |
| 12347 | 8105f3ffac326680f09514db300ba39611553e6e10e818cfd71fa53cdd7bfc95 | 2026-12-17 16:10:38 +0800 |
| 12345 | 0d6c1965051859a783b08f0024409eb18975a0e0ee2cb6a7e8f8b593bd45170f | 2026-12-17 16:10:47 +0800 |

符合预期：12346 两次相同；12347、12345 与之不同且互不相同。

## 6. Runner（只写未跑）
`run_e1c_seedpairs.sh`：s12346 w → s12346 u → s12347 w → s12347 u 串行，任一臂 exit≠0 即停；日志 `logs/seedpairs-s<seed>-<arm>{,.err}.log` 行级时间戳；
启动打印两变体 sha 与 git HEAD。每臂执行的精确命令（PYTHONPATH=src:scripts，`$PY=~/work/BodyDonor/.venv-nnunet/bin/python -u`）：
```
scripts/run_nnunet_stage2b.py train --arm w --seed 12346 --weight-manifest eval/e1b_weight_manifest_v2.json --results-root ~/data/BodyDonor/nnUNet_results_e1c_seedpairs/s12346/w --config config/e1c_seedpair_12346.yaml
scripts/run_nnunet_stage2b.py train --arm u --seed 12346 --weight-manifest eval/e1c_u_weight_manifest.json --results-root ~/data/BodyDonor/nnUNet_results_e1c_seedpairs/s12346/u --config config/e1c_seedpair_12346.yaml
scripts/run_nnunet_stage2b.py train --arm w --seed 12347 --weight-manifest eval/e1b_weight_manifest_v2.json --results-root ~/data/BodyDonor/nnUNet_results_e1c_seedpairs/s12347/w --config config/e1c_seedpair_12347.yaml
scripts/run_nnunet_stage2b.py train --arm u --seed 12347 --weight-manifest eval/e1c_u_weight_manifest.json --results-root ~/data/BodyDonor/nnUNet_results_e1c_seedpairs/s12347/u --config config/e1c_seedpair_12347.yaml
```
启动（放行后）：`nohup bash run_e1c_seedpairs.sh > logs/seedpairs-runner.log 2>&1 &`。预计 4×33h ≈ 132h。

## 7. 已知问题
- 上述 3 个既有失败测试（原 U 臂目录已非空）需协调方决定如何更新，本轮未动。
- runner 不带 `--continue`；某臂中断后须人工跑 `... train <同参数> --continue`（prelaunch 对该臂改查 fold_0 checkpoint 在场）。续跑路径只有 mock 测试，未端到端实跑。
- 同种子全训不保证逐位复现（冻结配置 d2，cudnn.benchmark + 多进程增强）；探针只证明"种子 → 初始权重"接线，不证明训练轨迹一致。
- measure JSON 写 ~/m4-logs/，四臂文件名 `stage2b-train-<arm>-seed<seed>.json` 互不覆盖；原种子文件名不变。
