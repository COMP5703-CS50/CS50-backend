from stock_analysis.base import BasePattern
from stock_analysis.Enums.category import Category
from stock_analysis.tools.chart_utils import (
    detect_pivots,
    fit_line_slope,
    safe_ratio,
)

import pandas as pd


class SymmetricalTriangleChartPattern(BasePattern):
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

        # 2. Lows should be ascending (max 35)
        if low_slope > 0.003:
            confidence += 35
        elif low_slope > 0.002:
            confidence += 25
        elif low_slope > 0.001:
            confidence += 15
        else:
            return {"confirmed": False, "confidence": 0}

        # 3. Convergence balance (max 20)
        # slopes should be somewhat balanced
        slope_gap = abs(abs(high_slope) - abs(low_slope))
        slope_scale = max(abs(high_slope), abs(low_slope), 1e-9)
        slope_balance = 1 - safe_ratio(slope_gap, slope_scale)

        if slope_balance >= 0.8:
            confidence += 20
        elif slope_balance >= 0.6:
            confidence += 15
        elif slope_balance >= 0.4:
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