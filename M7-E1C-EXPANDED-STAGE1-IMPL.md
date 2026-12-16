# M7-E1C 扩集评估 阶段②·第一段 — 实施日志

日期：2026-12-16 至 2026-12-17。分支：`feat/m7-e1c-fulltrain-fix`，起点 2111489。

本段只做三件事：下载、完整性校验、冻结协议。**没有推理，没有产生或查看任何新队列分数**，也没有改动 config、两臂 checkpoint、既有评估产物、生产库或影子 scratch。

## 产物

- `eval/e1c_expand_download.py`：
  - `download` 子命令：用 Zenodo 7262581 Range 按成员提取，复用 `scripts/build_e1a_calib_split.py` 的 `_range` / `_head`。每例至多 3 次尝试；本地文件的 CRC32 与大小若与 zip 中央目录一致就跳过；失败例写入清单，不替换。
  - `integrity` 子命令。
- `eval/e1c_expanded_integrity.json`：逐例记录大小、sha256、shape、spacing、标签值域、缺类、异常，另有汇总。
- `M7-E1C-EXPANDED-EVAL-FROZEN.md`：冻结协议。
- 数据：`~/data/BodyDonor/e1c_expanded_eval/{images,labels}/`，218+218 个文件，共 10.26 GB。

## 前置复核

两臂 checkpoint_final 的 sha256 在开工时和冻结前各实测一次，均与任务书一致：
- W `0ad36f65e7d1b1ddb5fe0c61ad213b184fca959a1a9a60bcba0fe736ec6083eb`
- U `2705338a20c6e7e9dca3049ce21462734ebdfab6a2e436f50fab0813f8457e3f`

## 下载结果

- **218/218 成功，失败 0，无替换。**
- 重跑幂等验证：第 4 次运行时 218 例的 image 和 label 全部是 `skipped_verified`（逐个文件校验 CRC32），结果 `done: ok=218 failed=[]`。
- 过程记录（如实）：
  1. 第 1 次运行（4 workers）跑了约 3 分钟。实测吞吐约 0.7 MB/s，我手动停掉，改测并发。curl 实测单流约 0.31 MB/s，8 流每流约 0.145 MB/s，可见 Zenodo 对总带宽封顶，加并发也没用。
  2. 第 2 次运行（8 workers）在达到后台 2 h 时限时被杀，当时完成 127 例。
  3. 第 3 次运行启动时，HEAD 请求遇到 SSL 读超时，脚本当时没有重试，整轮退出。我给 HEAD 补上有界重试（3 次），重启。
  4. 第 4 次运行补完剩余 91 例，用时 02:27–04:04。
  5. 每次中断后都删掉了 `.part` 半成品。半成品从不会成为正式文件：下载完 zipfile 先做 CRC 校验，再原子 rename。
- 整个过程没有出现单例 attempt 失败（日志中没有 `attempt N failed`）。

## 完整性校验

- **218/218 无异常。**
  - 全部 NIfTI 可读，且全量解压。
  - image/label 的 shape、spacing、affine 全部一致。
  - 影像全为有限值。
  - 标签值域都在 {0..15} 内，标签 dtype 为 uint16 172 例、uint8 46 例。
- 失败名单：无。异常名单：无。

### Va 来源病例标签值域实测（盘点时未实测，本段补上）

- Va 91 例：所有标签值的并集 = {0..15}，与 Tr 相同，**Va 中的 CT 也是 1..15 编码**。
- 各类出现例数：1:91、2:89、3:91、4:85、5:91、6:91、7:90、8:91、9:91、10:91、11:91、12:91、13:90、14:91、15:90。
- Va 缺类明细：
  - 2：amos_0112、amos_0323
  - 4：amos_0056、0070、0150、0191、0313、0356
  - 7：amos_0311
  - 13：amos_0056
  - 15：amos_0247（M）
- Tr 127 例（作对照）：
  - 各类出现例数：1:126、2:127、3:126、4:120、5:126、6:127、7:126、8:127、9:127、10:127、11:127、12:127、13:127、14:125、15:123。
  - label 15 缺席：amos_0134（M）、0153（F）、0158（F）、0225（F）。
- 每例最多缺 2 类，全部按「GT 缺席（人工全类标注下）」记录，不算异常，也不剔除。

## 冻结

- 冻结文档：`M7-E1C-EXPANDED-EVAL-FROZEN.md`
- **sha256 = `e67db8f53120ea6418f6dff6b48ecdbae12b0e4f89950d58b47c954403e097ba`**
- 名单哈希：`445ffb02721ea35bc7601e4d8c0f507678ba55ef5344d927b704ffda67f5af77`，即 clean_case_ids 排序后用 `\n` 连接再取 sha256。
- 盘点 JSON 的 sha256：`b6fdf85516d81cf064d5786f6d6fc0a0f9fa8f2074a261672af4cc2c761d30e5`
- 完整性 JSON 的 sha256：`72153ebf09d6dcd8b008b27f7c9de74a45ff4727fc1cedebcb4dcf4c61c702e0`

## 质量

- 对 `eval/e1c_expand_download.py` 运行 `ruff check` 与 `ruff format --check`，均通过。
- 没有新增单元测试。脚本的自检方式是：断言名单为 218 例且不重复；zip 成员唯一性断言；下载后 CRC32 和大小比对；跑完整个 integrity 全量。
- `eval/` 目录默认被 gitignore，所以本次产物与 e1c 既有文件一样，用 `git add -f` 加入版本库。

## 未决与交给推理段

- 推理段需按冻结文档第 6–8 节实现驱动，可参照 `eval/e1c_gate_eval.py` 的隔离与 GPU 锁写法。驱动脚本不在本段范围。
- 许可两处说法不一致（dataset.json 为 CC-BY-SA 4.0，Zenodo 为 cc-by-4.0），已按严格的一方处理，预测掩码不再分发。
