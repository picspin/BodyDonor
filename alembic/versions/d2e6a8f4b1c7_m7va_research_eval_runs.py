"""m7va: research_eval_runs 新表（研究评估运行审计，run 维度）

Revision ID: d2e6a8f4b1c7
Revises: f8a3b9c2d1e4
Create Date: 2026-11-30

M7 §12：研究评估运行的 run 维度审计记录（不复用 UsageLedger 的按病例、
按月/年去重口径）。run 粒度 append-only，每次直调 run_total 的入口一条。
列全可空除 PK/entry_source/run_id/purpose/operator——新表无存量行，
NOT NULL 无迁移风险。
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d2e6a8f4b1c7"
down_revision: str | Sequence[str] | None = "f8a3b9c2d1e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _table_exists(conn: Any, table: str) -> bool:
    row = conn.execute(
        sa.text("SELECT COUNT(*) FROM pragma_table_info(:table)"),
        {"table": table},
    ).scalar()
    return bool(row)


def upgrade() -> None:
    """Upgrade schema."""
    conn = op.get_bind()
    if _table_exists(conn, "research_eval_runs"):
        return
    op.create_table(
        "research_eval_runs",
        sa.Column("research_run_id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("entry_source", sa.String(length=16), nullable=False),
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("purpose", sa.String(length=255), nullable=False),
        sa.Column("dataset_name", sa.String(length=64), nullable=False),
        sa.Column("operator", sa.String(length=128), nullable=False),
        sa.Column("input_key", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("research_run_id"),
    )
    with op.batch_alter_table("research_eval_runs") as batch:
        batch.create_index("ix_research_eval_runs_run_id", ["run_id"])
        batch.create_index("ix_research_eval_runs_entry_source", ["entry_source"])


def downgrade() -> None:
    """Downgrade schema."""
    conn = op.get_bind()
    if not _table_exists(conn, "research_eval_runs"):
        return
    op.drop_table("research_eval_runs")
