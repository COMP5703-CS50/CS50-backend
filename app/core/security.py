from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any

import bcrypt
import jwt as pyjwt
import requests
from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer

from app.core.config import settings

logger = logging.getLogger(__name__)

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")

# ---------------------------------------------------------------------------
# Password hashing  (bcrypt – compatible with bcrypt 4.x / 5.x)
# ---------------------------------------------------------------------------


def hash_password(password: str) -> str:
    """Return a bcrypt hash of *password*."""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Return True if *plain_password* matches *hashed_password*."""
    return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))


# ---------------------------------------------------------------------------
# Local HS256 JWT  (dev / testing via /api/auth/login)
# ---------------------------------------------------------------------------


def create_access_token(subject: str) -> str:
    """Create a signed HS256 JWT for local dev/testing."""
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_expire_minutes)
    return pyjwt.encode({"sub": subject, "exp": expire}, settings.jwt_secret_key, algorithm="HS256")


def _decode_local_token(token: str) -> dict[str, Any]:
    try:
        data = pyjwt.decode(token, settings.jwt_secret_key, algorithms=["HS256"])
        email: str = data["sub"]
        return {"sub": email, "email": email, "name": data.get("name", email), "source": "local"}
    except pyjwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token has expired")
    except pyjwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")


# ---------------------------------------------------------------------------
# Cognito RS256 JWT  (production – issued by AWS Cognito after signIn())
# ---------------------------------------------------------------------------

_jwks_cache: dict[str, Any] = {}
_jwks_lock = Lock()
_JWKS_TTL = 3600  # refresh public keys every hour


def _fetch_cognito_jwks() -> dict[str, Any]:
    """Fetch Cognito JWKS and cache by kid for fast lookup."""
    with _jwks_lock:
        if _jwks_cache.get("keys") and time.time() - _jwks_cache.get("fetched_at", 0) < _JWKS_TTL:
            return _jwks_cache["keys"]

        url = (
            f"https://cognito-idp.{settings.cognito_region}.amazonaws.com"
            f"/{settings.cognito_user_pool_id}/.well-known/jwks.json"
        )
        try:
            resp = requests.get(url, timeout=10)
            resp.raise_for_status()
            keys = {k["kid"]: k for k in resp.json()["keys"]}
            _jwks_cache["keys"] = keys
            _jwks_cache["fetched_at"] = time.time()
            logger.info("Fetched Cognito JWKS (%d keys)", len(keys))
            return keys
        except Exception as exc:
            logger.error("Failed to fetch Cognito JWKS: %s", exc)
            if _jwks_cache.get("keys"):
                logger.warning("Using stale Cognito JWKS cache")
                return _jwks_cache["keys"]
            raise HTTPException(status_code=503, detail="Auth service temporarily unavailable")


def _decode_cognito_token(token: str) -> dict[str, Any]:
    """Verify and decode a Cognito RS256 ID token, returning normalised claims."""
    if not settings.cognito_user_pool_id or not settings.cognito_client_id:
        raise HTTPException(status_code=401, detail="Cognito is not configured on this server")

    try:
        from jose import jwk, jwt as jose_jwt

        headers = jose_jwt.get_unverified_headers(token)
        kid = headers.get("kid")
        if not kid:
            raise HTTPException(status_code=401, detail="Token missing key ID")

        keys = _fetch_cognito_jwks()

        # Refresh once if kid not found (key rotation)
        if kid not in keys:
            with _jwks_lock:
                _jwks_cache.clear()
            keys = _fetch_cognito_jwks()
            if kid not in keys:
                raise HTTPException(status_code=401, detail="Token signed by unknown key")

        public_key = jwk.construct(keys[kid])

        issuer = (
            f"https://cognito-idp.{settings.cognito_region}.amazonaws.com"
            f"/{settings.cognito_user_pool_id}"
        )
        claims = jose_jwt.decode(
            token,
            public_key,
            algorithms=["RS256"],
            audience=settings.cognito_client_id,
            issuer=issuer,
        )

        # Cognito issues both id_token and access_token – require id_token
        token_use = claims.get("token_use")
        if token_use and token_use != "id":
            raise HTTPException(
                status_code=401,
                detail="Send the Cognito ID token, not the access token",
            )

        email: str = claims.get("email") or claims.get("sub", "")
        name: str = (
            claims.get("name")
            or claims.get("cognito:username")
            or email
        )
        return {"sub": claims["sub"], "email": email, "name": name, "source": "cognito"}

    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Cognito token verification failed: %s", exc)
        raise HTTPException(status_code=401, detail="Invalid or expired token")


# ---------------------------------------------------------------------------
# Unified decoder  (auto-detects RS256 Cognito vs HS256 local)
# ---------------------------------------------------------------------------


def decode_token(token: str) -> dict[str, Any]:
    """Decode any supported token type.

    - RS256  →  Cognito ID token (production / frontend flow)
    - HS256  →  local dev token from /api/auth/login (testing)

    Returns a dict with at minimum: ``sub``, ``email``, ``name``, ``source``.
    """
    try:
        headers = pyjwt.get_unverified_header(token)
    except Exception:
        raise HTTPException(status_code=401, detail="Malformed token")

    if headers.get("alg") == "RS256":
        return _decode_cognito_token(token)
    return _decode_local_token(token)


# ---------------------------------------------------------------------------
# FastAPI dependencies
# ---------------------------------------------------------------------------


async def get_current_user_claims(token: str = Depends(oauth2_scheme)) -> dict[str, Any]:
    """Dependency – returns the full decoded claims dict (email, name, source …)."""
    return decode_token(token)


async def get_current_user_email(token: str = Depends(oauth2_scheme)) -> str:
    """Dependency – returns only the authenticated user's email (backward compat)."""
    return decode_token(token)["email"]
