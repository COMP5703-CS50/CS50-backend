from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.services.cache_service import cache_stock_summary, get_stock_summary_from_cache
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


def _context_score_from_pattern(pattern: object) -> float:
	context_score = getattr(pattern, "context_score", None)
	if not isinstance(context_score, dict):
		return 0.0

	score = context_score.get("score")
	try:
		return float(score)
	except (TypeError, ValueError):
		return 0.0


def _build_pattern_rows(patterns: list[object], max_patterns: int) -> list[str]:
	rows: list[str] = []
	for index, pattern in enumerate(patterns[:max_patterns], start=1):
		name = getattr(pattern, "pattern", "") or "Unknown Pattern"
		category = getattr(pattern, "category", "") or "unknown"
		confidence = float(getattr(pattern, "confidence", 0.0) or 0.0)
		context_score = _context_score_from_pattern(pattern)
		trend = _trend_from_pattern(pattern)
		rows.append(
			f"{index}. pattern_name={name}; pattern_category={category}; confidence_score={confidence:.2f}; "
			f"context_score={context_score:.3f}; trend={trend}"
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
		context_score=_context_score_from_pattern(primary_pattern),
		pattern_name=str(getattr(primary_pattern, "pattern", "Unknown Pattern") or "Unknown Pattern"),
		pattern_category=str(getattr(primary_pattern, "category", category_lower) or category_lower),
		trend=_trend_from_pattern(primary_pattern),
		pattern_rows=pattern_rows,
	)


def build_stock_pattern_summary_prompt(context: StockPatternSummaryContext) -> str:
	pattern_rows = "\n".join(f"- {row}" for row in context.pattern_rows)

	return (
		"Role: Senior market analyst writing for beginner retail investors.\n"
		"Task: Convert the data below into a short plain-English summary.\n\n"
		"Stock\n"
		f"Company: {context.stock_name}\n"
		f"Ticker: {context.symbol}\n"
		f"Exchange: {context.exchange}\n\n"
		"Pattern\n"
		f"Name: {context.pattern_name}\n"
		f"Category: {context.pattern_category}\n"
		f"Trend: {context.trend}\n"
		f"Confidence: {context.confidence_score:.2f}\n"
		f"Context: {context.context_score:.3f}\n\n"
		"Recent patterns (latest first)\n"
		f"{pattern_rows}\n\n"
		"Output rules\n"
		"- Return up to 4 lines total (1 to 4), each a full sentence ending with a period.\n"
		"- Cover: detected pattern + stock, typical signal meaning, strength using confidence/context, "
		"trend impact + overall BULLISH/BEARISH/NEUTRAL takeaway.\n"
		"- Use simple language, neutral tone, no financial advice wording.\n"
		"- Use only provided fields; do not invent prices, dates, news, targets, or percentages.\n"
		"- Return plain text only (no headings, markdown, bullets, or extra notes)."
	)


def generate_stock_pattern_summary(
	symbol: str,
	category: str,
	days_lookback: Optional[int] = None,
	max_patterns: int = 5,
) -> str:
	symbol_upper = _normalize_symbol(symbol)
	category_lower = _normalize_category(category)

	cached_summary = get_stock_summary_from_cache(
		symbol=symbol_upper,
		category=category_lower,
	)
	if cached_summary:
		return cached_summary

	context = build_stock_pattern_summary_context(
		symbol=symbol_upper,
		category=category_lower,
		days_lookback=days_lookback,
		max_patterns=max_patterns,
	)
	prompt = build_stock_pattern_summary_prompt(context)
	summary = generate_llm_response(prompt)
	cache_stock_summary(
		symbol=symbol_upper,
		category=category_lower,
		summary=summary,
	)
	return summary

