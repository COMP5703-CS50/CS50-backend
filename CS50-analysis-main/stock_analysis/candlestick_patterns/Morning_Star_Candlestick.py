from stock_analysis.base import BasePattern
from stock_analysis.Enums.category import Category
from stock_analysis.tools.candlestick_utils import (
    add_candlestick_features,
    safe_ratio,
)

import pandas as pd


class MorningStarCandlestickPattern(BasePattern):
    enabled = True
    category = Category.CANDLESTICK.value

    def _run(self, df: pd.DataFrame) -> dict:
        # Need at least 3 candles
        if len(df) < 3:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        df_feat = add_candlestick_features(df)

        c1 = df_feat.iloc[-3]   # first candle
        c2 = df_feat.iloc[-2]   # middle small candle
        c3 = df_feat.iloc[-1]   # last bullish candle

        confidence = 0

        # 1. Basic shape conditions
        first_bearish = c1["direction"] == "bearish"
        middle_small = safe_ratio(c2["body"], c2["range"]) <= 0.3
        last_bullish = c3["direction"] == "bullish"

        # Third candle closes back into first candle's body
        midpoint_c1 = (c1["Open"] + c1["Close"]) / 2
        recovery_ok = c3["Close"] >= midpoint_c1

        shape_ok = first_bearish and middle_small and last_bullish and recovery_ok

        if not shape_ok:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        # 2. Confidence calculation

        # A. First candle bearish body strength (max 25)
        c1_body_ratio = safe_ratio(c1["body"], c1["range"])
        if c1_body_ratio >= 0.6:
            confidence += 25
        elif c1_body_ratio >= 0.4:
            confidence += 18
        elif c1_body_ratio >= 0.25:
            confidence += 10

        # B. Middle candle smallness (max 25)
        c2_body_ratio = safe_ratio(c2["body"], c2["range"])
        if c2_body_ratio <= 0.1:
            confidence += 25
        elif c2_body_ratio <= 0.2:
            confidence += 20
        elif c2_body_ratio <= 0.3:
            confidence += 12

        # C. Third candle bullish body strength (max 25)
        c3_body_ratio = safe_ratio(c3["body"], c3["range"])
        if c3_body_ratio >= 0.6:
            confidence += 25
        elif c3_body_ratio >= 0.4:
            confidence += 18
        elif c3_body_ratio >= 0.25:
            confidence += 10

        # D. Recovery strength into first candle body (max 25)
        c1_open = c1["Open"]
        c1_close = c1["Close"]

        # For bearish c1: open > close
        # Recovery depth measured relative to c1 body
        c1_body = abs(c1_open - c1_close)
        recovery_depth = c3["Close"] - c1_close
        recovery_ratio = safe_ratio(recovery_depth, c1_body)

        if recovery_ratio >= 0.8:
            confidence += 25
        elif recovery_ratio >= 0.6:
            confidence += 18
        elif recovery_ratio >= 0.5:
            confidence += 12

        confirmed = confidence > 50

        return {
            "confirmed": confirmed,
            "confidence": round(confidence, 2),
        }