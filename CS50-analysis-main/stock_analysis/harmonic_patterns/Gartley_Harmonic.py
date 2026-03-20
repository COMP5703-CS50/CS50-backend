from stock_analysis.base import BasePattern
from stock_analysis.Enums.category import Category
from stock_analysis.tools.chart_utils import detect_pivots
from stock_analysis.tools.harmonic_utils import (
    extract_recent_xabcd_candidates,
    build_harmonic_context,
    fib_score,
    range_score,
    average_scores,
    clip_confidence,
    is_valid_xabcd_alternating,
)

import pandas as pd


class GartleyHarmonicPattern(BasePattern):
    enabled = True
    category = Category.HARMONIC.value

    def _run(self, df: pd.DataFrame) -> dict:
        # Need enough candles
        if len(df) < 15:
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

        # 2. Build recent XABCD candidates
        candidates = extract_recent_xabcd_candidates(
            pivots,
            max_candidates=10,
        )

        if not candidates:
            return {
                "confirmed": False,
                "confidence": 0,
            }

        best_confidence = 0.0

        for candidate in candidates:
            if not is_valid_xabcd_alternating(candidate):
                continue

            ctx = build_harmonic_context(candidate)
            if ctx is None:
                continue

            ratios = ctx["ratios"]
            direction = ctx["direction"]

            # Must have a valid bullish or bearish harmonic direction
            if direction == "unknown":
                continue

            ab_xa = ratios["AB_XA"]
            bc_ab = ratios["BC_AB"]
            cd_bc = ratios["CD_BC"]
            xd_xa = ratios["XD_XA"]

            # Gartley Fibonacci rules
            # AB ≈ 0.618 XA
            score_ab = fib_score(ab_xa, 0.618, tol=0.08)

            # BC in [0.382, 0.886] of AB
            score_bc = range_score(bc_ab, 0.382, 0.886)

            # CD in [1.272, 1.618] of BC
            score_cd = range_score(cd_bc, 1.272, 1.618)

            # D ≈ 0.786 retracement of XA
            score_xd = fib_score(xd_xa, 0.786, tol=0.08)

            # Aggregate score
            overall_score = average_scores([
                score_ab,
                score_bc,
                score_cd,
                score_xd,
            ])

            confidence = clip_confidence(overall_score)

            if confidence > best_confidence:
                best_confidence = confidence

        confirmed = best_confidence > 50

        return {
            "confirmed": confirmed,
            "confidence": round(best_confidence, 2),
        }