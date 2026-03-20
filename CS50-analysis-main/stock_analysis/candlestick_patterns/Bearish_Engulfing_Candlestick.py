from stock_analysis.base import BasePattern
from stock_analysis.Enums.category import Category
from stock_analysis.tools.candlestick_utils import (
    add_candlestick_features,
    safe_ratio,
)

import pandas as pd


class BearishEngulfingCandlestickPattern(BasePattern):
    enabled = True
    category = Category.CANDLESTICK.value

    def _run(self, df: pd.DataFrame) -> dict:
        # Need at least 2 candles
        if len(df) < 2:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        df_feat = add_candlestick_features(df)

        prev = df_feat.iloc[-2]
        curr = df_feat.iloc[-1]

        confidence = 0

        # Basic bearish engulfing shape
        shape_ok = (
            prev["direction"] == "bullish"
            and curr["direction"] == "bearish"
            and curr["Open"] >= prev["Close"]
            and curr["Close"] <= prev["Open"]
        )

        if not shape_ok:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        prev_body = prev["body"]
        curr_body = curr["body"]

        prev_range = prev["range"]
        curr_range = curr["range"]

        body_ratio = safe_ratio(curr_body, prev_body)
        range_ratio = safe_ratio(curr_range, prev_range)

        # 1. Body engulf strength (max 70)
        if body_ratio >= 2:
            confidence += 70
        elif body_ratio >= 1.5:
            confidence += 60
        elif body_ratio >= 1.2:
            confidence += 50
        else:
            confidence += 40

        # 2. Candle range strength (max 30)
        if range_ratio >= 1.5:
            confidence += 30
        elif range_ratio >= 1.2:
            confidence += 20
        else:
            confidence += 10

        confirmed = confidence > 50

        return {
            "confirmed": confirmed,
            "confidence": round(confidence, 2),
        }