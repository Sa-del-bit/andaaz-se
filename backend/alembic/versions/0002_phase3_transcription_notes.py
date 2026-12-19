"""Add transcription_jobs table and Phase 3 provenance columns on segments and notes.

Revision ID: 0002_phase3_transcription_notes
Revises: 0001_initial_schema
Create Date: 2026-12-19 13:05:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0002_phase3_transcription_notes"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "transcription_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("media_asset_id", sa.String(length=36), nullable=False),
        sa.Column("job_name", sa.String(length=200), nullable=False),
        sa.Column("source_type", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("language_code", sa.String(length=32), nullable=True),
        sa.Column("identify_language", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("detected_language", sa.String(length=32), nullable=True),
        sa.Column("transcript_s3_key", sa.String(length=512), nullable=True),
        sa.Column("full_text", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "source_type IN ('original_media', 'audio_note')",
            name="ck_transcription_jobs_source_type",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'in_progress', 'completed', 'failed')",
            name="ck_transcription_jobs_status",
        ),
        sa.ForeignKeyConstraint(["media_asset_id"], ["media_assets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_transcription_jobs_session_id", "transcription_jobs", ["session_id"], unique=False
    )
    op.create_index(
        "ix_transcription_jobs_media_asset_id",
        "transcription_jobs",
        ["media_asset_id"],
        unique=False,
    )
    op.create_index(
        "ix_transcription_jobs_job_name", "transcription_jobs", ["job_name"], unique=True
    )
    op.create_index(
        "ix_transcription_jobs_source_type", "transcription_jobs", ["source_type"], unique=False
    )
    op.create_index("ix_transcription_jobs_status", "transcription_jobs", ["status"], unique=False)
    op.create_index(
        "ix_transcription_jobs_created_at", "transcription_jobs", ["created_at"], unique=False
    )

    with op.batch_alter_table("transcript_segments", schema=None) as batch_op:
        batch_op.add_column(sa.Column("media_asset_id", sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column("transcription_job_id", sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column("language", sa.String(length=32), nullable=True))
        batch_op.add_column(
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("CURRENT_TIMESTAMP"),
            )
        )
        batch_op.create_index(
            "ix_transcript_segments_media_asset_id", ["media_asset_id"], unique=False
        )
        batch_op.create_index(
            "ix_transcript_segments_transcription_job_id", ["transcription_job_id"], unique=False
        )
        batch_op.create_foreign_key(
            "fk_transcript_segments_media_asset_id",
            "media_assets",
            ["media_asset_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            "fk_transcript_segments_transcription_job_id",
            "transcription_jobs",
            ["transcription_job_id"],
            ["id"],
            ondelete="CASCADE",
        )

    with op.batch_alter_table("user_notes", schema=None) as batch_op:
        batch_op.add_column(sa.Column("media_asset_id", sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column("transcription_job_id", sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column("note_type", sa.String(length=50), nullable=True))
        batch_op.add_column(
            sa.Column(
                "source",
                sa.String(length=50),
                nullable=False,
                server_default="user_typed",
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
        batch_op.create_index("ix_user_notes_media_asset_id", ["media_asset_id"], unique=False)
        batch_op.create_index(
            "ix_user_notes_transcription_job_id", ["transcription_job_id"], unique=False
        )
        batch_op.create_index("ix_user_notes_note_type", ["note_type"], unique=False)
        batch_op.create_index("ix_user_notes_source", ["source"], unique=False)
        batch_op.create_foreign_key(
            "fk_user_notes_media_asset_id",
            "media_assets",
            ["media_asset_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            "fk_user_notes_transcription_job_id",
            "transcription_jobs",
            ["transcription_job_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("user_notes", schema=None) as batch_op:
        batch_op.drop_constraint("fk_user_notes_transcription_job_id", type_="foreignkey")
        batch_op.drop_constraint("fk_user_notes_media_asset_id", type_="foreignkey")
        batch_op.drop_index("ix_user_notes_source")
        batch_op.drop_index("ix_user_notes_note_type")
        batch_op.drop_index("ix_user_notes_transcription_job_id")
        batch_op.drop_index("ix_user_notes_media_asset_id")
        batch_op.drop_column("updated_at")
        batch_op.drop_column("source")
        batch_op.drop_column("note_type")
        batch_op.drop_column("transcription_job_id")
        batch_op.drop_column("media_asset_id")

    with op.batch_alter_table("transcript_segments", schema=None) as batch_op:
        batch_op.drop_constraint("fk_transcript_segments_transcription_job_id", type_="foreignkey")
        batch_op.drop_constraint("fk_transcript_segments_media_asset_id", type_="foreignkey")
        batch_op.drop_index("ix_transcript_segments_transcription_job_id")
        batch_op.drop_index("ix_transcript_segments_media_asset_id")
        batch_op.drop_column("created_at")
        batch_op.drop_column("language")
        batch_op.drop_column("transcription_job_id")
        batch_op.drop_column("media_asset_id")

    op.drop_index("ix_transcription_jobs_created_at", table_name="transcription_jobs")
    op.drop_index("ix_transcription_jobs_status", table_name="transcription_jobs")
    op.drop_index("ix_transcription_jobs_source_type", table_name="transcription_jobs")
    op.drop_index("ix_transcription_jobs_job_name", table_name="transcription_jobs")
    op.drop_index("ix_transcription_jobs_media_asset_id", table_name="transcription_jobs")
    op.drop_index("ix_transcription_jobs_session_id", table_name="transcription_jobs")
    op.drop_table("transcription_jobs")
