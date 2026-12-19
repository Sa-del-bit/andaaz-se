from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, UTCDateTime, generate_uuid, utc_now

if TYPE_CHECKING:
    from app.models.session import Session


class UserNote(Base):
    """Additional cooking context supplied by the user as typed text or audio note."""

    __tablename__ = "user_notes"
    __table_args__ = (
        CheckConstraint("input_type IN ('text', 'audio')", name="ck_user_notes_input_type"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    input_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_audio_s3_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now, index=True
    )

    session: Mapped[Session] = relationship(back_populates="notes")
