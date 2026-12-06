"""e1b trace 接线单测（M7-NEXT-PLAN §1.4 第 4 项，D6/D13 已定，红先于绿）。

- 新 stage `distill_weighting`（真实新阶段，不复用 QC 阶段；pipeline_stage
  为 String(32)，仅新增取值不需要改表——D13：本轮不加表/列）。
- DecisionTrace 的 series_id / mask_version_id 非空列：训练批次**不伪造**
  这两个标识——批次级证据（manifest 哈希、checkpoint 哈希）放 run manifest
  （不可变 run manifest），不进 trace。
- D12：scratch 环境（tmp_path 临时库）真实 trace 写入、查询和来源回溯。
"""

# ruff: noqa: N802, N803 — 测试辅助保持同形
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, SRC)

trace_mod = pytest.importorskip("bodydonor.qc_trace")


@pytest.fixture
def scratch_db(tmp_path: Path, monkeypatch):
    """临时库 + Settings 绑定（不动真库；test_verify_loop_chain 同模式）。"""
    from bodydonor import db as bdb
    from bodydonor.config import Settings

    url = f"sqlite:///{tmp_path / 'e1b_trace.db'}"
    bdb.init_db(url)
    s = Settings()
    s.database.url = url
    return s


def _write_distill_trace(scratch_db, run_id: str, series_id: str,
                         mask_version_id: str, manifest_sha: str) -> None:
    """scratch 库真实写一条 distill_weighting trace（qc_trace 记录函数）。"""
    from sqlalchemy.orm import Session

    from bodydonor import db as bdb
    from bodydonor.qc_trace import record_distill_weighting_trace

    engine = bdb._engine(scratch_db.database.url)
    try:
        with engine.connect() as conn:
            sess = Session(conn)
            try:
                sess.add(
                    record_distill_weighting_trace(
                        series_id=series_id,
                        mask_version_id=mask_version_id,
                        run_id=run_id,
                        manifest_sha256=manifest_sha,
                    )
                )
                sess.commit()
            finally:
                sess.close()
    finally:
        engine.dispose()


class TestDistillWeightingStage:
    """新 stage distill_weighting：批次证据放 run manifest，不伪造 series/mv。"""

    def test_trace_records_real_stage(self, scratch_db) -> None:
        """写入 → 查询 → 来源回溯（D12：scratch 环境三步真实验证）。"""
        from sqlalchemy import select
        from sqlalchemy.orm import Session

        from bodydonor import db as bdb
        from bodydonor.models import DecisionTrace

        run_id = "e1b-w-20261206T000000Z"
        manifest_sha = "9" * 64
        # 真实 series_id / mask_version_id（非伪造占位——引用真实病例/mask）
        _write_distill_trace(
            scratch_db, run_id,
            series_id="series-e1b-real", mask_version_id="mv-e1b-real",
            manifest_sha=manifest_sha,
        )
        # 查询（scratch 库真实 SQL 查）
        engine = bdb._engine(scratch_db.database.url)
        try:
            with engine.connect() as conn:
                s = Session(conn)
                try:
                    rows = (
                        s.execute(
                            select(DecisionTrace).where(
                                DecisionTrace.pipeline_stage == "distill_weighting"
                            )
                        )
                        .scalars()
                        .all()
                    )
                finally:
                    s.close()
        finally:
            engine.dispose()
        assert len(rows) == 1
        row = rows[0]
        assert row.series_id == "series-e1b-real"
        assert row.mask_version_id == "mv-e1b-real"
        # 来源回溯：input_refs 带回 run manifest（批次级证据）
        refs = row.input_refs
        assert refs["run_manifest"]["run_id"] == run_id
        assert refs["run_manifest"]["weight_manifest_sha256"] == manifest_sha

    def test_no_fake_series_for_batches(self, scratch_db) -> None:
        """批次级 trace 不伪造 series_id/mask_version_id（非空列不造假填充）。

        run manifest 只进 input_refs（批次证据），series_id/mask_version_id
        必须由调用方给真实值——给空即 raise，不落"伪占位"行。
        """
        from bodydonor.qc_trace import record_distill_weighting_trace

        with pytest.raises(ValueError, match="series_id"):
            record_distill_weighting_trace(
                series_id="",  # 空 = 无真实病例可引用
                mask_version_id="mv-x",
                run_id="run-x",
                manifest_sha256="a" * 64,
            )
        with pytest.raises(ValueError, match="mask_version_id"):
            record_distill_weighting_trace(
                series_id="s-x",
                mask_version_id="",
                run_id="run-x",
                manifest_sha256="a" * 64,
            )

    def test_stage_value_within_string32(self) -> None:
        """pipeline_stage 值长度 ≤ 32（String(32) 列，仅新增取值不改表）。"""
        assert len("distill_weighting") <= 32

    def test_run_manifest_immutable_document(self, tmp_path: Path) -> None:
        """run manifest 落盘后不可变（批次级证据的持久事实源）。

        同路径重写（含同输入）即 raise——不可变 = 不原地改写既有 manifest，
        不同 run 用不同路径。
        """
        from bodydonor.e1b_trainer import write_run_manifest

        p = tmp_path / "run-manifest.json"
        m = tmp_path / "m.json"
        m.write_text("{}", encoding="utf-8")
        write_run_manifest(
            p,
            run_id="run-1",
            weight_manifest_path=m,
            arm_id="w",
        )
        first = p.read_text(encoding="utf-8")
        assert '"run_id": "run-1"' in first
        assert '"arm_id": "w"' in first
        # 同输入重写也拒绝（不可变：不原地改写，不同 run 用不同路径）
        with pytest.raises(RuntimeError, match="已存在"):
            write_run_manifest(
                p,
                run_id="run-1",
                weight_manifest_path=m,
                arm_id="w",
            )
        # 拒绝后字节不变（无半写状态）
        assert p.read_text(encoding="utf-8") == first
