import logging
from datetime import datetime
from typing import Optional

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.models.financial_data import Base, FinancialPrice
from app.models.schemas import Candle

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
) -> Optional[FinancialPrice]:
    session = get_db_session()
    try:
        # Check if record already exists
        existing = session.query(FinancialPrice).filter(
            FinancialPrice.symbol == symbol,
            FinancialPrice.datetime == datetime_val,
        ).first()

        if existing:
            # Update existing record
            existing.open = open_price
            existing.high = high_price
            existing.low = low_price
            existing.close = close_price
            existing.volume = volume
            logger.debug(f"Updated financial price for {symbol} at {datetime_val}")
        else:
            # Create new record
            price = FinancialPrice(
                symbol=symbol,
                datetime=datetime_val,
                open=open_price,
                high=high_price,
                low=low_price,
                close=close_price,
                volume=volume,
            )
            session.add(price)
            logger.debug(f"Inserted new financial price for {symbol} at {datetime_val}")

        session.commit()
        return existing if existing else price
    except Exception as exc:
        session.rollback()
        logger.error(f"Error inserting financial price: {exc}")
        raise
    finally:
        session.close()


def get_financial_prices(
    symbol: str, limit: int = 100, offset: int = 0
) -> list[FinancialPrice]:
    session = get_db_session()
    try:
        stmt = (
            select(FinancialPrice)
            .where(FinancialPrice.symbol == symbol)
            .order_by(FinancialPrice.datetime.desc())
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
            timestamp=fp.datetime,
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
        stmt = select(FinancialPrice).where(
            FinancialPrice.symbol == symbol,
            FinancialPrice.datetime < cutoff_date,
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

