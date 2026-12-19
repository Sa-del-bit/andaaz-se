from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, UTCDateTime, generate_uuid, utc_now

if TYPE_CHECKING:
    from app.models.clarification import ClarificationItem
    from app.models.recipe import Recipe
    from app.models.session import Session


class RecipeSynthesisJob(Base):
    """Tracks a single Strands Agents recipe synthesis run for a cooking session."""

    __tablename__ = "recipe_synthesis_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed')",
            name="ck_recipe_synthesis_jobs_status",
        ),
        Index("ix_recipe_synthesis_jobs_session_created", "session_id", "created_at"),
        Index("ix_recipe_synthesis_jobs_session_status", "session_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued", index=True)
    model_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    input_snapshot_summary: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now, onupdate=utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    session: Mapped[Session] = relationship(back_populates="recipe_synthesis_jobs")
    recipes: Mapped[list[Recipe]] = relationship(back_populates="synthesis_job")
    clarifications: Mapped[list[ClarificationItem]] = relationship(back_populates="synthesis_job")
