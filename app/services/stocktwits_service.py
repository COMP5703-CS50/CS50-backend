from __future__ import annotations

import logging
import math
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from curl_cffi import requests
from pydantic import ValidationError

from app.models.schemas import StockTwitsMessage, StockTwitsResponse
from app.services.cache_service import cache_external_data, get_external_data_from_cache
from app.services.social_sentiment_service import get_social_platform_ticker

logger = logging.getLogger(__name__)
_STOCKTWITS_CACHE_TTL_SECONDS = 180

STOCKTWITS_API_BASE = "https://api.stocktwits.com/api/2/streams/symbol"
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9'-]*")
_THESIS_TERMS = {
    "because",
    "breakout",
    "guidance",
    "growth",
    "margin",
    "revenue",
    "support",
    "resistance",
    "valuation",
    "volume",
}
_PROMO_TERMS = {
    "freealerts",
    "educational purposes only",
    "not financial advice",
    "roi:",
    "entry:",
    "exit:",
    "contracts to trade",
}


def _parse_created_at(created_at: Optional[str]) -> Optional[datetime]:
    if not created_at:
        return None
    try:
        dt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _compute_recency_score(created_at: Optional[str], now_utc: datetime) -> float:
    parsed = _parse_created_at(created_at)
    if parsed is None:
        return 0.3
    age_hours = max((now_utc - parsed).total_seconds() / 3600.0, 0.0)
    latest_day_bonus = 0.25 if age_hours <= 24 else 0.0
    return round(max(0.0, min(1.0, math.exp(-age_hours / 16.0) + latest_day_bonus)), 4)


def _compute_sentiment_score(sentiment: Optional[str]) -> float:
    normalized = (sentiment or "").strip().lower()
    if normalized == "bullish":
        return 1.0
    if normalized == "bearish":
        return -1.0
    return 0.0


def _compute_relevance_score(symbol: str, body: Optional[str]) -> float:
    text = (body or "").lower()
    if not text:
        return 0.2

    score = 0.2
    cash_tag = f"${symbol.lower()}"
    plain = symbol.lower()
    score += min(text.count(cash_tag), 3) * 0.20
    score += min(text.count(plain), 3) * 0.10
    return round(max(0.0, min(1.0, score)), 4)


def _compute_engagement_score(likes: int) -> float:
    return round(max(0.0, min(1.0, math.log1p(max(likes, 0)) / math.log(101))), 4)


def _compute_quality_score(symbol: str, body: Optional[str]) -> float:
    text = (body or "").strip()
    if not text:
        return 0.0

    lowered = text.lower()
    tokens = _WORD_RE.findall(lowered)
    token_count = len(tokens)
    cashtags = re.findall(r"\$[A-Za-z.]+", text)
    unique_cashtags = {tag.upper() for tag in cashtags}

    score = 0.25
    if token_count >= 6:
        score += 0.18
    if token_count >= 12:
        score += 0.15

    if any(term in lowered for term in _THESIS_TERMS):
        score += 0.18

    if f"${symbol.upper()}" in text.upper():
        score += 0.10

    if len(unique_cashtags) > 1:
        score -= min(0.12 * (len(unique_cashtags) - 1), 0.40)

    if any(term in lowered for term in _PROMO_TERMS):
        score -= 0.38

    if "http://" in lowered or "https://" in lowered:
        score -= 0.18

    if token_count <= 2:
        score -= 0.35

    if token_count <= 5 and len(unique_cashtags) > 1:
        score -= 0.15

    return round(max(0.0, min(1.0, score)), 4)


def _compute_ranking_score(
    sentiment_score: float,
    relevance_score: float,
    recency_score: float,
    engagement_score: float,
    quality_score: float,
) -> float:
    ranking = (
        0.34 * recency_score
        + 0.16 * engagement_score
        + 0.18 * relevance_score
        + 0.12 * abs(sentiment_score)
        + 0.20 * quality_score
    )
    return round(max(0.0, min(1.0, ranking)), 4)


def _build_overall_sentiment(messages: List[StockTwitsMessage], crowd_signal: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not messages and not crowd_signal:
        return {"label": "neutral", "score": 0.0, "message_count": 0}

    weighted_sum = 0.0
    weight_total = 0.0
    bullish_count = 0
    bearish_count = 0
    neutral_count = 0

    for message in messages:
        score = float(message.sentiment_score or 0.0)
        weight = max(float(message.ranking_score or 0.0), 0.1)
        weighted_sum += score * weight
        weight_total += weight
        if score > 0:
            bullish_count += 1
        elif score < 0:
            bearish_count += 1
        else:
            neutral_count += 1

    if crowd_signal and crowd_signal.get("sentiment_score") is not None:
        weighted_sum += float(crowd_signal["sentiment_score"]) * 2.0
        weight_total += 2.0

    aggregate = round(max(-1.0, min(1.0, weighted_sum / weight_total if weight_total else 0.0)), 4)
    if aggregate >= 0.2:
        label = "positive"
    elif aggregate <= -0.2:
        label = "negative"
    else:
        label = "neutral"

    return {
        "label": label,
        "score": aggregate,
        "message_count": len(messages),
        "bullish_count": bullish_count,
        "bearish_count": bearish_count,
        "neutral_count": neutral_count,
    }


def get_stocktwits_messages(symbol: str, limit: int = 15) -> StockTwitsResponse:
    if not symbol or not isinstance(symbol, str):
        raise ValueError("Symbol must be a non-empty string")

    symbol_upper = symbol.strip().upper()
    if not symbol_upper:
        raise ValueError("Symbol cannot be empty after trimming")

    limit = max(1, min(limit, 30))

    try:
        cache_key = f"{symbol_upper}:limit_{limit}"
        cached_payload = get_external_data_from_cache("social", cache_key)
        if cached_payload is not None:
            try:
                return StockTwitsResponse(**cached_payload)
            except ValidationError as exc:
                logger.warning("Invalid cached social payload for %s: %s", cache_key, exc)

        url = f"{STOCKTWITS_API_BASE}/{symbol_upper}.json"
        response = requests.get(url, impersonate="chrome124", timeout=30)

        if response.status_code == 404:
            logger.warning("StockTwits: symbol not found: %s", symbol_upper)
            crowd_signal = get_social_platform_ticker(symbol_upper)
            payload = StockTwitsResponse(
                symbol=symbol_upper,
                sentiment=_build_overall_sentiment([], crowd_signal.model_dump()),
                source_breakdown=[
                    {
                        "source": "StockTwits",
                        "status": "symbol_not_found",
                    },
                    {
                        "source": "ApeWisdom",
                        "status": "ok" if crowd_signal.source_breakdown else "no_match",
                        "sentiment_score": crowd_signal.sentiment_score,
                        "sentiment": crowd_signal.sentiment,
                        "mentions": crowd_signal.mentions,
                    },
                ],
            )
            cache_external_data("social", cache_key, payload.model_dump(mode="json"), ttl_seconds=_STOCKTWITS_CACHE_TTL_SECONDS)
            return payload

        if response.status_code != 200:
            logger.warning("StockTwits API returned %s for %s", response.status_code, symbol_upper)
            raise ValueError(f"StockTwits API error {response.status_code} for symbol '{symbol_upper}'")

        data = response.json()
        raw_messages = data.get("messages", [])
        now_utc = datetime.now(timezone.utc)

        messages: List[StockTwitsMessage] = []
        for msg in raw_messages:
            sentiment = ((msg.get("entities", {}) or {}).get("sentiment") or {}).get("basic")
            likes = int(((msg.get("likes") or {}).get("total") or 0))
            created_at = msg.get("created_at")
            sentiment_score = _compute_sentiment_score(sentiment)
            relevance_score = _compute_relevance_score(symbol_upper, msg.get("body"))
            recency_score = _compute_recency_score(created_at, now_utc)
            engagement_score = _compute_engagement_score(likes)
            quality_score = _compute_quality_score(symbol_upper, msg.get("body"))
            ranking_score = _compute_ranking_score(
                sentiment_score=sentiment_score,
                relevance_score=relevance_score,
                recency_score=recency_score,
                engagement_score=engagement_score,
                quality_score=quality_score,
            )

            username = (msg.get("user") or {}).get("username")
            message_id = msg.get("id")
            message_url = None
            if username and message_id is not None:
                message_url = f"https://stocktwits.com/{username}/message/{message_id}"

            messages.append(
                StockTwitsMessage(
                    id=message_id,
                    username=username,
                    created_at=created_at,
                    sentiment=sentiment,
                    likes=likes,
                    body=msg.get("body"),
                    source="StockTwits",
                    url=message_url,
                    sentiment_score=sentiment_score,
                    relevance_score=relevance_score,
                    recency_score=recency_score,
                    engagement_score=engagement_score,
                    quality_score=quality_score,
                    ranking_score=ranking_score,
                )
            )

        high_quality_messages = [message for message in messages if float(message.quality_score or 0.0) >= 0.36]
        candidate_messages = high_quality_messages if high_quality_messages else [
            message for message in messages if float(message.quality_score or 0.0) >= 0.26
        ]
        if not candidate_messages:
            candidate_messages = messages

        candidate_messages.sort(
            key=lambda message: (
                float(message.ranking_score or 0.0),
                message.likes,
                float(message.recency_score or 0.0),
            ),
            reverse=True,
        )
        messages = candidate_messages[:limit]

        crowd_signal = get_social_platform_ticker(symbol_upper)
        crowd_dump = crowd_signal.model_dump()

        payload = StockTwitsResponse(
            symbol=symbol_upper,
            total_count=len(messages),
            messages=messages,
            sentiment=_build_overall_sentiment(messages, crowd_dump),
            source_breakdown=[
                {
                    "source": "StockTwits",
                    "status": "ok",
                    "raw_count": len(raw_messages),
                    "returned_count": len(messages),
                },
                {
                    "source": "ApeWisdom",
                    "status": "ok" if crowd_signal.source_breakdown else "no_match",
                    "sentiment_score": crowd_signal.sentiment_score,
                    "sentiment": crowd_signal.sentiment,
                    "mentions": crowd_signal.mentions,
                    "subreddits": crowd_signal.subreddits,
                },
            ],
        )
        cache_external_data("social", cache_key, payload.model_dump(mode="json"), ttl_seconds=_STOCKTWITS_CACHE_TTL_SECONDS)
        return payload
    except ValueError:
        raise
    except Exception as exc:
        logger.error("Failed to fetch StockTwits messages for %s: %s", symbol_upper, exc)
        raise ValueError(f"Unable to fetch StockTwits data for symbol '{symbol_upper}': {str(exc)}")
