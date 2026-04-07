from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy import or_, select

from app.models import OhlcData
from app.models.schemas import (
    FrontendCandle,
    ModeEnum,
    OverlayItem,
    PopularStockItem,
    SearchResultResponse,
    StockAnalysisResponse,
)
from app.services.database_service import get_db_session, get_detected_patterns

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Static reference data
# ---------------------------------------------------------------------------

# ticker -> (company_name, exchange)
_KNOWN_STOCKS: dict[str, tuple[str, str]] = {
    "AAPL": ("Apple Inc.", "NASDAQ"),
    "MSFT": ("Microsoft Corporation", "NASDAQ"),
    "GOOGL": ("Alphabet Inc.", "NASDAQ"),
    "GOOG": ("Alphabet Inc.", "NASDAQ"),
    "AMZN": ("Amazon.com Inc.", "NASDAQ"),
    "META": ("Meta Platforms Inc.", "NASDAQ"),
    "NVDA": ("NVIDIA Corporation", "NASDAQ"),
    "TSLA": ("Tesla Inc.", "NASDAQ"),
    "NFLX": ("Netflix Inc.", "NASDAQ"),
    "AMD": ("Advanced Micro Devices Inc.", "NASDAQ"),
    "INTC": ("Intel Corporation", "NASDAQ"),
    "CRM": ("Salesforce Inc.", "NYSE"),
    "ORCL": ("Oracle Corporation", "NYSE"),
    "IBM": ("IBM Corporation", "NYSE"),
    "JPM": ("JPMorgan Chase & Co.", "NYSE"),
    "BAC": ("Bank of America Corp.", "NYSE"),
    "GS": ("Goldman Sachs Group Inc.", "NYSE"),
    "V": ("Visa Inc.", "NYSE"),
    "MA": ("Mastercard Inc.", "NYSE"),
    "DIS": ("The Walt Disney Company", "NYSE"),
    "BTCUSD": ("Bitcoin USD", "CRYPTO"),
    "ETHUSD": ("Ethereum USD", "CRYPTO"),
}

_POPULAR_TICKERS: list[str] = ["AAPL", "TSLA", "NVDA", "AMZN"]

# mode -> (pattern_category, candle_limit)
_MODE_CONFIG: dict[str, tuple[str, int]] = {
    ModeEnum.SHORT: ("candlestick", 100),
    ModeEnum.MEDIUM: ("chart", 200),
    ModeEnum.LONG: ("harmonic", 300),
}

_POSITIVE_HINTS = (
    "Bullish", "Double Bottom", "Morning Star", "Ascending",
    "Hammer", "Inverted Hammer", "Cup",
)
_NEGATIVE_HINTS = (
    "Bearish", "Double Top", "Evening Star", "Descending",
    "Shooting Star", "Head And Shoulders",
)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _get_company_name(ticker: str, db_stock_name: Optional[str] = None) -> str:
    if db_stock_name:
        return db_stock_name
    info = _KNOWN_STOCKS.get(ticker.upper())
    return info[0] if info else ticker.upper()


def _get_exchange(ticker: str) -> str:
    info = _KNOWN_STOCKS.get(ticker.upper())
    return info[1] if info else "UNKNOWN"


def _direction_of(pattern_name: str) -> float:
    if any(h in pattern_name for h in _POSITIVE_HINTS):
        return 1.0
    if any(h in pattern_name for h in _NEGATIVE_HINTS):
        return -1.0
    return 0.0


def _compute_technical_context_score(patterns: list) -> float:
    """Weighted average of (confidence * direction) across all detected patterns.

    Returns a value typically in the range [-1.0, 1.0].
    """
    if not patterns:
        return 0.0
    total = sum(
        (p.confidence / 100.0) * _direction_of(p.pattern)
        for p in patterns
    )
    return round(total / len(patterns), 3)


def _derive_trend(score: float) -> str:
    if score > 0.05:
        return "Bullish"
    if score < -0.05:
        return "Bearish"
    return "Neutral"


def _build_interpretation(pattern_names: list[str], trend: str, ticker: str) -> str:
    if not pattern_names:
        return (
            f"No significant patterns were detected for {ticker} in this timeframe. "
            "Market conditions appear unclear or data is insufficient."
        )
    top = pattern_names[:3]
    pattern_str = ", ".join(top)
    if trend == "Bullish":
        direction_text = (
            "suggesting potential upside continuation or a reversal from recent weakness."
        )
    elif trend == "Bearish":
        direction_text = (
            "suggesting potential downside continuation or a reversal from recent strength."
        )
    else:
        direction_text = "indicating a period of consolidation with no clear directional bias."
    return (
        f"Technical analysis for {ticker} identifies the following pattern(s): {pattern_str}. "
        f"The overall trend is {trend.lower()}, {direction_text}"
    )


# ---------------------------------------------------------------------------
# Public service functions
# ---------------------------------------------------------------------------


def get_stock_analysis(ticker: str, mode: str) -> StockAnalysisResponse:
    """Fetch OHLC data and detected patterns for *ticker* / *mode* and return
    the formatted analysis response for the frontend contract."""
    ticker_upper = ticker.upper()
    mode_lower = mode.lower()
    category, limit = _MODE_CONFIG.get(mode_lower, ("candlestick", 100))

    # --- Fetch OHLC rows --------------------------------------------------
    session = get_db_session()
    try:
        stmt = (
            select(OhlcData)
            .where(OhlcData.symbol == ticker_upper)
            .order_by(OhlcData.ts.desc())
            .limit(limit)
        )
        ohlc_rows = list(reversed(session.execute(stmt).scalars().all()))
    except Exception as exc:
        logger.error("Error fetching OHLC for %s: %s", ticker_upper, exc)
        ohlc_rows = []
    finally:
        session.close()

    # --- Build candle list ------------------------------------------------
    candles: list[FrontendCandle] = [
        FrontendCandle(
            timestamp=row.ts,
            open=row.open,
            high=row.high,
            low=row.low,
            close=row.close,
        )
        for row in ohlc_rows
    ]

    # --- Company name -----------------------------------------------------
    db_stock_name: Optional[str] = ohlc_rows[0].stock_name if ohlc_rows else None
    company_name = _get_company_name(ticker_upper, db_stock_name)

    # --- Detected patterns ------------------------------------------------
    db_patterns = get_detected_patterns(category, ticker_upper)

    # --- Build overlay ----------------------------------------------------
    n = len(candles)
    overlay: list[OverlayItem] = []
    for p in db_patterns:
        start = max(0, p.window_start)
        end = min(n - 1, p.window_end) if n > 0 else 0
        points = (
            [candles[i].close for i in range(start, min(end + 1, n))]
            if candles
            else []
        )
        overlay.append(
            OverlayItem(
                startIndex=start,
                endIndex=end,
                points=points,
                label=p.pattern,
                confidence=round(p.confidence, 2),
            )
        )

    # --- Aggregate fields -------------------------------------------------
    pattern_names = [p.pattern for p in db_patterns]
    confidence_scores = [round(p.confidence, 2) for p in db_patterns]
    tech_score = _compute_technical_context_score(db_patterns)
    trend = _derive_trend(tech_score)
    interpretation = _build_interpretation(pattern_names, trend, ticker_upper)

    return StockAnalysisResponse(
        ticker=ticker_upper,
        companyName=company_name,
        mode=mode_lower,
        patternName=pattern_names,
        confidenceScore=confidence_scores,
        technicalContextScore=tech_score,
        trend=trend,
        interpretation=interpretation,
        candles=candles,
        overlay=overlay,
    )


def get_popular_stocks() -> list[PopularStockItem]:
    """Return the four most popular assets with their latest daily change."""
    results: list[PopularStockItem] = []

    for ticker in _POPULAR_TICKERS:
        session = get_db_session()
        try:
            stmt = (
                select(OhlcData)
                .where(OhlcData.symbol == ticker)
                .order_by(OhlcData.ts.desc())
                .limit(2)
            )
            rows = session.execute(stmt).scalars().all()
        except Exception as exc:
            logger.warning("Error fetching popular stock %s: %s", ticker, exc)
            rows = []
        finally:
            session.close()

        db_stock_name: Optional[str] = rows[0].stock_name if rows else None
        company_name = _get_company_name(ticker, db_stock_name)

        daily_change = 0.0
        if len(rows) >= 2:
            latest_close = rows[0].close
            prev_close = rows[1].close
            if prev_close and prev_close != 0:
                daily_change = round((latest_close - prev_close) / prev_close, 3)

        results.append(
            PopularStockItem(
                ticker=ticker,
                companyName=company_name,
                dailyChange=daily_change,
            )
        )

    return results


def search_stocks(query: str) -> SearchResultResponse:
    """Find an asset matching the *query* string (ticker or company name)."""
    query_stripped = query.strip()
    query_upper = query_stripped.upper()

    session = get_db_session()
    try:
        # 1. Exact ticker match
        stmt = (
            select(OhlcData.symbol, OhlcData.stock_name)
            .where(OhlcData.symbol == query_upper)
            .limit(1)
        )
        row = session.execute(stmt).first()

        if not row:
            # 2. Prefix match on symbol OR partial match on stock_name
            stmt = (
                select(OhlcData.symbol, OhlcData.stock_name)
                .where(
                    or_(
                        OhlcData.symbol.ilike(f"{query_upper}%"),
                        OhlcData.stock_name.ilike(f"%{query_stripped}%"),
                    )
                )
                .order_by(OhlcData.symbol)
                .limit(1)
            )
            row = session.execute(stmt).first()
    except Exception as exc:
        logger.error("Error searching stocks for query '%s': %s", query_stripped, exc)
        row = None
    finally:
        session.close()

    if row:
        found_ticker: str = row[0]
        found_name: Optional[str] = row[1]
        return SearchResultResponse(
            ticker=found_ticker,
            companyName=_get_company_name(found_ticker, found_name),
            exchange=_get_exchange(found_ticker),
            isValid=True,
        )

    # 3. Fallback: check static mapping (handles tickers not yet in DB)
    if query_upper in _KNOWN_STOCKS:
        info = _KNOWN_STOCKS[query_upper]
        return SearchResultResponse(
            ticker=query_upper,
            companyName=info[0],
            exchange=info[1],
            isValid=True,
        )

    # Not found
    return SearchResultResponse(
        ticker=query_upper,
        companyName="",
        exchange="",
        isValid=False,
    )
