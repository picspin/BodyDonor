# diff 触发清单（M7 Vb V3）

本轮（验证阶段 V1–V6）积累的 diff 教训 → 语义类检查规则清单。每条规则对应
本轮（或验证轮）的一处具体 diff 教训；guard 测试见
`tests/test_v3_diff_trigger_guards.py`（断言规则被违反时测试失败）。

ruff 可覆盖的静态模式进 `pyproject.toml [tool.ruff.lint]`（select 规则）；
语义类规则（需要领域判断、无法静态匹配）落本清单，由 review/guard 测试承接。

## 规则清单（语义类）

### D1. 收敛判定方向类错误（相似度误当差异度）
- **diff 教训**：Item 1——`interaction_metrics` 旧口径用 `perStepDeltaDice`
  （ΔDice 越大越"收敛"），方向反转：收敛步数按"相似度"（1−Dice）计，
  不是"差异度"。修复后 `1−Dice < τ` 连续 consecutive 步才收敛
  （设计稿 §4.1.1）。
- **规则**：凡新增收敛/相似度/差异度判定，须先声明方向（值越大是越相似
  还是越不同），并用单调性属性测试钉住方向（值抬高后触发步数不晚于原序
  列=相似度方向；永不收敛分支=差异度方向）。
- **guard**：`tests/test_interaction_metrics.py::TestConvergenceProperties`
  （`test_dice_one_always_converges` / `test_dice_zero_never_converges` /
  `test_all_unstable_never_converges`——方向反了这三个全红）。

### D2. scope 里混批次标识
- **diff 教训**：Item 4 / 设计稿 §3.3——早期评估口径把例数写进 scope 标识
  （`adaptation-institution-<n>-cases` 形态），批次大小与适用范围两种语义
  混在一个字符串里；已废止：scope 只写适用范围（任务/模态/类别），批次
  另用 run/batch ID（`research_eval_runs.run_id` / `job_id` 前缀）。
- **规则**：配置或报告里出现的 scope 值不得内嵌例数/批次计数；批次维度
  （第几轮、多少例）走独立 run/batch 字段，两个维度不合并。
- **guard**：`tests/test_v3_diff_trigger_guards.py::TestScopeNoBatchMix`
  （research_eval.yaml 的 scope 值不含 `-cases` 后缀/内嵌计数）。

### D3. 改 source 名拿准入
- **diff 教训**：设计稿 §2.2 / S7 阴性对照——仅把 `MaskVersion.source` 改成
  `institution_local`（或任何新名称）不得获得蒸馏训练集准入；准入判定须
  同时查数据来源维度与用途授权记录。
- **规则**：蒸馏准入白名单（`distill_data.ALLOWED_TRAIN_SOURCES`）是封闭集；
  新来源名进训练集必须先过注册表+用途授权，改名字不是路径。
- **guard**：`tests/test_v3_diff_trigger_guards.py::TestSourceRenameNoAdmission`
  （`check_distill_source("institution_local")` = `(False, …)`，阴性对照）。

### D4. determinant 变号当手性证据
- **diff 教训**：Item 4——已废止的 S5 错误构造"仅改变 affine determinant"
  来构造手性错误 case：负 determinant 本身不代表错误（正确 case 也有负
  determinant），几何拒收依据是"数组索引→物理坐标"映射失配，不是行列式
  符号。修复后几何校验 determinant 符号无关（`geometry_check` 硬红线）。
- **规则**：几何校验新增判定不得以 determinant 符号（或"疑似手性反了"）
  为由拒收或自动 flip；拒收依据须是像素级/映射级证据。
- **guard**：`tests/test_geometry_check.py::test_negative_determinant_passes`
  （负 determinant 但对应正确的 case 必须通过）+
  `TestConvergenceProperties` 同文件的 determinant 符号无关属性测试。

### D5. 未审核区域当真值
- **diff 教训**：Item 2 / 设计稿 §3.4——部分审核的 mask 若整幅进损失/偏好
  比较，未审核区域会变成伪真值；三区记录（domain/replace/deletable/
  unreviewed）把未审核区显式分离，训练侧只能消费 reviewed
  （replace ∪ deletable）。
- **规则**：任何进损失计算/偏好比较/训练集的 mask 侧车，须携带
  reviewedMask 且消费侧只读 reviewed 区域；未审核区域不进比较。
- **guard**：`tests/test_v3_diff_trigger_guards.py::TestUnreviewedNotGroundTruth`
  （`reviewed_mask` 不含 unreviewed 体素；全 unreviewed 时 reviewed 全零）。

### D6. 直调 run_total 绕过运行配置校验
- **diff 教训**：设计稿 §12 / 摸底报告——`scripts/qc_coldstart.py`、
  `eval/evaluate_holdout.py`、`scripts/run_distill_teacher_inference.py`
  三处独立入口直调 `run_total`，完全绕过 ingest 路径的 trial 计数；
  §12 显式研究评估配置落地后，这三个入口已接 `load_research_eval()`
  校验 + run 维度审计（`log_run_line`），fail-closed。
- **规则**：新增直调 `run_total` 的独立入口（不经 app/cli）须接
  研究入口运行配置校验（`load_research_eval`）+ 独立审计（`log_run_line`
  或 `record_research_run`），不得裸调。
- **guard**：`tests/test_v3_diff_trigger_guards.py::TestDirectRunTotalWiring`
  （三个既有入口源码含 `load_research_eval` 引用——新入口漏接时此测试
  模式可复制；扫描 scripts/eval 直调入口）。

## ruff 层（静态可覆盖）

`pyproject.toml [tool.ruff.lint]` select 已含 `B`（bugbear）与 `SIM`；
本轮 diff 教训中可静态匹配的：
- D1 类方向错误、D4 几何构造、D5 区域语义均需领域判断，不进 ruff；
- 静态可守的边界（未用变量/可疑比较）已由 `F`/`B` 覆盖，无新增项。
