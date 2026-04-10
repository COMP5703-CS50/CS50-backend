from sqlalchemy import Column, Float, Identity, Index, Integer, String, TIMESTAMP, func

from app.models.base import Base


class _FinancialDataBase(Base):
    __abstract__ = True

    id = Column(Integer, Identity(), nullable=False)
    symbol = Column(String, primary_key=True, nullable=False)
    stock_name = Column(String, nullable=True)
    stock_exchange = Column(String, nullable=True)
    ts = Column(TIMESTAMP(timezone=True), primary_key=True, nullable=False)
    open = Column(Float, nullable=False)
    high = Column(Float, nullable=False)
    low = Column(Float, nullable=False)
    close = Column(Float, nullable=False)
    volume = Column(Integer, nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=func.now())


class FinancialData1H(_FinancialDataBase):
    __tablename__ = "financial_1h"
    __table_args__ = (Index("idx_financial_1h_symbol_ts", "symbol", "ts"),)


class FinancialData1M(_FinancialDataBase):
    __tablename__ = "financial_1m"
    __table_args__ = (Index("idx_financial_1m_symbol_ts", "symbol", "ts"),)


class FinancialData1Y(_FinancialDataBase):
    __tablename__ = "financial_1y"
    __table_args__ = (Index("idx_financial_1y_symbol_ts", "symbol", "ts"),)


