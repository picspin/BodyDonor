# M7-E1C-FULLTRAIN-FIX 实施日志

- 2026-12-13 复现：.venv-nnunet 跑真实 `recursive_find_trainer_class_by_name('nnUNetTrainer_BDWeighted')`，nnUNet_results 被改为 `/tmp/e1c-det-*`，nnUNet_n_proc_DA/raw/preprocessed/compile 均被改写；发现顺序 backfill_source_json…e1c_determinism_check，trainer 类在 e1c_determinism_check 命名空间就被找到（它顶层 import 了该类）。
- 写失败测试 tests/test_e1c_scripts_import_hygiene.py（子进程跑真实发现路径）→ 5 failed。
- 修复 e1c_determinism_check：`_setup_env()` + 懒导入，trainer 换成 5epochs 变体（避开 U1 包装标记）。
- 测试的 sys.path 外仓检查抓到 rerun_chaos_gate_f2 顶层插入 BodyDonor-total-mr/src → 改为 __main__ 守卫。torch 自带的 mkdtemp sys.path 项放行。
- 输出根断言：专用变量 BD_E1C_EXPECTED_RESULTS_ROOT（由包装设置）；trainer `__init__` 在建目录前、`initialize` 各核对一次。
- 第一次相关测试放在后台跑，受 10 分钟时限约束（主 venv 跑完 70p/4s，nnunet venv 被 timeout 杀掉）。改为写日志文件、7200s 时限后重跑：主 venv 70p/4s，nnunet 95p，旧 W 日志 28→28。
- prelaunch 20/20 PASS；ruff check 全绿；冻结 sha 未变。
