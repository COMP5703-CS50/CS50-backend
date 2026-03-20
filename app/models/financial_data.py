from sqlalchemy import Column, DateTime, Float, Integer, String, UniqueConstraint, Index
from sqlalchemy.ext.declarative import declarative_base

Base = declarative_base()


class FinancialPrice(Base):
    __tablename__ = "financial_prices"

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String, nullable=False)
    datetime = Column(DateTime, nullable=False)
    open = Column(Float, nullable=False)
    high = Column(Float, nullable=False)
    low = Column(Float, nullable=False)
    close = Column(Float, nullable=False)
    volume = Column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint("symbol", "datetime", name="unique_symbol_datetime"),
        Index("idx_symbol_datetime", "symbol", "datetime"),
    )
