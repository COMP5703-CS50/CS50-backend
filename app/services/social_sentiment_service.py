from __future__ import annotations

import logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import requests
from pydantic import ValidationError

from app.models.schemas import (
    SocialSentimentDetailsResponse,
    SocialSentimentResponse,
    SocialSentimentTicker,
)
from app.services.cache_service import cache_external_data, get_external_data_from_cache

logger = logging.getLogger(__name__)
_SOCIAL_PLATFORM_CACHE_TTL_SECONDS = 300

APEWISDOM_API_BASE = "https://apewisdom.io/api/v1.0"
VALID_FILTERS = {
    "all-stocks",
    "all-crypto",
    "wallstreetbets",
    "stocks",
    "options",
    "stockmarket",
    "robinhoodpennystocks",
    "pennystocks",
    "shortsqueeze",
    "cryptocurrency",
}
_TICKER_LOOKUP_FILTERS = ["all-stocks", "wallstreetbets", "stocks", "options", "stockmarket"]


def _safe_int(value: Any) -> Optional[int]:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _safe_float(value: Any) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _fetch_apewisdom_top(filter_type: str = "wallstreetbets", page: int = 1) -> List[Dict[str, Any]]:
    try:
        url = f"{APEWISDOM_API_BASE}/filter/{filter_type}/page/{page}"
        response = requests.get(url, timeout=10)
        if response.status_code != 200:
            logger.warning("ApeWisdom API status code for %s page %s: %s", filter_type, page, response.status_code)
            return []
        data = response.json()
        results = data.get("results", [])
        if isinstance(results, list):
            return results
        return []
    except Exception as exc:
        logger.error("Error fetching ApeWisdom data: %s", exc)
        return []


def _to_social_ticker(row: Dict[str, Any]) -> SocialSentimentTicker:
    mentions = _safe_int(row.get("mentions"))
    mentions_24h = _safe_int(row.get("mentions_24h_ago"))
    upvotes = _safe_int(row.get("upvotes"))
    rank = _safe_int(row.get("rank"))
    rank_24h = _safe_int(row.get("rank_24h_ago"))

    # ApeWisdom may not return a provider-side sentiment score any more,
    # so we derive a stable fallback from mentions/upvotes/rank movement.
    sentiment_score = _safe_float(row.get("sentiment_score"))
    if sentiment_score is None:
        score = 0.0
        if mentions is not None and mentions_24h is not None:
            change = mentions - mentions_24h
            baseline = max(mentions_24h, 1)
            score += max(-1.0, min(1.0, change / baseline))
        if upvotes is not None:
            score += max(-1.0, min(1.0, upvotes / 5000.0))
        if rank is not None and rank_24h is not None:
            score += max(-1.0, min(1.0, (rank_24h - rank) / 50.0))
        sentiment_score = round(max(-1.0, min(1.0, score / 3.0)), 4)

    sentiment = row.get("sentiment")
    if not sentiment:
        if sentiment_score >= 0.2:
            sentiment = "positive"
        elif sentiment_score <= -0.2:
            sentiment = "negative"
        else:
            sentiment = "neutral"

    return SocialSentimentTicker(
        ticker=row.get("ticker"),
        name=row.get("name"),
        mentions=mentions,
        mentions_24h_ago=mentions_24h,
        upvotes=upvotes,
        rank=rank,
        rank_24h_ago=rank_24h,
        sentiment=sentiment,
        sentiment_score=sentiment_score,
    )


def _analyze_sentiment_summary(tickers: List[SocialSentimentTicker]) -> Dict[str, Any]:
    if not tickers:
        return {}

    total_mentions = sum(t.mentions or 0 for t in tickers)
    total_upvotes = sum(t.upvotes or 0 for t in tickers)
    total_sentiment_score = sum(t.sentiment_score or 0.0 for t in tickers)

    sentiments = [t.sentiment for t in tickers if t.sentiment]
    sentiment_distribution = dict(Counter(sentiments).most_common()) if sentiments else {}

    gainers = []
    for item in tickers:
        if item.rank is not None and item.rank_24h_ago is not None and item.rank_24h_ago > item.rank:
            gainers.append(
                {
                    "ticker": item.ticker,
                    "rank": item.rank,
                    "rank_24h_ago": item.rank_24h_ago,
                    "improvement": item.rank_24h_ago - item.rank,
                }
            )

    most_mentioned = sorted(tickers, key=lambda x: x.mentions or 0, reverse=True)[:5]

    return {
        "total_tickers": len(tickers),
        "average_mentions": total_mentions / len(tickers),
        "average_upvotes": total_upvotes / len(tickers),
        "average_sentiment_score": total_sentiment_score / len(tickers),
        "sentiment_distribution": sentiment_distribution,
        "top_gainers": sorted(gainers, key=lambda x: x["improvement"], reverse=True)[:5],
        "most_mentioned": [{"ticker": t.ticker, "mentions": t.mentions} for t in most_mentioned],
    }


def _fetch_apewisdom_ticker_breakdown(ticker: str) -> List[Dict[str, Any]]:
    breakdown: List[Dict[str, Any]] = []
    ticker_upper = ticker.upper()

    def _lookup_filter(filter_type: str) -> Optional[Dict[str, Any]]:
        rows = _fetch_apewisdom_top(filter_type, page=1)
        match = next((row for row in rows if str(row.get("ticker", "")).upper() == ticker_upper), None)
        if match is None and filter_type == "all-stocks":
            rows_page_2 = _fetch_apewisdom_top(filter_type, page=2)
            match = next((row for row in rows_page_2 if str(row.get("ticker", "")).upper() == ticker_upper), None)
        if match is None:
            return None
        return {
            "source": f"ApeWisdom:{filter_type}",
            "filter_type": filter_type,
            "ticker": ticker_upper,
            "name": match.get("name"),
            "mentions": _safe_int(match.get("mentions")),
            "mentions_24h_ago": _safe_int(match.get("mentions_24h_ago")),
            "upvotes": _safe_int(match.get("upvotes")),
            "rank": _safe_int(match.get("rank")),
            "rank_24h_ago": _safe_int(match.get("rank_24h_ago")),
        }

    with ThreadPoolExecutor(max_workers=min(len(_TICKER_LOOKUP_FILTERS), 5)) as executor:
        futures = [executor.submit(_lookup_filter, filter_type) for filter_type in _TICKER_LOOKUP_FILTERS]
        for future in as_completed(futures):
            result = future.result()
            if result is not None:
                breakdown.append(result)

    return breakdown


def _aggregate_breakdown_sentiment(breakdown: List[Dict[str, Any]]) -> tuple[str, float]:
    if not breakdown:
        return "neutral", 0.0

    weighted_sum = 0.0
    weight_total = 0.0

    for item in breakdown:
        mentions = item.get("mentions") or 0
        mentions_24h = item.get("mentions_24h_ago") or 0
        upvotes = item.get("upvotes") or 0
        rank = item.get("rank")
        rank_24h = item.get("rank_24h_ago")

        delta_component = 0.0
        if mentions or mentions_24h:
            delta_component = max(-1.0, min(1.0, (mentions - mentions_24h) / max(mentions_24h, 1)))
        upvote_component = max(-1.0, min(1.0, upvotes / 5000.0))
        rank_component = 0.0
        if rank is not None and rank_24h is not None:
            rank_component = max(-1.0, min(1.0, (rank_24h - rank) / 40.0))

        score = (0.45 * delta_component) + (0.30 * upvote_component) + (0.25 * rank_component)
        weight = max(float(mentions) / 25.0, 1.0)
        weighted_sum += score * weight
        weight_total += weight

    aggregate = round(max(-1.0, min(1.0, weighted_sum / weight_total if weight_total else 0.0)), 4)
    if aggregate >= 0.2:
        label = "positive"
    elif aggregate <= -0.2:
        label = "negative"
    else:
        label = "neutral"
    return label, aggregate


def get_social_platform_top(filter_type: str = "wallstreetbets", page: int = 1) -> SocialSentimentResponse:
    if filter_type not in VALID_FILTERS:
        raise ValueError(
            f"Invalid filter_type '{filter_type}'. Must be one of: {', '.join(sorted(VALID_FILTERS))}"
        )
    if page < 1:
        raise ValueError("Page must be >= 1")

    try:
        cache_key = f"{filter_type}:page_{page}"
        cached_payload = get_external_data_from_cache("social-platform-top", cache_key)
        if cached_payload is not None:
            try:
                return SocialSentimentResponse(**cached_payload)
            except ValidationError as exc:
                logger.warning("Invalid cached social platform top payload for %s: %s", cache_key, exc)

        rows = _fetch_apewisdom_top(filter_type, page)
        tickers = [_to_social_ticker(row) for row in rows]
        tickers.sort(key=lambda item: ((item.mentions or 0), (item.upvotes or 0)), reverse=True)
        response = SocialSentimentResponse(
            filter_type=filter_type,
            page=page,
            data=tickers,
            total_count=len(tickers),
            summary=_analyze_sentiment_summary(tickers),
        )
        cache_external_data(
            "social-platform-top",
            cache_key,
            response.model_dump(mode="json"),
            ttl_seconds=_SOCIAL_PLATFORM_CACHE_TTL_SECONDS,
        )
        return response
    except Exception as exc:
        logger.error("Failed to fetch social platform data for filter '%s': %s", filter_type, exc)
        raise ValueError(f"Unable to fetch social platform data for filter '{filter_type}': {str(exc)}")


def get_social_platform_ticker(ticker: str) -> SocialSentimentDetailsResponse:
    if not ticker or not isinstance(ticker, str):
        raise ValueError("Ticker must be a non-empty string")

    ticker_upper = ticker.strip().upper()
    if not ticker_upper:
        raise ValueError("Ticker cannot be empty after trimming")

    try:
        cache_key = ticker_upper
        cached_payload = get_external_data_from_cache("social-platform-ticker", cache_key)
        if cached_payload is not None:
            try:
                return SocialSentimentDetailsResponse(**cached_payload)
            except ValidationError as exc:
                logger.warning("Invalid cached social platform ticker payload for %s: %s", ticker_upper, exc)

        breakdown = _fetch_apewisdom_ticker_breakdown(ticker_upper)
        if not breakdown:
            response = SocialSentimentDetailsResponse(ticker=ticker_upper, last_updated=datetime.now(timezone.utc).isoformat())
            cache_external_data(
                "social-platform-ticker",
                cache_key,
                response.model_dump(mode="json"),
                ttl_seconds=_SOCIAL_PLATFORM_CACHE_TTL_SECONDS,
            )
            return response

        mentions = sum(item.get("mentions") or 0 for item in breakdown)
        mentions_24h = sum(item.get("mentions_24h_ago") or 0 for item in breakdown)
        upvotes = sum(item.get("upvotes") or 0 for item in breakdown)
        best_rank = min((item.get("rank") for item in breakdown if item.get("rank") is not None), default=None)
        best_rank_24h = min((item.get("rank_24h_ago") for item in breakdown if item.get("rank_24h_ago") is not None), default=None)
        label, score = _aggregate_breakdown_sentiment(breakdown)

        response = SocialSentimentDetailsResponse(
            ticker=ticker_upper,
            name=next((item.get("name") for item in breakdown if item.get("name")), None),
            mentions=mentions,
            mentions_24h_ago=mentions_24h,
            upvotes=upvotes,
            rank=best_rank,
            rank_24h_ago=best_rank_24h,
            sentiment=label,
            sentiment_score=score,
            subreddits=[item["filter_type"] for item in breakdown if item.get("filter_type")],
            source_breakdown=breakdown,
            last_updated=datetime.now(timezone.utc).isoformat(),
        )
        cache_external_data(
            "social-platform-ticker",
            cache_key,
            response.model_dump(mode="json"),
            ttl_seconds=_SOCIAL_PLATFORM_CACHE_TTL_SECONDS,
        )
        return response
    except Exception as exc:
        logger.error("Failed to fetch social platform details for %s: %s", ticker_upper, exc)
        raise ValueError(f"Unable to fetch social platform data for ticker '{ticker_upper}': {str(exc)}")
