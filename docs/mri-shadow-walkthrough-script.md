# MR 影子走查剧本（MR Shadow Walkthrough Script）

定位：院内科研 RESEARCH-ONLY 准备文档，CT 影子走查剧本（`feat/m7-shadow-walkthrough-prep`
分支 `docs/shadow-walkthrough-script.md`）的 MR 版。影子走查 = 医生按真实流程走一遍
导入 → 分割 → 审阅 → 决策，不修改产品代码与生产库（走查动作会产生受控写入：
worktree DB 行、config/qc_thresholds.yaml 的 calibrated_on——收尾还原、
submit-nni 的新 MaskVersion）；数据只用合成/公开脱敏集（AMOS22 公开子集
CC-BY-4.0、CHAOS cc-by-nc-sa-4.0 隔离独立制品），**绝不碰真实患者数据**。
医生人选与走查时间待用户定（见文末「待用户定」），材料备好即不阻塞。

环境前提（走查当天核对）：

- worktree：`~/work/BodyDonor-total-mr`（或专用 worktree），分支
  `feat/m7-n1-total-mr`；`total_mr` 权重已注册（850/851 verified，commit 2378d91）。
- 数据目录 `~/data/BodyDonor/`；DB 用 worktree 根的 `bodydonor.db` 副本
  （生产库 `~/data/BodyDonor/bodydonor.db` 只读不写）。
- **MR 数据无 license 试用限制坑**：N1 实测 DB 试用计数每月 20 例上限，超过报
  「试用限制超限」（gate_inference.log 实录）。走查前核对当月计数
  （`bodydonor status` 或 DB usage_ledger）；超限则改 run_total 直调路径
  （eval-script 先例 `run_gate_rest.sh`），并在走查记录里注明。
- 后端启动（CT 走查先例，**必须 cd 进 worktree 并设 PYTHONPATH**）：
  `cd ~/work/BodyDonor-total-mr && PYTHONPATH=$PWD/src nohup ~/work/BodyDonor/.venv/bin/python -m uvicorn bodydonor.app:app --host 0.0.0.0 --port 8000 > ~/data/BodyDonor/tmp/mri-walkthrough-uvicorn.log 2>&1 &`，
  健康检查 `curl http://127.0.0.1:8000/health`，核对
  `python -c "import bodydonor; print(bodydonor.__file__)"` 输出本 worktree 路径。
- 测试命令用 venv：`~/work/BodyDonor/.venv/bin/python`，PYTHONPATH 指本 worktree 的 `src`。

## Case 选择（四个，全部实测核实过存在性与许可）

| # | case | 来源 | 许可 | 为什么选它（覆盖环节/风险） |
|---|------|------|------|------------------------------|
| A | amos_0575 | `~/data/BodyDonor/downloads/n1/amos22_mri/amos22/imagesVa/amos_0575.nii.gz` | AMOS22 公开子集（CC-BY-4.0） | 常规通过例：门禁 30 例最高分 0.8404（gate_results.json）——验证「没 flag 的真好」；也是确定性对照输入（sha256 7a86ff92…） |
| B | amos_0553 | `~/data/BodyDonor/downloads/n1/amos22_mri/amos22/imagesVa/amos_0553.nii.gz` | 同 A | 门禁最低分例 0.6175（仍过 0.60 观察阈值）：看医生如何处置贴阈值例；逐类低分（肾上腺/十二指肠 0.52–0.57 区域） |
| C | amos_0507 | `~/data/BodyDonor/downloads/n1/amos22_mri/amos22/imagesTr/amos_0507.nii.gz` | 同 A | N1-4 首跑例（mean Dice 0.7786，calib 集）：per-class 明细已出（大器官 >0.92、肾上腺/食管/十二指肠 0.53–0.64），有完整端到端先例 |
| D | chaos_10_T1DUAL | `~/data/BodyDonor/downloads/n1/chaos_nii/chaos_10_T1DUAL_image.nii.gz` | CHAOS（cc-by-nc-sa-4.0，出站形态与 nni 同类隔离，M7-S3P2-D ⑥） | 泛化层例：N1-F2 修复后（转换面内转置已修复）T1DUAL mean Dice ≈0.72 量级（chaos_summary.json），四器官可用但低于 AMOS ~0.91——观察医生如何处置跨数据集质量下降例（旧 "≈0.002 = 模型失效" 结论已作废：根因是 CHAOS DICOM→NIfTI 转换几何 bug，N1-F1/F2） |

**与 CT 走查的差异**：四例全 MR（modality=MR 必须显式传）；HU 规则 skipped
（`{"skipped": "modality unsupported"}`，N1-4 实测）；CT 走查的 nnInteractive
修正例（Case C）本轮**不设**——nni 是 CT 权重路径，MR 修正无对应工具，如实
写明，不凑环节。

case 存在性核实方法（走查当天复核一遍即可）：
`ls ~/data/BodyDonor/downloads/n1/amos22_mri/amos22/imagesVa/ | head`、
`ls ~/data/BodyDonor/downloads/n1/chaos_nii/ | head`。

## 完整流程（每例相同骨架，差异在标 ★ 的步骤）

端点与 CT 走查剧本一致（app.py 行号亲读自该分支 HEAD 421ef0c，走查当天以
实际代码为准复核）。

### 第 0 步：准备（一次性）

1. 启动后端（命令见上），`curl http://127.0.0.1:8000/health` 返回 ok。
2. `bodydonor status` 确认 deployment_mode=on_prem、data_dir、storage backend。
3. 核对当月 DB 试用计数 <20（MR 例都走 DB 计数时）。
4. 开录屏（方案见 docs/mri-shadow-walkthrough-recording.md）。

### 第 1 步：导入（ingest）

- CLI 通道：`bodydonor import <nii 路径> --modality MR`
  （**MR 必须显式 --modality MR**，cli.py 模态必填语义，N1-4 实测）。
- 记下输出的 Series ID（形如 `nifti-xxxxxxxx`）。
- 层数参照：amos_0507=72 层（N1-4 实测）；<30 层 guard_min_slices 拒绝
  （CHAOS 例约 20–40 层，层厚 5.5–9mm，当天以实际输出为准）。

### 第 2 步：teacher 分割（看 teacher mask）

- `bodydonor segment <series_id>`（GPU 锁互斥，四例**串行**跑，不并行——
  N1-5 实测并发批量推理撞 GPU 锁 409）。
- 或 API 等价：`POST /segments?series_id=...`。
- 产物：50 类 mask + labels.json 落盘 + MaskVersion 行
  （created_by=totalsegmentator-total_mr, source=teacher）。
- mask.nii.gz 是 **uint8 索引图**（1..N，labels.json 的 index→totalseg_class
  投影，N1-4 踩坑记录）——审阅页按 labels.json 渲染，勿直接按类名读。

### 第 3 步：QC 与 ReviewTask 生成

1. 每例 `POST /qc/series/{series_id}` 产 QCReport + qc_scoring DecisionTrace
   （同一事务）。★ 预期 HU 规则 skipped（MR 不适用 HU）——以当天实际输出为准。
2. 全部例跑完后 `POST /qc/review-tasks` 按 gating 三档生成 ReviewTask。
3. 核对：`GET /qc/review-tasks` 列出 pending 任务。
   ★ MR 优先级排序信号（convergence/abandonment/disagreement）在本轮无历史
   trace，cold_start 等权进 qc_thresholds.yaml——gating 档位以当天实际输出为准，
   不预设结论。

### 第 4 步：审阅页看 mask（每例）

- 浏览器打开 `http://127.0.0.1:8000/review?series_id=<series_id>`。
- 页面数据源：`/review/{series_id}/meta`、`/image.nii.gz`、`/mask.nii.gz`、
  `/labels.json`、`/seg-meta`。
- 医生逐类开关核对 teacher mask（50 类，含 teacher_only 肌肉 20 + brain +
  prostate——**AMOS GT 无这些类，逐类开关只看教师输出有无**）。
- ★ Case D（chaos_10）预期四器官 mask 可用但质量低于 AMOS（N1-F2 修复后
  T1DUAL mean ≈0.72 量级；旧 Dice≈0.002 结论已作废——转换几何 bug 已修）——观察医生
  如何处置。

### 第 5 步：nnInteractive 修正 ★ 本轮不适用（如实写明）

nnInteractive 是 CT 权重路径（CC BY-NC-SA，不进蒸馏），MR 修正无对应工具。
Case D 的处置走第 6 步 rejected 决策路径，不走 nni 修正。若后续 MR nni 工具
落地再补本步（草稿 §4 N2–N5 排期）。

### 第 6 步：决策回流（每例）

- 审阅屏判定后逐例调 `POST /qc/review-tasks/{review_task_id}/decision
  ?decision=accepted|corrected|rejected&notes=...`。
- ★ 预期：Case A accepted、Case B corrected（贴阈值例，医生裁量）、
  Case C accepted（首跑已知行为）、Case D rejected（完全不可用）——
  **以医生当天判定为准，不预设结论**。
- auto 档未建 ReviewTask 时**没有决策端点路径**（端点以 review_task_id 为锚）：
  医生判定直接写入走查记录，注明「auto 档无决策端点路径，human_outcome 不补填
  （设计语义）」，不绕过产品行为。
- 注意：决策回流会写 `config/qc_thresholds.yaml` 的 `calibrated_on`（受 git
  管理）；走查收尾时 `git checkout -- config/qc_thresholds.yaml` 还原，防误
  提交（先例 759411f）。

### 第 7 步：收尾核对

- 跑 docs/mri-shadow-walkthrough-checklist.md 全部打勾项。
- 停录屏；归档录屏与会话索引（recording.md 命名规则）。

## 待用户定（不阻塞材料就绪）

- 医生人选：待用户定。
- 走查时间：待用户定。
- CHAOS 例是否进场：若用户认为泛化边界例对走查目标无益，可降为三例（A/B/C），
  剧本其余步骤不变。
