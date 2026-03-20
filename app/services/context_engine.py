from __future__ import annotations

from statistics import mean
from typing import Dict, List

from app.models.schemas import Pattern, TechnicalContext


PATTERN_WEIGHTS: Dict[str, float] = {
    "Bullish Engulfing": 1.1,
    "Bearish Engulfing": 1.1,
    "Hammer": 1.0,
    "Doji": 0.7,
    "Morning Star": 1.1,
    "Evening Star": 1.1,
    "Shooting Star": 1.0,
    "Double Top": 1.2,
    "Double Bottom": 1.2,
    "Ascending Triangle": 1.15,
    "Descending Triangle": 1.15,
    "Symmetrical Triangle": 1.0,
    "Flag": 1.0,
    "Head And Shoulders": 1.2,
    "Bat": 1.0,
    "Butterfly": 1.0,
    "Crab": 1.0,
    "Gartley": 1.0,
}

POSITIVE_NAME_HINTS = (
    "Bullish",
    "Double Bottom",
    "Morning Star",
    "Ascending Triangle",
    "Hammer",
)

NEGATIVE_NAME_HINTS = (
    "Bearish",
    "Double Top",
    "Evening Star",
    "Descending Triangle",
    "Shooting Star",
    "Head And Shoulders",
)


def _normalize(value: float, lower: float, upper: float) -> float:
    if upper <= lower:
        return 0.0
    return max(0.0, min(1.0, (value - lower) / (upper - lower)))


def _direction_multiplier(p: Pattern) -> float:
    if p.trend_alignment in (-1, 1):
        return float(p.trend_alignment)

    if any(hint in p.name for hint in POSITIVE_NAME_HINTS):
        return 1.0
    if any(hint in p.name for hint in NEGATIVE_NAME_HINTS):
        return -1.0
    return 0.0


def classify_context(patterns: List[Pattern], max_patterns: int = 5) -> tuple[TechnicalContext, float]:
    if not patterns:
        return TechnicalContext.NEUTRAL, 50.0

    recent = patterns[:max_patterns]

    score = 0.0
    confidence_points = []

    for p in recent:
        weight = PATTERN_WEIGHTS.get(p.name, 0.8)
        direction_multiplier = _direction_multiplier(p)
        confidence = p.confidence / 100.0
        score += weight * confidence * direction_multiplier
        confidence_points.append(p.confidence)

    normalized = _normalize(score, -5.0, 5.0)
    context_confidence = round(mean(confidence_points), 2)

    if normalized > 0.6:
        return TechnicalContext.POSITIVE, context_confidence
    if normalized < 0.4:
        return TechnicalContext.NEGATIVE, context_confidence
    return TechnicalContext.NEUTRAL, context_confidence
