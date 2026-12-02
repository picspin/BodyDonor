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

## 第二轮续跑新增（2026-12-01，submit-nni 接线 + 6 nit 轮）

### D7. allowlist 绕行硬编码默认清单
- **diff 教训**：nit b——`ingest()` dicomweb 分支的 allowlist 校验在非显式
  `OnPremLimits` 入参时回退硬编码默认 `OnPremLimits()`（含 dicomweb），
  部署方 config/settings.yaml 的 restrictive 清单只在会话路径
  （`InstitutionSession._check_allowed`）强制，直接调用可绕过部署配置。
- **规则**：安全清单（ingest allowlist、许可白名单等）的默认回退须读
  部署方配置（`_deployed_settings()` 模式：load_settings 默认路径，测试
  可 monkeypatch），不得回退代码内硬编码默认值；显式入参与会话路径同一
  强制口径。
- **guard**：`tests/test_wiring_nits.py::TestAllowlistDirectCallEnforced`
  （restrictive 清单直接调用拒收、会话路径既有强制回归、默认配置不因
  allowlist 拒收）。

### D8. frozen dataclass 字段经 object.__setattr__ 注入
- **diff 教训**：nit c——`DicomwebRef._pixel_dir` 经 `object.__setattr__`
  注入（frozen dataclass 绕行），5 处调用点 + `getattr` 软读；注入路径
  绕过类型检查与 dataclass 字段契约，漏注入只在中途报错。
- **规则**：frozen dataclass 的新增携带数据一律走显式字段（默认值 +
  显式传参），不得 `object.__setattr__` 注入；已注入字段退役时全部调用点
  同步改传参（grep `object.__setattr__` 清零）。
- **guard**：`tests/test_wiring_nits.py::TestPixelDirExplicitParam`
  （字段在 dataclass fields 列表、kwarg 可传、frozen 语义不变）+
  `grep -c "object.__setattr__" src/` = 0。

### D9. 逐轴 shortcut 对斜向 orientation 不完备
- **diff 教训**：nit d——像素抽检 flip 判据 `flip_rows=iop[0]<0 /
  flip_cols=iop[4]<0` 逐轴固定位置 shortcut：对行 x 分量为负或斜向列分量
  为负的 orientation 误翻转，正确转换的 series 被拒收（probe 实测 3 种
  orientation 误翻）。逐分量点积（affine 列 vs -IOP 轴）对 12 种轴向/斜向
  orientation 全部与事实一致。
- **规则**：方向/符号判定不得取固定轴位分量（iop[0]/iop[4]），须按逐分量
  符号比对（点积/全分量取负不变式）；新 orientation 判据须参数化测试覆盖
  轴向 + 斜向 + 负分量 case。
- **guard**：`tests/test_geometry_check.py::
  test_flip_per_component_all_iop_orientations_pass`（10 种 orientation
  参数化）。

### D10. 双路径预览切片按文件名排序取层
- **diff 教训**：nit f——`_build_dicom_series` 预览（pixel_data/hu_range）
  取 `items[0]` = 文件名排序首个；文件夹导入（sliceNNNN.dcm）与 dicomweb
  导入（SOP-UID.dcm）落盘文件名不同，同一 series 两路预览取到不同层
  （实测 hu_range 失配）。
- **规则**：多路径共享的取样（预览层、HU 范围、统计抽样）不得依赖落盘
  文件名顺序，须按几何/语义排序（法向投影降序，与 `_sort_by_normal_
  descending` 同惯例）；差分测试须有"文件名序与几何序相反"的构造。
- **guard**：`tests/test_v5_differential.py::TestIngestOutputDifferential::
  test_preview_slice_same_both_paths`（逆序落盘构造，两路 hu_range 相等）。

### D11. Session 事务包裹错误（engine.begin() 不提交被回滚）
- **diff 教训**：nit e——落库首版用 `engine.begin()` 包裹 `Session`：
  `session.flush` 不经 `engine.begin()` 的连接，`session.close()` 无提交
  即回滚，DB 零行（探针实测）。仓库既定模式是 `Session(conn)` +
  `s.commit()`。
- **规则**：SQLAlchemy 落库一律用 `with engine.connect() as conn:
  Session(conn)` + 显式 `commit()`；不得用 `engine.begin()` 包裹 Session
  （事务主体错位）。写后断言须经新连接回读（不读同一 Session 缓存）。
- **guard**：`tests/test_wiring_nits_e.py` 三入口 DB 行断言（经新连接
  回读；事务模式错了即 0 行红）。

## 第三轮新增（2026-12-02，PR #11 评审修复轮）

### D12. 几何约定自洽假阳性（P1-1）
- **diff 教训**：`geometry_check._expected_affine` 方向列三全负（`diag(-1,-1,-1)`）而 origin 列是 (-x,-y,+z)（`diag(-1,-1,1)` 形态），自相矛盾；正确转换在斜向 IOP 下被三项校验全部拒收，错误约定直构的产物反而全过（自洽假阳性）。另两处：`_expected_pixel_axis` 用 RAS 步进向量直接投影 LPS IPP；层间步进 `dot(d, normal_ras)` 用 LPS d 与 RAS normal 混点积。
- **规则**：几何转换与校验不得同源自证；新几何约定须用独立坐标参考交叉验证（非方形/非等间距/斜向样本），且须有"错误约定被拒收"的阴性对照。
- **guard**：`tests/test_geometry_check.py::TestDicomToRasConvention`。

### D13. 会话临时目录不得承载已提交产物（P1-2）
- **diff 教训**：submit-nni 把 MaskVersion 文件写在会话临时目录，`end_session` 整树删除；DB 仍有 2 个 MaskVersion，文件均不存在；`review_mask` 因绝对 key 报 ValueError。
- **规则**：已提交的修正结果（合并 mask、审核区域、sidecar）须落持久存储、写有效相对 key；`end_session` 只删原影像、转换影像及临时草稿；DB 行不得悬空。
- **guard**：`tests/test_review_api.py::TestSessionSubmitPersistence`。

### D14. 强度缩放不得丢弃（P1-3）
- **diff 教训**：会话物化直接 `.astype(np.int16)`，忽略 RescaleSlope/Intercept（存值 1000、slope 0.5、intercept -1024 应得 -524，实得 1000），unsigned 超 int16 值回绕。
- **规则**：DICOM→NIfTI 须逐层应用 modality scaling，数值类型按缩放后取值选（整数 int16/int32、小数 float32）；校验须读缩放后的实际物化产物。
- **guard**：`tests/test_institution_session.py::TestSessionIntensityScaling`。

### D15. 测试不得写真实路径（P1-4）
- **diff 教训**：distill 测试调 `main()`，实测记录写到真实路径 `~/data/BodyDonor/nnUNet_raw/distill_teacher_inference.json`（每次跑都覆盖）。
- **规则**：脚本/入口的输出路径须可注入（CLI 参数或显式参数）；测试断言全部写入在 tmp 内，且真实路径字节不变；不通过改 HOME 隐藏问题。
- **guard**：`tests/test_wiring_nits_e.py::test_distill_main_loop_persists_run_record`。

### D16. 多序列须按 series 精确选择（P2-5）
- **diff 教训**：`run_geometry_checks` / `materialize_series_nifti` 用 `pixel_dir`=整个像素目录 + `report.series[0]`；第二序列查第一序列的 SOP UID → KeyError。
- **规则**：扫描须限定目标 series 目录，报告条目须按 series_uid 精确选择；不得用 `report.series[0]` 默认首条。
- **guard**：`tests/test_institution_session.py::TestSessionMultiSeries`。

### D17. 审核产物须按版本唯一键持久化（P2-6）
- **diff 教训**：不同 MaskVersion 共享 `reviewed_mask.nii.gz` 固定路径，第二次提交覆盖旧版本引用的文件字节。
- **规则**：审核区域及删除意图按 MaskVersion 唯一键持久化并保留哈希，历史版本不可覆盖；版本化 key 变更须有差分测试（除 key/哈希外其余行为一致）。
- **guard**：`tests/test_review_api.py::TestSessionSubmitPersistence::test_reviewed_mask_versioned_keys` + `TestSubmitNniLabelContract::test_storage_path_unchanged_except_reviewed_key`。

### D18. 研究预算须三入口统一（P2-7）
- **diff 教训**：eval 与 coldstart 只加载配置和写审计，未调用 `check_research_budget`；max_cases=1 的探针仍执行两个独立输入。
- **规则**：新增直调推理入口须接 `check_research_budget`；批次共享一个 seen 集；拒绝在推理前（check 在 log/DB/推理之前）；重试同一输入不重复计。
- **guard**：`tests/test_wiring_nits_e.py::TestResearchBudgetEnforced`。

### D19. 影像读路径须与写路径同分流（P1-2 image route）
- **diff 教训**：`review_image` 对 `storage_key` 为空的会话 series 直接 404，会话存活也读不到原影像。
- **规则**：读原影像的路径须与 submit-nni 同款会话分流（会话存活经会话契约读，过期/不存在才 404 且报错明确）；不得只判 `storage_key` 为空就 404。
- **guard**：`tests/test_review_api.py::TestSessionSubmitPersistence::test_session_image_route_alive`。

## ruff 层（静态可覆盖）

`pyproject.toml [tool.ruff.lint]` select 已含 `B`（bugbear）与 `SIM`；
本轮 diff 教训中可静态匹配的：
- D1 类方向错误、D4 几何构造、D5 区域语义均需领域判断，不进 ruff；
- 静态可守的边界（未用变量/可疑比较）已由 `F`/`B` 覆盖，无新增项。

## follow-up 新增（2026-12-02，PR #12，评审修复 follow-up，P2-8/P2-9）

D1–D19 已随 PR #11 合入 main；D20/D21 为本 PR 新增。

### D20. --keep-server 不得删服务数据（P2-8）
- **diff 教训**：`run_chain.sh` 的 `cleanup()` 在 `KEEP_SERVER=1` 时不杀 uvicorn，但无条件 `rm -rf "$TMPD"`——服务还活着，临时 DB 和数据已被删。
- **规则**：保活路径不得删工作目录；退出时输出工作目录位置与停止/清理指令；清理只发生在显式停止服务后（非保活分支）。
- **guard**：`tests/test_run_chain_keep_server.py`。

### D21. 走查文档须显式 scratch 隔离（P2-9）
- **diff 教训**：影子走查剧本只隔离 DB（worktree 副本），仍指向共享 data 目录；默认 storage 在该目录下，导入/分割/修正都写进去。
- **规则**：涉写的操作文档须显式 scratch 设置，同时隔离 DB、data_dir、storage、临时目录和 QC 配置；公开原始输入只读引用；收尾还原本地配置并删除 scratch。
- **guard**：`tests/test_v3_diff_trigger_guards.py::TestShadowWalkthroughScratch`。
