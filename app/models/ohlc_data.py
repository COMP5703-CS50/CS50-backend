from sqlalchemy import Column, Float, Identity, Index, Integer, String, TIMESTAMP, func

from app.models.base import Base


class OhlcData(Base):
    __tablename__ = "ohlc_data"

    id = Column(Integer, Identity(), nullable=False)
    symbol = Column(String,primary_key=True, nullable=False)
    stock_name = Column(String, nullable=True)
    stock_exchange = Column(String, nullable=True)
    ts = Column(TIMESTAMP(timezone=True), primary_key=True, nullable=False)
    open = Column(Float, nullable=False)
    high = Column(Float, nullable=False)
    low = Column(Float, nullable=False)
    close = Column(Float, nullable=False)
    volume = Column(Integer, nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        Index("idx_symbol_ts", "symbol", "ts"),
    )

