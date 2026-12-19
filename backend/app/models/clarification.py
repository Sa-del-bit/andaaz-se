from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, generate_uuid

if TYPE_CHECKING:
    from app.models.session import Session


class ClarificationItem(Base):
    """Missing quantity or uncertain instruction requiring user confirmation."""

    __tablename__ = "clarification_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    question: Mapped[str] = mapped_column(Text, nullable=False)
    suggested_value: Mapped[str | None] = mapped_column(String(255), nullable=True)
    user_response: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="pending", index=True)
    source: Mapped[str] = mapped_column(String(100), nullable=False, default="strands_agent")

    session: Mapped[Session] = relationship(back_populates="clarifications")
