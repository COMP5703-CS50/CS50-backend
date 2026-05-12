from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.user import User, UsageEvent
from app.services.database_service import get_db_session

logger = logging.getLogger(__name__)

CREDIT_COST_ANALYSIS = 1
CREDIT_COST_SUMMARY  = 2
FREE_ANALYSES_PER_MONTH = 3


DEFAULT_PRO_CREDITS = 10


def set_subscription(user_id: str, subscription_type: str) -> None:
    """Update subscription_type for a user. Pro gets DEFAULT_PRO_CREDITS, basic gets 0."""
    session: Session = get_db_session()
    try:
        user = session.get(User, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")
        user.subscription_type = subscription_type
        user.credits_remaining = DEFAULT_PRO_CREDITS if subscription_type == "pro" else 0
        session.commit()
    except HTTPException:
        raise
    except Exception as exc:
        session.rollback()
        logger.error("Error in set_subscription for %s: %s", user_id, exc)
        raise
    finally:
        session.close()


def get_profile_info(user_id: str) -> dict[str, Any]:
    session: Session = get_db_session()
    try:
        user = session.get(User, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")
        return {
            "subscription_type":       user.subscription_type,
            "credits_remaining":       user.credits_remaining,
            "free_analyses_remaining": user.free_analyses_remaining,
        }
    finally:
        session.close()


def check_and_deduct_credit(
    user_id: str,
    ticker: str,
    analysis_type: str,
    credit_cost: int,
    cache_hit: bool = False,
) -> str:
    session: Session = get_db_session()
    try:
        user = session.get(User, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")

        if cache_hit:
            deducted_from = "cache"
        elif user.free_analyses_remaining > 0:
            user.free_analyses_remaining -= 1
            deducted_from = "free"
        elif user.credits_remaining >= credit_cost:
            user.credits_remaining -= credit_cost
            deducted_from = "credits"
        else:
            raise HTTPException(
                status_code=402,
                detail={
                    "error": "insufficient_credits",
                    "message": (
                        "You have used all your free analyses and have no credits remaining. "
                        "Please purchase credits to continue."
                    ),
                    "free_analyses_remaining": user.free_analyses_remaining,
                    "credits_remaining":       user.credits_remaining,
                },
            )

        event = UsageEvent(
            user_id=user_id,
            ticker=ticker.upper(),
            analysis_type=analysis_type,
            credit_cost=0 if cache_hit else credit_cost,
            deducted_from=deducted_from,
            cache_hit=cache_hit,
        )
        session.add(event)
        session.commit()

        logger.info(
            "Usage: user=%s ticker=%s type=%s deducted_from=%s cache_hit=%s",
            user_id, ticker, analysis_type, deducted_from, cache_hit,
        )
        return deducted_from

    except HTTPException:
        session.rollback()
        raise
    except Exception as exc:
        session.rollback()
        logger.error("Error in check_and_deduct_credit for %s: %s", user_id, exc)
        raise
    finally:
        session.close()


def reset_monthly_free_analyses() -> int:
    session: Session = get_db_session()
    try:
        users = session.query(User).filter(User.subscription_type == "pro").all()
        now = datetime.now(timezone.utc)
        for u in users:
            u.free_analyses_remaining = FREE_ANALYSES_PER_MONTH
            u.free_analyses_reset_at  = now
        session.commit()
        logger.info("Reset free analyses for %d pro users", len(users))
        return len(users)
    except Exception as exc:
        session.rollback()
        logger.error("Error resetting monthly free analyses: %s", exc)
        raise
    finally:
        session.close()
