import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, TypeAlias
from uuid import uuid4

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.models import Base, DetectedPattern, FinancialData1H, FinancialData1M, FinancialData1Y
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

FinancialDataModel: TypeAlias = FinancialData1H | FinancialData1M | FinancialData1Y


def _normalize_timeframe(timeframe: str) -> str:
    return timeframe.strip().lower()


def _get_financial_model_for_timeframe(timeframe: str):
    normalized = _normalize_timeframe(timeframe)
    if normalized == "1h":
        return FinancialData1H
    if normalized == "1m":
        return FinancialData1M
    if normalized == "1y":
        return FinancialData1Y
    raise ValueError("Unsupported timeframe. Expected one of: 1h, 1m, 1y")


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
    timeframe: str,
    symbol: str,
    datetime_val: datetime,
    open_price: float,
    high_price: float,
    low_price: float,
    close_price: float,
    volume: int,
    stock_name: Optional[str] = None,
    stock_exchange: Optional[str] = None,
) -> Optional[FinancialDataModel]:
    model = _get_financial_model_for_timeframe(timeframe)
    session = get_db_session()
    price: Optional[FinancialDataModel] = None
    try:
        # Check if record already exists
        existing = session.query(model).filter(
            model.symbol == symbol,
            model.ts == datetime_val,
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
            price = model(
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
            logger.debug(
                "Inserted new financial price for %s at %s (%s)",
                symbol,
                datetime_val,
                _normalize_timeframe(timeframe),
            )

        session.commit()
        if existing is not None:
            return existing
        if price is None:
            raise RuntimeError("Financial price insert did not produce a record")
        return price
    except Exception as exc:
        session.rollback()
        logger.error("Error inserting financial price (%s): %s", timeframe, exc)
        raise
    finally:
        session.close()


def get_financial_prices(
    symbol: str,
    timeframe: str = "1h",
    limit: int = 100,
    offset: int = 0,
) -> list[FinancialDataModel]:
    model = _get_financial_model_for_timeframe(timeframe)
    session = get_db_session()
    try:
        stmt = (
            select(model)
            .where(model.symbol == symbol)
            .order_by(model.ts.desc())
            .limit(limit)
            .offset(offset)
        )
        results = session.execute(stmt).scalars().all()
        # Reverse to get chronological order
        return list(reversed(results))
    except Exception as exc:
        logger.error("Error fetching financial prices for %s (%s): %s", symbol, timeframe, exc)
        return []
    finally:
        session.close()


def get_candles_from_db(symbol: str, timeframe: str = "1h", limit: int = 100) -> list[Candle]:
    financial_prices = get_financial_prices(symbol=symbol, timeframe=timeframe, limit=limit)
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


def delete_old_prices(symbol: str, timeframe: str = "1h", keep_days: int = 365) -> int:
    model = _get_financial_model_for_timeframe(timeframe)
    session = get_db_session()
    try:
        cutoff_date = datetime.utcnow() - timedelta(days=keep_days)
        stmt = select(model).where(
            model.symbol == symbol,
            model.ts < cutoff_date,
        )
        records = session.execute(stmt).scalars().all()
        for record in records:
            session.delete(record)
        session.commit()
        logger.info(
            "Deleted %d records for %s (%s) older than %d days",
            len(records),
            symbol,
            _normalize_timeframe(timeframe),
            keep_days,
        )
        return len(records)
    except Exception as exc:
        session.rollback()
        logger.error("Error deleting old prices for %s (%s): %s", symbol, timeframe, exc)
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


def _parse_detected_at(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def insert_detected_patterns_from_kafka_payload(payload: dict[str, Any]) -> int:
    instrument = str(payload.get("stock_ticker") or payload.get("instrument") or "").strip().upper()
    if not instrument:
        raise ValueError("Kafka pattern payload missing stock_ticker/instrument")

    category = str(payload.get("pattern_type") or payload.get("category") or "").strip().lower()
    if not category:
        raise ValueError("Kafka pattern payload missing pattern_type/category")

    results = payload.get("result")
    if not isinstance(results, list) or not results:
        logger.debug("Pattern payload for %s has no result entries", instrument)
        return 0

    default_timeframe = str(payload.get("timeframe") or "1h").strip().lower() or "1h"
    default_analysis_id = str(payload.get("analysis_id") or f"kafka-{category}-{uuid4().hex}")

    session = get_db_session()
    try:
        rows: list[DetectedPattern] = []
        for idx, item in enumerate(results):
            if not isinstance(item, dict):
                logger.warning("Skipping non-dict pattern result at index=%d for %s", idx, instrument)
                continue

            pattern_name = str(item.get("pattern") or "").strip()
            if not pattern_name:
                logger.warning("Skipping pattern result without pattern name index=%d for %s", idx, instrument)
                continue

            entry_category = str(item.get("category") or category).strip().lower() or category
            entry_timeframe = str(item.get("timeframe") or default_timeframe).strip().lower() or default_timeframe
            signal_payload = item.get("signal") if isinstance(item.get("signal"), dict) else {}
            pre_trend_payload = item.get("pre_trend") if isinstance(item.get("pre_trend"), dict) else {}
            post_trend_payload = item.get("post_trend") if isinstance(item.get("post_trend"), dict) else {}

            confirmed = bool(item.get("confirmed", signal_payload.get("confirmed", True)))
            confidence = float(item.get("confidence", signal_payload.get("confidence", 0.0)))
            structure_detected = bool(signal_payload.get("structure_detected", confirmed))

            window_start_raw = item.get("window_start", 0)
            window_end_raw = item.get("window_end", window_start_raw if window_start_raw is not None else 0)

            window_start = int(window_start_raw) if window_start_raw is not None else 0
            window_end = int(window_end_raw) if window_end_raw is not None else window_start

            row_analysis_id = str(item.get("analysis_id") or default_analysis_id)
            detected_at = _parse_detected_at(
                item.get("detected_at")
                or item.get("timestamp")
                or payload.get("detected_at")
                or payload.get("timestamp")
            )

            rows.append(
                DetectedPattern(
                    analysis_id=row_analysis_id,
                    instrument=instrument,
                    timeframe=entry_timeframe,
                    detected_at=detected_at,
                    pattern=pattern_name,
                    category=entry_category,
                    pattern_type=str(item.get("pattern_type") or category),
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

        if not rows:
            return 0

        session.add_all(rows)
        session.commit()
        logger.debug("Inserted %d kafka detected patterns for %s (%s)", len(rows), instrument, category)
        return len(rows)
    except Exception:
        session.rollback()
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


def search_stock(query: str, timeframe: str = "1h") -> Optional[dict]:
    """
    Search for a stock by ticker symbol.
    Returns stock information if found, None otherwise.
    """
    if not query:
        return None

    model = _get_financial_model_for_timeframe(timeframe)
    
    session = get_db_session()
    try:
        symbol_upper = query.upper().strip()
        
        # Query for the stock by symbol, get the most recent record
        stmt = (
            select(model)
            .where(model.symbol == symbol_upper)
            .order_by(model.ts.desc())
            .limit(1)
        )
        result = session.execute(stmt).scalars().first()
        
        if result is None:
            logger.debug("Stock search: %s not found for timeframe=%s", symbol_upper, timeframe)
            return None
        
        # Return stock information
        stock_info = {
            "ticker": result.symbol,
            "companyName": result.stock_name or symbol_upper,
            "exchange": result.stock_exchange or "UNKNOWN",
            "isValid": True,
        }
        
        logger.debug(
            "Stock search: Found %s - %s (timeframe=%s)",
            symbol_upper,
            result.stock_name,
            timeframe,
        )
        return stock_info
    except Exception as exc:
        logger.error("Error searching for stock %s (%s): %s", query, timeframe, exc)
        return None
    finally:
        session.close()
