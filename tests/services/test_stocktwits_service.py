from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.models.schemas import SocialSentimentDetailsResponse
from app.services import stocktwits_service


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload


def test_get_stocktwits_messages_ranks_messages_and_merges_crowd_signal(monkeypatch):
    now = datetime.now(timezone.utc)
    payload = {
        "messages": [
            {
                "id": 1001,
                "created_at": (now - timedelta(hours=1)).isoformat(),
                "body": "$AAPL bullish breakout with strong volume",
                "likes": {"total": 44},
                "entities": {"sentiment": {"basic": "Bullish"}},
                "user": {"username": "alice"},
            },
            {
                "id": 1002,
                "created_at": (now - timedelta(hours=12)).isoformat(),
                "body": "$MSFT $NVDA $AAPL to the moon",
                "likes": {"total": 3},
                "entities": {"sentiment": {"basic": None}},
                "user": {"username": "bob"},
            },
            {
                "id": 1003,
                "created_at": (now - timedelta(hours=3)).isoformat(),
                "body": "$AAPL bearish after weak guidance",
                "likes": {"total": 18},
                "entities": {"sentiment": {"basic": "Bearish"}},
                "user": {"username": "carol"},
            },
        ]
    }

    monkeypatch.setattr(
        stocktwits_service.requests,
        "get",
        lambda *args, **kwargs: _FakeResponse(200, payload),
    )
    monkeypatch.setattr(
        stocktwits_service,
        "get_social_platform_ticker",
        lambda symbol: SocialSentimentDetailsResponse(
            ticker=symbol,
            sentiment="positive",
            sentiment_score=0.42,
            mentions=120,
            subreddits=["wallstreetbets", "stocks"],
            source_breakdown=[{"source": "ApeWisdom:wallstreetbets"}],
        ),
    )

    response = stocktwits_service.get_stocktwits_messages("AAPL", limit=2)

    assert response.symbol == "AAPL"
    assert response.total_count == 2
    assert [message.id for message in response.messages] == [1001, 1003]
    assert response.messages[0].url == "https://stocktwits.com/alice/message/1001"
    assert response.messages[0].ranking_score >= response.messages[1].ranking_score
    assert response.messages[0].quality_score > response.messages[1].quality_score
    assert response.sentiment["message_count"] == 2
    assert response.source_breakdown[1]["source"] == "ApeWisdom"


def test_compute_relevance_score_rewards_cashtag_mentions():
    with_cashtag = stocktwits_service._compute_relevance_score("AAPL", "$AAPL still looks strong")
    plain = stocktwits_service._compute_relevance_score("AAPL", "AAPL still looks strong")

    assert with_cashtag > plain


def test_compute_quality_score_penalizes_low_information_and_promo_posts():
    low_info = stocktwits_service._compute_quality_score("ACN", "$ACN --")
    promo = stocktwits_service._compute_quality_score(
        "ACN",
        "$ACN Current Stock Price: $177.82 ROI: 75% https://dailypickai.com/freealerts",
    )
    thesis = stocktwits_service._compute_quality_score(
        "ACN",
        "$ACN bullish breakout because revenue growth and AI demand keep improving.",
    )

    assert thesis > low_info
    assert thesis > promo


def test_compute_quality_score_penalizes_multi_ticker_noise():
    focused = stocktwits_service._compute_quality_score(
        "TSLA",
        "$TSLA Could consolidate before another push because volume remains strong.",
    )
    noisy = stocktwits_service._compute_quality_score(
        "TSLA",
        "$SPY $TSLA $AMD $AMZN all ripping today",
    )

    assert focused > noisy
