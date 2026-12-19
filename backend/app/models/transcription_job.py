from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, UTCDateTime, generate_uuid, utc_now

if TYPE_CHECKING:
    from app.models.media import MediaAsset
    from app.models.session import Session
    from app.models.transcript import TranscriptSegment


class TranscriptionJob(Base):
    """Tracks an asynchronous Amazon Transcribe job and its provenance."""

    __tablename__ = "transcription_jobs"
    __table_args__ = (
        CheckConstraint(
            "source_type IN ('original_media', 'audio_note')",
            name="ck_transcription_jobs_source_type",
        ),
        CheckConstraint(
            "status IN ('queued', 'in_progress', 'completed', 'failed')",
            name="ck_transcription_jobs_status",
        ),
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
        ForeignKey("media_assets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    job_name: Mapped[str] = mapped_column(String(200), nullable=False, unique=True, index=True)
    source_type: Mapped[str] = mapped_column(
        String(40), nullable=False, default="original_media", index=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued", index=True)
    language_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    identify_language: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    detected_language: Mapped[str | None] = mapped_column(String(32), nullable=True)
    transcript_s3_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    full_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now, onupdate=utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    session: Mapped[Session] = relationship(back_populates="transcription_jobs")
    media_asset: Mapped[MediaAsset] = relationship()
    segments: Mapped[list[TranscriptSegment]] = relationship(
        back_populates="transcription_job",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="TranscriptSegment.start_time",
    )
