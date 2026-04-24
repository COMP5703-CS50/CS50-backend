from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.models.schemas import (
    ModeEnum,
    PopularStockItem,
    SearchResultResponse,
    StockAnalysisResponse,
    StockDirectoryItem,
    StockSummaryResponse,
)
from app.services.csv_export_service import build_pattern_signals_csv
from app.services.auth_service import get_current_user
from app.services.stock_service import get_popular_stocks, get_stock_analysis, get_stock_directory, search_stocks
from app.services.stock_summary_service import generate_stock_pattern_summary
from app.services.external_stock_analysis_service import external_stock_analysis_service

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


@router.get("/stocks/list", response_model=list[StockDirectoryItem])
def stock_directory(
    current_user: dict[str, Any] = Depends(get_current_user),
) -> list[StockDirectoryItem]:
    return get_stock_directory()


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


@router.get("/stocks/{ticker}/export")
def export_stock_pattern_signals_csv(
    ticker: str,
    category: str = Query(
        "short",
        description="short | medium | long  (or candlestick | chart | harmonic)",
    ),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    mapped_mode = _MODE_PARAM_MAP.get(category.strip().lower())
    if mapped_mode is None:
        raise HTTPException(
            status_code=422,
            detail="category must be one of: short, medium, long, candlestick, chart, harmonic",
        )

    normalized_ticker = ticker.strip().upper()
    normalized_category = mapped_mode.value
    csv_content = build_pattern_signals_csv(
        ticker=normalized_ticker,
        category=normalized_category,
    )

    filename = f"{normalized_ticker}_{normalized_category}_signals.csv"
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    return StreamingResponse(iter([csv_content]), media_type="text/csv", headers=headers)


@router.get("/stocks/{ticker}/summary", response_model=StockSummaryResponse)
def generate_stock_ai_summary(
    ticker: str,
    category: str = Query(
        "short",
        description="short | medium | long  (or candlestick | chart | harmonic)",
    ),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> StockSummaryResponse:
    mapped_mode = _MODE_PARAM_MAP.get(category.strip().lower())
    if mapped_mode is None:
        raise HTTPException(
            status_code=422,
            detail="category must be one of: short, medium, long, candlestick, chart, harmonic",
        )

    normalized_ticker = ticker.strip().upper()
    try:
        summary = generate_stock_pattern_summary(
            symbol=normalized_ticker,
            category=mapped_mode.value,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return StockSummaryResponse(
        ticker=normalized_ticker,
        category=mapped_mode,
        summary=summary,
    )


@router.post("/auth/login")
def login(body: dict[str, Any] = {}) -> dict[str, Any]:
    return {"detail": "Use Cognito Amplify SDK to authenticate"}


@router.post("/auth/register")
def register(body: dict[str, Any] = {}) -> dict[str, Any]:
    return {"detail": "Use Cognito Amplify SDK to register"}


@router.post("/stocks/run-analysis-external-stock")
def run_analysis_external_stock(
    body: dict[str, Any],
) -> dict[str, Any]:
    ticker = body.get("ticker", "")

    try:
        result = external_stock_analysis_service.trigger_analysis(ticker)
        return result
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


