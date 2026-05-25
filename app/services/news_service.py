from __future__ import annotations

import html
import logging
import math
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import requests
import yfinance as yf
from pydantic import ValidationError

from app.models.schemas import (
    NewsArticle,
    NewsContent,
    NewsContextScore,
    NewsFinance,
    NewsMetadata,
    NewsProvider,
    NewsResolution,
    NewsResponse,
    NewsSentimentSummary,
    NewsThumbnail,
    NewsUrl,
)
from app.services.cache_service import cache_external_data, get_external_data_from_cache

logger = logging.getLogger(__name__)
_NEWS_CACHE_TTL_SECONDS = 300

_REQUEST_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; SafeguardBot/1.0)"}
_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9'-]*")
_HTML_RE = re.compile(r"<[^>]+>")

_NEWS_SOURCE_WEIGHTS = {
    "Yahoo Finance": 0.92,
    "Seeking Alpha": 0.88,
    "CNBC": 0.87,
    "MarketWatch": 0.84,
    "Investing.com": 0.80,
}

_POSITIVE_TERMS = {
    "beat": 1.3,
    "beats": 1.3,
    "bullish": 1.5,
    "buy": 0.9,
    "buyback": 1.0,
    "growth": 1.0,
    "gain": 1.0,
    "gains": 1.0,
    "guidance": 0.7,
    "outperform": 1.2,
    "profit": 1.1,
    "rally": 1.2,
    "record": 1.0,
    "strong": 0.8,
    "surge": 1.2,
    "upgrade": 1.2,
}

_NEGATIVE_TERMS = {
    "bearish": 1.5,
    "concerns": 1.1,
    "cut": 0.9,
    "cuts": 0.9,
    "downgrade": 1.2,
    "drop": 1.0,
    "drops": 1.0,
    "fall": 1.0,
    "falls": 1.0,
    "lawsuit": 1.2,
    "miss": 1.3,
    "misses": 1.3,
    "risk": 1.0,
    "sell": 1.1,
    "slid": 1.3,
    "slowing": 1.0,
    "slump": 1.2,
    "short": 0.8,
    "weak": 0.8,
    "warning": 1.0,
}

_POSITIVE_PHRASES = {
    "outpaces stock market gains": 0.9,
    "turnaround bet": 0.5,
}

_NEGATIVE_PHRASES = {
    "bad news": 1.8,
    "concerns over slowing growth": 1.8,
    "slowing growth momentum": 1.6,
    "time to short": 1.1,
    "wait to buy": 0.8,
}


def _normalize_score(value: float, lower: float = -1.0, upper: float = 1.0) -> float:
    return max(lower, min(upper, value))


def _clean_text(value: Optional[str]) -> str:
    if not value:
        return ""
    cleaned = html.unescape(_HTML_RE.sub(" ", value))
    return " ".join(cleaned.split())


def _parse_pub_date(pub_date: Optional[str]) -> Optional[datetime]:
    if not pub_date:
        return None

    normalized = pub_date.strip()
    if not normalized:
        return None

    try:
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        try:
            dt = parsedate_to_datetime(normalized)
        except (TypeError, ValueError):
            return None

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _to_iso(pub_date: Optional[str]) -> Optional[str]:
    parsed = _parse_pub_date(pub_date)
    return parsed.isoformat() if parsed else None


def _count_term_hits(text: str, lexicon: Dict[str, float]) -> float:
    tokens = _TOKEN_RE.findall(text.lower())
    return sum(lexicon.get(token, 0.0) for token in tokens)


def _count_phrase_hits(text: str, lexicon: Dict[str, float]) -> float:
    lowered = text.lower()
    return sum(weight for phrase, weight in lexicon.items() if phrase in lowered)


def _compute_sentiment_scores(title: str, summary: str, description: str) -> tuple[str, float]:
    weighted_positive = (
        1.8 * _count_term_hits(title, _POSITIVE_TERMS)
        + 1.2 * _count_term_hits(summary, _POSITIVE_TERMS)
        + 0.9 * _count_term_hits(description, _POSITIVE_TERMS)
        + 2.0 * _count_phrase_hits(title, _POSITIVE_PHRASES)
        + 1.1 * _count_phrase_hits(summary, _POSITIVE_PHRASES)
    )
    weighted_negative = (
        1.8 * _count_term_hits(title, _NEGATIVE_TERMS)
        + 1.2 * _count_term_hits(summary, _NEGATIVE_TERMS)
        + 0.9 * _count_term_hits(description, _NEGATIVE_TERMS)
        + 2.2 * _count_phrase_hits(title, _NEGATIVE_PHRASES)
        + 1.2 * _count_phrase_hits(summary, _NEGATIVE_PHRASES)
    )

    total_weight = weighted_positive + weighted_negative
    if total_weight == 0:
        return "neutral", 0.0

    raw_score = (weighted_positive - weighted_negative) / total_weight
    score = round(_normalize_score(raw_score), 4)

    if score >= 0.2:
        return "positive", score
    if score <= -0.2:
        return "negative", score
    return "neutral", score


def _compute_recency_score(pub_date: Optional[str], now_utc: datetime) -> float:
    published_at = _parse_pub_date(pub_date)
    if published_at is None:
        return 0.3

    age_hours = max((now_utc - published_at).total_seconds() / 3600.0, 0.0)
    latest_day_bonus = 0.25 if age_hours <= 24 else 0.0
    score = math.exp(-age_hours / 24.0) + latest_day_bonus
    return round(max(0.0, min(1.0, score)), 4)


def _compute_source_score(provider_name: Optional[str]) -> float:
    if not provider_name:
        return 0.55
    return _NEWS_SOURCE_WEIGHTS.get(provider_name, 0.68)


def _compute_relevance_score(
    symbol: str,
    company_name: Optional[str],
    title: str,
    summary: str,
    description: str,
    metadata: NewsMetadata,
    primary_url: Optional[str],
) -> float:
    haystack = " ".join(part for part in [title, summary, description] if part).lower()
    symbol_hits = haystack.count(symbol.lower())
    company_hits = haystack.count((company_name or "").lower()) if company_name else 0
    title_hits = title.lower().count(symbol.lower()) + (title.lower().count((company_name or "").lower()) if company_name else 0)

    score = 0.15
    score += min(symbol_hits, 4) * 0.18
    score += min(company_hits, 3) * 0.10
    if title_hits > 0:
        score += 0.18
    if metadata.editorsPick:
        score += 0.10
    if primary_url:
        score += 0.08

    return round(max(0.0, min(1.0, score)), 4)


def _compute_ranking_score(
    source_score: float,
    relevance_score: float,
    recency_score: float,
    sentiment_score: float,
) -> float:
    ranking = (
        0.24 * source_score
        + 0.24 * relevance_score
        + 0.42 * recency_score
        + 0.10 * abs(sentiment_score)
    )
    return round(max(0.0, min(1.0, ranking)), 4)


def _build_sentiment_summary(articles: List[NewsArticle]) -> NewsSentimentSummary:
    if not articles:
        return NewsSentimentSummary()

    positive_count = 0
    negative_count = 0
    neutral_count = 0
    weighted_sum = 0.0
    weight_total = 0.0

    for article in articles:
        content = article.content
        if content is None:
            neutral_count += 1
            continue

        label = content.sentimentLabel or "neutral"
        score = float(content.sentimentScore or 0.0)
        weight = max(float(content.rankingScore or 0.0), 0.1)

        if label == "positive":
            positive_count += 1
        elif label == "negative":
            negative_count += 1
        else:
            neutral_count += 1

        weighted_sum += score * weight
        weight_total += weight

    aggregate = round(_normalize_score(weighted_sum / weight_total if weight_total else 0.0), 4)
    if aggregate >= 0.2:
        label = "positive"
    elif aggregate <= -0.2:
        label = "negative"
    else:
        label = "neutral"

    return NewsSentimentSummary(
        label=label,
        score=aggregate,
        article_count=len(articles),
        positive_count=positive_count,
        negative_count=negative_count,
        neutral_count=neutral_count,
    )


def _build_news_context(summary: NewsSentimentSummary) -> NewsContextScore:
    return NewsContextScore(
        score=round(float(summary.score), 4),
        signal=summary.label,
    )


def _fetch_rss_articles(feed_url: str, source_name: str, limit: int) -> List[Dict[str, Any]]:
    try:
        response = requests.get(feed_url, timeout=10, headers=_REQUEST_HEADERS)
        response.raise_for_status()
        root = ET.fromstring(response.content)
    except Exception as exc:
        logger.warning("News RSS feed %s failed: %s", feed_url, exc)
        return []

    articles: List[Dict[str, Any]] = []
    for index, item in enumerate(root.findall(".//item")):
        if index >= limit:
            break

        title = _clean_text(item.findtext("title"))
        url = _clean_text(item.findtext("link"))
        summary = _clean_text(item.findtext("description"))
        pub_date = _clean_text(item.findtext("pubDate"))
        source = source_name
        source_el = item.find("source")
        if source_el is not None and source_el.text:
            source = _clean_text(source_el.text) or source_name

        if not title or not url:
            continue

        article_slug = re.sub(r"[^a-z0-9]+", "-", url.lower()).strip("-")[-80:] or f"{source_name.lower()}-{index}"

        articles.append(
            {
                "id": f"{source_name.lower().replace(' ', '-')}-{index}-{article_slug}",
                "content": {
                    "id": f"{source_name.lower().replace(' ', '-')}-{index}",
                    "contentType": "story",
                    "title": title,
                    "description": summary,
                    "summary": summary,
                    "pubDate": _to_iso(pub_date) or pub_date,
                    "displayTime": pub_date or None,
                    "provider": {
                        "displayName": source,
                        "url": f"https://{urlparse(url).netloc}" if urlparse(url).netloc else None,
                        "sourceId": source.lower().replace(" ", "-"),
                    },
                    "canonicalUrl": {"url": url},
                    "clickThroughUrl": {"url": url},
                    "metadata": {"editorsPick": False},
                    "finance": {},
                },
            }
        )

    return articles


def _fetch_yahoo_finance_news(symbol: str) -> tuple[Optional[str], List[Dict[str, Any]]]:
    ticker = yf.Ticker(symbol)
    info = ticker.info or {}
    return info.get("longName"), ticker.news or []


def _fetch_additional_news(symbol: str) -> List[Dict[str, Any]]:
    feeds = [
        (
            f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={symbol}&region=US&lang=en-US",
            "Yahoo Finance",
            12,
        ),
        (f"https://seekingalpha.com/api/sa/combined/{symbol}.xml", "Seeking Alpha", 12),
        (
            "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114",
            "CNBC",
            30,
        ),
        ("https://feeds.marketwatch.com/marketwatch/topstories/", "MarketWatch", 30),
        ("https://www.investing.com/rss/news_25.rss", "Investing.com", 30),
    ]

    articles: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=min(len(feeds), 5)) as executor:
        futures = [
            executor.submit(_fetch_rss_articles, feed_url, source_name, limit)
            for feed_url, source_name, limit in feeds
        ]
        for future in as_completed(futures):
            try:
                articles.extend(future.result())
            except Exception as exc:
                logger.warning("Parallel RSS fetch failed: %s", exc)
    return articles


def _is_ticker_relevant(symbol: str, company_name: Optional[str], article: Dict[str, Any]) -> bool:
    content = article.get("content", {})
    text = " ".join(
        _clean_text(content.get(key))
        for key in ("title", "summary", "description")
        if content.get(key)
    ).lower()

    title = _clean_text(content.get("title")).lower()
    if symbol.lower() in title:
        return True

    if symbol.lower() in text:
        return True

    company_tokens = [token for token in _clean_text(company_name).lower().split() if len(token) > 2] if company_name else []
    title_token_hits = sum(1 for token in company_tokens[:3] if token in title)
    if title_token_hits >= 1:
        return True

    return sum(1 for token in company_tokens[:3] if token in text) >= 2


def _normalize_article_url(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    path = (parsed.path or "").rstrip("/")

    if "finance.yahoo.com" in host and path:
        return f"finance.yahoo.com{path}"

    if path:
        return f"{host}{path}"
    return f"{host}{parsed.query}".lower()


def _dedupe_articles(articles: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: set[str] = set()
    deduped: List[Dict[str, Any]] = []

    for article in articles:
        content = article.get("content", {})
        raw_url = _clean_text(
            ((content.get("clickThroughUrl") or {}).get("url"))
            or ((content.get("canonicalUrl") or {}).get("url"))
        )
        canonical_url = _clean_text(((content.get("canonicalUrl") or {}).get("url")))
        title = _clean_text(content.get("title")).lower()

        normalized_candidates = []
        if raw_url:
            normalized_candidates.append(_normalize_article_url(raw_url))
        if canonical_url:
            normalized_candidates.append(_normalize_article_url(canonical_url))
        if title:
            normalized_candidates.append(title)

        if not normalized_candidates:
            continue

        if any(candidate in seen for candidate in normalized_candidates):
            continue

        seen.update(normalized_candidates)
        deduped.append(article)

    return deduped


def _build_news_article(
    article: Dict[str, Any],
    symbol: str,
    company_name: Optional[str],
    now_utc: datetime,
) -> NewsArticle:
    try:
        article_id = article.get("id")
        content_data = article.get("content", {})

        thumbnail_data = content_data.get("thumbnail")
        thumbnail = None
        if thumbnail_data:
            resolutions = [
                NewsResolution(
                    url=res.get("url"),
                    width=res.get("width"),
                    height=res.get("height"),
                    tag=res.get("tag"),
                )
                for res in thumbnail_data.get("resolutions", []) or []
            ]
            thumbnail = NewsThumbnail(
                originalUrl=thumbnail_data.get("originalUrl"),
                originalWidth=thumbnail_data.get("originalWidth"),
                originalHeight=thumbnail_data.get("originalHeight"),
                caption=thumbnail_data.get("caption"),
                resolutions=resolutions or None,
            )

        provider_data = content_data.get("provider", {})
        provider = NewsProvider(
            displayName=provider_data.get("displayName"),
            url=provider_data.get("url"),
            sourceId=provider_data.get("sourceId"),
        )

        canonical_url_data = content_data.get("canonicalUrl", {})
        canonical_url = NewsUrl(
            url=canonical_url_data.get("url"),
            site=canonical_url_data.get("site"),
            region=canonical_url_data.get("region"),
            lang=canonical_url_data.get("lang"),
        )

        click_url_data = content_data.get("clickThroughUrl", {})
        click_url = NewsUrl(
            url=click_url_data.get("url"),
            site=click_url_data.get("site"),
            region=click_url_data.get("region"),
            lang=click_url_data.get("lang"),
        )

        metadata_data = content_data.get("metadata", {})
        metadata = NewsMetadata(editorsPick=metadata_data.get("editorsPick"))
        finance_data = content_data.get("finance", {})
        finance = NewsFinance(premiumFinance=finance_data.get("premiumFinance"))

        title = _clean_text(content_data.get("title"))
        summary = _clean_text(content_data.get("summary"))
        description = _clean_text(content_data.get("description"))
        pub_date = _to_iso(content_data.get("pubDate")) or content_data.get("pubDate")
        primary_url = click_url.url or canonical_url.url

        sentiment_label, sentiment_score = _compute_sentiment_scores(title, summary, description)
        source_score = _compute_source_score(provider.displayName)
        recency_score = _compute_recency_score(pub_date, now_utc)
        relevance_score = _compute_relevance_score(
            symbol=symbol,
            company_name=company_name,
            title=title,
            summary=summary,
            description=description,
            metadata=metadata,
            primary_url=primary_url,
        )
        ranking_score = _compute_ranking_score(
            source_score=source_score,
            relevance_score=relevance_score,
            recency_score=recency_score,
            sentiment_score=sentiment_score,
        )

        content = NewsContent(
            id=content_data.get("id"),
            contentType=(content_data.get("contentType") or "story"),
            title=title,
            description=description,
            summary=summary,
            pubDate=pub_date,
            displayTime=content_data.get("displayTime"),
            isHosted=content_data.get("isHosted"),
            bypassModal=content_data.get("bypassModal"),
            previewUrl=content_data.get("previewUrl"),
            thumbnail=thumbnail,
            provider=provider,
            canonicalUrl=canonical_url,
            clickThroughUrl=click_url,
            metadata=metadata,
            finance=finance,
            storyline=content_data.get("storyline"),
            primaryUrl=primary_url,
            sentimentLabel=sentiment_label,
            sentimentScore=sentiment_score,
            relevanceScore=relevance_score,
            recencyScore=recency_score,
            rankingScore=ranking_score,
        )

        return NewsArticle(id=article_id, content=content)
    except Exception as exc:
        logger.error("Error parsing news article: %s", exc)
        return NewsArticle()


def fetch_news(symbol: str, limit: Optional[int] = None) -> NewsResponse:
    try:
        cache_key = f"{symbol.upper()}:limit_{limit or 'all'}"
        cached_payload = get_external_data_from_cache("news", cache_key)
        if cached_payload is not None:
            try:
                return NewsResponse(**cached_payload)
            except ValidationError as exc:
                logger.warning("Invalid cached news payload for %s: %s", symbol, exc)

        company_name, yahoo_articles = _fetch_yahoo_finance_news(symbol)
        rss_articles = _fetch_additional_news(symbol)

        filtered_rss = [
            article
            for article in rss_articles
            if article.get("content", {}).get("provider", {}).get("displayName") in {"Yahoo Finance", "Seeking Alpha"}
            or _is_ticker_relevant(symbol, company_name, article)
        ]

        raw_articles = _dedupe_articles([*yahoo_articles, *filtered_rss])
        now_utc = datetime.now(timezone.utc)
        parsed_articles = [
            _build_news_article(article, symbol=symbol.upper(), company_name=company_name, now_utc=now_utc)
            for article in raw_articles
        ]

        parsed_articles = [article for article in parsed_articles if article.content and article.content.title and article.content.primaryUrl]
        parsed_articles.sort(
            key=lambda article: (
                float(article.content.rankingScore or 0.0),
                float(article.content.relevanceScore or 0.0),
                float(article.content.recencyScore or 0.0),
            ),
            reverse=True,
        )

        if limit:
            parsed_articles = parsed_articles[:limit]

        sentiment_summary = _build_sentiment_summary(parsed_articles)

        response = NewsResponse(
            symbol=symbol.upper(),
            name=company_name,
            articles=parsed_articles,
            total_count=len(parsed_articles),
            sentiment=sentiment_summary,
            news_context=_build_news_context(sentiment_summary),
        )
        cache_external_data("news", cache_key, response.model_dump(mode="json"), ttl_seconds=_NEWS_CACHE_TTL_SECONDS)
        return response
    except Exception as exc:
        logger.error("Failed to fetch news for %s: %s", symbol, exc)
        raise ValueError(f"Unable to fetch news for symbol '{symbol}': {str(exc)}")


def get_news(symbol: str, limit: Optional[int] = None) -> NewsResponse:
    if not symbol or not isinstance(symbol, str):
        raise ValueError("Symbol must be a non-empty string")

    symbol_upper = symbol.strip().upper()
    if not symbol_upper:
        raise ValueError("Symbol cannot be empty after trimming")

    if limit is not None and limit < 1:
        raise ValueError("Limit must be at least 1")

    return fetch_news(symbol_upper, limit)
