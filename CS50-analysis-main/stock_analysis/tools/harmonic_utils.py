import pandas as pd
import numpy as np


# 1. Basic numeric helpers
def safe_ratio(numerator: float, denominator: float) -> float:
    """
    Safe division to avoid division by zero.
    """
    if denominator == 0:
        return 0.0
    return numerator / denominator


def pct_diff(a: float, b: float) -> float:
    """
    Percentage difference between two values.
    Example:
        a=100, b=105 -> 0.05
    """
    if a == 0 and b == 0:
        return 0.0
    base = (abs(a) + abs(b)) / 2
    if base == 0:
        return 0.0
    return abs(a - b) / base


def is_close_pct(a: float, b: float, tol: float = 0.03) -> bool:
    """
    Check whether two values are close within percentage tolerance.
    """
    return pct_diff(a, b) <= tol


def in_range(value: float, low: float, high: float) -> bool:
    """
    Check whether value is inside [low, high].
    """
    return low <= value <= high


# 2. Fibonacci matching helpers
def is_fib_match(value: float, target: float, tol: float = 0.05) -> bool:
    """
    Check whether a ratio is close to a target Fibonacci level.
    Example:
        is_fib_match(0.62, 0.618, tol=0.05)
    """
    return abs(value - target) <= tol


def fib_score(value: float, target: float, tol: float = 0.05) -> float:
    """
    Score how close a ratio is to a Fibonacci target.
    Returns a score in [0, 1].

    1.0 -> exact match
    0.0 -> outside tolerance
    """
    diff = abs(value - target)
    if diff > tol:
        return 0.0
    return max(0.0, 1 - diff / max(tol, 1e-9))


def range_score(value: float, low: float, high: float) -> float:
    """
    Score how well a value lies inside a target interval.
    Returns score in [0, 1].

    - 1.0 if inside the interval midpoint exactly
    - decreases toward boundaries
    - 0.0 if outside the interval
    """
    if not in_range(value, low, high):
        return 0.0

    mid = (low + high) / 2
    half = (high - low) / 2

    if half == 0:
        return 1.0 if value == mid else 0.0

    return max(0.0, 1 - abs(value - mid) / half)


# 3. Pivot extraction helpers
def get_last_n_pivots(pivots: pd.DataFrame, n: int) -> pd.DataFrame:
    """
    Get last n pivots from pivot dataframe.
    """
    if pivots.empty:
        return pivots.copy()
    return pivots.tail(n).reset_index(drop=True)


def extract_xabcd_from_pivots(pivots: pd.DataFrame) -> dict | None:
    """
    Extract X, A, B, C, D from exactly 5 pivots.

    Expected pivot dataframe columns:
        ['Datetime', 'pivot_type', 'pivot_price', 'candle_index']

    Returns
    -------
    dict or None
        {
            "types": [...],
            "prices": [...],
            "indices": [...],
            "times": [...]
        }
    """
    if pivots is None or len(pivots) != 5:
        return None

    pivots = pivots.reset_index(drop=True)

    return {
        "types": pivots["pivot_type"].tolist(),
        "prices": pivots["pivot_price"].tolist(),
        "indices": pivots["candle_index"].tolist(),
        "times": pivots["Datetime"].tolist(),
    }


def extract_recent_xabcd_candidates(pivots: pd.DataFrame, max_candidates: int = 10) -> list:
    """
    Extract rolling 5-pivot XABCD candidates from the most recent pivots.

    Parameters
    ----------
    pivots : pd.DataFrame
    max_candidates : int
        Only keep the most recent few candidate windows for efficiency.

    Returns
    -------
    list[dict]
        Each item is the same structure as extract_xabcd_from_pivots(...)
    """
    if pivots is None or len(pivots) < 5:
        return []

    pivots = pivots.reset_index(drop=True)
    candidates = []

    start_idx = max(0, len(pivots) - 5 - max_candidates + 1)

    for i in range(start_idx, len(pivots) - 4):
        window = pivots.iloc[i:i + 5].reset_index(drop=True)
        candidate = extract_xabcd_from_pivots(window)
        if candidate is not None:
            candidates.append(candidate)

    return candidates


# 4. XABCD move & ratio computation
def compute_xabcd_moves(candidate: dict) -> dict | None:
    """
    Compute signed and absolute move lengths for XABCD.

    candidate must contain:
        candidate["prices"] = [X, A, B, C, D]

    Returns
    -------
    dict or None
        {
            "X": x, "A": a, "B": b, "C": c, "D": d,
            "XA": ... , "AB": ... , "BC": ... , "CD": ... , "XD": ...,
            "XA_len": ... , "AB_len": ... , ...
        }
    """
    if candidate is None or "prices" not in candidate or len(candidate["prices"]) != 5:
        return None

    x, a, b, c, d = candidate["prices"]

    XA = a - x
    AB = b - a
    BC = c - b
    CD = d - c
    XD = d - x

    return {
        "X": x,
        "A": a,
        "B": b,
        "C": c,
        "D": d,
        "XA": XA,
        "AB": AB,
        "BC": BC,
        "CD": CD,
        "XD": XD,
        "XA_len": abs(XA),
        "AB_len": abs(AB),
        "BC_len": abs(BC),
        "CD_len": abs(CD),
        "XD_len": abs(XD),
    }


def compute_xabcd_ratios(moves: dict) -> dict | None:
    """
    Compute common harmonic ratios.

    Returns
    -------
    dict or None
        {
            "AB_XA": AB/XA,
            "BC_AB": BC/AB,
            "CD_BC": CD/BC,
            "XD_XA": XD/XA
        }
    """
    if moves is None:
        return None

    XA_len = moves["XA_len"]
    AB_len = moves["AB_len"]
    BC_len = moves["BC_len"]
    CD_len = moves["CD_len"]
    XD_len = moves["XD_len"]

    return {
        "AB_XA": safe_ratio(AB_len, XA_len),
        "BC_AB": safe_ratio(BC_len, AB_len),
        "CD_BC": safe_ratio(CD_len, BC_len),
        "XD_XA": safe_ratio(XD_len, XA_len),
    }


# 5. Structure / direction helpers
def is_valid_xabcd_alternating(candidate: dict) -> bool:
    """
    Check whether pivot types alternate properly.

    Valid alternating structures:
        H-L-H-L-H
        L-H-L-H-L
    """
    if candidate is None or "types" not in candidate:
        return False

    types = candidate["types"]

    return types in [
        ["H", "L", "H", "L", "H"],
        ["L", "H", "L", "H", "L"],
    ]


def is_bullish_xabcd(moves: dict) -> bool:
    """
    Bullish harmonic structure:
        XA down, AB up, BC down, CD up
    """
    if moves is None:
        return False

    return (
        moves["XA"] < 0
        and moves["AB"] > 0
        and moves["BC"] < 0
        and moves["CD"] > 0
    )


def is_bearish_xabcd(moves: dict) -> bool:
    """
    Bearish harmonic structure:
        XA up, AB down, BC up, CD down
    """
    if moves is None:
        return False

    return (
        moves["XA"] > 0
        and moves["AB"] < 0
        and moves["BC"] > 0
        and moves["CD"] < 0
    )


def structure_direction(candidate: dict, moves: dict) -> str:
    """
    Return:
        'bullish' / 'bearish' / 'unknown'
    """
    if not is_valid_xabcd_alternating(candidate):
        return "unknown"

    if is_bullish_xabcd(moves):
        return "bullish"

    if is_bearish_xabcd(moves):
        return "bearish"

    return "unknown"


# 6. Scoring helpers
def average_scores(scores: list[float]) -> float:
    """
    Average a list of scores in [0, 1].
    """
    if not scores:
        return 0.0
    return float(sum(scores) / len(scores))


def clip_confidence(score_0_to_1: float) -> float:
    """
    Convert score from [0, 1] to [0, 100], clipped.
    """
    return float(np.clip(score_0_to_1 * 100, 0, 100))


def build_harmonic_context(candidate: dict) -> dict | None:
    """
    Build a compact context dict that detector can directly use.

    Returns
    -------
    dict or None
        {
            "candidate": ...,
            "moves": ...,
            "ratios": ...,
            "direction": ...
        }
    """
    if candidate is None:
        return None

    moves = compute_xabcd_moves(candidate)
    ratios = compute_xabcd_ratios(moves)
    direction = structure_direction(candidate, moves)

    return {
        "candidate": candidate,
        "moves": moves,
        "ratios": ratios,
        "direction": direction,
    }