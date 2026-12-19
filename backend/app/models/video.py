from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Table,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, UTCDateTime, generate_uuid, utc_now

if TYPE_CHECKING:
    from app.models.media import MediaAsset
    from app.models.session import Session
    from app.models.transcript import TranscriptSegment
    from app.models.video_analysis_job import VideoAnalysisJob


# Association table enforcing DB-level referential integrity for supporting frames.
observation_evidence_frames = Table(
    "observation_evidence_frames",
    Base.metadata,
    Column(
        "observation_id",
        String(36),
        ForeignKey("visual_observations.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "frame_id",
        String(36),
        ForeignKey("video_frames.id", ondelete="RESTRICT"),
        primary_key=True,
    ),
)


class VideoFrame(Base):
    """Selected key frame extracted from a session cooking video."""

    __tablename__ = "video_frames"
    __table_args__ = (
        CheckConstraint(
            "timestamp_source IN ('decoder_reported', 'fps_derived_estimate', 'unavailable')",
            name="ck_video_frames_timestamp_source",
        ),
        CheckConstraint(
            "cleanup_status IN ('none', 'pending', 'failed')",
            name="ck_video_frames_cleanup_status",
        ),
        Index("ix_video_frames_session_timestamp", "session_id", "timestamp"),
        Index("ix_video_frames_job_frame_index", "analysis_job_id", "frame_index"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    media_asset_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("media_assets.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    analysis_job_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("video_analysis_jobs.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    frame_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    timestamp: Mapped[float | None] = mapped_column(Float, nullable=True)
    timestamp_source: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unavailable"
    )
    timestamp_is_estimated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    s3_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    storage_type: Mapped[str] = mapped_column(String(32), nullable=False, default="local")
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    blur_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    selection_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    processing_status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="pending", index=True
    )
    cleanup_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="none", index=True
    )
    cleanup_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)

    session: Mapped[Session] = relationship(back_populates="video_frames")
    media_asset: Mapped[MediaAsset | None] = relationship()
    analysis_job: Mapped[VideoAnalysisJob | None] = relationship(back_populates="frames")
    observations: Mapped[list[VisualObservation]] = relationship(back_populates="frame")


class VisualObservation(Base):
    """Visual cue or gesture-to-measurement observation derived from real frame evidence."""

    __tablename__ = "visual_observations"
    __table_args__ = (
        CheckConstraint(
            "evidence_timestamp_source IN ('decoder_reported', 'fps_derived_estimate', 'unavailable')",
            name="ck_visual_observations_ts_source",
        ),
        Index("ix_visual_observations_session_evidence_ts", "session_id", "evidence_timestamp"),
        Index("ix_visual_observations_job_ts", "analysis_job_id", "evidence_timestamp"),
        Index("ix_visual_observations_session_category", "session_id", "category"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    frame_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("video_frames.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    media_asset_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("media_assets.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    analysis_job_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("video_analysis_jobs.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    transcript_segment_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("transcript_segments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    category: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    observation_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    evidence_timestamp: Mapped[float | None] = mapped_column(Float, nullable=True)
    evidence_timestamp_source: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unavailable"
    )
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    source: Mapped[str] = mapped_column(String(100), nullable=False, default="bedrock_vision")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)

    session: Mapped[Session] = relationship(back_populates="visual_observations")
    frame: Mapped[VideoFrame] = relationship(back_populates="observations")
    media_asset: Mapped[MediaAsset | None] = relationship()
    analysis_job: Mapped[VideoAnalysisJob | None] = relationship(back_populates="observations")
    transcript_segment: Mapped[TranscriptSegment | None] = relationship()
    supporting_frames: Mapped[list[VideoFrame]] = relationship(
        secondary=observation_evidence_frames,
    )

    @property
    def supporting_frame_ids(self) -> list[str]:
        return [f.id for f in self.supporting_frames]
