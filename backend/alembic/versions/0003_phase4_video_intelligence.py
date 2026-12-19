"""Add video_analysis_jobs, observation_evidence_frames, timestamp provenance, and RESTRICT FKs.

Revision ID: 0003_phase4_video_intelligence
Revises: 0002_phase3_transcription_notes
Create Date: 2026-12-19 13:18:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_phase4_video_intelligence"
down_revision: Union[str, Sequence[str], None] = "0002_phase3_transcription_notes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "video_analysis_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("media_asset_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False),
        sa.Column("model_id", sa.String(length=200), nullable=True),
        sa.Column("frame_interval_sec", sa.Integer(), nullable=False),
        sa.Column("max_frames", sa.Integer(), nullable=False),
        sa.Column("frames_extracted", sa.Integer(), nullable=False),
        sa.Column("observations_created", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'extracting_frames', 'analyzing', 'completed', 'failed')",
            name="ck_video_analysis_jobs_status",
        ),
        sa.CheckConstraint(
            "mode IN ('frames_only', 'full_analysis')",
            name="ck_video_analysis_jobs_mode",
        ),
        sa.ForeignKeyConstraint(["media_asset_id"], ["media_assets.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_video_analysis_jobs_session_id", "video_analysis_jobs", ["session_id"], unique=False
    )
    op.create_index(
        "ix_video_analysis_jobs_media_asset_id",
        "video_analysis_jobs",
        ["media_asset_id"],
        unique=False,
    )
    op.create_index(
        "ix_video_analysis_jobs_status", "video_analysis_jobs", ["status"], unique=False
    )
    op.create_index(
        "ix_video_analysis_jobs_created_at", "video_analysis_jobs", ["created_at"], unique=False
    )
    op.create_index(
        "ix_video_analysis_jobs_session_created",
        "video_analysis_jobs",
        ["session_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_video_analysis_jobs_media_status",
        "video_analysis_jobs",
        ["media_asset_id", "status"],
        unique=False,
    )

    with op.batch_alter_table("video_frames", schema=None) as batch_op:
        batch_op.add_column(sa.Column("media_asset_id", sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column("analysis_job_id", sa.String(length=36), nullable=True))
        batch_op.add_column(
            sa.Column("frame_index", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.alter_column("timestamp", existing_type=sa.Float(), nullable=True)
        batch_op.add_column(
            sa.Column(
                "timestamp_source",
                sa.String(length=32),
                nullable=False,
                server_default="unavailable",
            )
        )
        batch_op.add_column(
            sa.Column(
                "timestamp_is_estimated",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            )
        )
        batch_op.add_column(
            sa.Column("storage_type", sa.String(length=32), nullable=False, server_default="local")
        )
        batch_op.add_column(sa.Column("width", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("height", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("file_size", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("blur_score", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("selection_reason", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column(
                "cleanup_status", sa.String(length=32), nullable=False, server_default="none"
            )
        )
        batch_op.add_column(sa.Column("cleanup_error", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("CURRENT_TIMESTAMP"),
            )
        )
        batch_op.create_check_constraint(
            "ck_video_frames_timestamp_source",
            "timestamp_source IN ('decoder_reported', 'fps_derived_estimate', 'unavailable')",
        )
        batch_op.create_check_constraint(
            "ck_video_frames_cleanup_status",
            "cleanup_status IN ('none', 'pending', 'failed')",
        )
        batch_op.create_index("ix_video_frames_media_asset_id", ["media_asset_id"], unique=False)
        batch_op.create_index("ix_video_frames_analysis_job_id", ["analysis_job_id"], unique=False)
        batch_op.create_index("ix_video_frames_cleanup_status", ["cleanup_status"], unique=False)
        batch_op.create_index(
            "ix_video_frames_job_frame_index", ["analysis_job_id", "frame_index"], unique=False
        )
        batch_op.create_foreign_key(
            "fk_video_frames_media_asset_id",
            "media_assets",
            ["media_asset_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            "fk_video_frames_analysis_job_id",
            "video_analysis_jobs",
            ["analysis_job_id"],
            ["id"],
            ondelete="RESTRICT",
        )

    # Fail loudly if any legacy visual_observations row lacks a valid frame_id
    # instead of silently dropping rows during migration.
    bind = op.get_bind()
    null_frame_count = bind.execute(
        sa.text("SELECT COUNT(*) FROM visual_observations WHERE frame_id IS NULL")
    ).scalar_one()
    if null_frame_count > 0:
        raise RuntimeError(
            f"Migration 0003 cannot safely proceed: found {null_frame_count} legacy "
            "visual_observations row(s) with frame_id IS NULL. Remediate those rows "
            "(assign a valid video_frames.id or remove invalid rows) before upgrading."
        )

    # Recreate visual_observations with non-nullable frame_id (RESTRICT) cleanly.
    op.create_table(
        "visual_observations_new",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("frame_id", sa.String(length=36), nullable=False),
        sa.Column("media_asset_id", sa.String(length=36), nullable=True),
        sa.Column("analysis_job_id", sa.String(length=36), nullable=True),
        sa.Column("transcript_segment_id", sa.String(length=36), nullable=True),
        sa.Column("category", sa.String(length=100), nullable=True),
        sa.Column("observation_type", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("evidence_timestamp", sa.Float(), nullable=True),
        sa.Column(
            "evidence_timestamp_source",
            sa.String(length=32),
            nullable=False,
            server_default="unavailable",
        ),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            "evidence_timestamp_source IN ('decoder_reported', 'fps_derived_estimate', 'unavailable')",
            name="ck_visual_observations_ts_source",
        ),
        sa.ForeignKeyConstraint(["analysis_job_id"], ["video_analysis_jobs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["frame_id"], ["video_frames.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["media_asset_id"], ["media_assets.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["transcript_segment_id"], ["transcript_segments.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.execute(
        """
        INSERT INTO visual_observations_new
            (id, session_id, frame_id, observation_type, description, confidence,
             evidence_timestamp, evidence_timestamp_source, source, created_at)
        SELECT id, session_id, frame_id, observation_type, description, confidence,
               evidence_timestamp, 'unavailable', source, CURRENT_TIMESTAMP
        FROM visual_observations
        """
    )
    op.drop_table("visual_observations")
    op.rename_table("visual_observations_new", "visual_observations")

    op.create_index(
        "ix_visual_observations_session_id", "visual_observations", ["session_id"], unique=False
    )
    op.create_index(
        "ix_visual_observations_frame_id", "visual_observations", ["frame_id"], unique=False
    )
    op.create_index(
        "ix_visual_observations_media_asset_id",
        "visual_observations",
        ["media_asset_id"],
        unique=False,
    )
    op.create_index(
        "ix_visual_observations_analysis_job_id",
        "visual_observations",
        ["analysis_job_id"],
        unique=False,
    )
    op.create_index(
        "ix_visual_observations_transcript_segment_id",
        "visual_observations",
        ["transcript_segment_id"],
        unique=False,
    )
    op.create_index(
        "ix_visual_observations_category", "visual_observations", ["category"], unique=False
    )
    op.create_index(
        "ix_visual_observations_observation_type",
        "visual_observations",
        ["observation_type"],
        unique=False,
    )
    op.create_index(
        "ix_visual_observations_session_evidence_ts",
        "visual_observations",
        ["session_id", "evidence_timestamp"],
        unique=False,
    )
    op.create_index(
        "ix_visual_observations_job_ts",
        "visual_observations",
        ["analysis_job_id", "evidence_timestamp"],
        unique=False,
    )
    op.create_index(
        "ix_visual_observations_session_category",
        "visual_observations",
        ["session_id", "category"],
        unique=False,
    )

    op.create_table(
        "observation_evidence_frames",
        sa.Column("observation_id", sa.String(length=36), nullable=False),
        sa.Column("frame_id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["frame_id"], ["video_frames.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["observation_id"], ["visual_observations.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("observation_id", "frame_id"),
    )


def downgrade() -> None:
    op.drop_table("observation_evidence_frames")

    op.create_table(
        "visual_observations_old",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("frame_id", sa.String(length=36), nullable=True),
        sa.Column("observation_type", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("evidence_timestamp", sa.Float(), nullable=True),
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.ForeignKeyConstraint(["frame_id"], ["video_frames.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.execute(
        """
        INSERT INTO visual_observations_old
            (id, session_id, frame_id, observation_type, description, confidence,
             evidence_timestamp, source)
        SELECT id, session_id, frame_id, observation_type, description, confidence,
               evidence_timestamp, source
        FROM visual_observations
        """
    )
    op.drop_table("visual_observations")
    op.rename_table("visual_observations_old", "visual_observations")
    op.create_index(
        "ix_visual_observations_session_id", "visual_observations", ["session_id"], unique=False
    )
    op.create_index(
        "ix_visual_observations_frame_id", "visual_observations", ["frame_id"], unique=False
    )
    op.create_index(
        "ix_visual_observations_observation_type",
        "visual_observations",
        ["observation_type"],
        unique=False,
    )
    op.create_index(
        "ix_visual_observations_session_evidence_ts",
        "visual_observations",
        ["session_id", "evidence_timestamp"],
        unique=False,
    )

    with op.batch_alter_table("video_frames", schema=None) as batch_op:
        batch_op.drop_constraint("fk_video_frames_analysis_job_id", type_="foreignkey")
        batch_op.drop_constraint("fk_video_frames_media_asset_id", type_="foreignkey")
        batch_op.drop_constraint("ck_video_frames_cleanup_status", type_="check")
        batch_op.drop_constraint("ck_video_frames_timestamp_source", type_="check")
        batch_op.drop_index("ix_video_frames_job_frame_index")
        batch_op.drop_index("ix_video_frames_cleanup_status")
        batch_op.drop_index("ix_video_frames_analysis_job_id")
        batch_op.drop_index("ix_video_frames_media_asset_id")
        batch_op.drop_column("created_at")
        batch_op.drop_column("cleanup_error")
        batch_op.drop_column("cleanup_status")
        batch_op.drop_column("selection_reason")
        batch_op.drop_column("blur_score")
        batch_op.drop_column("file_size")
        batch_op.drop_column("height")
        batch_op.drop_column("width")
        batch_op.drop_column("storage_type")
        batch_op.drop_column("timestamp_is_estimated")
        batch_op.drop_column("timestamp_source")
        batch_op.alter_column("timestamp", existing_type=sa.Float(), nullable=False)
        batch_op.drop_column("frame_index")
        batch_op.drop_column("analysis_job_id")
        batch_op.drop_column("media_asset_id")

    op.drop_index("ix_video_analysis_jobs_media_status", table_name="video_analysis_jobs")
    op.drop_index("ix_video_analysis_jobs_session_created", table_name="video_analysis_jobs")
    op.drop_index("ix_video_analysis_jobs_created_at", table_name="video_analysis_jobs")
    op.drop_index("ix_video_analysis_jobs_status", table_name="video_analysis_jobs")
    op.drop_index("ix_video_analysis_jobs_media_asset_id", table_name="video_analysis_jobs")
    op.drop_index("ix_video_analysis_jobs_session_id", table_name="video_analysis_jobs")
    op.drop_table("video_analysis_jobs")
