from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, UTCDateTime, generate_uuid, utc_now

if TYPE_CHECKING:
    from app.models.clarification import ClarificationItem
    from app.models.media import MediaAsset
    from app.models.note import UserNote
    from app.models.recipe import Recipe
    from app.models.recipe_synthesis_job import RecipeSynthesisJob
    from app.models.transcript import TranscriptSegment
    from app.models.transcription_job import TranscriptionJob
    from app.models.video import VideoFrame, VisualObservation
    from app.models.video_analysis_job import VideoAnalysisJob


class Session(Base):
    """Top-level cooking session representing one family recipe capture workflow."""

    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    title: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="created", index=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now, onupdate=utc_now
    )

    media_assets: Mapped[list[MediaAsset]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    transcript_segments: Mapped[list[TranscriptSegment]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    transcription_jobs: Mapped[list[TranscriptionJob]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    video_analysis_jobs: Mapped[list[VideoAnalysisJob]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    video_frames: Mapped[list[VideoFrame]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    visual_observations: Mapped[list[VisualObservation]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    notes: Mapped[list[UserNote]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    clarifications: Mapped[list[ClarificationItem]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    recipe_synthesis_jobs: Mapped[list[RecipeSynthesisJob]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    recipes: Mapped[list[Recipe]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
