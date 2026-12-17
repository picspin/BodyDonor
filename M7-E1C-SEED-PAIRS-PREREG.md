# M7-e e1c 种子对验证预注册（补 2 对成对种子）

- 状态：预注册，2026-12-17 写定于任何新种子训练启动之前。
- 批准：用户 2026-12-17 15:47「补成对种子验证种子方差」。
- 背景：e1c 收口口径「成对全训和既定门禁评估完成，未证明加权收益」不变；门禁 30 例 W−U −0.0003 证据不足；218 例新队列扩集评估 W−U +0.0016、bootstrap 区间下限 >0、按冻结规则支持加权收益（`M7-E1C-EXPANDED-EVAL-REPORT.md`）。最大未控变量为单种子、种子方差未知；本预注册的目的就是测种子间差异量级，判读后由用户裁决是否将 W 定为默认配方。

## 1. 设计

- 新增 2 对种子：**12346、12347**（原种子 12345 的确定性后继，启动前写定；不许看结果后换种子、加种子或删种子）。连同原种子 12345 共 3 个种子。
- 每对内 W/U 同种子随机初始化（与原对一致的配对设计，不传 `-pretrained_weights`）；除种子与输出目录外一切与冻结配置相同：同一训练池 35 例（fold 0，splits 不变）、同一 W manifest v2 与 U 全 1 manifest、同一超参、1000 epoch、checkpoint_final 为终点。
- 顺序：s12346 W → s12346 U → s12347 W → s12347 U，串行持 GPU 锁，nohup 脱离；任一臂失败后续臂不自动启动（runner 停），按 §6 处理。
- 输出目录：`~/data/BodyDonor/nnUNet_results_e1c_seedpairs/s<seed>/{w,u}/Dataset501_BodyDonorDistill/<trainer>__nnUNetPlans__3d_lowres/fold_0/`，与原 w/u 目录物理分开、空目录起步。model_version_id 用 `exp-e1c-{w,u}-seed<seed>`（exp- 隔离，pending，不进 passed 选择集）。
- 配置变体：`config/e1c_seedpair_12346.yaml`（sha256 d03d1146dc7f24c054ed6e7f8c67918ccf59ef1007a52f3cc8ac2d3f8536f007）、`config/e1c_seedpair_12347.yaml`（sha256 eab21b9768cc929a03fa9a0cb77ec7535ed8eb93ddb9bc5b3fe245c8f2d9ae16），由冻结配置 `config/e1c_frozen_config.yaml`（sha256 0ae1c71109bda98f266c27e79abd9f963f2e747f56213a38542a86571ce36315，原件不动）派生，diff 仅种子与路径类字段（逐项见实施报告 `M7-E1C-SEEDPAIRS-PREP-IMPL.md`，协调方已亲 diff 核实）。
- 守卫适配（最小改动，不削弱）：入口 `--config` 选变体；配置 sha 须 ∈ 代码内 allowlist（原冻结 + 两变体）；`BD_E1C_FROZEN_CHECKED` 传所选配置实际 sha，trainer 侧校验 ∈ allowlist；prelaunch 对所选变体逐项跑（四组均 20/20 PASS，协调方复跑 s12346-w 一致）。禁止绕过守卫裸启 trainer。

## 2. 种子接线核实（启动前完成）

- 代码路径：`--seed` → env `BD_SEED` → trainer.initialize() 建网络前 `seed_everything`（python/numpy/torch/cuda 种子 + cudnn deterministic）。
- 实证探针 `eval/e1c_seed_probe.py` / 结果 `eval/e1c_seed_probe.json`：独立进程 initialize 后网络初始权重 sha256（292 tensor）：seed 12346 两次均为 `4976635791ecb809c24f1121b3516fb0f0de36b1fc4d1b24d339f300fc96b441`；seed 12347 为 `8105f3ffac326680f09514db300ba39611553e6e10e818cfd71fa53cdd7bfc95`（协调方独立复跑同值）；seed 12345 为 `0d6c1965051859a783b08f0024409eb18975a0e0ee2cb6a7e8f8b593bd45170f`。同种子逐位相同、异种子互不相同，种子接线生效。
- 限定：种子确定性控制初始化；采样与多进程 DA 的随机性受种子影响但完整训练不承诺逐位复现（冻结配置既定口径，cudnn.benchmark 与多进程增强非确定）。本验证测的是「换种子重跑整条流水线」的总变异，这正是决策需要的量。

## 3. 评估口径

- 4 臂全部完成后统一评估（避免与训练抢 GPU 锁）：每对在 218 例队列上评估，主口径 15 类等权、checkpoint_final、预测隔离新目录、计分规则与扩集评估冻结协议一致；门禁 30 例与假阳性面（器官阳性 Dice + GT 缺席假阳性率/体积，prostate 重点）附报。
- 218 队列已被原对评估用过：对新种子它是固定评估集、非全新未见集；同数据集验证不外推跨院。原种子 12345 的 218 队列 W−U = +0.001622 直接引用扩集评估结果，不重算。
- 逐对结果可作进度汇报，但决策只在 2 对全部完成并评估后按 §4 作；不因第 1 对结果提前停、提前下结论或改设计。

## 4. 判读规则（预先写明）

主指标：每种子 218 队列类等权 W−U（共 3 个值：12345、12346、12347）。

- **支持采用加权为默认配方**：3 种子均值 > 0、至少 2/3 种子为正、且无一种子 W−U < −0.001。
- **不支持**：均值 ≤ 0，或出现 W−U < −0.001 的损害种子。
- **其余情形**：记证据仍不足，汇报后由用户决定是否再补。
- 假阳性面逐器官单独报告，不合并裁决。种子间 SD 与每种子 bootstrap 区间一并报告。最终裁决留用户；判读前 W 不改默认配方、实验模型保持隔离。

## 5. 监控

- 4 小时巡查 cron `e1c-seedpairs-watch`：查 runner/包装/nnUNet 进程、GPU 显存与利用率、当前臂 epoch 与速率、checkpoint_latest/best 新鲜度、GPU 锁；臂切换点重点核查下一臂正确启动（原 W→U 曾被守卫拦截）；健康只记 RUNLOG 与状态文件不打扰，异常按 §6 处理并汇报。
- 记录：VM `~/workspace/bodydonor/M7-E1C-FULLTRAIN-RUNLOG.md` 追加；状态文件 `~/workspace/bodydonor/e1c-seedpairs-watch-state.json`。

## 6. 停止/续跑规则

沿用原全训保活口径：checkpoint_latest 每 50 epoch；续跑用 wrapper `--continue`（透传 nnU-Net `--c`，与 `-pretrained_weights` 互斥，本设计不用后者；prelaunch 对续跑臂改查 checkpoint 在场，其余照跑）；无 checkpoint 不续跑；每臂最多 2 次续跑，连续两次失败停下报警等用户决定。训练写进 /tmp、DA 单线程（`nnUNet_n_proc_DA=0` 出现在子进程 environ）、输出目录不在预注册路径下，均视为启动失败立即停并汇报。日志：laptop worktree `logs/seedpairs-s<seed>-<arm>.log` / `.err.log`、runner 日志 `logs/seedpairs-runner.log`。

## 7. 边界

不推、不合、不开 PR；不改冻结配置原件、原两臂 checkpoint 与既有评估产物；新权重 pending/隔离，不注册进 passed，不动生产库；218 队列数据按 CC-BY-SA 保守处理不再分发；影子走查 GPU 步骤与训练错开，不动 scratch。
