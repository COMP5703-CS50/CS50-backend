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


class HeadAndShouldersChartPattern(BasePattern):
    enabled = True
    category = Category.CHART.value

    def _run(self, df: pd.DataFrame) -> dict:
        # Need enough candles to form a 5-pivot structure
        if len(df) < 11:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        # 1. Detect pivots inside this window
        pivots = detect_pivots(
            df,
            lookback=2,
            min_move_pct=0.005,
        )

        if len(pivots) < 5:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        # 2. Use the latest 5 pivots
        last_pivots = get_last_n_pivots(pivots, 5)
        pivot_info = pivots_to_lists(last_pivots)

        types = pivot_info["types"]
        prices = pivot_info["prices"]
        indices = pivot_info["indices"]

        # Must be H-L-H-L-H
        if types != ["H", "L", "H", "L", "H"]:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        ls, nl1, head, nl2, rs = prices
        i_ls, i_nl1, i_head, i_nl2, i_rs = indices

        confidence = 0

        # 1. Head must be clearly above shoulders (max 35)
        head_vs_ls = safe_ratio(head - ls, ls)
        head_vs_rs = safe_ratio(head - rs, rs)

        if head_vs_ls >= 0.03 and head_vs_rs >= 0.03:
            confidence += 35
        elif head_vs_ls >= 0.02 and head_vs_rs >= 0.02:
            confidence += 25
        elif head_vs_ls >= 0.01 and head_vs_rs >= 0.01:
            confidence += 15
        else:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        # 2. Left and right shoulders should be similar (max 25)
        if is_close_pct(ls, rs, tol=0.01):
            confidence += 25
        elif is_close_pct(ls, rs, tol=0.02):
            confidence += 20
        elif is_close_pct(ls, rs, tol=0.03):
            confidence += 10
        else:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        # 3. Neckline lows should be reasonably close (max 20)
        if is_close_pct(nl1, nl2, tol=0.01):
            confidence += 20
        elif is_close_pct(nl1, nl2, tol=0.02):
            confidence += 15
        elif is_close_pct(nl1, nl2, tol=0.04):
            confidence += 8

        # 4. Structure span balance (max 20)
        left_span = i_head - i_ls
        right_span = i_rs - i_head

        if left_span > 0 and right_span > 0:
            span_ratio = safe_ratio(min(left_span, right_span), max(left_span, right_span))

            if span_ratio >= 0.8:
                confidence += 20
            elif span_ratio >= 0.6:
                confidence += 15
            elif span_ratio >= 0.4:
                confidence += 8

        confirmed = confidence > 50

        return {
            "confirmed": confirmed,
            "confidence": round(confidence, 2),
        }