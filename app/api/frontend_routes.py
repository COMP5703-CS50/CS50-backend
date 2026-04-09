from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.security import get_current_user_claims
from app.models.schemas import (
    ModeEnum,
    PopularStockItem,
    SearchResultResponse,
    StockAnalysisResponse,
    UserProfileResponse,
)

from app.services.stock_service import get_popular_stocks, get_stock_analysis, search_stocks
from app.services.user_service import get_user_by_email

router = APIRouter()

# Shorthand for the auth dependency used on every protected endpoint
_Auth = Annotated[dict, Depends(get_current_user_claims)]

# GET /api/stocks/{ticker}/analysis?mode=short|medium|long

@router.get(
    "/stocks/{ticker}/analysis",
    response_model=StockAnalysisResponse,
    summary="Fetch stock analysis",
    responses={
        401: {"description": "Unauthorised"},
        500: {"description": "Internal server error"},
    },
)
def stock_analysis(
    ticker: str,
    pattern_type: ModeEnum = Query(default=ModeEnum.CANDLESTICK, description="Pattern type: candlestick, chart or harmonic"),
    _current_user: _Auth = None,
) -> StockAnalysisResponse:
    try:
        return get_stock_analysis(ticker, pattern_type.value)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

# GET /api/stocks/popular

@router.get(
    "/stocks/popular",
    response_model=list[PopularStockItem],
    summary="Fetch popular stocks list",
    responses={
        401: {"description": "Unauthorised"},
        500: {"description": "Internal server error"},
    },
)
def popular_stocks(_current_user: _Auth = None) -> list[PopularStockItem]:
    """Return the four most popular / featured assets."""
    try:
        return get_popular_stocks()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

# GET /api/stocks/search?query=AAPL

@router.get(
    "/stocks/search",
    response_model=SearchResultResponse,
    summary="Stock search validation",
    responses={
        401: {"description": "Unauthorised"},
        500: {"description": "Internal server error"},
    },
)
def search(
    query: str = Query(min_length=1, description="Ticker symbol or company name"),
    _current_user: _Auth = None,
) -> SearchResultResponse:
    """Locate an asset by ticker symbol or partial company name."""
    try:
        return search_stocks(query)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

# GET /api/me

@router.get(
    "/me",
    response_model=UserProfileResponse,
    summary="Fetch user profile information",
    responses={
        401: {"description": "Unauthorised"},
        500: {"description": "Internal server error"},
    },
)
def get_me(current_user_claims: _Auth = None) -> UserProfileResponse:
    # Cognito path – name is already in the token
    if current_user_claims.get("source") == "cognito":
        name = current_user_claims.get("name") or current_user_claims.get("email", "")
        return UserProfileResponse(name=name)

    # Local JWT path – look up name from the database
    email = current_user_claims.get("email", "")
    user = get_user_by_email(email)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return UserProfileResponse(name=user.name)
