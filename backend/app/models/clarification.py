from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import ForeignKey, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, UTCDateTime, generate_uuid, utc_now

if TYPE_CHECKING:
    from app.models.recipe_synthesis_job import RecipeSynthesisJob
    from app.models.session import Session


class ClarificationItem(Base):
    """Missing quantity, uncertain estimate, or conflict requiring user confirmation."""

    __tablename__ = "clarification_items"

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
    category: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    field_reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    evidence_refs: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    suggested_value: Mapped[str | None] = mapped_column(String(255), nullable=True)
    user_response: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="pending", index=True)
    source: Mapped[str] = mapped_column(String(100), nullable=False, default="strands_agent")
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now, onupdate=utc_now
    )

    session: Mapped[Session] = relationship(back_populates="clarifications")
    synthesis_job: Mapped[RecipeSynthesisJob | None] = relationship(
        back_populates="clarifications"
    )
