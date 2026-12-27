# M7 §4#4 Alembic 最小纪律（草案，待用户批准）

> 依据：M7-NEXT-PLAN §4#4。§5.1 把本项列为 e1b 的**前置检查项**：e1 若新增
> DecisionTrace 列则须先定纪律。本文件起草纪律文本 + 记录现有迁移链核实结果。
> **本轮未执行任何生产库迁移、未改任何迁移文件。**

## 1. 现有迁移链核实（2026-12-28 只读实测）

按 revision 图（`revision` / `down_revision`，**不按文件名排序**）核实的链：

```
3c17abaf19f7 (m0 core entities)
  → e7f3a1c9d204 (m5e maskversion source 32 + provenance)
  → b8e21c4a7f05 (m0 stale series source_instances_json)
  → a4f9e2c81d03 (m6f decision_traces 新表)
  → f8a3b9c2d1e4 (m7s3 decision_trace modality 列)
  → d2e6a8f4b1c7 (m7va research_eval_runs 新表)   ← 单 head
```

- `alembic heads` 实测：唯一 head = **`d2e6a8f4b1c7`**（与 §4#4 所述一致；其父
  才是 `f8a3b9c2d1e4`）。
- **生产库实测（只读连 `~/work/BodyDonor/bodydonor.db`，`mode=ro`）**：
  `alembic_version` = **`f8a3b9c2d1e4`**，即生产库**落后
  head 一个迁移**（`d2e6a8f4b1c7` 未升级）。其 `research_eval_runs` 表列已在
  但有 0 行——该表由 `init_db`/`create_all` 建出，非迁移升级所得。
  **本项只记录事实，不升级**（升级属用户批准的独立动作）。
- 守卫测试：`tests/test_alembic_chain.py`（链自洽 + 单 head + 往返 + 生产库落后如实标注）。

## 2. 最小纪律（草案，3 条）

### D-A. 每个迁移带 upgrade / downgrade 往返测试
- 每个新迁移必须能 `upgrade head → downgrade <prev> → upgrade head` 往返，且往返
  后 schema 与直接 `upgrade head` 一致（列/索引/约束）。
- 往返测试在临时库（`tmp_path`）跑，**不得连生产库**。
- 归属：`tests/test_db.py`（既有 `test_alembic_downgrade_up_roundtrip`）或迁移专属
  测试（如 `tests/test_m6f_trace.py::test_migration_s3_roundtrip_upgrade_downgrade_upgrade`）。

### D-B. 生产库先备份再迁移
- 迁移生产库前，先对 `bodydonor.db`（含 `-wal`/`-shm`）做快照备份，记录备份
  sha256；迁移后核对 `alembic_version` = 预期 head 且 `PRAGMA foreign_key_check`
  为空。
- 备份/迁移是一次**人工批准**的动作，不写进自动测试、不在 CI 里对生产库执行。

### D-C. 迁移只增不改
- 已合入的迁移文件**不再改写**（不改 `upgrade()`/`downgrade()` 语义、不改
  `revision`）。修正 schema 一律**新增**迁移接在链尾。
- 新增列尽量可空或带默认；新表 NOT NULL 只对无存量行的表成立（如既有
  `d2e6a8f4b1c7` 的说明）。
- 本项不改既有迁移文件（`git log -- alembic/versions/` 只应看到新增）。

## 3. 与 e1 的关系

- e1 若**仅新增 `pipeline_stage` 取值**（D6：`distill_weighting`），`pipeline_stage`
  是 `String(32)`，**不需要迁移**（D13 已定）。
- e1 若**新增 DecisionTrace 列**，则须先定本纪律，并按 D-A～D-C 执行。

## 4. 未决（留用户定）

- 是否批准本纪律文本作为 e1b 前置检查项。
- 生产库何时从 `f8a3b9c2d1e4` 升级到 `d2e6a8f4b1c7`（需用户批准备份+迁移窗口）。
