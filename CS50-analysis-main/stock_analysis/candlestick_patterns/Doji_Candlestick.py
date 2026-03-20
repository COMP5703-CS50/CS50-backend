from stock_analysis.base import BasePattern
from stock_analysis.Enums.category import Category
from stock_analysis.tools.candlestick_utils import (
    add_candlestick_features,
    safe_ratio,
    get_last_candle,
)

import pandas as pd


class DojiCandlestickPattern(BasePattern):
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


        # Confidence Calculation
        confidence = 0

        # --- 1. Body smallness (max 60) ---
        if body_ratio < 0.05:
            confidence += 60
        elif body_ratio < 0.1:
            confidence += 50
        elif body_ratio < 0.2:
            confidence += 30

        # --- 2. Wick existence (max 20) ---
        if upper_wick > 0 and lower_wick > 0:
            confidence += 20
        elif upper_wick > 0 or lower_wick > 0:
            confidence += 10

        # --- 3. Wick balance (max 20) ---
        wick_diff_ratio = safe_ratio(abs(upper_wick - lower_wick), range_)

        if wick_diff_ratio < 0.2:
            confidence += 20
        elif wick_diff_ratio < 0.4:
            confidence += 10

        # 🎯 Final Decision
        confirmed = confidence > 50

        return {
            "confirmed": confirmed,
            "confidence": round(confidence, 2),
        }