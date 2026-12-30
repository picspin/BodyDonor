# M7-E1C-FREEZE 实施终报

分支 `feat/m7-e1c-freeze`（off `58321a8`，本地，未推未合）。每一步的证据见 `docs/M7-E1C-FREEZE-IMPL-LOG.md`，验收内容见 `M7-E1C-FREEZE-REPORT.md`。

## 提交
101a58c task1 冻结配置定稿 · d7e6c45 task2 W 非全 1 + pin · d3b895b task3 注册入口 exp- 强制 · b97eda3 task4 盘点 + 新空目录 · a3903df task5 启动前检查 · （本提交）task6 报告

## 改动文件
- 改：`config/e1c_frozen_config.yaml`（定稿）、`src/bodydonor/e1b_trainer.py`（E1C_W_MANIFEST_SHA256、manifest_content_sha256、W 臂 pin）、`scripts/register_student_model.py`（register_model_version + exp- 拒绝 + --model-version-id）、`scripts/run_nnunet_stage2b.py`（--results-root）、`eval/.gitignore`（盘点文件白名单）
- 新增：`scripts/e1c_inventory_w_logs.py`、`scripts/e1c_prelaunch_check.py`、`eval/w_training_log_inventory.json`、tests/test_e1c_{frozen_config,w_pin,register_exp_guard,results_root,prelaunch_check}.py（共 27 个测试）、两份报告和 impl log
- 没有改任何既有测试文件；没有动 W v2 原件和旧训练目录。

## 冻结配置哈希
`config/e1c_frozen_config.yaml` sha256 = `0ae1c71109bda98f266c27e79abd9f963f2e747f56213a38542a86571ce36315`

## 测试
全量 1163 passed / 4 failed / 0 errors / 8 skipped（4 个失败与基线相同，都是缺 gitignored 评估 JSON；补上产物后 4/4 通过）。nnunet venv 43 passed。ruff check 全绿。启动前检查 20/20 PASS。

## 未决
U1 训练入口不读冻结配置 · U2 新目录必须靠 --results-root 显式传入，漏传就落回旧目录 · U3 test_e1b_trainer 会往旧 W 目录追加日志 · U4 三个既有文件 format 不合规（基线就有） · U5 基线 collect 数 1146 对不上提示词的 1148+4+8=1160。详见 REPORT §5。
