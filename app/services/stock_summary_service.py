from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.services.context_score_service import compute_technical_context_score
from app.services.database_service import get_detected_patterns, search_stock
from app.services.llm_service import generate_llm_response

_ALLOWED_CATEGORIES = {"candlestick", "chart", "harmonic"}


@dataclass(frozen=True)
class StockPatternSummaryContext:
	symbol: str
	stock_name: str
	exchange: str
	category: str
	confidence_score: float
	context_score: float
	pattern_name: str
	pattern_category: str
	trend: str
	pattern_rows: list[str]


def _normalize_symbol(symbol: str) -> str:
	return symbol.strip().upper()


def _normalize_category(category: str) -> str:
	normalized = category.strip().lower()
	if normalized not in _ALLOWED_CATEGORIES:
		raise ValueError("category must be one of: candlestick, chart, harmonic")
	return normalized


def _get_stock_name_and_exchange(symbol: str) -> tuple[str, str]:
	stock = search_stock(symbol)
	if stock is None:
		return symbol, "UNKNOWN"
	return stock.get("companyName") or symbol, stock.get("exchange") or "UNKNOWN"


def _trend_from_pattern(pattern: object) -> str:
	signal = getattr(pattern, "signal", None) or {}
	direction = str(signal.get("direction") or "").strip().lower()
	if direction in {"bullish", "bearish", "neutral"}:
		return direction
	return "neutral"


def _build_pattern_rows(patterns: list[object], max_patterns: int) -> list[str]:
	rows: list[str] = []
	for index, pattern in enumerate(patterns[:max_patterns], start=1):
		name = getattr(pattern, "pattern", "") or "Unknown Pattern"
		category = getattr(pattern, "category", "") or "unknown"
		confidence = float(getattr(pattern, "confidence", 0.0) or 0.0)
		trend = _trend_from_pattern(pattern)
		rows.append(
			f"{index}. pattern_name={name}; pattern_category={category}; confidence_score={confidence:.2f}; trend={trend}"
		)
	return rows


def build_stock_pattern_summary_context(
	symbol: str,
	category: str,
	days_lookback: Optional[int] = None,
	max_patterns: int = 5,
) -> StockPatternSummaryContext:
	symbol_upper = _normalize_symbol(symbol)
	category_lower = _normalize_category(category)
	patterns = get_detected_patterns(category_lower, symbol_upper, days_lookback=days_lookback)

	if not patterns:
		raise LookupError(f"No detected patterns found for {symbol_upper} ({category_lower})")

	stock_name, exchange = _get_stock_name_and_exchange(symbol_upper)
	primary_pattern = patterns[0]
	pattern_rows = _build_pattern_rows(patterns, max_patterns=max_patterns)

	return StockPatternSummaryContext(
		symbol=symbol_upper,
		stock_name=stock_name,
		exchange=exchange,
		category=category_lower,
		confidence_score=float(getattr(primary_pattern, "confidence", 0.0) or 0.0),
		context_score=compute_technical_context_score(patterns),
		pattern_name=str(getattr(primary_pattern, "pattern", "Unknown Pattern") or "Unknown Pattern"),
		pattern_category=str(getattr(primary_pattern, "category", category_lower) or category_lower),
		trend=_trend_from_pattern(primary_pattern),
		pattern_rows=pattern_rows,
	)


def build_stock_pattern_summary_prompt(context: StockPatternSummaryContext) -> str:
	pattern_rows = "\n".join(f"- {row}" for row in context.pattern_rows)

	return (
		"You are a senior financial market analyst writing for everyday retail investors "
		"who are not finance experts. Your job is to turn the technical pattern data below "
		"into a short, friendly, easy-to-understand summary.\n\n"

		"=== STOCK DETAILS ===\n"
		f"Company:          {context.stock_name}\n"
		f"Ticker Symbol:    {context.symbol}\n"
		f"Exchange:         {context.exchange}\n\n"

		"=== PATTERN DETAILS ===\n"
		f"Pattern Name:     {context.pattern_name}\n"
		f"Pattern Category: {context.pattern_category}\n"
		f"Trend Direction:  {context.trend}\n"
		f"Confidence Score: {context.confidence_score:.2f}  (higher means the pattern is clearer)\n"
		f"Context Score:    {context.context_score:.3f}  (higher means the market setup supports this pattern)\n\n"

		"=== RECENT PATTERN DATA (most recent first) ===\n"
		f"{pattern_rows}\n\n"

		"=== WRITING INSTRUCTIONS ===\n"
		"Write the summary following ALL of these rules:\n"
		"1. The summary MUST be EXACTLY 5 lines — no more, no less. Each line should be a complete sentence "
		"ending with a period. Separate lines with a single newline character.\n"
		"2. Use simple, plain English that a beginner investor can understand. Avoid heavy jargon; "
		"if you must use a technical term, briefly explain it in the same sentence.\n"
		"3. Line 1: State what pattern was detected and on which stock.\n"
		"   Line 2: Explain in plain words what this pattern usually signals.\n"
		"   Line 3: Comment on the strength of the signal using the confidence and context scores "
		"(e.g., strong, moderate, or weak setup).\n"
		"   Line 4: Describe the current trend direction and what it means for the stock right now.\n"
		"   Line 5: Clearly state whether the overall setup looks BULLISH, BEARISH, or NEUTRAL, "
		"and give a one-line takeaway for the reader.\n"
		"4. Base every statement strictly on the fields provided above. "
		"Do NOT invent prices, dates, news, targets, percentages, or any data that is not given.\n"
		"5. Do not add headings, bullet points, markdown, disclaimers, or extra commentary — "
		"return only the 5-line summary as plain text.\n"
		"6. Keep a neutral, informative tone. This is an observation of a pattern, not financial advice.\n"
	)


def generate_stock_pattern_summary(
	symbol: str,
	category: str,
	days_lookback: Optional[int] = None,
	max_patterns: int = 5,
) -> str:
	context = build_stock_pattern_summary_context(
		symbol=symbol,
		category=category,
		days_lookback=days_lookback,
		max_patterns=max_patterns,
	)
	prompt = build_stock_pattern_summary_prompt(context)
	return generate_llm_response(prompt)

