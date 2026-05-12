import logging
from typing import Dict, Any, Optional, List

import yfinance as yf

from app.models.schemas import (
    NewsResponse,
    NewsArticle,
    NewsContent,
    NewsProvider,
    NewsUrl,
    NewsThumbnail,
    NewsResolution,
    NewsMetadata,
    NewsFinance,
)

logger = logging.getLogger(__name__)


def _parse_news_article(article: Dict[str, Any]) -> NewsArticle:
    """Parse a raw news article dict into NewsArticle model."""
    try:
        article_id = article.get("id")
        content_data = article.get("content", {})

        # Parse thumbnail
        thumbnail_data = content_data.get("thumbnail")
        thumbnail = None
        if thumbnail_data:
            resolutions = []
            if thumbnail_data.get("resolutions"):
                for res in thumbnail_data.get("resolutions", []):
                    resolutions.append(
                        NewsResolution(
                            url=res.get("url"),
                            width=res.get("width"),
                            height=res.get("height"),
                            tag=res.get("tag"),
                        )
                    )
            thumbnail = NewsThumbnail(
                originalUrl=thumbnail_data.get("originalUrl"),
                originalWidth=thumbnail_data.get("originalWidth"),
                originalHeight=thumbnail_data.get("originalHeight"),
                caption=thumbnail_data.get("caption"),
                resolutions=resolutions if resolutions else None,
            )

        # Parse provider
        provider_data = content_data.get("provider", {})
        provider = NewsProvider(
            displayName=provider_data.get("displayName"),
            url=provider_data.get("url"),
            sourceId=provider_data.get("sourceId"),
        )

        # Parse URLs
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

        # Parse metadata
        metadata_data = content_data.get("metadata", {})
        metadata = NewsMetadata(editorsPick=metadata_data.get("editorsPick"))

        # Parse finance
        finance_data = content_data.get("finance", {})
        finance = NewsFinance(premiumFinance=finance_data.get("premiumFinance"))

        # Create content
        content = NewsContent(
            id=content_data.get("id"),
            contentType=content_data.get("contentType"),
            title=content_data.get("title"),
            description=content_data.get("description"),
            summary=content_data.get("summary"),
            pubDate=content_data.get("pubDate"),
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
        )

        return NewsArticle(id=article_id, content=content)

    except Exception as exc:
        logger.error(f"Error parsing news article: {exc}")
        return NewsArticle()


def fetch_news(symbol: str, limit: Optional[int] = None) -> NewsResponse:
    """Fetch news articles for a given ticker symbol."""
    try:
        ticker = yf.Ticker(symbol)
        info = ticker.info or {}

        # Fetch news from yfinance
        news_list = ticker.news or []

        # Parse articles
        articles = []
        for article in news_list:
            parsed_article = _parse_news_article(article)
            articles.append(parsed_article)

        # Apply limit if specified
        if limit:
            articles = articles[:limit]

        return NewsResponse(
            symbol=symbol.upper(),
            name=info.get("longName"),
            articles=articles,
            total_count=len(articles),
        )

    except Exception as exc:
        logger.error(f"Failed to fetch news for {symbol}: {exc}")
        raise ValueError(f"Unable to fetch news for symbol '{symbol}': {str(exc)}")


def get_news(symbol: str, limit: Optional[int] = None) -> NewsResponse:
    """Get news articles for a stock symbol with validation."""
    if not symbol or not isinstance(symbol, str):
        raise ValueError("Symbol must be a non-empty string")

    symbol_upper = symbol.strip().upper()
    if not symbol_upper:
        raise ValueError("Symbol cannot be empty after trimming")

    if limit is not None and limit < 1:
        raise ValueError("Limit must be at least 1")

    return fetch_news(symbol_upper, limit)

