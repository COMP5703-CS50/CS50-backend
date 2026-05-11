from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Integer, String

from app.models.base import Base


class User(Base):
    __tablename__ = "users"

    id                      = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    email                   = Column(String, nullable=False, unique=True, index=True)
    password_hash           = Column(String, nullable=False)
    subscription_type       = Column(String, nullable=False, default="basic")  # "basic" | "pro"
    credits_remaining       = Column(Integer, nullable=False, default=0)
    free_analyses_remaining = Column(Integer, nullable=False, default=3)
    free_analyses_reset_at  = Column(DateTime(timezone=True), nullable=True)
    created_at              = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )


class UsageEvent(Base):
    __tablename__ = "usage_events"

    id            = Column(Integer, primary_key=True, autoincrement=True)
    user_id       = Column(String, nullable=False, index=True)
    ticker        = Column(String, nullable=True)
    analysis_type = Column(String, nullable=True)   # "analysis" | "summary"
    credit_cost   = Column(Integer, nullable=False, default=1)
    deducted_from = Column(String, nullable=True)   # "free" | "credits" | "cache"
    cache_hit     = Column(Boolean, nullable=False, default=False)
    created_at    = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
