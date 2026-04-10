from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app.models.schemas import (
    ModeEnum,
    PopularStockItem,
    SearchResultResponse,
    StockAnalysisResponse,
)
from app.services.auth_service import get_current_user
from app.services.stock_service import get_popular_stocks, get_stock_analysis, search_stocks

router = APIRouter()

# Maps the frontend tab identifiers (short/medium/long) to pattern categories
_MODE_PARAM_MAP: dict[str, ModeEnum] = {
    "short": ModeEnum.CANDLESTICK,
    "medium": ModeEnum.CHART,
    "long": ModeEnum.HARMONIC,
    # also accept canonical names directly
    "candlestick": ModeEnum.CANDLESTICK,
    "chart": ModeEnum.CHART,
    "harmonic": ModeEnum.HARMONIC,
}


@router.get("/me")
def me(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {
        "sub": current_user.get("sub"),
        "email": current_user.get("email"),
        "name": current_user.get("name") or current_user.get("email", "").split("@")[0],
    }


@router.get("/stocks/popular", response_model=list[PopularStockItem])
def popular_stocks(
    current_user: dict[str, Any] = Depends(get_current_user),
) -> list[PopularStockItem]:
    return get_popular_stocks()


@router.get("/stocks/search", response_model=SearchResultResponse)
def search_stock_frontend(
    q: str = Query(..., min_length=1),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> SearchResultResponse:
    return search_stocks(q)


@router.get("/stocks/{ticker}/analysis", response_model=StockAnalysisResponse)
def stock_analysis(
    ticker: str,
    mode: str = Query("short", description="short | medium | long  (or candlestick | chart | harmonic)"),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> StockAnalysisResponse:
    """
    Frontend calls this with ?mode=short|medium|long
    'short'  → candlestick patterns
    'medium' → chart patterns
    'long'   → harmonic patterns
    """
    pattern_type = _MODE_PARAM_MAP.get(mode.lower(), ModeEnum.CANDLESTICK)
    result = get_stock_analysis(ticker, pattern_type)
    if result is None:
        raise HTTPException(
            status_code=404,
            detail=f"No {pattern_type.value} patterns found for {ticker.upper()}",
        )
    return result


@router.post("/auth/login")
def login(body: dict[str, Any] = {}) -> dict[str, Any]:
    return {"detail": "Use Cognito Amplify SDK to authenticate"}


@router.post("/auth/register")
def register(body: dict[str, Any] = {}) -> dict[str, Any]:
    return {"detail": "Use Cognito Amplify SDK to register"}
