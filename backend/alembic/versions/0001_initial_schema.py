"""Initial Phase 1 schema for Andaaz Se (SQLite & PostgreSQL compatible).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-19 00:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0001_initial_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "sessions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sessions_title", "sessions", ["title"], unique=False)
    op.create_index("ix_sessions_status", "sessions", ["status"], unique=False)
    op.create_index("ix_sessions_created_at", "sessions", ["created_at"], unique=False)

    op.create_table(
        "media_assets",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("file_type", sa.String(length=100), nullable=False),
        sa.Column("storage_type", sa.String(length=50), nullable=False),
        sa.Column("s3_key", sa.String(length=512), nullable=True),
        sa.Column("file_size", sa.BigInteger(), nullable=True),
        sa.Column("upload_status", sa.String(length=50), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_media_assets_session_id", "media_assets", ["session_id"], unique=False)
    op.create_index(
        "ix_media_assets_upload_status", "media_assets", ["upload_status"], unique=False
    )

    op.create_table(
        "transcript_segments",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("start_time", sa.Float(), nullable=False),
        sa.Column("end_time", sa.Float(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("speaker", sa.String(length=100), nullable=True),
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_transcript_segments_session_id", "transcript_segments", ["session_id"], unique=False
    )
    op.create_index(
        "ix_transcript_segments_source", "transcript_segments", ["source"], unique=False
    )
    op.create_index(
        "ix_transcript_segments_session_start",
        "transcript_segments",
        ["session_id", "start_time"],
        unique=False,
    )

    op.create_table(
        "video_frames",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("timestamp", sa.Float(), nullable=False),
        sa.Column("s3_key", sa.String(length=512), nullable=True),
        sa.Column("processing_status", sa.String(length=50), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_video_frames_session_id", "video_frames", ["session_id"], unique=False)
    op.create_index(
        "ix_video_frames_processing_status", "video_frames", ["processing_status"], unique=False
    )
    op.create_index(
        "ix_video_frames_session_timestamp",
        "video_frames",
        ["session_id", "timestamp"],
        unique=False,
    )

    op.create_table(
        "visual_observations",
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

    op.create_table(
        "user_notes",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("input_type", sa.String(length=20), nullable=False),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("original_audio_s3_key", sa.String(length=512), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("input_type IN ('text', 'audio')", name="ck_user_notes_input_type"),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_user_notes_session_id", "user_notes", ["session_id"], unique=False)
    op.create_index("ix_user_notes_input_type", "user_notes", ["input_type"], unique=False)
    op.create_index("ix_user_notes_created_at", "user_notes", ["created_at"], unique=False)

    op.create_table(
        "clarification_items",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("suggested_value", sa.String(length=255), nullable=True),
        sa.Column("user_response", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_clarification_items_session_id", "clarification_items", ["session_id"], unique=False
    )
    op.create_index(
        "ix_clarification_items_status", "clarification_items", ["status"], unique=False
    )

    op.create_table(
        "recipes",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("ingredients", sa.JSON(), nullable=False),
        sa.Column("preparation_steps", sa.JSON(), nullable=False),
        sa.Column("cooking_steps", sa.JSON(), nullable=False),
        sa.Column("cooking_cues", sa.JSON(), nullable=False),
        sa.Column("uncertainties", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_recipes_session_id", "recipes", ["session_id"], unique=False)
    op.create_index("ix_recipes_title", "recipes", ["title"], unique=False)
    op.create_index("ix_recipes_created_at", "recipes", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_recipes_created_at", table_name="recipes")
    op.drop_index("ix_recipes_title", table_name="recipes")
    op.drop_index("ix_recipes_session_id", table_name="recipes")
    op.drop_table("recipes")

    op.drop_index("ix_clarification_items_status", table_name="clarification_items")
    op.drop_index("ix_clarification_items_session_id", table_name="clarification_items")
    op.drop_table("clarification_items")

    op.drop_index("ix_user_notes_created_at", table_name="user_notes")
    op.drop_index("ix_user_notes_input_type", table_name="user_notes")
    op.drop_index("ix_user_notes_session_id", table_name="user_notes")
    op.drop_table("user_notes")

    op.drop_index(
        "ix_visual_observations_session_evidence_ts", table_name="visual_observations"
    )
    op.drop_index("ix_visual_observations_observation_type", table_name="visual_observations")
    op.drop_index("ix_visual_observations_frame_id", table_name="visual_observations")
    op.drop_index("ix_visual_observations_session_id", table_name="visual_observations")
    op.drop_table("visual_observations")

    op.drop_index("ix_video_frames_session_timestamp", table_name="video_frames")
    op.drop_index("ix_video_frames_processing_status", table_name="video_frames")
    op.drop_index("ix_video_frames_session_id", table_name="video_frames")
    op.drop_table("video_frames")

    op.drop_index("ix_transcript_segments_session_start", table_name="transcript_segments")
    op.drop_index("ix_transcript_segments_source", table_name="transcript_segments")
    op.drop_index("ix_transcript_segments_session_id", table_name="transcript_segments")
    op.drop_table("transcript_segments")

    op.drop_index("ix_media_assets_upload_status", table_name="media_assets")
    op.drop_index("ix_media_assets_session_id", table_name="media_assets")
    op.drop_table("media_assets")

    op.drop_index("ix_sessions_created_at", table_name="sessions")
    op.drop_index("ix_sessions_status", table_name="sessions")
    op.drop_index("ix_sessions_title", table_name="sessions")
    op.drop_table("sessions")
