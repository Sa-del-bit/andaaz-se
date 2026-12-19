from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, UTCDateTime, generate_uuid, utc_now

if TYPE_CHECKING:
    from app.models.recipe_synthesis_job import RecipeSynthesisJob
    from app.models.session import Session


class Recipe(Base):
    """Structured beginner-friendly recipe generated for a cooking session."""

    __tablename__ = "recipes"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'needs_clarification', 'finalized')",
            name="ck_recipes_status",
        ),
        Index("ix_recipes_session_version", "session_id", "version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    synthesis_job_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("recipe_synthesis_jobs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    servings_text: Mapped[str | None] = mapped_column(String(100), nullable=True)
    servings_source_refs: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft", index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    model_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    source_summary: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    ingredients: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    preparation_steps: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    cooking_steps: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    cooking_cues: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    uncertainties: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now, onupdate=utc_now
    )

    session: Mapped[Session] = relationship(back_populates="recipes")
    synthesis_job: Mapped[RecipeSynthesisJob | None] = relationship(back_populates="recipes")
