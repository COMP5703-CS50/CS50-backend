from stock_analysis.base import BasePattern
from stock_analysis.Enums.category import Category
from stock_analysis.tools.chart_utils import (
    detect_pivots,
    fit_line_slope,
)

import pandas as pd
import numpy as np


class DescendingTriangleChartPattern(BasePattern):
    enabled = True
    category = Category.CHART.value

    def _run(self, df: pd.DataFrame) -> dict:
        if len(df) < 12:
            return {"confirmed": False, "confidence": 0}

        # 1. Detect pivots
        pivots = detect_pivots(
            df,
            lookback=2,
            min_move_pct=0.005,
        )

        if len(pivots) < 4:
            return {"confirmed": False, "confidence": 0}

        # 2. Split highs & lows
        highs = pivots[pivots["pivot_type"] == "H"].copy()
        lows = pivots[pivots["pivot_type"] == "L"].copy()

        if len(highs) < 2 or len(lows) < 2:
            return {"confirmed": False, "confidence": 0}

        high_x = highs["candle_index"].tolist()
        high_y = highs["pivot_price"].tolist()

        low_x = lows["candle_index"].tolist()
        low_y = lows["pivot_price"].tolist()

        # 3. Fit slopes
        high_slope = fit_line_slope(high_x, high_y)
        low_slope = fit_line_slope(low_x, low_y)

        confidence = 0

        # 1. Highs should be descending (max 35)
        if high_slope < -0.003:
            confidence += 35
        elif high_slope < -0.002:
            confidence += 25
        elif high_slope < -0.001:
            confidence += 15
        else:
            return {"confirmed": False, "confidence": 0}

        # 2. Lows should be horizontal (max 35)
        if abs(low_slope) < 0.001:
            confidence += 35
        elif abs(low_slope) < 0.002:
            confidence += 25
        elif abs(low_slope) < 0.005:
            confidence += 10
        else:
            return {"confirmed": False, "confidence": 0}

        # 3. Low consistency (max 20)
        # lows should be close to each other
        low_std = np.std(low_y)
        low_mean = np.mean(low_y)

        if low_mean > 0:
            deviation = low_std / low_mean

            if deviation < 0.003:
                confidence += 20
            elif deviation < 0.005:
                confidence += 15
            elif deviation < 0.01:
                confidence += 8

        # 4. Pivot richness (max 10)
        pivot_count = len(highs) + len(lows)

        if pivot_count >= 6:
            confidence += 10
        elif pivot_count >= 5:
            confidence += 7
        elif pivot_count >= 4:
            confidence += 4

        confirmed = confidence > 50

        return {
            "confirmed": confirmed,
            "confidence": round(confidence, 2),
        }