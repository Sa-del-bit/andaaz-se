from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import Float, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, generate_uuid

if TYPE_CHECKING:
    from app.models.session import Session


class VideoFrame(Base):
    """Selected key frame extracted from a session cooking video."""

    __tablename__ = "video_frames"
    __table_args__ = (Index("ix_video_frames_session_timestamp", "session_id", "timestamp"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    timestamp: Mapped[float] = mapped_column(Float, nullable=False)
    s3_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    processing_status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="pending", index=True
    )

    session: Mapped[Session] = relationship(back_populates="video_frames")
    observations: Mapped[list[VisualObservation]] = relationship(back_populates="frame")


class VisualObservation(Base):
    """Visual cue or gesture-to-measurement observation derived from video analysis."""

    __tablename__ = "visual_observations"
    __table_args__ = (
        Index("ix_visual_observations_session_evidence_ts", "session_id", "evidence_timestamp"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    frame_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("video_frames.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    observation_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    evidence_timestamp: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(100), nullable=False, default="bedrock_vision")

    session: Mapped[Session] = relationship(back_populates="visual_observations")
    frame: Mapped[VideoFrame | None] = relationship(back_populates="observations")
