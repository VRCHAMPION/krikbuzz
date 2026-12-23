"""Tables. Each feature phase adds its own; the Alembic revision is the source of truth."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from krikbuzz.infra.db.base import Base

ROLE_FAN = "fan"
ROLE_ADMIN = "admin"
ROLES = (ROLE_FAN, ROLE_ADMIN)


class User(Base):
    """An account. The email is stored normalised (trimmed, lower case) and unique."""

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("email", name="uq_users_email"),
        CheckConstraint("email = lower(btrim(email))", name="email_normalized"),
        CheckConstraint("char_length(email) BETWEEN 3 AND 254", name="email_length"),
        CheckConstraint("char_length(btrim(name)) BETWEEN 1 AND 50", name="name_length"),
        CheckConstraint("role IN ('fan', 'admin')", name="role_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, server_default=ROLE_FAN)
    # Lets an operator revoke access (including a leaked token) without deleting the account.
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class RateCounter(Base):
    """Fixed-window counters shared by every application instance (database time)."""

    __tablename__ = "rate_counters"
    __table_args__ = (
        PrimaryKeyConstraint("key", "window_start", name="pk_rate_counters"),
        Index("ix_rate_counters_window_start", "window_start"),
    )

    key: Mapped[str] = mapped_column(Text, nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False)
