import logging
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.models import Base, DetectedPattern, OhlcData
from app.models.schemas import Candle, Pattern, TrendDirection

logger = logging.getLogger(__name__)

# Database engine and session factory
engine = create_engine(
    settings.database_url,
    echo=False,
    pool_pre_ping=True,
    pool_recycle=3600,
)
SessionLocal = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)


def init_db() -> None:
    try:
        Base.metadata.create_all(bind=engine)
        logger.info("Database tables initialized successfully")
    except Exception as exc:
        logger.error("Failed to initialize database: %s", exc)
        raise


def get_db_session() -> Session:
    return SessionLocal()


def insert_financial_price(
    symbol: str,
    datetime_val: datetime,
    open_price: float,
    high_price: float,
    low_price: float,
    close_price: float,
    volume: int,
    stock_name: Optional[str] = None,
    stock_exchange: Optional[str] = None,
) -> Optional[OhlcData]:
    session = get_db_session()
    price: Optional[OhlcData] = None
    try:
        # Check if record already exists
        existing = session.query(OhlcData).filter(
            OhlcData.symbol == symbol,
            OhlcData.ts == datetime_val,
        ).first()

        if existing:
            # Update existing record
            existing.stock_name = stock_name
            existing.stock_exchange = stock_exchange
            existing.open = open_price
            existing.high = high_price
            existing.low = low_price
            existing.close = close_price
            existing.volume = volume
            logger.debug(f"Updated financial price for {symbol} at {datetime_val}")
        else:
            # Create new record
            price = OhlcData(
                symbol=symbol,
                stock_name=stock_name,
                stock_exchange=stock_exchange,
                ts=datetime_val,
                open=open_price,
                high=high_price,
                low=low_price,
                close=close_price,
                volume=volume,
            )
            session.add(price)
            logger.debug(f"Inserted new financial price for {symbol} at {datetime_val}")

        session.commit()
        if existing is not None:
            return existing
        if price is None:
            raise RuntimeError("Financial price insert did not produce a record")
        return price
    except Exception as exc:
        session.rollback()
        logger.error(f"Error inserting financial price: {exc}")
        raise
    finally:
        session.close()


def get_financial_prices(
    symbol: str, limit: int = 100, offset: int = 0
) -> list[OhlcData]:
    session = get_db_session()
    try:
        stmt = (
            select(OhlcData)
            .where(OhlcData.symbol == symbol)
            .order_by(OhlcData.ts.desc())
            .limit(limit)
            .offset(offset)
        )
        results = session.execute(stmt).scalars().all()
        # Reverse to get chronological order
        return list(reversed(results))
    except Exception as exc:
        logger.error(f"Error fetching financial prices for {symbol}: {exc}")
        return []
    finally:
        session.close()


def get_candles_from_db(symbol: str, limit: int = 100) -> list[Candle]:
    financial_prices = get_financial_prices(symbol, limit)
    return [
        Candle(
            timestamp=fp.ts,
            open=fp.open,
            high=fp.high,
            low=fp.low,
            close=fp.close,
            volume=float(fp.volume),
        )
        for fp in financial_prices
    ]


def delete_old_prices(symbol: str, keep_days: int = 365) -> int:
    from datetime import timedelta

    session = get_db_session()
    try:
        cutoff_date = datetime.utcnow() - timedelta(days=keep_days)
        stmt = select(OhlcData).where(
            OhlcData.symbol == symbol,
            OhlcData.ts < cutoff_date,
        )
        records = session.execute(stmt).scalars().all()
        for record in records:
            session.delete(record)
        session.commit()
        logger.info(f"Deleted {len(records)} records for {symbol} older than {keep_days} days")
        return len(records)
    except Exception as exc:
        session.rollback()
        logger.error(f"Error deleting old prices: {exc}")
        return 0
    finally:
        session.close()


def _derive_pattern_type(pattern_name: str) -> str:
    lowered = pattern_name.lower()
    if "bullish" in lowered:
        return "bullish"
    if "bearish" in lowered:
        return "bearish"
    return pattern_name.split(" ", 1)[0].lower()


def insert_detected_patterns(
    analysis_id: str,
    instrument: str,
    timeframe: str,
    patterns: list[Pattern],
    pre_trend: TrendDirection,
    post_trend: TrendDirection,
) -> int:
    if not patterns:
        return 0

    session = get_db_session()
    try:
        rows: list[DetectedPattern] = []
        for pattern in patterns:
            category = str(pattern.type.value)
            window_start = int(pattern.metadata.get("window_start", 0))
            window_end = int(pattern.metadata.get("window_end", window_start))
            confidence = float(pattern.confidence)
            confirmed = bool(pattern.metadata.get("confirmed", True))
            structure_detected = bool(pattern.metadata.get("structure_detected", confirmed))
            pattern_type = str(pattern.metadata.get("pattern_type", _derive_pattern_type(pattern.name)))

            signal_payload = {
                "confirmed": confirmed,
                "structure_detected": structure_detected,
                "confidence": confidence,
                "confidence_breakdown": pattern.metadata.get("confidence_breakdown", {}),
                "confidence_metadata": pattern.metadata.get("confidence_metadata", {}),
            }

            pre_trend_payload = {
                "label": pattern.metadata.get("pretrend_label") or pre_trend.value,
                "strength": pattern.metadata.get("pretrend_strength"),
            }
            post_trend_payload = {
                "label": pattern.metadata.get("posttrend_label") or post_trend.value,
                "strength": pattern.metadata.get("posttrend_strength"),
                "realized_move_pct": pattern.metadata.get("realized_move_pct"),
            }

            rows.append(
                DetectedPattern(
                    analysis_id=analysis_id,
                    instrument=instrument,
                    timeframe=timeframe,
                    detected_at=pattern.end_time,
                    pattern=pattern.name,
                    category=category,
                    pattern_type=pattern_type,
                    window_start=window_start,
                    window_end=window_end,
                    confidence=confidence,
                    confirmed=confirmed,
                    structure_detected=structure_detected,
                    signal=signal_payload,
                    pre_trend=pre_trend_payload,
                    post_trend=post_trend_payload,
                )
            )

        session.add_all(rows)
        session.commit()
        logger.debug("Inserted %d detected patterns for %s", len(rows), instrument)
        return len(rows)
    except Exception as exc:
        session.rollback()
        logger.error("Error inserting detected patterns: %s", exc)
        raise
    finally:
        session.close()


def get_detected_patterns(
    category: str, instrument: str, days_lookback: Optional[int] = None
) -> list[DetectedPattern]:
    if days_lookback is None:
        category_lower = category.lower()
        if category_lower == "candlestick":
            days_lookback = settings.pattern_lookback_candlestick_days
        elif category_lower == "chart":
            days_lookback = settings.pattern_lookback_chart_days
        elif category_lower == "harmonic":
            days_lookback = settings.pattern_lookback_harmonic_days
        else:
            days_lookback = 30

    session = get_db_session()
    try:
        cutoff_date = datetime.utcnow() - timedelta(days=days_lookback)
        stmt = (
            select(DetectedPattern)
            .where(
                DetectedPattern.instrument == instrument.upper(),
                DetectedPattern.category == category.lower(),
                DetectedPattern.detected_at >= cutoff_date,
            )
            .order_by(DetectedPattern.detected_at.desc())
        )
        results = session.execute(stmt).scalars().all()
        logger.debug(
            "Retrieved %d detected patterns for %s (%s) from last %d days",
            len(results),
            instrument,
            category,
            days_lookback,
        )
        return results
    except Exception as exc:
        logger.error(
            "Error fetching detected patterns for %s (%s): %s", instrument, category, exc
        )
        return []
    finally:
        session.close()


def search_stock(query: str) -> Optional[dict]:
    """
    Search for a stock by ticker symbol.
    Returns stock information if found, None otherwise.
    """
    if not query:
        return None
    
    session = get_db_session()
    try:
        symbol_upper = query.upper().strip()
        
        # Query for the stock by symbol, get the most recent record
        stmt = (
            select(OhlcData)
            .where(OhlcData.symbol == symbol_upper)
            .order_by(OhlcData.ts.desc())
            .limit(1)
        )
        result = session.execute(stmt).scalars().first()
        
        if result is None:
            logger.debug(f"Stock search: {symbol_upper} not found")
            return None
        
        # Return stock information
        stock_info = {
            "ticker": result.symbol,
            "companyName": result.stock_name or symbol_upper,
            "exchange": result.stock_exchange or "UNKNOWN",
            "isValid": True,
        }
        
        logger.debug(f"Stock search: Found {symbol_upper} - {result.stock_name}")
        return stock_info
    except Exception as exc:
        logger.error(f"Error searching for stock {query}: {exc}")
        return None
    finally:
        session.close()
