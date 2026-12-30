# M7-E1C 扩评估集冻结协议（W vs U，AMOS22 CT 新队列）

冻结日期：2026-12-16/17。分支：`feat/m7-e1c-fulltrain-fix`。本文件在**任何新队列推理之前**冻结；冻结时未产生、未查看任何新队列分数。

定位：e1c 收口口径为「成对全训和既定门禁评估完成，未证明加权收益」。W 不改默认配方，实验模型隔离。本评估是**追加证据**，效果最终裁决留用户。许可按 CC-BY-SA 保守处理（dataset.json 写 CC-BY-SA 4.0，Zenodo 记 cc-by-4.0，取严者），不再分发衍生数据（含预测掩码）。

## 1. 病例名单

- 来源：Zenodo record 7262581 `amos22.zip`，按 zip 成员 Range 提取（`eval/e1c_expand_download.py`）。
- 名单：`eval/e1c_expand_inventory.json` 的 `clean_case_ids`，共 **218 例**，不增删、不替换。
  - 盘点 JSON 文件 sha256：`b6fdf85516d81cf064d5786f6d6fc0a0f9fa8f2074a261672af4cc2c761d30e5`
  - 名单哈希（clean_case_ids 排序后以 `\n` 连接，utf-8，sha256；前 16 位即 `bodydonor.holdout.case_ids_hash` 格式）：`445ffb02721ea35bc7601e4d8c0f507678ba55ef5344d927b704ffda67f5af77`
- 构成：Tr 127 / Va 91；M 137 / F 81；center-Philips 63、center-TOSHIBA 58、people-SIEMENS 97。
  - Tr：people-SIEMENS 50、center-Philips 41、center-TOSHIBA 36；Va：people-SIEMENS 47、center-Philips 22、center-TOSHIBA 22。
  - Tr：M 80 / F 47；Va：M 57 / F 34。
- 字段来源：来源（Tr/Va）取自 zip 成员路径（`labelsTr`/`labelsVa`）；站点（`Site`）、厂商（`Manufacturer`）、性别（`Patient's Sex`）取自 `~/data/BodyDonor/amos22_meta/labeled_data_meta_0000_0599.csv`（Zenodo 7262581 元数据）。218 例三字段均非空，无缺字段。

### 1.1 排重证据摘要

- **ID 级**：AMOS 有标签 CT 300 例（Tr 200 / Va 100）中，排除已用 65 例（train 25 + calib 25 + gate 15，均为 AMOS Tr、均为 center 站点），剩 235 例。脚本断言 clean ∩ calib = ∅。
- **患者级**（共排除 17 例）：AMOS 无患者 ID，以元数据（出生日期, 性别）相同视为疑似同一患者。
  - 与已用病例同键排除 9 例：amos_0029（calib amos_0104）、amos_0117（train amos_0044）、amos_0119（gate amos_0019）、amos_0120（gate amos_0021）、amos_0136（calib amos_0094）、amos_0156（calib amos_0088）、amos_0167（train amos_0064）、amos_0173（train amos_0049）、amos_0207（calib amos_0102，厂商不同，可能误杀，保守排除）。
  - 候选内同键 8 组，每组保留 ID 最小者，去掉：amos_0219、0280、0111、0143、0185、0200、0177、0138。
- **局限**：只做元数据键排重，无影像比对；生日+性别可能误杀（巧合同键），也可能漏检（元数据录错）。

### 1.2 名单明细（218 例，顺序 = clean_case_ids）

| # | case_id | 来源 | 站点 | 厂商 | 性别 |
|---|---|---|---|---|---|
| 1 | amos_0008 | Va | center | Philips | M |
| 2 | amos_0013 | Va | center | TOSHIBA | F |
| 3 | amos_0018 | Va | center | TOSHIBA | M |
| 4 | amos_0022 | Va | center | Philips | M |
| 5 | amos_0032 | Va | center | TOSHIBA | M |
| 6 | amos_0034 | Va | center | TOSHIBA | M |
| 7 | amos_0040 | Va | center | TOSHIBA | F |
| 8 | amos_0041 | Va | center | TOSHIBA | F |
| 9 | amos_0051 | Va | center | TOSHIBA | M |
| 10 | amos_0056 | Va | center | Philips | M |
| 11 | amos_0061 | Va | center | TOSHIBA | F |
| 12 | amos_0063 | Va | center | TOSHIBA | F |
| 13 | amos_0070 | Va | center | Philips | M |
| 14 | amos_0073 | Va | center | TOSHIBA | M |
| 15 | amos_0085 | Va | center | TOSHIBA | F |
| 16 | amos_0087 | Va | center | TOSHIBA | M |
| 17 | amos_0090 | Va | center | TOSHIBA | M |
| 18 | amos_0106 | Va | center | Philips | F |
| 19 | amos_0108 | Va | center | TOSHIBA | F |
| 20 | amos_0112 | Va | center | Philips | M |
| 21 | amos_0113 | Tr | center | Philips | M |
| 22 | amos_0115 | Tr | center | Philips | F |
| 23 | amos_0116 | Tr | center | TOSHIBA | F |
| 24 | amos_0118 | Tr | center | TOSHIBA | F |
| 25 | amos_0121 | Tr | center | TOSHIBA | M |
| 26 | amos_0123 | Va | center | TOSHIBA | M |
| 27 | amos_0124 | Tr | center | TOSHIBA | M |
| 28 | amos_0125 | Tr | center | Philips | F |
| 29 | amos_0126 | Tr | center | TOSHIBA | M |
| 30 | amos_0127 | Tr | center | TOSHIBA | F |
| 31 | amos_0128 | Va | center | Philips | M |
| 32 | amos_0129 | Tr | center | TOSHIBA | M |
| 33 | amos_0131 | Tr | center | TOSHIBA | M |
| 34 | amos_0132 | Va | center | TOSHIBA | M |
| 35 | amos_0133 | Tr | center | Philips | M |
| 36 | amos_0134 | Tr | center | TOSHIBA | M |
| 37 | amos_0135 | Tr | center | TOSHIBA | M |
| 38 | amos_0137 | Tr | center | TOSHIBA | M |
| 39 | amos_0140 | Va | center | Philips | M |
| 40 | amos_0141 | Tr | center | TOSHIBA | M |
| 41 | amos_0142 | Tr | center | Philips | M |
| 42 | amos_0144 | Va | center | TOSHIBA | M |
| 43 | amos_0147 | Tr | center | TOSHIBA | M |
| 44 | amos_0149 | Tr | center | TOSHIBA | F |
| 45 | amos_0150 | Va | center | Philips | M |
| 46 | amos_0152 | Tr | center | TOSHIBA | M |
| 47 | amos_0153 | Tr | center | TOSHIBA | F |
| 48 | amos_0154 | Tr | center | TOSHIBA | M |
| 49 | amos_0155 | Va | center | TOSHIBA | M |
| 50 | amos_0157 | Va | center | TOSHIBA | F |
| 51 | amos_0158 | Tr | center | TOSHIBA | F |
| 52 | amos_0159 | Tr | center | TOSHIBA | M |
| 53 | amos_0160 | Tr | center | TOSHIBA | F |
| 54 | amos_0161 | Tr | center | TOSHIBA | F |
| 55 | amos_0162 | Tr | center | TOSHIBA | M |
| 56 | amos_0166 | Tr | center | TOSHIBA | M |
| 57 | amos_0170 | Tr | center | TOSHIBA | M |
| 58 | amos_0171 | Tr | center | Philips | F |
| 59 | amos_0172 | Tr | center | Philips | M |
| 60 | amos_0174 | Va | center | TOSHIBA | M |
| 61 | amos_0175 | Tr | center | TOSHIBA | M |
| 62 | amos_0176 | Va | center | TOSHIBA | F |
| 63 | amos_0179 | Tr | center | TOSHIBA | M |
| 64 | amos_0180 | Tr | center | Philips | F |
| 65 | amos_0181 | Tr | center | TOSHIBA | M |
| 66 | amos_0184 | Tr | center | TOSHIBA | M |
| 67 | amos_0186 | Tr | center | Philips | F |
| 68 | amos_0188 | Tr | center | TOSHIBA | M |
| 69 | amos_0189 | Va | center | Philips | F |
| 70 | amos_0190 | Tr | center | TOSHIBA | M |
| 71 | amos_0191 | Va | center | Philips | F |
| 72 | amos_0192 | Tr | center | TOSHIBA | M |
| 73 | amos_0193 | Tr | center | TOSHIBA | F |
| 74 | amos_0194 | Va | center | TOSHIBA | M |
| 75 | amos_0195 | Tr | center | TOSHIBA | M |
| 76 | amos_0196 | Tr | center | TOSHIBA | F |
| 77 | amos_0197 | Tr | center | TOSHIBA | M |
| 78 | amos_0198 | Tr | center | TOSHIBA | F |
| 79 | amos_0199 | Tr | center | Philips | M |
| 80 | amos_0202 | Va | people | SIEMENS | M |
| 81 | amos_0203 | Va | people | SIEMENS | M |
| 82 | amos_0204 | Va | people | SIEMENS | F |
| 83 | amos_0206 | Va | people | SIEMENS | F |
| 84 | amos_0208 | Va | people | SIEMENS | M |
| 85 | amos_0212 | Tr | people | SIEMENS | F |
| 86 | amos_0214 | Tr | people | SIEMENS | M |
| 87 | amos_0215 | Tr | people | SIEMENS | F |
| 88 | amos_0216 | Va | people | SIEMENS | F |
| 89 | amos_0217 | Tr | people | SIEMENS | M |
| 90 | amos_0218 | Va | people | SIEMENS | M |
| 91 | amos_0223 | Va | people | SIEMENS | F |
| 92 | amos_0224 | Tr | people | SIEMENS | M |
| 93 | amos_0225 | Tr | people | SIEMENS | F |
| 94 | amos_0226 | Tr | people | SIEMENS | M |
| 95 | amos_0228 | Va | people | SIEMENS | F |
| 96 | amos_0230 | Tr | people | SIEMENS | M |
| 97 | amos_0231 | Tr | people | SIEMENS | M |
| 98 | amos_0233 | Va | people | SIEMENS | M |
| 99 | amos_0235 | Tr | people | SIEMENS | M |
| 100 | amos_0237 | Tr | people | SIEMENS | F |
| 101 | amos_0238 | Va | people | SIEMENS | M |
| 102 | amos_0239 | Tr | people | SIEMENS | F |
| 103 | amos_0242 | Tr | people | SIEMENS | M |
| 104 | amos_0244 | Va | people | SIEMENS | F |
| 105 | amos_0245 | Tr | people | SIEMENS | F |
| 106 | amos_0247 | Va | people | SIEMENS | M |
| 107 | amos_0248 | Tr | people | SIEMENS | M |
| 108 | amos_0249 | Tr | people | SIEMENS | M |
| 109 | amos_0250 | Va | people | SIEMENS | F |
| 110 | amos_0254 | Tr | people | SIEMENS | M |
| 111 | amos_0255 | Va | people | SIEMENS | M |
| 112 | amos_0257 | Va | people | SIEMENS | M |
| 113 | amos_0258 | Va | people | SIEMENS | F |
| 114 | amos_0259 | Tr | people | SIEMENS | F |
| 115 | amos_0263 | Tr | people | SIEMENS | F |
| 116 | amos_0264 | Tr | people | SIEMENS | M |
| 117 | amos_0268 | Tr | people | SIEMENS | M |
| 118 | amos_0272 | Tr | people | SIEMENS | F |
| 119 | amos_0273 | Tr | people | SIEMENS | M |
| 120 | amos_0274 | Tr | people | SIEMENS | M |
| 121 | amos_0276 | Tr | people | SIEMENS | F |
| 122 | amos_0278 | Va | people | SIEMENS | F |
| 123 | amos_0279 | Tr | people | SIEMENS | F |
| 124 | amos_0281 | Tr | people | SIEMENS | F |
| 125 | amos_0282 | Tr | people | SIEMENS | M |
| 126 | amos_0283 | Va | people | SIEMENS | F |
| 127 | amos_0284 | Va | people | SIEMENS | M |
| 128 | amos_0286 | Va | people | SIEMENS | M |
| 129 | amos_0287 | Va | people | SIEMENS | M |
| 130 | amos_0288 | Tr | people | SIEMENS | F |
| 131 | amos_0289 | Va | people | SIEMENS | M |
| 132 | amos_0290 | Va | people | SIEMENS | M |
| 133 | amos_0292 | Va | people | SIEMENS | M |
| 134 | amos_0293 | Va | people | SIEMENS | M |
| 135 | amos_0294 | Tr | people | SIEMENS | M |
| 136 | amos_0296 | Tr | people | SIEMENS | F |
| 137 | amos_0297 | Tr | people | SIEMENS | F |
| 138 | amos_0299 | Tr | people | SIEMENS | F |
| 139 | amos_0301 | Tr | people | SIEMENS | F |
| 140 | amos_0302 | Tr | people | SIEMENS | F |
| 141 | amos_0304 | Va | people | SIEMENS | F |
| 142 | amos_0307 | Tr | people | SIEMENS | M |
| 143 | amos_0308 | Va | people | SIEMENS | M |
| 144 | amos_0309 | Va | people | SIEMENS | M |
| 145 | amos_0310 | Va | people | SIEMENS | M |
| 146 | amos_0311 | Va | people | SIEMENS | M |
| 147 | amos_0313 | Va | people | SIEMENS | F |
| 148 | amos_0316 | Va | people | SIEMENS | M |
| 149 | amos_0317 | Tr | people | SIEMENS | M |
| 150 | amos_0318 | Va | people | SIEMENS | M |
| 151 | amos_0320 | Tr | people | SIEMENS | M |
| 152 | amos_0321 | Tr | people | SIEMENS | M |
| 153 | amos_0323 | Va | people | SIEMENS | M |
| 154 | amos_0325 | Va | people | SIEMENS | M |
| 155 | amos_0326 | Va | people | SIEMENS | F |
| 156 | amos_0328 | Va | people | SIEMENS | M |
| 157 | amos_0330 | Tr | people | SIEMENS | M |
| 158 | amos_0332 | Tr | people | SIEMENS | M |
| 159 | amos_0333 | Va | people | SIEMENS | F |
| 160 | amos_0334 | Va | people | SIEMENS | F |
| 161 | amos_0336 | Tr | people | SIEMENS | F |
| 162 | amos_0337 | Tr | people | SIEMENS | M |
| 163 | amos_0339 | Va | people | SIEMENS | F |
| 164 | amos_0341 | Tr | people | SIEMENS | M |
| 165 | amos_0342 | Va | people | SIEMENS | M |
| 166 | amos_0344 | Va | people | SIEMENS | M |
| 167 | amos_0346 | Va | people | SIEMENS | M |
| 168 | amos_0348 | Tr | people | SIEMENS | M |
| 169 | amos_0349 | Tr | people | SIEMENS | F |
| 170 | amos_0350 | Tr | people | SIEMENS | M |
| 171 | amos_0351 | Tr | people | SIEMENS | M |
| 172 | amos_0352 | Va | people | SIEMENS | M |
| 173 | amos_0353 | Tr | people | SIEMENS | F |
| 174 | amos_0356 | Va | people | SIEMENS | M |
| 175 | amos_0357 | Va | people | SIEMENS | F |
| 176 | amos_0358 | Tr | people | SIEMENS | F |
| 177 | amos_0361 | Tr | center | Philips | M |
| 178 | amos_0362 | Tr | center | Philips | M |
| 179 | amos_0363 | Va | center | Philips | M |
| 180 | amos_0364 | Va | center | Philips | M |
| 181 | amos_0365 | Va | center | Philips | M |
| 182 | amos_0366 | Tr | center | Philips | M |
| 183 | amos_0367 | Tr | center | Philips | M |
| 184 | amos_0368 | Va | center | Philips | F |
| 185 | amos_0370 | Tr | center | Philips | M |
| 186 | amos_0371 | Tr | center | Philips | M |
| 187 | amos_0372 | Va | center | Philips | M |
| 188 | amos_0373 | Va | center | Philips | F |
| 189 | amos_0374 | Tr | center | Philips | F |
| 190 | amos_0376 | Tr | center | Philips | M |
| 191 | amos_0377 | Va | center | Philips | F |
| 192 | amos_0378 | Tr | center | Philips | M |
| 193 | amos_0379 | Tr | center | Philips | F |
| 194 | amos_0380 | Tr | center | Philips | M |
| 195 | amos_0381 | Tr | center | Philips | M |
| 196 | amos_0383 | Tr | center | Philips | M |
| 197 | amos_0384 | Tr | center | Philips | F |
| 198 | amos_0385 | Va | center | Philips | F |
| 199 | amos_0387 | Tr | center | Philips | F |
| 200 | amos_0388 | Tr | center | Philips | M |
| 201 | amos_0390 | Tr | center | Philips | F |
| 202 | amos_0391 | Tr | center | Philips | M |
| 203 | amos_0392 | Tr | center | Philips | M |
| 204 | amos_0395 | Tr | center | Philips | F |
| 205 | amos_0396 | Tr | center | Philips | M |
| 206 | amos_0397 | Va | center | Philips | F |
| 207 | amos_0398 | Tr | center | Philips | M |
| 208 | amos_0399 | Va | center | Philips | M |
| 209 | amos_0400 | Tr | center | Philips | M |
| 210 | amos_0401 | Tr | center | Philips | F |
| 211 | amos_0402 | Tr | center | Philips | M |
| 212 | amos_0403 | Tr | center | Philips | M |
| 213 | amos_0404 | Tr | center | Philips | F |
| 214 | amos_0405 | Tr | center | Philips | F |
| 215 | amos_0406 | Tr | center | Philips | M |
| 216 | amos_0408 | Tr | center | Philips | M |
| 217 | amos_0409 | Va | center | Philips | M |
| 218 | amos_0410 | Tr | center | Philips | M |

## 2. 数据目录与完整性校验

- 影像：`~/data/BodyDonor/e1c_expanded_eval/images/amos_XXXX.nii.gz`（218 个）
- 标签：`~/data/BodyDonor/e1c_expanded_eval/labels/amos_XXXX.nii.gz`（218 个）
- 与既有 train/calib/gate 物理分开；下载日志与结果在同根 `download_log.txt` / `download_result.json`。
- 完整性结果：`eval/e1c_expanded_integrity.json`（sha256 `72153ebf09d6dcd8b008b27f7c9de74a45ff4727fc1cedebcb4dcf4c61c702e0`），其中有逐例文件大小与 sha256。
  - 下载：**218/218 成功，失败 0**（每个文件与 zip 中央目录比对 CRC32 和大小均一致）。
  - 完整性：**218/218 无异常，异常 0**。检查项：NIfTI 可读并全量解压；image/label 维度一致；spacing 一致（容差 1e-3）；affine 一致（容差 1e-3）；影像全有限值；标签值域 ⊆ {0..15}；标签非空。
  - 标签值域：Tr 127 例与 Va 91 例的并集均为 {0..15}。每例最多缺 2 类，缺类按「GT 缺席（人工全类标注下）」处理，不视为异常。
  - label 15 缺席共 5 例：amos_0134 (M)、amos_0153 (F)、amos_0158 (F)、amos_0225 (F)、amos_0247 (M)。
- 冻结时无失败例和异常例，推理段的剔除计数从 0 起算。

## 3. 两臂 checkpoint（冻结时实测复核）

| 臂 | 路径 | sha256 |
|---|---|---|
| W | `~/data/BodyDonor/nnUNet_results_e1c/w/Dataset501_BodyDonorDistill/nnUNetTrainer_BDWeighted__nnUNetPlans__3d_lowres/fold_0/checkpoint_final.pth` | `0ad36f65e7d1b1ddb5fe0c61ad213b184fca959a1a9a60bcba0fe736ec6083eb` |
| U | `~/data/BodyDonor/nnUNet_results_e1c/u/Dataset501_BodyDonorDistill/nnUNetTrainer_BDIdentity__nnUNetPlans__3d_lowres/fold_0/checkpoint_final.pth` | `2705338a20c6e7e9dca3049ce21462734ebdfab6a2e436f50fab0813f8457e3f` |

推理前、推理后各复核一次；任一不符立即停止。

## 4. 标签语义

- 15 类 in-scope，与门禁评估同类表（AMOS 官方编码 1–15 = Dataset501 `DISTILL_CLASSES`）：1 spleen、2 kidney_right、3 kidney_left、4 gallbladder、5 esophagus、6 liver、7 stomach、8 aorta、9 inferior_vena_cava、10 pancreas、11 adrenal_gland_right、12 adrenal_gland_left、13 duodenum、14 urinary_bladder、15 prostate。
- label 15 是 AMOS 的 prostate/uterus 合并类：主口径**按合并类整类评分**；男性子集（元数据 `Patient's Sex`=M）的 label 15 另行附报。
- GT 缺席：AMOS 为人工全类标注，GT 缺席格作确认阴性的近似；报告用语一律写「GT 缺席（人工全类标注下）」，不写「确认阴性」。

## 5. 计分规则

- **主口径**（沿用现行门禁规则，与 `eval/e1c_gate_eval.py` 同代码路径）：
  - 只计 GT 出现的 (case, class) 格；GT 有、预测空记 Dice 0；GT 无的格整格排除。
  - 逐类均值的分母 = 该类 GT 出现例数；主指标 = 15 类逐类均值等权平均。
- **附报**：v2 空类规则 `empty_empty_eq_1`（全部格计分，双空 1.0，单边空 0.0）。

## 6. 推理设置（与门禁评估一致）

- 命令：`nnUNetv2_predict -i <input> -o <pred> -d 501 -c 3d_lowres -f 0 -tr <trainer> -chk checkpoint_final.pth -npp 1 -nps 1 -device cuda --disable_progress_bar`。
- TTA 保持默认开启，无额外后处理。
- 两臂仅 trainer 类（W `nnUNetTrainer_BDWeighted` / U `nnUNetTrainer_BDIdentity`）与 `nnUNet_results` 根（`nnUNet_results_e1c/w` / `nnUNet_results_e1c/u`）不同。
- env 含 `nnUNet_extTrainer=<repo>/scripts`、`PYTHONPATH=src:scripts`（绝对路径）。
- 预测目录：隔离新目录 `~/data/BodyDonor/e1c_expanded_eval/pred/{w,u}/`；输入目录同根另建；预测目录非空即拒绝（不复用旧预测）。
- GPU 锁 `~/data/BodyDonor/.gpu.lock`，两臂串行。

## 7. 指标（新队列单独主分析）

1. W、U、W−U（主口径，15 类等权）。
2. 逐例配对差（逐例 15 类等权均值的 W−U）：均值、中位数、SD、胜/负/平例数。
3. bootstrap 95% 区间：病例配对重抽样，B=20000，种子 20261216（与 `eval/e1c_stats_recheck.py` 一致）。分别给逐例配对差均值区间与主指标 W−U 区间。
4. 逐类表：支持数（GT 出现例数）、W、U、W−U。
5. 器官阳性 Dice：即主口径下各类 GT 出现格的 Dice。
6. GT 缺席（人工全类标注下）格的假阳性：逐器官发生率（预测非空格数 / GT 缺席格数）与体积（mL，由体素数 × spacing 乘积换算），prostate（label 15）重点单列。
7. 分层：站点（center/people）、厂商（Philips/TOSHIBA/SIEMENS）、性别（M/F）、Tr/Va。
8. 附报：旧门禁 30 例与新队列合并结果；v2 口径结果。

## 8. 停止条件

- 单例推理失败重试 1 次；仍失败则两臂同剔该例并记录。
- 剔除累计超 5%（>10 例）暂停汇报，不继续出分。
- 标签异常例（第 2 节）按同一规则剔除并记录，计入上述剔除计数。
- checkpoint 哈希变化，或发现预测污染（读入旧预测、预测目录非空），立即停止。

## 9. 判读规则

- 主指标 bootstrap 区间**与**逐例配对差 bootstrap 区间的下限均 >0，才支持加权收益。
- 两者上限均 <0，提示加权损害。
- 其余情形仍为证据不足：保留「收益未证实」，资源转步骤④，A 补种子暂缓。
- 假阳性面逐器官单独判读，不与主指标合并裁决。
- 效果最终裁决留用户。

## 10. 限制（预声明）

- 同数据集（AMOS22）新病例验证，不外推跨院泛化。
- 每臂单种子，种子方差未知。
- 排重方法局限见 1.1。
- 分布偏移：新队列含 people/SIEMENS 97 例；已用 65 例 AMOS 全部为 center 站点。

## 11. 冻结声明

本文件冻结后，不得增删病例或修改口径。确需改动时，作废本版、重新冻结、记录原因，并重记 sha256。冻结文档 sha256 记录于 `M7-E1C-EXPANDED-STAGE1-IMPL.md`。
