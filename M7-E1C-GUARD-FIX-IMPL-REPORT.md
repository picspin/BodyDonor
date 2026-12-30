# M7-e1c 守卫修复实施报告（new_dirs_exist_empty 按启动臂作用域）

## 根因
`arms.new_dirs_exist_empty` 无条件要求 w、u 两臂新输出目录都为空。顺序执行时 W 已于 2026-12-14 17:42 完成（目录非空），U 启动前预检必然 FAIL → 被拦。

## 修复（按文件）
- `scripts/e1c_prelaunch_check.py`：`checks(c, arm=None)`，arm="w"/"u" 只校验将启动臂目录为空，None 保留两臂都校验；非法 arm raise ValueError；CLI 新增 `--arm {w,u}`。
- `scripts/run_nnunet_stage2b.py`：`prelaunch_failures(arm)` 透传给 `checks`；`cmd_train` 传 `args.arm`。
- `tests/test_e1c_prelaunch_check.py`：真实环境用例改 `arm="u"`（注释说明依赖训练状态）；新增 5 组参数化覆盖作用域语义（目标臂非空仍 FAIL、None 两臂都须空）+ 非法 arm 用例。
- `tests/test_e1c_launch_guard.py`：mock 签名加 `arm=None`；断言 arm 透传（prelaunch_failures("u")、cmd_train→"w"）；第 176 行 E501 折行。
- `tests/test_e1c_results_root.py`：mock 签名加 `arm=None`；`test_new_output_dirs_exist_and_empty` 改为 w 非空、u 为空（注释：依赖当前训练状态，U 完成后需再更新）。

## 验证
- `PYTHONPATH=src ~/work/BodyDonor/.venv/bin/python -m pytest tests/test_e1c_prelaunch_check.py tests/test_e1c_launch_guard.py tests/test_e1c_results_root.py -q`
  → exit 0，41 passed / 0 failed（-q 吞摘要行，按 41 个进度点 + exit code 计）。
- `ruff check` 5 个改动文件 → All checks passed!
- `scripts/e1c_prelaunch_check.py --arm u` → exit 0：
  ```
  PASS  arms.new_dirs_exist_empty  arm=u {'w': False, 'u': True}
  [prelaunch] 20/20 PASS
  ```
- `scripts/e1c_prelaunch_check.py`（无参）→ exit 1，恰 1 项 FAIL：
  ```
  FAIL  arms.new_dirs_exist_empty  arm=None {'w': False, 'u': True}
  [prelaunch] 19/20 PASS
  ```
  （状态字典里 False=非空，即 w 已填满、u 为空。）
- `sha256sum config/e1c_frozen_config.yaml` → `0ae1c71109bda98f266c27e79abd9f963f2e747f56213a38542a86571ce36315`（不变）。

## 偏差 / 已知项
- pytest 跑了超过 600s，超过工具前台时限，被工具自动转到后台；没有轮询，等完成通知后读取结果。
- 两个 local_artifacts 用例绑定当前训练状态（W 完成、U 空），U 训练开始后会失败，需要再更新。
- 未启动训练；没改冻结配置、W 目录、生产库；未推送。
- 未跟踪文件 `m7-e1c-fulltrain-fix-claude.log`、`run_e1c_fulltrain.sh` 没有动过。
- commit hash 见 `git log`（报告随该提交一起提交，无法自引用）。
