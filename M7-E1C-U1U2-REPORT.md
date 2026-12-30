# M7-E1C U1+U2 修复轮报告

**结论**：U1、U2 都已修复并验证。全训入口现在会强制核对冻结配置并执行 prelaunch check，而且必须显式给 `--results-root`。冻结配置没改，旧 W 目录没动，没有启动训练，没有推送。

- U1：`run_nnunet_stage2b.py train` 抢锁前先核对种子 / split（n + 哈希）/ 预算 / 初始化 / manifest 哈希 / 输出目录，再跑 20 项 prelaunch check，任一不过就拒绝，并点名期望值和实际值。nnU-Net trainer 层另有一道兜底：直接跑 1000-epoch `nnUNetv2_train` 绕过包装会被拒绝。
- U2：缺 `--results-root` 就拒绝启动，报错点名参数和旧目录；内部函数不再回落到旧目录。
- 测试：全量 1189 passed / 4 failed（基线缺产物，补后通过）/ 8 skipped；新增 26 个测试，零新增失败；ruff 绿；nnunet 子集 63 passed。

**需要知道的风险 / 变化**
1. 每次 `train` 启动会多花约 2–4 分钟跑 prelaunch，主要耗在 label-15 verify 子进程。
2. `train` 不带 manifest 的旧 M4 路径现在被拒（有意为之）。
3. trainer 兜底只覆盖 BD trainer 类；原生 `nnUNetTrainer` 不在本仓控制范围内。
4. 冻结配置要是合法地重新冻结，必须同步更新 `E1C_FROZEN_CONFIG_SHA256` 常量，否则入口会拒绝启动。
