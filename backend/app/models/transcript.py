from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import Float, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, generate_uuid

if TYPE_CHECKING:
    from app.models.session import Session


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
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    speaker: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source: Mapped[str] = mapped_column(
        String(100), nullable=False, default="transcribe", index=True
    )

    session: Mapped[Session] = relationship(back_populates="transcript_segments")
