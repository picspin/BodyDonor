# MR 影子走查录屏方案（MR Shadow Walkthrough Recording Plan）

定位：走查当天的录屏与归档方案；CT 版（`feat/m7-shadow-walkthrough-prep`
分支 `docs/shadow-walkthrough-recording.md`）的 MR 版。医生人选与走查时间
待用户定（不阻塞）。

## 录什么（四个界面，对应剧本第 1–6 步）

| 界面 | 录制内容 | 对应剧本步骤 |
|------|----------|--------------|
| 终端 | `bodydonor import --modality MR` / `bodydonor segment` 输出（Series ID、层数、耗时） | 第 1–2 步 |
| 审阅屏（浏览器 `http://127.0.0.1:8000/review?series_id=<series_id>`） | niivue 三正交面 + MIP + 50 类逐类开关（含 teacher_only 肌肉类）；无 nni 步骤（MR 不适用） | 第 4 步 |
| 终端/HTTP | `POST /qc/series/...`（HU skipped 留记录）、`POST /qc/review-tasks`、`GET /qc/review-tasks` 输出 | 第 3 步 |
| 终端/HTTP | `POST /qc/review-tasks/{id}/decision?decision=...&notes=...` 调用与响应 | 第 6 步 |

每例一段（四例 = 四段），段内不剪辑；**串行跑，不并行录**（GPU 锁互斥，
N1-5 实测并发撞锁 409）。

## 录多久

- 每例一段：导入 + 分割（total_mr GPU 分割分钟级，全程录）+ 审阅 + 决策，
  单段预估 30–60 分钟；四例合计预估半天。以当天实际为准，不预设上限。
- 审阅屏页面加载包含等待，不剪掉（CT 先例 160–180s）。

## 谁在场

- 医生：操作审阅屏（看 mask、判定 accepted/corrected/rejected）。人选待用户定。
- 实施方（Claude Code/headless 当天由用户或指定人执行）：跑导入/分割/端点
  调用、核对 DecisionTrace 落库、记走查记录。
- 其余人员不进场（院内科研 RESEARCH-ONLY，数据为公开脱敏集）。

## 录屏文件存放与命名

- 存放：`~/data/BodyDonor/walkthrough-recordings/`（data_dir 下；**不进 git
  仓库**——像素/录屏属数据目录，仓库只留文档）。
- 命名（沿用 CT 走查惯例 `wt-` 前缀 + 本轮 `mr` 前缀）：
  `mrt-<case_id>-<step>-<YYYYMMDD-HHMM>.<ext>`，例：
  - `mrt-amos_0575-import-20261127-1400.mkv`
  - `mrt-amos_0553-review-20261127-1430.mkv`
  - `mrt-amos_0507-review-20261127-1500.mkv`
  - `mrt-chaos_10_T1DUAL-decision-20261127-1600.mkv`
- 每例一个会话索引 JSON：`mrt-<case_id>-session.json`（对齐 CT 走查
  `wt-<case_id>-session.json` 惯例），字段见下。

## 录屏与 DecisionTrace 的对应（具体字段，不是原则）

索引键与 CT 版一致（字段名亲读自 src/bodydonor/models.py DecisionTrace 定义，
走查当天以实际代码为准复核）：

| 索引键 | 来源（代码字段） | 说明 |
|--------|------------------|------|
| `case_id` | `DecisionTrace.case_id` | 与录屏文件名一致 |
| `series_id` | `DecisionTrace.series_id` | 导入输出（`nifti-xxxxxxxx`） |
| `mask_version_id` | `DecisionTrace.mask_version_id` | QC 时记录 |
| `qc_report_id` | `DecisionTrace.input_refs.qc_report_id` | qc_scoring trace 里 |
| `review_task_id` | `DecisionTrace.review_task_id`（仅 forced/suggested） | gate_decision trace 里 |
| `modality` | `DecisionTrace.modality`（**MR**） | MR 专项：全 trace 断言 |
| `recording_file` | 录屏文件名 | 上表命名 |
| `recording_start` / `recording_end` | 录屏起止（**UTC**，秒级，格式
  `%Y-%m-%dT%H:%M:%SZ`） | 对应 `DecisionTrace.timestamp` / `human_outcome.decided_at` |
| `decided_at` | `DecisionTrace.human_outcome.decided_at` | 决策回流端点响应里可查 |
