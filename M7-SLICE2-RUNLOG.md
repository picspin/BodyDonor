# M7 切片 2 实施 RUNLOG（MR 几何修复与独立校准）

依据：`docs/M7-SLICE2-DISPATCH-PLAN.md`（用户 2026-12-30 审查修订版）。分支
`feat/m7-slice2-mr-geometry`，基线 origin/main 3bf1a56（PR #14 合并点）。

## 0. 前置核实（2026-12-31）

- **源 DICOM 完整性：通过**。`~/data/BodyDonor/downloads/n1/chaos/CHAOS_Train_Sets.zip`
  （849.5 MB，`zipfile.testzip()` 返回 None）内含 `Train_Sets/MR/` 20 例 ×
  T1DUAL+T2SPIR，共 3368 个 MR 成员（DICOM + Ground PNG）。已解压至独立目录
  `~/data/BodyDonor/downloads/n1/chaos_src/`（280 MB），不覆盖任何既有产物。
- **40 series 标头齐全**：每个 series 的 DICOM 层数与 Ground PNG 数逐一相等
  （26–50 层；T1DUAL 的 Ground 与 InPhase 文件名逐一对应，与 OutPhase 不对应）。
- **A2 可表示性初测**（40 series，全部）：IOP 逐层唯一（每 series 1 个值）、
  PixelSpacing 逐层唯一、无重复 IPP（无同位置多帧）、层间最大面内位移
  ≤ 1.7e-6 mm、IPP 步进相对均值的最大偏差 ≤ 2.4e-5 mm。结论：全部 40 series
  可由**单一 affine** 精确表示，不需要重采样。
- 环境：主 .venv（pydicom 3.0.2 / nibabel 5.4.2）跑本体与测试；
  `.venv-totalseg` 跑教师推理。GPU：Quadro RTX 5000 空闲（707/16384 MiB），
  无训练进程。

下一步：A0 源 DICOM/GT 对应审计（逐 series 审计文件）。

## 1. 阶段 A：几何修复（A0–A3、A5）

- **A0 审计**：`scripts/rebuild_chaos_mr_geometry.py --src-root ...` 产出
  `~/data/BodyDonor/downloads/n1/chaos_nii_v2/v2_mr_geometry/audit/chaos_<case>_<seq>.json`
  ×40。每份含逐层 `k → source_file/SOPInstanceUID/InstanceNumber/IPP(LPS) → GT PNG`，
  以及 `in_plane_ops=pixels[k].T -> NIfTI[:,:,k]`、`slice_order=IPP 法向投影升序`、
  `mapping_rule=gt_png_same_stem`、`phase`。T1DUAL 一律取 **InPhase**，且 GT 文件茎
  与 InPhase 层逐一相等（对 OutPhase 不相等）——GT 与源 DICOM 的逐层对应先证后用。
  院内入口 `materialize_series_nifti` 已调用 `_expected_affine`，本切片**未改动**。
- **A2 可表示性**（`plan_series`）：40 series 全部 IOP 逐层唯一、PixelSpacing 逐层
  唯一、无重复 IPP、面内位移 ≤1.7e-6 mm、步进偏差 ≤2.4e-5 mm → 全部可由单一 affine
  精确表示，**不需要重采样**。合成测试覆盖 IOP 不一致 / 重复层 / 面内位移 / 缺层
  → 全部拒收（不静默压规则体）。
- **A1 新入口**：`scripts/rebuild_chaos_mr_geometry.py`，产物落
  `~/data/BodyDonor/downloads/n1/chaos_nii_v2/v2_mr_geometry/`（含 `version.json`：
  zip sha256、转换版本、代码/几何模块 sha256）。二次运行 80 个 NIfTI 逐字节不变
  （`second_run_identical=True`），旧 `chaos_nii/` 未被触碰。
  - 复跑校正（08:07）：首轮产物写于 07:42，之后代码在 07:49 又有格式性改动，
    故重跑一次让 `version.json` 的 `code_sha256`/`geometry_module_sha256` 指到最终
    代码；只有 `version.json` 变化（`second_run_identical=False` 即来自它），80 个
    NIfTI 与 `convert_report.json` 的 mtime/sha256 均未变（07:42、ad627be5…）。
    再跑一次 → `second_run_identical=True`。
  - 同一校正的第一次调用把 `--out-root` 误传成版本目录本身，产生了嵌套重复
    `v2_mr_geometry/v2_mr_geometry/`；逐文件 sha256 与正式产物完全相同后已删除，
    随后用正确 `--out-root` 重跑。正式产物未受影响（上一条 mtime 可对）。
- **A3 验收**（逐层原始标头四角点，方案公式，未四舍五入）：
  - 修复前（沿用隔离记录口径，旧 NIfTI affine）：12 倾斜 series 2.2466–25.8358 mm。
  - 修复后：**全部 40 series 最大残差 1.859e-04 mm**（阈值 1e-3 mm）；写盘重读后
    同一数值（`residual_reread_mm` 与 `residual_after_mm` 一致）。
  - 28 轴位：重建 affine 与旧 affine 一致（<1e-3 mm），体素逐字节不变。
  - 像素/GT/层序另行核验：每层 `NIfTI[:,:,k] == pixel_array.T`、`label[:,:,k] == PNG.T`，
    GT 值域 {0,63,126,189,252}，image/label affine 相同。
  - 教师读取路径实测：`.venv-totalseg` 的 SimpleITK 读修复版 chaos_21_T1DUAL，
    size/spacing/origin/direction 与源 IOP 一致（direction 含 x/y 倾斜分量）。
  - 阈值 1e-3 mm 的依据：实测最大 1.859e-4 mm 来自 DICOM DS 文本精度（IPP 以
    15 位有效数字存储）与 NIfTI float32 affine 存储误差，均已含在内。
- **A5 称呼订正**：`scripts/rerun_chaos_gate_f2.py` 文件头与隔离记录注明
  「CHAOS gate」不是门禁（正式 MR gate = AMOS 30 例）；输出键 `gate_notes` → `notes`
  （历史冻结的 chaos_summary.json 在仓外、不改）。

测试（JUnit 实测，2026-12-31）：`tests/test_chaos_mr_geometry.py` 19、
`tests/test_rebuild_chaos_mr_geometry.py` 3、`tests/test_slice2_calib_report.py` 4、
`tests/test_slice2_docs_and_guards.py` 4、`tests/test_slice2_mcf_geometry.py` 3，
合计 33 passed / 0 failed / 0 skipped；受影响既有测试
`tests/test_oblique_series_quarantine.py`＋`tests/test_mri_gate_calib.py`＋
`tests/test_mri_baseline_n1_7.py` 14 passed、`tests/test_selector_guard.py` 8 passed。

## 2. 阶段 B：推理与计分（进行中）

- 链：`chaos_old`（旧转换 20 例）→ `chaos_new`（修复版 40 例）→ `amos_calib`
  （30 例 AMOS Tr；与 mri_gate ts_out 零交集，需真跑）。
- GPU 锁串行；逐例 jsonl 增量落盘；日志
  `~/work/bodydonor-plans/logs/slice2-eval-*.log`。

### 2.1 中间发现（2026-12-31，等待全链完成）

- `chaos_old` 组（旧转换 chaos_nii/ 重跑，20 例）与历史 `mri_gate/chaos_results.json`
  可比的 16 例 4 位小数全部相同，未四舍五入最大差 **5.99e-05**（4 例历史为
  MIN_SLICES 排除、无分数；本轮按其原层数推理但不进有效校准）。差异量级即
  GPU 推理非确定性，**不是逐位一致**；推理与计分路径可复现历史口径。
- 旧转换里 26 层 series（chaos_2/15/20/39 T1DUAL）在本脚本按原层数推理；
  是否纳入校准资格由 B1 的 MIN_SLICES 规则单独判定（不在此处预先排除）。
- 操作失误（08:11）：误在链运行中另起了一个同 group 的 `run_slice2_mr_calib.py`，
  ~2 分钟内即停（TaskStop）。核对：日志无重复 GPU 锁获取、`chaos_new_cases.jsonl`
  无重复病例、仍只有原链进程 537578 → 无脏数据，链未受影响。
- **chaos_new 完成（08:30，40/40，err=0；reused=1 = chaos_1_T1DUAL 早前冒烟，
  其内容 sha256 与当前磁盘文件一致后才复用）**。
  - 旧/新配对（同 20 例 T1DUAL，只换 affine 不改像素）：差值 mean +0.00000、
    范围 −0.00007…+0.00010；6 个倾斜 series 单独 mean +0.00002
    （−0.00002…+0.00010），14 个轴位 series mean −0.00001
    （−0.00007…+0.00005）。即**几何修正对 Dice 无可测影响**，差异量级 = GPU
    推理非确定性。这与「像素/层序不变、只修 affine」的事实一致，也说明旧 Dice
    不是被几何错误压低的——旧 affine 错误是在物理定位上，不在像素对应上。
  - 修复版 40 series 全部 err=0；按 MIN_SLICES=30：T1DUAL 16 例可评
    （mean 0.8294，0.7700–0.8820），T2SPIR 14 例可评（mean 0.8932，
    0.8566–0.9208），其余 10 例 26/29 层被排除。

## 3. MCF_T1_0021 独立核实（不并入 CHAOS 验收）

- 事实：标签 affine == `diag(-1,-1,1) @ 图像 affine`（max|diff|=2.1875，原点相同）。
- 数据对照：as-is 掩膜内/外强度对比 2.647；把标签 x/y 翻转后降到 1.770
  （只翻 x 1.796、只翻 y 1.976）；p90 亮组织与掩膜重合率 as-is 0.696 vs 翻转 0.285
  → **数据不支持翻转标签**（早前 §3 写「数据指向需 x/y 翻转」方向反了，2026-12-31
  复核后订正；测试断言本来就写的是 `flipped < as_is`，只有文字描述错）。
- 结论口径仍为「几何对齐待核实」（affine 关系已定，适用哪一侧方向需上游/用户裁决）；
  不改 manifest、不改计数、不改排除记录。

## 4. 阶段 B 完成（2026-12-31 08:52）

- 三组全部 exit 0：chaos_old 20、chaos_new 40（reused=1）、amos_calib 30，err 均 0。
  链日志 `~/work/bodydonor-plans/logs/slice2-eval-20261231-0744.log`。
- 报告生成：`build_slice2_calib_report.py` → `valid_calib.json`（有效 46 = AMOS 30 +
  CHAOS T1DUAL 16，`valid_calib_hash=1a8f0bf68bdf12d8`；冻结 50 未删 ID）+
  `descriptive.md`（按来源/序列分开，含共同四器官跨集表、T2SPIR 配对观察、
  旧/新修复前后对照）。
- 跳过仅一类：4 个 26 层 T1DUAL 几何通过但 < MIN_SLICES=30。
- 口径核对：chaos_old 与历史 16 个可比值最大差 5.99e-05；抽 amos_0510 独立重算
  0.7218 = 历史门禁值。
- 发现（只记录，不改口径）：AMOS 30 例里 GT 仅 1 例有前列腺、1 例有膀胱；GT 空类
  但教师预测非空现按 0 分计，影响 amos_0541（0.4639→0.5412）与 amos_0514
  （0.5703→0.6142）及 urinary_bladder 逐类值。是否改口径待用户裁决。
- 终报 `M7-SLICE2-REPORT.md` 已写完（阶段 A / 阶段 B 分开，findings 围栏收尾）。

## 5. PR15 前六项收尾（2026-12-31）

依据 `SLICE2-PR15-PROMPT.md`（用户 2026-12-31 裁决：阶段 A 通过验收、阶段 B
接受描述性结论、三档不赋值；允许整理提交与开 PR #15，本机只做本地提交）。

- **P1-1 坐标关系勘误（实测三值，chaos_21_T1DUAL v2）**：DICOM k=0 IPP（LPS）
  = (−252.334916, −231.795990, −187.719730)；SimpleITK origin =
  (−252.334915, −231.795990, −187.719727) **≈ IPP**（差 3.47e-6 mm）；
  Nibabel affine 平移列 = (+252.334915, +231.795990, −187.719727) **= LPS→RAS @
  IPP**（差 3.47e-6 mm）。12 个倾斜 series 最大偏差 7.41e-6 mm。**原终报 A3 句
  「SimpleITK origin 与首层 IPP×diag(−1,−1,1) 一致」表述错误**（SimpleITK 与
  DICOM 同为 LPS；NIfTI 文件存 RAS，SimpleITK 读取后已换算回 LPS），已订正终报
  该句，新增 `tests/test_slice2_pr15_coords.py::TestCoordinateConventions` 断言。
- **P1-2 隔离状态机器可读 + 默认消费路径**：`eval/oblique_series_quarantine.json`
  每 series 补 7 字段（legacy=quarantined / current=repaired /
  v2_mr_geometry / geometry_passed / inference_eligible / score_eligible +
  score_exclusion_reason：26 层 4 例 false+insufficient_slices）；历史字段与历史
  数值原样保留（文件无哈希引用，`valid_calib_hash` 是清单哈希非文件哈希）。
  顶层 `legacy_archive` 记旧 chaos_nii / 历史 summary 只读指纹与 40/40 image+label
  sha256 不同（缓存不复用）。新增 `default_chaos_nifti_dir()` /
  `resolve_chaos_nifti_dir()`（legacy 无 version.json 拒绝），
  `run_slice2_mr_calib.py` 经其解析；历史入口 `rerun_chaos_gate_f2.py` /
  `run_chaos_gate.sh` 读 legacy 须 `CHAOS_ALLOW_LEGACY=1`。数据目录
  `chaos_nii/LEGACY_README.md`、`mri_gate/LEGACY_README.md` 只读标注（只加说明
  文件，不改文件内容）。
- **P1-4 掩膜回写验证**：`scripts/verify_slice2_mask_writeback.py` 对 chaos_new
  40 例 × 50 类 = 2000 个预测 mask 对照 v2 原图：affine/origin/direction/spacing
  最大偏差均 0.0，shape 全一致，层序（原生 Dice > k 轴翻转 Dice）全通过，含 12
  个倾斜 series。
- **P2-5 配对 / 短序列 / 双肾登记**：`scripts/slice2_pr15_supplement.py` 产
  `slice2_eval/pr15_supplement.json`（14 对逐器官差值、配对 t 95% CI、精确二项
  符号检验；10 个短序列物理覆盖/层厚/层间距；AMOS 双轨附报）。双肾 candidate 登记
  在 `eval/mri_sequence_sensitive.json::sequence_sensitive_candidates`（正式名单
  不变、仅 candidate）。
- **P2-6 表述修订 + 双轨**：终报删「教师在切片内按像素工作」句，改为「当前推理链
  对这组几何变化 Dice 不敏感，不能据此推断教师只利用切片内信息」；面内转置/坐标
  约定错误与倾斜信息缺失分列两类缺陷。amos_0510 标注为正式 MR gate 独立回归检查
  （非 calib 样本）。
- **五项裁决记录面**：`docs/M7-SLICE2-PR15-DECISIONS.md`（MCF 继续隔离、三档不
  赋值与 0.60 观察线、1e-3 mm 冻结、几何验收通用能力复用点、两类缺陷区分）。

- **P1-3 全量测试 + ruff**：全量 tests/ 1327 tests / 1305 passed / 13 failed /
  9 skipped / 0 error（exit 1，1204s）；JUnit 副本
  `~/work/bodydonor-plans/logs/pr15-junit.xml`。13 失败在 main 基线 detached
  worktree（3bf1a56）同 6 文件对照 154/13/0，失败集合逐条一致 → 全部既有基线失败
  （真实环境/缺 gitignored 产物/nnInteractive 模型元数据缺失），本分支引入 0。
  全量跑时 4 个 PR15 测试文件已拆为 coords/quarantine/writeback/supplement
  （主提交前），拆分后 14/14 passed；全量日志里仍是拆分前的 3 文件
  `test_slice2_pr15_geometry` 10 用例全过（等价）。ruff check/format 全绿。
  本地结果，不是 CI 全绿。
