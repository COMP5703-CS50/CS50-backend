from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext

from app.core.config import settings
from app.models.user import User
from app.services.database_service import get_db_session

logger = logging.getLogger(__name__)

_BEARER = HTTPBearer(auto_error=False)
_pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

FREE_ANALYSES_DEFAULT = 3


# ── Password helpers ──────────────────────────────────────────────────────────

def hash_password(plain: str) -> str:
    return _pwd_context.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    return _pwd_context.verify(plain, hashed)


# ── JWT helpers ───────────────────────────────────────────────────────────────

def _create_token(user: User) -> str:
    expiry = datetime.now(timezone.utc) + timedelta(hours=settings.jwt_expiry_hours)
    payload = {
        "sub":   user.id,
        "email": user.email,
        "exp":   expiry,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def _decode_token(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except JWTError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


# ── FastAPI dependency ────────────────────────────────────────────────────────

def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(_BEARER),
) -> dict[str, Any]:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return _decode_token(credentials.credentials)


# ── Register / Login ──────────────────────────────────────────────────────────

def register_user(email: str, password: str) -> dict[str, Any]:
    session = get_db_session()
    try:
        existing = session.query(User).filter(User.email == email.lower().strip()).first()
        if existing:
            raise HTTPException(status_code=409, detail="Email already registered")

        if len(password) < 8:
            raise HTTPException(status_code=422, detail="Password must be at least 8 characters")

        user = User(
            email=email.lower().strip(),
            password_hash=hash_password(password),
            subscription_type="basic",
            credits_remaining=0,
            free_analyses_remaining=FREE_ANALYSES_DEFAULT,
        )
        session.add(user)
        session.commit()
        session.refresh(user)
        logger.info("Registered new user: %s", user.email)

        token = _create_token(user)
        return {
            "token":                   token,
            "user_id":                 user.id,
            "email":                   user.email,
            "subscription_type":       user.subscription_type,
            "credits_remaining":       user.credits_remaining,
            "free_analyses_remaining": user.free_analyses_remaining,
        }
    except HTTPException:
        session.rollback()
        raise
    except Exception as exc:
        session.rollback()
        logger.error("Error registering user: %s", exc)
        raise
    finally:
        session.close()


def login_user(email: str, password: str) -> dict[str, Any]:
    session = get_db_session()
    try:
        user = session.query(User).filter(User.email == email.lower().strip()).first()
        if user is None or not verify_password(password, user.password_hash):
            raise HTTPException(status_code=401, detail="Invalid email or password")

        token = _create_token(user)
        logger.info("User logged in: %s", user.email)
        return {
            "token":                   token,
            "user_id":                 user.id,
            "email":                   user.email,
            "subscription_type":       user.subscription_type,
            "credits_remaining":       user.credits_remaining,
            "free_analyses_remaining": user.free_analyses_remaining,
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error logging in user: %s", exc)
        raise
    finally:
        session.close()
