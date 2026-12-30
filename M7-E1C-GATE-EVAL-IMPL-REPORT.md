# M7-E1C 门禁集 W/U 对照评估 — 实施报告

日期 2026-12-16。分支 `feat/m7-e1c-fulltrain-fix`。第二轮（口径已由协调方拍板）在前，第一轮停机报告原文保留在后。

# 第二轮：开跑结果

## 结论先行（主口径 = 现行门禁规则，checkpoint_final）

| | mean Dice（15 类等权） |
|---|---|
| **W**（nnUNetTrainer_BDWeighted） | **0.8029** (0.802950) |
| **U**（nnUNetTrainer_BDIdentity） | **0.8032** (0.803209) |
| **W − U** | **−0.0003** (−0.000260) |
| 参考：S0 学生（同集同代码同规则，样本内开发指标） | 0.8014 |

- **回归线**：冻结配置 `acceptance.regression_line = {metric: in_scope_15_mean_dice_on_gate, arm: w, threshold: 0.8014}`。W = 0.8029 ≥ 0.8014，**过线**（+0.0015）。
- **W vs U**：差 −0.0003，单种子下无法区分。按冻结配置 `insufficient_evidence` 条目，判为**证据不足**：加权在这个门禁集上看不出收益，也看不出损害。
- 两臂绝对门禁（mean ≥ 0.75、支持 ≥10 的类不低于 0.5、无整类漏检）**全部通过**，failures 为空。
- 附报 v2 `empty_empty_eq_1`：W 0.8090、U 0.8139，W−U = **−0.0049**，几乎全部来自 prostate（−0.0611）。原因见下文。

## 口径与拍板依据

按协调方第二轮拍板：
1. 主口径沿用现行门禁规则：只计 GT 出现的 (case, class)；GT 有、预测空记 0；GT 无的格子整格排除。逐类均值（分母 = 该类 GT 出现的病例数），再 15 类等权平均。label 15 按 prostate/uterus 合并类评分（支持 18）。
2. 计分复用现有函数链：`split_pred`（新增可选 `out_dir` 参数做按臂隔离，默认行为不变）→ `dice_one_case` → 与 `evaluate_student_holdout.main` 逐行同义的 gt_classes 累加（`eval/e1c_gate_eval.py` `score_arm` 中 `# ↓ … # ↑` 标注段，对应 `evaluate_student_holdout.py` main 中 `mean, per_class = dice_one_case(...)` 及其后 `for cls in gt_classes:` 四行累加）→ `in_scope_gate_inputs` → `evaluate_gate`。
3. **等价性自证**：开跑前用同一驱动的 `score_arm` 对 S0 旧预测（`student_holdout/pred/`，只读，拆分写到 /tmp）重算，得 **0.801378 → 0.8014**，与历史值一致。该次只做自检，W/U 计分不读旧预测。
4. **交叉核对**：`score_arm` 末尾用逐格原始计数（gt/pred/intersection）独立复算主口径（`gt_present_rule`），逐类与总 mean 跟函数链结果的差异断言 < 1e-9，两臂均通过。

## 主口径逐类表（final）

| 类 | 支持数 | W | U | W−U |
|---|---|---|---|---|
| spleen | 29 | 0.9432 | 0.9293 | +0.0139 |
| kidney_right | 29 | 0.9244 | 0.9215 | +0.0028 |
| kidney_left | 28 | 0.9290 | 0.9289 | +0.0001 |
| gallbladder | 24 | 0.7321 | 0.7431 | -0.0109 |
| esophagus | 30 | 0.7793 | 0.7813 | -0.0020 |
| liver | 30 | 0.9363 | 0.9446 | -0.0083 |
| stomach | 29 | 0.8716 | 0.8733 | -0.0017 |
| aorta | 30 | 0.9092 | 0.9204 | -0.0112 |
| inferior_vena_cava | 30 | 0.8080 | 0.8075 | +0.0005 |
| pancreas | 29 | 0.7390 | 0.7405 | -0.0016 |
| adrenal_gland_right | 30 | 0.7275 | 0.7207 | +0.0068 |
| adrenal_gland_left | 30 | 0.6723 | 0.6791 | -0.0068 |
| duodenum | 28 | 0.6373 | 0.6341 | +0.0032 |
| urinary_bladder | 24 | 0.8246 | 0.8225 | +0.0022 |
| prostate | 18 | 0.6104 | 0.6012 | +0.0092 |

- **逐类最大正差**：spleen +0.0139，prostate +0.0092，adrenal_gland_right +0.0068。
- **逐类最大负差**：aorta −0.0112，gallbladder −0.0109，liver −0.0083，adrenal_gland_left −0.0068。
- **下限检查**（支持 ≥10 且 <0.5）：两臂都没有。最低的类是 prostate（W 0.6104 / U 0.6012），其次 duodenum。
- **整类漏检**：两臂都没有。
- **单例 Dice=0（in-scope）**：s0209 是 W 的低点（stomach/duodenum/pancreas/IVC/bladder/adrenal 多类 0），U 同样多类 0（但 U 的 stomach 不为 0）。prostate=0 出现在 amos_0004/0011/0014/0015，两臂相同，这 4 例都是女性 uterus。amos_0006：W 的 pancreas 为 0，U 的 pancreas 和 duodenum 为 0。

## 逐例 mean 分布（主口径定义）

定义：该例 GT 中出现的 in-scope 类，其 Dice 的均值（GT 缺席类不计）。**不是** `dice_one_case` 返回的 per-case mean，后者还计入 GT 缺席类的假阳性。

| | mean | median | p10 | p25 | min | max |
|---|---|---|---|---|---|---|
| W | 0.8027 | 0.8373 | 0.7100 | 0.7670 | 0.0482 (s0209) | 0.9441 |
| U | 0.8036 | 0.8364 | 0.7065 | 0.7707 | 0.0866 (s0209) | 0.9405 |

逐例值全集见 summary `primary.per_case_mean`。s0209 是已知的 orthofix 例，两臂都几乎全错。

## 附报 1：v2 `empty_empty_eq_1`（同批预测重算）

450 格全计分：双空 = 1.0，单边空 = 0.0，逐类分母 30，15 类等权。W **0.8090**，U **0.8139**，W−U **−0.0049**。

| 类 | W | U | W−U |
|---|---|---|---|
| spleen | 0.9117 | 0.9316 | -0.0199 |
| kidney_right | 0.9269 | 0.9242 | +0.0027 |
| kidney_left | 0.9337 | 0.9336 | +0.0001 |
| gallbladder | 0.7857 | 0.7611 | +0.0246 |
| esophagus | 0.7793 | 0.7813 | -0.0020 |
| liver | 0.9363 | 0.9446 | -0.0083 |
| stomach | 0.8426 | 0.8442 | -0.0017 |
| aorta | 0.9092 | 0.9204 | -0.0112 |
| inferior_vena_cava | 0.8080 | 0.8075 | +0.0005 |
| pancreas | 0.7477 | 0.7492 | -0.0015 |
| adrenal_gland_right | 0.7275 | 0.7207 | +0.0068 |
| adrenal_gland_left | 0.6723 | 0.6791 | -0.0068 |
| duodenum | 0.6615 | 0.6585 | +0.0030 |
| urinary_bladder | 0.8264 | 0.8247 | +0.0017 |
| prostate | 0.6662 | 0.7274 | -0.0611 |

与主口径的差异全部落在 32 个 GT 缺席格上。其中假阳性格：W 6 个（s0209 spleen；s0321/s0495/s0797 prostate；s0556 bladder；amos_0010 stomach），U 4 个（s0495 prostate；s0556 bladder；amos_0010 stomach；amos_0021 gallbladder 14 体素）。prostate 在 GT 缺席的 12 格里，W 有 3 格假阳性、U 有 1 格，因此 v2 下 prostate W−U = −0.0611，主导了总差。

## 附报 2：prostate 男性子集

AMOS 门禁例中 Patient's Sex = M 且 label 15 存在的 9 例：amos_0001/0005/0006/0007/0010/0017/0019/0021/0023（元数据 `~/data/BodyDonor/amos22_meta/labeled_data_meta_0000_0599.csv`）。

| | prostate Dice（9 例均值） |
|---|---|
| W | 0.7570 |
| U | 0.7469 |
| W−U | +0.0101 |

ts_public 有 prostate GT 的 4 例（s0045/s0147/s0319/s0662）性别未知，单独列出、不并入：W 0.8970，U 0.8942。合并类 18 例里另外 5 例是女性 uterus（amos_0004/0011/0014/0015/0016），其中 4 例两臂都是 0，这是合并类 prostate 只有约 0.6 的主因。

## 附报 3：checkpoint_best（secondary）

在 final 主结果落盘后顺手跑完，**仅作次要参考**：独立目录 `e1c_gate_eval/{w,u}/{pred,split}_best/`，与主口径完全相同。结果文件为 `eval/e1c_gate_eval_{per_cell,summary}_best.json`。

| | 主口径 | v2 |
|---|---|---|
| W best | 0.8024 | 0.8041 |
| U best | 0.8033 | 0.8139 |
| W−U | −0.0010 | −0.0098 |

两臂绝对门禁都通过，W best 也在 0.8014 之上。运行窗口：W 10:48:10–11:14:16，U 11:14:20–11:38:59，每臂 30 个文件，checkpoint sha 与上表一致。方向和 final 一致：主口径下差异可忽略，v2 下 U 略优。

## 0.7616 更正说明（防误用）

0.7616 是 **AMOS MRI 30 例上 TotalSegmentator `total_mr` 教师**的门禁 mean（`eval/mri_gate.txt`，case_ids_hash c53139780e87da33，14 类，prostate 列为 teacher_only）。它与本次的 CT 门禁集、nnU-Net 学生、15 类口径完全不同。按 M7-NEXT-PLAN D9，它只能用于 MR 链路回归检查，**不能用于验收 CT 学生，也不能作为 W/U 的对照**。本次唯一的参考基线是 0.8014。

## Provenance

| 项 | 值 |
|---|---|
| W checkpoint_final | `~/data/BodyDonor/nnUNet_results_e1c/w/Dataset501_BodyDonorDistill/nnUNetTrainer_BDWeighted__nnUNetPlans__3d_lowres/fold_0/checkpoint_final.pth` sha256 `0ad36f65e7d1b1ddb5fe0c61ad213b184fca959a1a9a60bcba0fe736ec6083eb`（推理前后一致） |
| U checkpoint_final | `…/u/…/nnUNetTrainer_BDIdentity__nnUNetPlans__3d_lowres/fold_0/checkpoint_final.pth` sha256 `2705338a20c6e7e9dca3049ce21462734ebdfab6a2e436f50fab0813f8457e3f`（推理前后一致） |
| W checkpoint_best sha256 | `201a06fb28a1f04fe9d1a0c51a354849c921d2c9df3f31e0f9a0044800de00a2` |
| U checkpoint_best sha256 | `febea770e050ed09473a1f36ff84d8ddb0e381952c1dce449bacc98f49e2f802` |
| 门禁集 | `eval/holdout.txt` sha256 cbce6f5e…c869，n=30，case_ids_hash 218a663e218d4ce7（开跑前与计分时各核一次） |
| 冻结配置 | sha256 0ae1c711…6315，开跑前 09:56 一次，计分时前后各一次，均一致 |
| 开跑前目录 | `~/data/BodyDonor/e1c_gate_eval/` 不存在（09:56 `ls` 留证）；GPU 无计算进程，`.gpu.lock` 不存在 |
| W 预测 | `~/data/BodyDonor/e1c_gate_eval/w/pred_final/` 30 个；运行窗口 09:56:47–10:22:29，文件 mtime 全部在窗口内（计分时断言） |
| U 预测 | `~/data/BodyDonor/e1c_gate_eval/u/pred_final/` 30 个；运行窗口 10:22:49–10:47:53，mtime 全部在窗口内 |
| 拆分 | `~/data/BodyDonor/e1c_gate_eval/{w,u}/split_final/<case>/` |
| 输入 | `…/{w,u}/input_final/<case>_0000.nii.gz` symlink：原图为 `ct_lite/images`、`amos22_subset/train/imagesTr`；s0209 用既有 `student_holdout/_orthofix/s0209.nii.gz`（与 S0 推理同规则，只读复用）。实际目标见 `predict_final.json.inputs` |
| GT | ct_lite `masks/<case>.nii.gz`、AMOS `labelsTr/<case>.nii.gz`（`_paths_for` 同源，summary `provenance.gt_paths`） |
| 每臂推理记录 | `~/data/BodyDonor/e1c_gate_eval/{w,u}/predict_final.json`（命令、env、时间窗、mtime、checkpoint 前后 sha），已内嵌到 summary `provenance.predict` |
| GPU 锁 | `bodydonor.gpu_lock.acquire(~/data/BodyDonor/.gpu.lock, reason=batch, task=student, job=e1c-gate-eval-<arm>-<ckpt>)`，每臂整段持锁、串行 W→U，跑完释放（日志有获得/释放行） |

实际推理命令（W；U 把 `-tr` 换成 `nnUNetTrainer_BDIdentity`、目录换成 u）：
```
~/work/BodyDonor/.venv-nnunet/bin/nnUNetv2_predict -i ~/data/BodyDonor/e1c_gate_eval/w/input_final \
  -o ~/data/BodyDonor/e1c_gate_eval/w/pred_final -d 501 -c 3d_lowres -f 0 -tr nnUNetTrainer_BDWeighted \
  -chk checkpoint_final.pth -npp 1 -nps 1 -device cuda --disable_progress_bar
```
env：`nnUNet_raw=~/data/BodyDonor/nnUNet_raw`、`nnUNet_preprocessed=~/data/BodyDonor/nnUNet_preprocessed`、`nnUNet_results=~/data/BodyDonor/nnUNet_results_e1c/{w,u}`、`nnUNet_compile=false`、`nnUNet_def_n_proc=1`（以上同 `NNUNET_ENV`，只换 results），另加 `nnUNet_extTrainer=<worktree>/scripts` 和 `PYTHONPATH=<worktree>/src:<worktree>/scripts`。这两项是 nnU-Net 推理按 checkpoint 中的 trainer 名重建网络所必需的，日志确认 `Using trainer 'nnUNetTrainer_BDWeighted' from: …/scripts`。`-chk checkpoint_final.pth` 是 nnU-Net 默认值，显式写出。TTA 默认开，无后处理。

驱动命令：
```
PYTHONPATH=src:. ~/work/BodyDonor/.venv/bin/python eval/e1c_gate_eval.py predict --arm w   # 1542s
PYTHONPATH=src:. ~/work/BodyDonor/.venv/bin/python eval/e1c_gate_eval.py predict --arm u   # 1504s
PYTHONPATH=src:. ~/work/BodyDonor/.venv/bin/python eval/e1c_gate_eval.py score
```
日志：`~/work/bodydonor-plans/e1c-gate-eval-logs/`。

## 已知限制

- 单种子（12345）、单折（fold 0）。|W−U| = 0.0003 远小于种子间的典型波动，不能据此说哪臂更好；要下结论需按冻结配置补成对种子。
- 30 例、每类支持 18–30，逐类差 ±0.01 量级都在噪声内。
- 0.8014 和本次 W/U 都是**样本内开发指标**（M7-S2 标注：门禁 30 例参与过蒸馏名单排除），不是独立测试集泛化估计。
- prostate 合并类含 5 例 uterus，类值偏低，男性子集只有 9 例。
- s0209 两臂近乎全错（orthofix 例），拉低了两臂的逐例最低值，对 W−U 的影响对称。
- 实验权重保持 pending：未注册、未入库、未进 passed。

## 代码改动

- `eval/e1c_gate_eval.py`（新）：`predict` / `score` 两个子命令的驱动，按臂、按 checkpoint 隔离目录；预测目录非空时拒绝覆盖或复用；计分时断言 30 个文件、mtime 落在运行窗口内、checkpoint sha 与推理时一致、冻结配置 sha 前后一致、回归线阈值与 yaml 一致。
- `eval/evaluate_student_holdout.py`：`split_pred` 新增可选 `out_dir`（默认 None 时行为不变）。
- `tests/test_e1c_gate_eval.py`（新）：两种空类规则聚合各一条 + 预测目录非空拒绝一条。
- `eval/.gitignore`：按现有白名单方式放行驱动脚本和结果 JSON（不改其他规则）。

# 第一轮停机报告（原文保留）

## （第一轮标题）M7-E1C 门禁集 W/U 对照评估 — 停在开跑前：口径不一致 ×2

日期 2026-12-16。分支 `feat/m7-e1c-fulltrain-fix`，HEAD `36e5951`（未变，无代码改动、无提交）。
**未跑推理、未持 GPU 锁、未建 `~/data/BodyDonor/e1c_gate_eval/`**。W/U 数字：无。

## 结论先行

按任务书两条显式停止条件停下：

1. **空类规则不一致**（任务书口径 3）：`evaluate_gate` 路径实际**不是** `empty_empty_eq_1`。
2. **0.7616 基线不同口径**（任务书口径 1）：0.7616 是 **AMOS MRI 教师（TS total_mr）门禁**，与本次 CT 门禁集学生评估不同集、不同模型、不同类表。

两条都需要协调方/用户定口径后才能开跑。下面是证据和已完成的核对。

## 已完成的核对（开跑前）

| 项 | 期望 | 实测 | 判定 |
|---|---|---|---|
| `config/e1c_frozen_config.yaml` sha256 | 0ae1c711…6315 | 0ae1c71109bda98f266c27e79abd9f963f2e747f56213a38542a86571ce36315 | 一致（只读，未改） |
| `eval/holdout.txt` sha256 | cbce6f5e…c869 | cbce6f5e762a282b2f6ea9496a3e25bd9eedb8388d5ed6ef5eb72402d6a8c869 | 一致 |
| 病例数 | 30 | 30（ts_public 15 + amos 15） | 一致 |
| case_ids_hash | 218a663e218d4ce7 | 218a663e218d4ce7 | 一致 |

case_ids_hash 算法（`src/bodydonor/holdout.py:55`）：`sha256("\n".join(sorted(case_ids)).encode("utf-8")).hexdigest()[:16]`，case_ids 取 `load_holdout()` 每行第一列。

两臂 checkpoint 均存在（final：W 2026-12-14 17:23、U 2026-12-16 09:09；未计算 sha256，开跑时再算）。

## 停止原因 1：空类规则

实际代码路径（`eval/evaluate_student_holdout.py` main + `eval/evaluate_holdout.py:dice_one_case` + `src/bodydonor/holdout.py:evaluate_gate`）：

- `dice_one_case`：逐类 `2|P∩G|/(|P|+|G|)`；**P、G 均空 → `continue`（不记分）**。
- 累加循环只遍历 `gt_classes`（该例 GT 中出现的类）：
  - GT 有、预测空 → 0.0（计入）
  - GT 有、预测有 → 正常 Dice
  - **GT 无、预测有（假阳性） → 不计入**（该类本例不进分子也不进 case_count）
  - GT 无、预测无 → 不计入
- 即实际规则 = **"GT 缺席的 (case, class) 排除"**，不是协议 v2 `empty_empty_eq_1`（双空=1.0、单边空=0.0）。

两者差异：v2 规则下双空记 1.0、仅预测有记 0.0；现行代码两者都排除。差异只落在 GT 缺席的格子上，数量：

**门禁 30 例 × 15 类 = 450 格中 GT 缺席 32 格**（GT 实测）：

| case | GT 缺席类 |
|---|---|
| s0071 | gallbladder, urinary_bladder, prostate |
| s0209 | spleen, kidney_right, kidney_left, gallbladder, prostate |
| s0321 | gallbladder, prostate |
| s0338 | kidney_left, gallbladder, pancreas, duodenum, urinary_bladder, prostate |
| s0392 | urinary_bladder, prostate |
| s0447 / s0495 / s0723 / s0797 | prostate |
| s0556 | urinary_bladder, prostate |
| s0847 | gallbladder, duodenum, urinary_bladder, prostate |
| amos_0009 | urinary_bladder, prostate |
| amos_0010 | stomach |
| amos_0021 | gallbladder |

prostate 有 12 格 GT 缺席，按现行规则学生在这些例里的 prostate 假阳性不扣分；换 v2 规则会改变 prostate 逐类数和总 mean。

另注：`empty_empty_eq_1` 在仓库里只出现在 e1a 权重 manifest（教师 vs 学生 raw_dice，`docs/M7-E1A-PROTOCOL.md:49`），门禁评估代码从未用过它。0.8014 是在现行"GT 缺席排除"规则下得到的（M4，同一代码路径），所以**若与 0.8014 回归线同口径比较，就应沿用现行规则**——这与任务书要求的 v2 规则冲突，需要定一个。

## 停止原因 2：0.7616 不同口径

出处：`~/work/bodydonor-plans/N1-PHASE2B-REPORT.md:66`、`M7-NEXT-PLAN.md:15,139`。
- 集：`eval/mri_gate.txt`（AMOS22 **MRI** 30 例，case_ids_hash `c53139780e87da33`），不是 `eval/holdout.txt`（CT，218a663e218d4ce7）。
- 模型：TotalSegmentator `total_mr` **教师**，不是 nnU-Net 学生。
- 类：AMOS MRI 14 类（prostate 列为 teacher_only，不进 mean）。
- M7-NEXT-PLAN §1 D9 已定："AMOS MRI / CHAOS 只作 MR 链路回归检查，不能拿来验收 CT 学生"。

因此 0.7616 不能作为本次 W/U 的参考基线。建议改用的同口径参考：**0.8014**（S0 学生，同 CT 门禁集、同代码路径、同 15 类、同"GT 缺席排除"规则；M7-S2 已改标为"样本内开发指标"，因为门禁 30 例同时参与了蒸馏名单排除）。

## 已查清、待开跑时使用的口径（供拍板参考）

- **聚合**：逐例逐类 Dice →（只对该例 GT 出现的类）逐类求和 / 逐类 case 数 → 逐类均值 → **15 类等权平均** = mean_dice。不是病例均值。（`evaluate_gate` holdout.py:274-279）
- **类别**：`dataset.json` 15 类（按值 1–15）：spleen, kidney_right, kidney_left, gallbladder, esophagus, liver, stomach, aorta, inferior_vena_cava, pancreas, adrenal_gland_right, adrenal_gland_left, duodenum, urinary_bladder, prostate。`in_scope_gate_inputs` 过滤掉 GT 里 15 类以外的类。这个评估路径里没有 teacher_only_classes 这个概念（那是 MRI 教师门禁的），超范围类只进 `scope_naive` 对照，不进 mean。
- **label 15**：`AMOS_LABEL_MAP[15] = "prostate"`，**直接按合并类评分**，不排除 uterus 病例。门禁集 AMOS 15 例按 AMOS 元数据 Patient's Sex：M 10 / F 5；label 15 存在 14 例 → **9 prostate + 5 uterus**（amos_0004/0011/0014/0015/0016）+ amos_0009（男，无 label 15）。ts_public 有 prostate GT 4 例（s0045/s0147/s0319/s0662）。prostate 支持数合计 18，其中 5 例实为 uterus。0.8014 也是这个口径。
- **推理设置（既往）**：`nnUNetv2_predict -d 501 -c 3d_lowres -f 0 -tr nnUNetTrainer -npp 1 -nps 1 -device cuda --disable_progress_bar`，默认 checkpoint_final、默认 TTA（镜像开），无额外后处理；env = `run_nnunet_stage2b.NNUNET_ENV`（nnUNet_results 指旧目录）。W/U 要换成 `-tr nnUNetTrainer_BDWeighted` / `nnUNetTrainer_BDIdentity`，`nnUNet_results` 指 `nnUNet_results_e1c/{w,u}`，其余不变。

## 隔离机制现状（陷阱已确认，未修）

- `student_predict_isolated` → `_infer_case` 只接受 `out_dir == PRED_DIR` 且无注入，然后调 `student_predict`。后者硬编码 `-tr nnUNetTrainer` 和旧 `nnUNet_results`，**推理的永远是 S0**，`_ARM_ID` 写死 `"u"`，输出永远落共享 `student_holdout/pred/`。所以它对 W/U 实际上什么都没隔离；cache_key 只防止复用不同键的旧缓存，换不了要推理的 checkpoint。
- `student_holdout/pred/` 现有 30 个 S0 预测，**无 `.cachekey` sidecar**；`split_pred` 也按 `student_holdout/<case>/` 缓存，存在就直接返回，同样共享不分臂。
- 开跑需要最小改动：`student_predict` / `split_pred` 参数化（trainer、results root、pred/split 目录），或者写一个单独驱动脚本直接调 `nnUNetv2_predict` 输出到 `e1c_gate_eval/{w,u}/pred_final/`，再复用 `split_pred` 逻辑 + `dice_one_case` + `in_scope_gate_inputs` + `evaluate_gate`。口径定下来后再动手。

## 需要拍板

1. 空类规则：(a) 沿用现行"GT 缺席排除"（与 0.8014 同口径），v2 `empty_empty_eq_1` 作为附报；还是 (b) 主结果用 v2（这样和 0.8014 就不同口径，回归线比较要另说）。
2. 参考基线：同意把 0.7616 从对照里去掉（或只标"不同集/不同模型，不可比"），用 0.8014 作同口径参考？
3. prostate（含 5 例 uterus）：沿用合并类口径（与 0.8014 一致），另附"仅男性 prostate"逐类数？

## 实际执行的命令（只读）

```
sha256sum config/e1c_frozen_config.yaml eval/holdout.txt; wc -l eval/holdout.txt
PYTHONPATH=src ~/work/BodyDonor/.venv/bin/python -c "from bodydonor.holdout import load_holdout, case_ids_hash; ..."
grep -rn 0.7616 / empty_empty / AMOS_LABEL_MAP（代码与 plans 仓）
python3 读 amos22_meta/labeled_data_meta_0000_0599.csv（门禁 AMOS 15 例性别）
PYTHONPATH=src:. ~/work/BodyDonor/.venv/bin/python <GT 缺席格统计脚本，只读 GT>
```
冻结配置 sha256 结束时与开始时相同（未改动，本轮没有写入任何受控文件；本报告未跟踪、未提交）。
