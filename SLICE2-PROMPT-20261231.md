任务：BodyDonor 切片 2 实施——MR 几何修复与独立校准。你在 worktree ~/work/BodyDonor-slice2（分支 feat/m7-slice2-mr-geometry，基线 origin/main 3bf1a56 = PR #14 合并点）工作。

## 唯一依据
先亲读全文 `docs/M7-SLICE2-DISPATCH-PLAN.md`（用户 2026-12-30 审查修订版），逐条落实，不得用旧口径替代。方案与本 prompt 冲突时以方案为准并在 RUNLOG 注明。

## 顺序（阶段 A 独立验收，不等三档定完）
A0 源 DICOM/GT 对应审计 → 12 个修复 + 28 个轴位回归 → 实际教师链路验证 → 重推理、重计分 → 有效校准清单与描述性报告 → 三档提案。
几何通过由空间对应证据决定；Dice 改善是独立模型表现结论，两者分开报告。

## 关键口径（细节以方案文件为准）
- 先查源 DICOM 是否完整在盘（现只有 ~/data/BodyDonor/downloads/n1/chaos/CHAOS_Train_Sets.zip + chaos_dicom_geometry.json 快照）；解压核对 12 series 标头齐全性，缺失即停下写 RUNLOG 汇报，不要用快照冒充源标头做验收。
- A0：每 series 可审计映射 NIfTI 层→SOPInstanceUID/IPP→GT PNG→转置/翻转，落成文件；T1DUAL phase 明确不混；GT 先证逐层对应再赋几何；CHAOS 与院内转换入口分别定位（院内 materialize_series_nifti 已调 _expected_affine，勿重复改已正确路径）。
- A1：新修复入口，不用旧 scripts/fix_chaos_nii_transpose.py 的 axcodes 跳过/倾斜跳过断言；独立版本目录、第二次运行幂等验证、不覆盖旧 NIfTI。
- A2：修复前判 affine 可表示性（IOP 一致、IPP 步进规则、重复/缺层/混合序列）；geometry_check.py 法向投影不是通用重建器；面内位移/不规则间距明确支持、显式重采样或继续隔离，不静默压规则体；像素层序正确仅 affine 丢倾斜则只修几何不插值。
- A3：验收逐层原始标头坐标公式（方案内 P_LPS/P_RAS），不复用生产 _expected_affine；每层四角点、未四舍五入最大残差；<1e-3mm 目标先核标头精度与写盘误差再冻结并写明；像素/标签编码/层序另行核验；合成测试覆盖倾斜/反向层序/非方形/不等间距；写盘重读 + 实际教师读取预处理路径验证。
- A4：旧数据保留，修复版新哈希/转换版本；版本记录含 image/GT 哈希、转换版本、教师权重、推理配置；名单哈希不变不复用旧预测缓存；重计分新旧并列不覆盖历史 summary。
- A5：「CHAOS gate」称呼只改生效代码/文档；历史冻结报告/协议/证据勘误关联，不批量替换。
- B1：几何通过≠进入校准，再过 MIN_SLICES 等准入；几何/推理/评分资格分别记录、跳过原因明确、有效数不预设 50；冻结名单 mri_calib.txt 保留不删 ID。
- B2：描述性校准报告先行；AMOS/CHAOS 分开、共同四器官跨集比较；T2SPIR 配对跨序列观察不称独立外验；AMOS 30 gate 不参与阈值调整。
- B3：旧 p10/p25 提案已被替代并在文档中明确标注；档位质量问题与选择规则先写清、各档互斥、低样本只报告、GT 分档与 QC 分档分别验证；无可靠标注不强行填数值；不启用任何新阈值。
- MCF_T1_0021 可共用工具链核实几何对齐，但结论独立记录，不并入 CHAOS 修复验收（原因口径「几何对齐待核实」，不擅自改 manifest 计数）。

## 环境与纪律
- 主 checkout .venv + PYTHONPATH 指本 worktree src；教师推理用 ~/work/BodyDonor/.venv-nnunet；pytest 以 exit code + JUnit 为准（-q 无 summary 尾行，JUnit tests 是总数）。
- GPU 推理串行持 ~/data/BodyDonor/.gpu.lock，不与其它训练并行；先确认无训练进程占用。
- verify-loop：每项先写失败测试再实施；属性/差分测试按验证框架；长测试前台跑 + 长时限，不紧轮询进度。
- 不动：生产库、默认配方、实验权重隔离、CT 冻结配置与既有评估证据、历史冻结报告原文。
- 本地分段提交，不推不开 PR。失败即提交已有进度、写 RUNLOG（M7-SLICE2-RUNLOG.md）后停，不要静默死亡；RUNLOG 随每个阶段追加（做了什么/证据/下一步）。
- 输出克制：日志与终报写文件，回复只给结论与路径。

## 交付
终报 `M7-SLICE2-REPORT.md`（worktree 根目录），阶段 A 验收结论与阶段 B 报告分开写，含：A0 审计结论（phase/对应关系/源 DICOM 完整性）、12+28 几何验收残差（未四舍五入最大值）、教师链路验证、重计分新旧对比、有效清单与跳过原因、描述性 calib 要点、三档提案状态、测试计数（逐文件）、仍待用户裁决事项。以 ```findings 围栏收尾。终报写完后本地提交全部改动。
