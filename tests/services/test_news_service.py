from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services import news_service


def _article(
    article_id: str,
    title: str,
    summary: str,
    hours_ago: int,
    *,
    editors_pick: bool = False,
    url: str | None = "https://example.com/article",
) -> dict:
    published_at = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()
    return {
        "id": article_id,
        "content": {
            "id": article_id,
            "contentType": "STORY",
            "title": title,
            "summary": summary,
            "description": summary,
            "pubDate": published_at,
            "provider": {
                "displayName": "Yahoo Finance",
                "url": "https://finance.yahoo.com",
                "sourceId": "yahoo-finance",
            },
            "canonicalUrl": {"url": url},
            "clickThroughUrl": {"url": url},
            "metadata": {"editorsPick": editors_pick},
            "finance": {},
        },
    }


def test_fetch_news_ranks_and_aggregates_sentiment(monkeypatch):
    monkeypatch.setattr(
        news_service,
        "_fetch_yahoo_finance_news",
        lambda symbol: (
            "Apple Inc.",
            [
                _article(
                    "weak-old",
                    "Apple stock drops after weak outlook",
                    "AAPL misses expectations and faces lawsuit risk.",
                    hours_ago=72,
                    url="https://example.com/weak-old",
                ),
                _article(
                    "strong-fresh",
                    "Apple surges after strong profit beat",
                    "AAPL gains as bullish analysts highlight growth and strong demand.",
                    hours_ago=2,
                    editors_pick=True,
                    url="https://example.com/strong-fresh",
                ),
            ],
        ),
    )
    monkeypatch.setattr(
        news_service,
        "_fetch_additional_news",
        lambda symbol: [
            _article(
                "neutral",
                "Apple unveils product event date",
                "AAPL confirmed its next product event schedule.",
                hours_ago=10,
                url="https://example.com/neutral",
            )
        ],
    )

    response = news_service.fetch_news("AAPL", limit=2)

    assert response.symbol == "AAPL"
    assert response.name == "Apple Inc."
    assert response.total_count == 2
    assert [article.id for article in response.articles] == ["strong-fresh", "neutral"]

    top_article = response.articles[0].content
    assert top_article is not None
    assert top_article.sentimentLabel == "positive"
    assert top_article.sentimentScore > 0
    assert top_article.rankingScore >= response.articles[1].content.rankingScore
    assert top_article.primaryUrl == "https://example.com/strong-fresh"

    assert response.sentiment.article_count == 2
    assert response.sentiment.positive_count == 1
    assert response.sentiment.negative_count == 0
    assert response.sentiment.label in {"positive", "neutral"}
    assert response.news_context.signal == response.sentiment.label
    assert response.news_context.score == response.sentiment.score


def test_compute_sentiment_scores_handles_negative_headline():
    label, score = news_service._compute_sentiment_scores(
        "Apple stock drops after weak outlook",
        "AAPL misses expectations and faces lawsuit risk.",
        "",
    )

    assert label == "negative"
    assert score < 0


def test_compute_sentiment_scores_handles_negative_phrases():
    label, score = news_service._compute_sentiment_scores(
        "Accenture slid on concerns over slowing growth momentum",
        "The upcoming event may be bad news for the stock.",
        "",
    )

    assert label == "negative"
    assert score < 0


def test_dedupe_articles_prefers_unique_urls():
    articles = [
        _article("1", "Apple jumps", "AAPL rises", 1, url="https://example.com/a"),
        _article("2", "Apple jumps", "AAPL rises", 2, url="https://example.com/a"),
        _article("3", "Apple expands", "AAPL growth", 3, url="https://example.com/b"),
    ]

    deduped = news_service._dedupe_articles(articles)

    assert [article["id"] for article in deduped] == ["1", "3"]


def test_dedupe_articles_collapses_yahoo_hosted_duplicates():
    articles = [
        _article(
            "rss",
            "Apple jumps",
            "AAPL rises",
            1,
            url="https://finance.yahoo.com/markets/stocks/articles/apple-jumps-123.html?.tsrc=rss",
        ),
        _article(
            "hosted",
            "Apple jumps",
            "AAPL rises",
            1,
            url="https://finance.yahoo.com/markets/stocks/articles/apple-jumps-123.html",
        ),
    ]

    deduped = news_service._dedupe_articles(articles)

    assert [article["id"] for article in deduped] == ["rss"]
