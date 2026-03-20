from stock_analysis.base import BasePattern
from stock_analysis.Enums.category import Category
from stock_analysis.tools.chart_utils import (
    fit_line_slope,
    safe_ratio,
)

import pandas as pd


class FlagChartPattern(BasePattern):
    enabled = True
    category = Category.CHART.value

    def _run(self, df: pd.DataFrame) -> dict:
        # Need enough candles
        if len(df) < 12:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        df = df.reset_index(drop=True).copy()

        # 1. Split window into pole + flag
        split_idx = len(df) // 2

        pole_df = df.iloc[:split_idx].copy()
        flag_df = df.iloc[split_idx:].copy()

        if len(pole_df) < 4 or len(flag_df) < 4:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        confidence = 0

        # 2. Pole strength
        # use close-to-close move
        pole_start = pole_df.iloc[0]["Close"]
        pole_end = pole_df.iloc[-1]["Close"]

        pole_move = pole_end - pole_start
        pole_move_pct = safe_ratio(abs(pole_move), abs(pole_start))

        # pole direction
        pole_is_bullish = pole_move > 0
        pole_is_bearish = pole_move < 0

        if pole_move_pct >= 0.03:
            confidence += 35
        elif pole_move_pct >= 0.02:
            confidence += 25
        elif pole_move_pct >= 0.015:
            confidence += 15
        else:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        # 3. Flag consolidation range should be smaller
        # than pole move
        flag_high = flag_df["High"].max()
        flag_low = flag_df["Low"].min()
        flag_range = flag_high - flag_low

        pole_range = pole_df["High"].max() - pole_df["Low"].min()

        range_ratio = safe_ratio(flag_range, pole_range)

        if range_ratio <= 0.5:
            confidence += 25
        elif range_ratio <= 0.7:
            confidence += 15
        elif range_ratio <= 0.9:
            confidence += 5
        else:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        # 4. Flag slope should be weaker than pole slope
        # and ideally opposite or near-flat
        pole_x = list(range(len(pole_df)))
        pole_y = pole_df["Close"].tolist()

        flag_x = list(range(len(flag_df)))
        flag_y = flag_df["Close"].tolist()

        pole_slope = fit_line_slope(pole_x, pole_y)
        flag_slope = fit_line_slope(flag_x, flag_y)

        # For bullish flag:
        # pole_slope > 0, flag_slope should be <= small positive or negative
        # For bearish flag:
        # pole_slope < 0, flag_slope should be >= small negative or positive
        slope_strength_ratio = safe_ratio(abs(flag_slope), max(abs(pole_slope), 1e-9))

        slope_condition_ok = False

        if pole_is_bullish:
            if flag_slope <= 0 or slope_strength_ratio <= 0.5:
                slope_condition_ok = True
        elif pole_is_bearish:
            if flag_slope >= 0 or slope_strength_ratio <= 0.5:
                slope_condition_ok = True

        if slope_condition_ok:
            if slope_strength_ratio <= 0.3:
                confidence += 25
            elif slope_strength_ratio <= 0.5:
                confidence += 18
            else:
                confidence += 10
        else:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        # 5. Mild candle compression in flag (optional)
        # smaller average candle range in consolidation
        pole_avg_range = pole_df["High"].sub(pole_df["Low"]).mean()
        flag_avg_range = flag_df["High"].sub(flag_df["Low"]).mean()

        avg_range_ratio = safe_ratio(flag_avg_range, pole_avg_range)

        if avg_range_ratio <= 0.8:
            confidence += 15
        elif avg_range_ratio <= 1.0:
            confidence += 8

        confirmed = confidence > 50

        return {
            "confirmed": confirmed,
            "confidence": round(confidence, 2),
        }