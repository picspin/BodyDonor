# M7 §4#5 MCF_T1_0021 排除注明方案（D14：继续排除并保留原因）

> 依据：M7-NEXT-PLAN §4#5 + D14（2026-12-06 用户已定）：**继续排除并保留原因**，
> 独立修复 MRI 几何问题，不阻塞 CT e1b。本文件核实现状 + 给排除注明方案。
> **未改 CrossPan manifest、未改任何计数口径、未重新推理。**

## 1. 现状核实（2026-12-28 实测）

- 病例：CrossPan `T1/train`，`MCF_T1_0021`。
  - 图像 `images/MCF_T1_0021_0000.nii.gz`：affine 轴 = `diag(-1.094, -1.094, 4.4)`，
    axcodes `('L','P','S')`（LPS）。
  - 标签 `labels/MCF_T1_0021.nii.gz`：affine 轴 = `diag(1.094, 1.094, 4.4)`，
    axcodes `('R','A','S')`（RAS）。shape (256,256,44)、spacing 一致，仅 x/y 方向相反。
  - `max(|img.affine − lab.affine|) = 2.1875`（N1 记为 2.19）——标签疑似方向翻转。
- **未进推理**：`~/data/BodyDonor/downloads/n1/crosspan_gate/manifest.json` 66 条
  状态全 `ok`，**零 MCF 条目**（`MCF` 子串匹配为空）→ 该例未参与已产出的
  序列敏感性数值。
- 背景：`T1/train/labels` 共 324 个 `.nii.gz`，其中 MCF 前缀 106 个；manifest 的
  66 条是推理构成（配对 a 侧 40 + OOP b 侧 20 + T2only 6），**不是** T1/train
  全量 → "未进推理"= 不在 66 条推理清单内，不涉及计数口径改动。

## 2. 排除注明方案（最小改法，待用户批准后再实施）

**不改 manifest 计数口径**（66 条是推理次数，不是数据全量）。用一份独立记录
文件承载排除标记与原因，与 §4#1 倾斜 series 隔离记录同形态：

- 拟新增 `eval/crosspan_exclusions.json`：
  ```json
  {
    "record": "M7 §4#5 MCF_T1_0021 排除（D14）",
    "exclusions": [{
      "case_id": "MCF_T1_0021", "split": "T1/train",
      "reason": "图像 LPS vs 标签 RAS，max|affine diff|=2.1875（标签疑似方向翻转）",
      "status": "excluded_not_in_inference",
      "manifest_present": false,
      "decision": "D14 继续排除并保留原因；修复另立 MRI 几何切片",
      "verified_at": "2026-12-28"
    }],
    "counting_note": "CrossPan 推理构成 66 条不含本例外；T1/train 数据 324 标签文件含本例（数据完整性计数不改）"
  }
  ```
- 附加一条守卫测试：该例不在 crosspan_gate manifest 的 66 条里（现状即成立），
  且记录文件里的 `manifest_present=false` 与实测一致；若将来有人把它拉进推理，
  测试红。
- 不改 `eval/mri_sequence_sensitive.json`、不改 `tests/test_mri_sequence_sensitive.py`
  的 66 条计数断言（66 口径不变）。

## 3. 为什么不改 manifest

manifest 是**推理运行记录**，不是"数据准入清单"。把排除写进 manifest 会污染
计数口径（66 变成 65 之类），与 §4#5"不擅自改 manifest 计数口径"冲突。
排除标记属"数据准入/几何质控"，用独立记录文件承载更干净。

## 4. 未决（留用户定）

- 是否实施上述 `eval/crosspan_exclusions.json`（本文件只给方案）。
- MCF_T1_0021 标签是否向上游核对 / 修（另立 MRI 几何切片，不在本项范围）。
