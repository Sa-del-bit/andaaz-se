from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Float, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, UTCDateTime, generate_uuid, utc_now

if TYPE_CHECKING:
    from app.models.media import MediaAsset
    from app.models.session import Session
    from app.models.transcription_job import TranscriptionJob


class TranscriptSegment(Base):
    """Timestamped spoken instruction segment produced by transcription."""

    __tablename__ = "transcript_segments"
    __table_args__ = (
        Index("ix_transcript_segments_session_start", "session_id", "start_time"),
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
    transcription_job_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("transcription_jobs.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    speaker: Mapped[str | None] = mapped_column(String(100), nullable=True)
    language: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source: Mapped[str] = mapped_column(
        String(100), nullable=False, default="original_media", index=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)

    session: Mapped[Session] = relationship(back_populates="transcript_segments")
    media_asset: Mapped[MediaAsset | None] = relationship()
    transcription_job: Mapped[TranscriptionJob | None] = relationship(back_populates="segments")
