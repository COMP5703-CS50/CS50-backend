from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.models.schemas import (
    Candle,
    ModeEnum,
    PatternSummaryItem,
    PopularStockItem,
    SearchResultResponse,
    StockAnalysisResponse,
    StockDirectoryItem,
    StockSummaryResponse,
    TechnicalContextScoreResponse,
)
from app.services.csv_export_service import build_pattern_signals_csv
from app.services.cache_service import cache_candles, get_candles_from_cache
from app.services.database_service import get_candles_from_db
from app.services.asset_service import get_popular_stocks, get_stock_analysis, get_stock_directory, search_stocks, get_technical_context_score, increment_search_count
from app.services.stock_summary_service import generate_stock_pattern_summaries
from app.services.external_stock_analysis_service import external_stock_analysis_service
from app.services.translation_service import translate_stock_analysis_response, translate_text

router = APIRouter()
logger = logging.getLogger(__name__)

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

# Maps frontend timeframe aliases to storage/database timeframes.
_TIMEFRAME_PARAM_MAP: dict[str, str] = {
    "short": "1m",
    "medium": "1h",
    "long": "1y",
}

_TIMEFRAME_LIMIT_MAP: dict[str, int] = {
    "short": 390,
    "medium": 720,
    "long": 365,
}


def _resolve_timeframe(timeframe: str) -> tuple[str, int]:
    normalized = timeframe.strip().lower()
    mapped = _TIMEFRAME_PARAM_MAP.get(normalized)
    if mapped is None:
        raise HTTPException(status_code=422, detail="timeframe must be one of: short, medium, long")
    return mapped, _TIMEFRAME_LIMIT_MAP[normalized]


def _resolve_language_code(accept_language: str | None) -> str | None:
    if not accept_language:
        return None

    primary = accept_language.split(",", 1)[0].strip()
    if not primary:
        return None

    code = primary.split(";", 1)[0].strip()
    return code or None


@router.get("/me")
def me() -> dict[str, Any]:
    return {
        "sub": "anonymous",
        "email": None,
        "name": "Guest",
    }


@router.get("/stocks/popular", response_model=list[PopularStockItem])
def popular_stocks() -> list[PopularStockItem]:
    return get_popular_stocks()


@router.get("/stocks/search", response_model=SearchResultResponse)
def search_stock_frontend(
    q: str = Query(..., min_length=1),
) -> SearchResultResponse:
    return search_stocks(q)


@router.post("/stocks/{ticker}/track-search")
def track_stock_search(ticker: str) -> dict[str, Any]:
    """Increment search count for a ticker in the assets table."""
    increment_search_count(ticker.strip().upper())
    return {"ticker": ticker.strip().upper(), "tracked": True}


@router.get("/stocks/list", response_model=list[StockDirectoryItem])
def stock_directory() -> list[StockDirectoryItem]:
    return get_stock_directory()


@router.get("/candles/{instrument}", response_model=list[Candle])
def get_candles(
    instrument: str,
    timeframe: str = Query(
        "short",
        description="short | medium | long",
    ),
) -> list[Candle]:
    instrument_upper = instrument.upper()
    timeframe_normalized, limit = _resolve_timeframe(timeframe)

    cached_candles = get_candles_from_cache(instrument_upper, timeframe_normalized, limit)
    if cached_candles:
        return cached_candles

    db_candles = get_candles_from_db(instrument_upper, timeframe=timeframe_normalized, limit=limit)
    if not db_candles:
        raise HTTPException(
            status_code=404,
            detail=f"No candle data found for instrument '{instrument}'",
        )

    cache_candles(instrument_upper, timeframe_normalized, db_candles)
    return db_candles


@router.get("/stocks/{ticker}/analysis", response_model=StockAnalysisResponse)
def stock_analysis(
    ticker: str,
    mode: str = Query("short", description="short | medium | long  (or candlestick | chart | harmonic)"),
    accept_language: str | None = Header(default="en", alias="Accept-Language"),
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

    language_code = _resolve_language_code(accept_language)
    if language_code and language_code not in {"en", "en-us", "en-gb"}:
        try:
            return translate_stock_analysis_response(result, language_code=language_code)
        except (ValueError, RuntimeError) as exc:
            # Fail open so analysis remains available even if translation is unavailable.
            logger.warning("Analysis translation skipped for %s (%s): %s", ticker.upper(), language_code, exc)
    return result


@router.get("/stocks/{ticker}/context-score", response_model=TechnicalContextScoreResponse)
def stock_technical_context_score(ticker: str) -> TechnicalContextScoreResponse:
    """
    Returns the technical context score for a ticker across all 3 pattern categories.
    shortScore  = candlestick context score (-1 to +1)
    mediumScore = chart context score normalized to (-1 to +1)
    longScore   = harmonic context score (-1 to +1)
    technicalContextScore = average of all three
    """
    try:
        return get_technical_context_score(ticker)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/stocks/{ticker}/export")
def export_stock_pattern_signals_csv(
    ticker: str,
    category: str = Query(
        "short",
        description="short | medium | long  (or candlestick | chart | harmonic)",
    ),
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
    accept_language: str | None = Header(default="en", alias="Accept-Language"),
) -> StockSummaryResponse:
    mapped_mode = _MODE_PARAM_MAP.get(category.strip().lower())
    if mapped_mode is None:
        raise HTTPException(
            status_code=422,
            detail="category must be one of: short, medium, long, candlestick, chart, harmonic",
        )

    normalized_ticker = ticker.strip().upper()
    try:
        summaries = generate_stock_pattern_summaries(
            symbol=normalized_ticker,
            category=mapped_mode.value,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    language_code = _resolve_language_code(accept_language)
    if language_code and language_code.lower() not in {"en", "en-us", "en-gb"}:
        try:
            summaries = [{'pattern_name': item['pattern_name'], 'summary': translate_text(language_code, item['summary'])} for item in summaries]
        except (ValueError, RuntimeError) as exc:
            # Fail open so summary endpoint still returns if translation is unavailable.
            logger.warning("Summary translation skipped for %s (%s): %s", normalized_ticker, language_code, exc)

    return StockSummaryResponse(
        ticker=normalized_ticker,
        category=mapped_mode,
        summaries=[PatternSummaryItem(pattern_name=item['pattern_name'], summary=item['summary']) for item in summaries],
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
