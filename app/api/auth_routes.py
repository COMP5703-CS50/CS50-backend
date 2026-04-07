from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import OAuth2PasswordRequestForm

from app.core.security import create_access_token, hash_password, verify_password
from app.models.schemas import RegisterRequest, TokenResponse
from app.services.user_service import create_user, get_user_by_email

router = APIRouter()


@router.post("/login", response_model=TokenResponse, summary="Obtain a JWT access token")
def login(form_data: OAuth2PasswordRequestForm = Depends()) -> TokenResponse:
    """Authenticate with *username* (email) and *password*, returns a Bearer token."""
    user = get_user_by_email(form_data.username)
    if not user or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Incorrect email or password")
    token = create_access_token(subject=user.email)
    return TokenResponse(access_token=token)


@router.post("/register", response_model=TokenResponse, status_code=201, summary="Register a new user")
def register(payload: RegisterRequest) -> TokenResponse:
    """Create a new user account and return a Bearer token immediately."""
    if get_user_by_email(payload.email):
        raise HTTPException(status_code=400, detail="Email already registered")
    try:
        user = create_user(
            name=payload.name,
            email=payload.email,
            hashed_password=hash_password(payload.password),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    token = create_access_token(subject=user.email)
    return TokenResponse(access_token=token)
