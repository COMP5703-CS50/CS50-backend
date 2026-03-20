from stock_analysis.base import BasePattern
from stock_analysis.Enums.category import Category
from stock_analysis.tools.candlestick_utils import (
    add_candlestick_features,
    safe_ratio,
    get_last_candle,
)

import pandas as pd


class ShootingStarCandlestickPattern(BasePattern):
    enabled = True
    category = Category.CANDLESTICK.value

    def _run(self, df: pd.DataFrame) -> dict:
        # --- Add features ---
        df_feat = add_candlestick_features(df)
        c = get_last_candle(df_feat)

        # --- Basic metrics ---
        body = c["body"]
        range_ = c["range"]
        upper_wick = c["upper_wick"]
        lower_wick = c["lower_wick"]

        body_ratio = safe_ratio(body, range_)
        upper_body_ratio = safe_ratio(upper_wick, max(body, 1e-9))
        lower_body_ratio = safe_ratio(lower_wick, max(body, 1e-9))

        confidence = 0

        # --- 1. Long upper wick (max 50) ---
        if upper_body_ratio >= 3:
            confidence += 50
        elif upper_body_ratio >= 2:
            confidence += 40
        elif upper_body_ratio >= 1.5:
            confidence += 20

        # --- 2. Small lower wick (max 25) ---
        if lower_body_ratio <= 0.5:
            confidence += 25
        elif lower_body_ratio <= 1:
            confidence += 15

        # --- 3. Small body relative to full range (max 25) ---
        if body_ratio <= 0.2:
            confidence += 25
        elif body_ratio <= 0.3:
            confidence += 15
        elif body_ratio <= 0.4:
            confidence += 5

        confirmed = confidence > 50

        return {
            "confirmed": confirmed,
            "confidence": round(confidence, 2),
        }