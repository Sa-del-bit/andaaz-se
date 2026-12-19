from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, UTCDateTime, generate_uuid, utc_now

if TYPE_CHECKING:
    from app.models.media import MediaAsset
    from app.models.session import Session
    from app.models.video import VideoFrame, VisualObservation


class VideoAnalysisJob(Base):
    """Tracks a video frame extraction / Bedrock multimodal analysis job."""

    __tablename__ = "video_analysis_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'extracting_frames', 'analyzing', 'completed', 'failed')",
            name="ck_video_analysis_jobs_status",
        ),
        CheckConstraint(
            "mode IN ('frames_only', 'full_analysis')",
            name="ck_video_analysis_jobs_mode",
        ),
        Index("ix_video_analysis_jobs_session_created", "session_id", "created_at"),
        Index("ix_video_analysis_jobs_media_status", "media_asset_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    media_asset_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("media_assets.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued", index=True)
    mode: Mapped[str] = mapped_column(String(32), nullable=False, default="full_analysis")
    model_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    frame_interval_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    max_frames: Mapped[int] = mapped_column(Integer, nullable=False, default=24)
    frames_extracted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    observations_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now, onupdate=utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    session: Mapped[Session] = relationship(back_populates="video_analysis_jobs")
    media_asset: Mapped[MediaAsset] = relationship()
    frames: Mapped[list[VideoFrame]] = relationship(back_populates="analysis_job")
    observations: Mapped[list[VisualObservation]] = relationship(back_populates="analysis_job")
