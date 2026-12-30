# M7-E1C 扩评估集数据源盘点 — 实施报告（B）

日期：2026-12-16。分支：`feat/m7-e1c-fulltrain-fix`。

本轮只读：没有下载，没有推理，没有冻结名单，也没有写库。前提是 A 的对账已经通过（最大差 2.22e-16）。

- 脚本：`eval/e1c_expand_inventory.py`
- 结果：`eval/e1c_expand_inventory.json`，包含全部名单与分组
- 复跑命令：`~/work/BodyDonor/.venv/bin/python eval/e1c_expand_inventory.py`，约 2–3 分钟，主要耗时在读 65 个本地标签抽取值集合

## 结论（先读）

1. **本地现有数据中没有任何干净的新 CT 病例。**
   - 本地 CT 共 90 例：`ct_lite` 25 例，`amos22_subset` 40 例，`calib/amos22_ct` 25 例。这 90 例恰好等于 train 35 + calib 25 + gate 30，全部已用。
   - 其他目录要么是 MRI（`n1/` 下的 AMOS MRI、CHAOS、CrossPan、TS-MRI zip），要么是派生物或测试数据（`storage`、`student_*`、`nnUNet_*`、`e1c_gate_eval`）。
2. **唯一可行的来源是 AMOS22 CT 的未下载部分**，即 Zenodo 7262581 的 `amos22.zip`。
   - 按 zip 中央目录清单统计，有标签的 CT（labelsTr + labelsVa）共 300 例，影像也齐全。
   - 去掉已用的 65 例，剩 235 例。
   - 再按患者级元数据排重，剩 **218 例干净候选**。按 zip 压缩体积估算，下载量约 **10.24 GB**。
   - **约 100 例的规模可以达到**，但前提是下载约 4.7 GB（100 例 × 平均 46.98 MB）。按任务书要求，本轮只报告，不下载。
3. **TotalSegmentator 数据集（CT-Lite 镜像）不建议作为新队列主源**：
   - 当前 25 例全部已用。
   - 它与 AMOS 的患者重叠无法排除，因为 TS 来自巴塞尔大学医院，AMOS 来自中国两家机构，理论上来源不同，但 TS 的元数据没有可比对字段。
   - 更关键的是，它的 GT 是半自动标注，GT 缺席不能当作确认阴性，不适合做假阳性主指标。
   - 详见第 3 节。

## 1. train / calib / gate 清单及出处

| 集 | n | 构成 | 出处（以实盘为准） |
|---|---|---|---|
| gate | 30 | ts_public 15 例（s0045…s0847）+ AMOS 15 例（amos_0001…0023） | `eval/holdout.txt`（第二列为来源） |
| calib | 25 | AMOS 25 例：amos_0069、0071、0072、0075–0079、0081、0083、0084、0086、0088、0089、0092、0094、0097–0099、0102–0105、0109、0110 | `eval/e1a_calib_split.json` 的 `case_ids`；本地 `~/data/BodyDonor/calib/amos22_ct/` 25 个目录与之逐一对应 |
| train | 35 | AMOS 25 例（amos_0024…0067）+ CT-Lite 10 例（s0899、s1049、s1055、s1079、s1128、s1345、s1354、s1374、s1391、s1394） | `~/data/BodyDonor/nnUNet_raw/Dataset501_BodyDonorDistill/labelsTr`（35 个文件，与 `manifest.json` 中 `n_cases` 一致） |

脚本断言三集两两不相交，与 `e1a_calib_split.json` 中 `disjointness` 字段的记录一致。

**calib 25 例的排除**：W 的类权重由 calib 导出，calib 病例绝不能进入新评估集。脚本做了两层排除：
- ID 级：全部排除，并断言 `clean ∩ calib = ∅`。
- 患者级：另外排除 5 例与 calib 疑似同患者的病例，见第 2.3 节。

## 2. 数据源盘点

### 2.1 本地目录（`~/data/BodyDonor/`）

| 目录 | 内容 | 病例数 | 新病例 | 说明 |
|---|---|---|---|---|
| `downloads/ct_lite/` | TS 数据集 CT-Lite 镜像（HF `YongchengYAO/TotalSegmentator-CT-Lite`）：images/masks 各 25 个，另有 ts_out、manifest、117 类 ts_class_map | 25 | 0 | 15 例在 gate，10 例在 train |
| `downloads/amos22_subset/` | AMOS CT 的 train/imagesTr+labelsTr（HF `MedOtter/amos22-ct-dataset`），每 case 一个 ts_out 目录 | 40 | 0 | 15 例在 gate，25 例在 train |
| `calib/amos22_ct/` | AMOS CT（Zenodo Range 提取），每例含影像、labelsTr、ts_out、source.json | 25 | 0 | 即 calib，**禁用** |
| `downloads/n1/amos22_mri/amos22/` | AMOS **MRI**（id ≥ 500）：Tr 40 / Va 20 / Ts 41，另有 dataset.json、readme.md、`_zip_inventory.json` | 101 | — | 模态不符；但 `_zip_inventory.json` 是整个 amos22.zip 的成员表，本盘点依据它 |
| `downloads/n1/{chaos*,crosspan*,mri_gate,tsmri_v3}` | CHAOS MRI、CrossPan MRI、TS-MRI v3 zip | — | — | 全部是 MRI，不适用 |
| `amos22_meta/` | `labeled_data_meta_0000_0599.csv`（Zenodo 7262581，sha256 cdb3ba1a…，见 `eval/label15_semantics_evidence.json`） | 599 行（CT 499 行） | — | 用于患者级排重 |
| `nnUNet_raw/`、`nnUNet_preprocessed/`、`student_train/`、`student_holdout/`、`e1c_gate_eval/`、`nnUNet_results*` | 训练与评估派生物 | — | 0 | 只是已用病例的副本或链接 |
| `storage/` | app 测试和 verify-loop 用的 5 个 series（amos_0004、case-m6b、case-s3、case-wired、img） | — | 0 | 合成或测试数据，或已用病例 |
| `tmp/` | 运行时临时目录 | — | 0 | — |

另外，`~/work/bodydonor-plans/n1-2a-evidence/meta-v{2,3}*.csv` 是 **TS-MRI** 的元数据，与 CT 无关。

### 2.2 AMOS22 CT（Zenodo 7262581 `amos22.zip`）

- **规模（实测，来自 zip 中央目录清单，不是凭记忆）**：

  | 部分 | CT 例数 | 压缩体积 |
  |---|---|---|
  | imagesTr | 200 | 8.20 GB |
  | labelsTr | 200 | 0.02 GB |
  | imagesVa | 100 | 4.70 GB |
  | labelsVa | 100 | 0.01 GB |
  | imagesTs（无标签） | 199 | 9.98 GB |

  zip 总大小 24.23 GB。按 readme，id < 500 为 CT，所以有标签 CT 共 300 例，影像与标签都齐全。
- **ID 格式**：`amos_NNNN`，readme 原文为 "id numbers less than 500 belong to CT data"。
- **许可**：
  - 本地 `dataset.json` 写的是 `"licence": "CC-BY-SA 4.0"`。
  - 项目 `LICENSES-THIRD-PARTY.md` 第 281 行按 Zenodo API 核查，记录为 `cc-by-4.0`（2026-11-06）。
  - 两处说法不一致，需要协调方确认以哪个为准。作为评估用途，两者都允许，署名义务同样适用。
- **标签值集合（抽样实测）**：读了本地 65 个 AMOS CT 标签（subset 40 + calib 25），值域为 {1..15}，每个值出现的例数为：1:64、2:65、3:65、4:62、5:65、6:65、7:64、8:65、9:65、10:65、11:64、12:65、13:65、14:63、15:62。
  - 另读了 labelsVa 中 2 例 MRI（amos_0544、0545），值为 {1..13}。这是 MRI 的情况，不能代表 Va 中的 CT。
  - Va 中 CT 的标签值集合还没有实测，因为没有下载。dataset.json 的 15 类定义对 Tr 和 Va 都适用。
- **与 15 类的映射**：AMOS 官方编码 1–15 与 Dataset501 的 15 类逐一对应（`AMOS_LABEL_MAP` 与 `e1a_calib_split.json` 的 `label_encoding`），没有缺失类。
  - **label 15 是 "prostate/uterus" 合并类**：男性为 prostate，女性为 uterus。学生模型输出名为 prostate。按 e1c 门禁惯例，label 15 整类计分，男性子集附报，性别取自元数据 `Patient's Sex`，候选池 218 例全部有性别字段。
- **标注完整性与阴性**：AMOS 每例都按 15 类人工精标。GT 缺少某值（例如 amos_0009 没有 14/15，amos_0067 没有 4）多是真实缺席（如切除）或视野外。
  - 本地没有逐例"阴性已确认"的书面声明。
  - 因此新队列中 AMOS 的 GT 缺席格可以作为"确认阴性"的**最佳可得近似**，但报告仍需写作"GT 缺席（人工全类标注下）"，不应写成确认阴性。
  - 如果要严格确认阴性，需要每例人工复核视野是否覆盖该器官区域，这超出本轮范围。

### 2.3 AMOS 患者级排重

AMOS 的 readme 和 dataset.json 都没有提供患者 ID。所以 `e1a_calib_split.json` 中"每 case 一患者"的说法**没有文档依据**，实测也表明不成立。

- **方法**：元数据中 `(Patient's Birth Date, Patient's Sex)` 相同，就视为疑似同一患者。
  - CT 共 499 行，出生日期 460 个不同值，空值 0 个。
  - 相同键的组共 37 组。其中大部分同时满足同厂商、同站点，而且采集日期相同或相近，所以是同患者的可能性很高，不像是巧合。
- **排除与已用病例同患者的候选（9 例）**：

  | 候选 | 疑似同患者的已用病例 |
  |---|---|
  | amos_0029 | calib amos_0104 |
  | amos_0136 | calib amos_0094 |
  | amos_0156 | calib amos_0088 |
  | amos_0207 | calib amos_0102 |
  | amos_0117 | train amos_0044 |
  | amos_0167 | train amos_0064 |
  | amos_0173 | train amos_0049 |
  | amos_0119 | gate amos_0019 |
  | amos_0120 | gate amos_0021 |

  - 注意 amos_0207 与 amos_0102 的厂商不同（SIEMENS 对 Philips），出生日期相同可能是巧合，但按保守原则排除。
- **候选之间同患者的组（8 组）**：每组保留 ID 最小的一例，去掉另一例，共去掉 8 例：0219、0280、0111、0143、0185、0200、0177、0138。
  - 如果改为按种子随机保留，结果是等价的；这只是确定性规则。
- **已用病例之间也有疑似同患者（既有问题，记录在案）**：
  - gate 的 amos_0014 与未标注 Ts 的 amos_0107 同键，不影响本次。
  - gate、train、calib 三集之间没有同键对。脚本已经遍历检查：37 组中没有任何一组同时含两个已用病例。
- **局限**：
  - 只有元数据排重，没有做影像哈希排重。同患者的不同扫描，影像哈希本来就不同，所以哈希只能抓到完全重复的文件。
  - 生日加性别会漏掉元数据录错的情况，也可能误杀巧合相同的情况。在 499 例中，生日巧合相同的概率很低。

**排重后的干净候选：218 例**（JSON 中 `clean_case_ids`，范围 amos_0008–amos_0410）。

| 维度 | 构成 |
|---|---|
| 划分 | Tr 127 / Va 91 |
| 性别 | M 137 / F 81 |
| 站点 / 厂商 | center-Philips 63、center-TOSHIBA 58、**people-SIEMENS 97** |
| 下载量 | zip 压缩 10.24 GB；平均 46.98 MB/例，100 例约 4.7 GB |

**分布偏移提示**：已用的 65 例 AMOS（train、calib、gate）**全部来自 center 站点（TOSHIBA 和 Philips）**，没有一例来自 people 站点（SIEMENS）。

- 新候选中有 97 例来自 people-SIEMENS 站点，在 AMOS 内部是"新站点、新厂商"。
- 这仍是同一数据集，按用户决定不能扩展成跨院泛化结论。但它会让新队列与门禁 AMOS 15 例在分布上不同，所以抽样时应按站点分层，并分层报告。

### 2.4 TotalSegmentator CT 数据集（CT-Lite 镜像 / Zenodo 6802614、10047292）

- **规模**：`LICENSES-THIRD-PARTY.md` 第 279–280、295 行记录 v1 为 1204 例、v2 为 1228 例，许可 cc-by-4.0。这是 2026-11-06 的核查记录，本轮没有重新核实。本地只有 25 例，`scripts/dl_ct_lite.py` 支持按 case 做 Range 抓取。
- **ID 格式**：`sNNNN`。
- **标签**：117 类（`ts_class_map.json`）。15 类中 14 类可以直接映射（编码见 `ts_class_map.json`）。**uterus 缺失**：TS 只有 prostate，没有 uterus，所以 label 15 对女性病例不可比。抽样 s0899 有 110 个值，s0045 有 75 个值，最大值 117。
- **排重**：ID 与已用 25 例不相交的病例都可算新病例。但 TS 元数据本地没有 CT 版（plans 仓只有 TS-MRI 的 meta），无法做患者级排重；与 AMOS 的患者重叠只能根据机构不同推断为不可能，无法验证。
- **标注完整性**：TS 的 mask 是 nnU-Net 预测后人工修正的半自动标注，扫描视野多变（全身、局部都有），**GT 缺席不能当作确认阴性**。另外，TS 的 GT 风格与本项目的 total 教师同源（TS 模型），用它评估学生，与"人工金标准"的独立性较弱。
- **结论**：不建议作为新队列主源。如果需要补到第二来源，可以作为附报层，但假阳性指标在该层只能报"GT 缺席格"，不能报确认阴性。

### 2.5 其他

本地没有其他公开 CT 源（例如 BTCV、FLARE、WORD、AbdomenCT-1K）。这些都没有下载，也没有许可记录，本轮不评估。

## 3. 能否达到约 100 例

**能。** AMOS22 CT 干净候选有 218 例，大于 100，但需要下载，本地现有 0 例。

**建议的候选池与抽选原则**（只是建议，冻结由协调方另行派发）：

1. 池子是第 2.3 节的 218 例，排除名单与理由写入冻结协议。
2. 预先固定种子做分层随机抽样，不挑病例：
   - 分层 = 站点/厂商三层（center-Philips、center-TOSHIBA、people-SIEMENS）× 性别。
   - 每层按池中比例分配，或等比例分配，由协调方定。
   - 抽完再下载，不按影像质量或标签内容做事后筛选。
3. 下载后、推理前做两项检查，失败的病例列入"存疑"并按协议处理，不静默替换：
   - 实测标签值集合，确认 Va 中 CT 也是 1..15。
   - 实测影像可读性，s0209 类 orthofix 的情况要提前发现。
4. Tr 与 Va 都可以用。两者都有人工标签，AMOS 的 Va 本来就是官方验证集。

**存疑病例单列**：
- 与已用病例疑似同患者的 9 例，已排除，见 2.3。
- 候选内疑似同患者去掉的 8 例，已排除。
- amos_0207 / amos_0102 厂商不同，可能误杀，按保守原则排除。
- 下载前无法预判标签缺类或视野不全的病例，按协议在推理前记录，不替换。

**样本量与区间半宽**：按逐例配对差 SD 0.009350（门禁 30 例，ddof=1）估算 t 95% 半宽 = t₀.₉₇₅,n−1 · SD/√n。

| n | 30 | 50 | 75 | 100 | 150 | 200 | 218 |
|---|---|---|---|---|---|---|---|
| 半宽 | 0.003491 | 0.002657 | 0.002151 | 0.001855 | 0.001509 | 0.001304 | 0.001248 |

注意：
- 新队列的 SD 可能不同。新站点和病例异质性可能使 SD 变大；而门禁的 SD 主要被 s0209 撑大，去掉它后为 0.0062。
- 门禁 W−U 点估计约为 −0.0009 到 +0.0004，在 n=100 的半宽下仍可能覆盖 0。100 例能把区间缩到约 ±0.0019，但如果真实效应在 0.001 量级，100 例不足以确证。这与用户已明确的"100 是预算起点"一致。

## 4. 下载选项（只报不下）

| 来源 | 内容 | 预计体积 | 许可 | 依据 |
|---|---|---|---|---|
| Zenodo 7262581 `amos22.zip`，按成员 Range 提取 | 100 例 CT（影像加标签） | 约 4.7 GB | CC BY 4.0（Zenodo）；dataset.json 写 CC-BY-SA 4.0 | `_zip_inventory.json` 逐成员压缩大小；`scripts/build_e1a_calib_split.py` 已有 Range 提取实现（calib 25 例即由此取得） |
| 同上 | 全部 218 例干净候选 | 约 10.24 GB | 同上 | 同上 |
| HF `MedOtter/amos22-ct-dataset` | per-case NIfTI | 未核实其是否含 Va | CC-BY-4.0（LICENSES 第 294 行） | subset 40 例来源；本轮未联网核实 |

## 5. 质量检查

- `ruff check` 和 `ruff format --check` 对 `eval/e1c_expand_inventory.py` 均通过。
- 脚本断言：三集规模与互斥；已用的 AMOS 全在 Tr；候选全部有元数据；`clean ∩ calib = ∅`。
- 没有新增测试：这是只读盘点脚本，用断言做自检。
