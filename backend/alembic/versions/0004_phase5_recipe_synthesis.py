"""Add recipe_synthesis_jobs table and extend clarification_items and recipes.

Revision ID: 0004_phase5_recipe_synthesis
Revises: 0003_phase4_video_intelligence
Create Date: 2026-12-19 13:45:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_phase5_recipe_synthesis"
down_revision: Union[str, Sequence[str], None] = "0003_phase4_video_intelligence"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "recipe_synthesis_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("model_id", sa.String(length=200), nullable=True),
        sa.Column("input_snapshot_summary", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed')",
            name="ck_recipe_synthesis_jobs_status",
        ),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_recipe_synthesis_jobs_session_id",
        "recipe_synthesis_jobs",
        ["session_id"],
        unique=False,
    )
    op.create_index(
        "ix_recipe_synthesis_jobs_status", "recipe_synthesis_jobs", ["status"], unique=False
    )
    op.create_index(
        "ix_recipe_synthesis_jobs_created_at",
        "recipe_synthesis_jobs",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_recipe_synthesis_jobs_session_created",
        "recipe_synthesis_jobs",
        ["session_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_recipe_synthesis_jobs_session_status",
        "recipe_synthesis_jobs",
        ["session_id", "status"],
        unique=False,
    )

    with op.batch_alter_table("clarification_items", schema=None) as batch_op:
        batch_op.add_column(sa.Column("synthesis_job_id", sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column("category", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("field_reference", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("evidence_refs", sa.JSON(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("CURRENT_TIMESTAMP"),
            )
        )
        batch_op.add_column(
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("CURRENT_TIMESTAMP"),
            )
        )
        batch_op.create_index(
            "ix_clarification_items_synthesis_job_id", ["synthesis_job_id"], unique=False
        )
        batch_op.create_index("ix_clarification_items_category", ["category"], unique=False)
        batch_op.create_index("ix_clarification_items_created_at", ["created_at"], unique=False)
        batch_op.create_foreign_key(
            "fk_clarification_items_synthesis_job_id",
            "recipe_synthesis_jobs",
            ["synthesis_job_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("recipes", schema=None) as batch_op:
        batch_op.add_column(sa.Column("synthesis_job_id", sa.String(length=36), nullable=True))
        batch_op.add_column(
            sa.Column("status", sa.String(length=32), nullable=False, server_default="draft")
        )
        batch_op.add_column(
            sa.Column("version", sa.Integer(), nullable=False, server_default="1")
        )
        batch_op.add_column(sa.Column("model_id", sa.String(length=200), nullable=True))
        batch_op.add_column(sa.Column("source_summary", sa.JSON(), nullable=True))
        batch_op.create_check_constraint(
            "ck_recipes_status",
            "status IN ('draft', 'needs_clarification', 'finalized')",
        )
        batch_op.create_index("ix_recipes_synthesis_job_id", ["synthesis_job_id"], unique=False)
        batch_op.create_index("ix_recipes_status", ["status"], unique=False)
        batch_op.create_index(
            "ix_recipes_session_version", ["session_id", "version"], unique=False
        )
        batch_op.create_foreign_key(
            "fk_recipes_synthesis_job_id",
            "recipe_synthesis_jobs",
            ["synthesis_job_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("recipes", schema=None) as batch_op:
        batch_op.drop_constraint("fk_recipes_synthesis_job_id", type_="foreignkey")
        batch_op.drop_constraint("ck_recipes_status", type_="check")
        batch_op.drop_index("ix_recipes_session_version")
        batch_op.drop_index("ix_recipes_status")
        batch_op.drop_index("ix_recipes_synthesis_job_id")
        batch_op.drop_column("source_summary")
        batch_op.drop_column("model_id")
        batch_op.drop_column("version")
        batch_op.drop_column("status")
        batch_op.drop_column("synthesis_job_id")

    with op.batch_alter_table("clarification_items", schema=None) as batch_op:
        batch_op.drop_constraint("fk_clarification_items_synthesis_job_id", type_="foreignkey")
        batch_op.drop_index("ix_clarification_items_created_at")
        batch_op.drop_index("ix_clarification_items_category")
        batch_op.drop_index("ix_clarification_items_synthesis_job_id")
        batch_op.drop_column("updated_at")
        batch_op.drop_column("created_at")
        batch_op.drop_column("evidence_refs")
        batch_op.drop_column("field_reference")
        batch_op.drop_column("category")
        batch_op.drop_column("synthesis_job_id")

    op.drop_index("ix_recipe_synthesis_jobs_session_status", table_name="recipe_synthesis_jobs")
    op.drop_index("ix_recipe_synthesis_jobs_session_created", table_name="recipe_synthesis_jobs")
    op.drop_index("ix_recipe_synthesis_jobs_created_at", table_name="recipe_synthesis_jobs")
    op.drop_index("ix_recipe_synthesis_jobs_status", table_name="recipe_synthesis_jobs")
    op.drop_index("ix_recipe_synthesis_jobs_session_id", table_name="recipe_synthesis_jobs")
    op.drop_table("recipe_synthesis_jobs")
