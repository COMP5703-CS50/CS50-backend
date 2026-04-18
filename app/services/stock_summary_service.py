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
		"You are a financial market analyst. Write a concise AI summary for the stock pattern below. "
		"Focus on what the detected pattern means for the stock, the overall context, and the trend direction.\n\n"
		f"Stock name: {context.stock_name}\n"
		f"Stock symbol: {context.symbol}\n"
		f"Stock exchange name: {context.exchange}\n"
		f"Confidence score: {context.confidence_score:.2f}\n"
		f"Context score: {context.context_score:.3f}\n"
		f"Pattern name: {context.pattern_name}\n"
		f"Pattern category name: {context.pattern_category}\n"
		f"Trend: {context.trend}\n\n"
		"Detected pattern rows from the database (most recent first):\n"
		f"{pattern_rows}\n\n"
		"Instructions:\n"
		"- Summarize the stock pattern in 3 to 5 sentences.\n"
		"- Use plain English.\n"
		"- Mention whether the setup looks bullish, bearish, or neutral.\n"
		"- Do not invent data that is not present in the fields above.\n"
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

