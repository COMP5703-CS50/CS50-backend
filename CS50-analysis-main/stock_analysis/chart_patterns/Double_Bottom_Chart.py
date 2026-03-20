from stock_analysis.base import BasePattern
from stock_analysis.Enums.category import Category
from stock_analysis.tools.chart_utils import (
    detect_pivots,
    get_last_n_pivots,
    pivots_to_lists,
    is_close_pct,
    safe_ratio,
)

import pandas as pd


class DoubleBottomChartPattern(BasePattern):
    enabled = True
    category = Category.CHART.value

    def _run(self, df: pd.DataFrame) -> dict:
        # Need enough candles to form pivots
        if len(df) < 7:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        # 1. Detect pivots inside this window
        pivots = detect_pivots(
            df,
            lookback=2,
            min_move_pct=0.005,   # 0.5% minimum move filter
        )

        if len(pivots) < 3:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        # 2. Use the latest 3 pivots
        last_pivots = get_last_n_pivots(pivots, 3)
        pivot_info = pivots_to_lists(last_pivots)

        types = pivot_info["types"]
        prices = pivot_info["prices"]
        indices = pivot_info["indices"]

        # Must be L-H-L
        if types != ["L", "H", "L"]:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        l1, h1, l2 = prices
        i1, i2, i3 = indices

        confidence = 0

        # 1. Bottom similarity (max 50)
        if is_close_pct(l1, l2, tol=0.01):      # within 1%
            confidence += 50
        elif is_close_pct(l1, l2, tol=0.02):    # within 2%
            confidence += 40
        elif is_close_pct(l1, l2, tol=0.03):    # within 3%
            confidence += 25
        else:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        # 2. Middle peak height (max 30)
        # how much higher is the middle high
        # compared with average of two lows
        avg_low = (l1 + l2) / 2
        rebound_ratio = safe_ratio(h1 - avg_low, avg_low)

        if rebound_ratio >= 0.05:      # 5% rebound
            confidence += 30
        elif rebound_ratio >= 0.03:    # 3% rebound
            confidence += 20
        elif rebound_ratio >= 0.02:    # 2% rebound
            confidence += 10

        # 3. Structure span (max 20)
        # pattern should not be too compressed
        left_span = i2 - i1
        right_span = i3 - i2
        total_span = i3 - i1

        if left_span >= 2 and right_span >= 2 and total_span >= 5:
            confidence += 20
        elif left_span >= 1 and right_span >= 1 and total_span >= 3:
            confidence += 10

        confirmed = confidence > 50

        return {
            "confirmed": confirmed,
            "confidence": round(confidence, 2),
        }