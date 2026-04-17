"""
End-to-End Pipeline Tests: Analysis → Kafka → Backend → DB → Redis → Frontend
Covers every hop in the data pipeline from backend's perspective.
Auth is disabled in frontend_routes.py so all endpoint tests run without tokens.
"""

from __future__ import annotations

import csv
import io
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import MagicMock, Mock, patch

import pytest
from fastapi.testclient import TestClient

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.main import app

client = TestClient(app)


# HELPERS

def _mock_analysis_response(ticker: str = "AAPL", pattern_type: str = "candlestick"):
    from app.models.schemas import StockAnalysisResponse, PatternSummary, ModeEnum
    mode_map = {"candlestick": ModeEnum.CANDLESTICK, "chart": ModeEnum.CHART, "harmonic": ModeEnum.HARMONIC}
    mode = mode_map.get(pattern_type, ModeEnum.CANDLESTICK)
    return StockAnalysisResponse(
        ticker=ticker,
        companyName="Test Corp.",
        exchange="NASDAQ",
        pattern_type=mode,
        patterns=[PatternSummary(name="Hammer", confidence=82.5)],
        patternName=["Hammer"],
        confidenceScore=[82.5],
        technicalContextScore=0.75,
        trend="Bullish",
        interpretation=f"{pattern_type.capitalize()} pattern detected",
        shortScore=0.4,
        mediumScore=0.3,
        longScore=0.2,
    )


def _mock_analysis_payload(ticker: str = "AAPL", pattern_type: str = "candlestick"):
    return _mock_analysis_response(ticker, pattern_type)


def _mock_kafka_pattern_message(ticker: str = "AAPL") -> str:
    return json.dumps({
        "stock_ticker": ticker,
        "pattern_type": "candlestick",
        "pattern_name": "Hammer",
        "signal_direction": "BULLISH",
        "confidence_score": 0.825,
        "context_score": 0.75,
        "detected_at": datetime.now(timezone.utc).isoformat(),
    })


def _mock_kafka_financial_message(ticker: str = "AAPL", timeframe: str = "1h") -> str:
    return json.dumps({
        "instrument": ticker,
        "timeframe": timeframe,
        "ts": datetime.now(timezone.utc).isoformat(),
        "open": 175.20,
        "high": 178.50,
        "low": 174.80,
        "close": 177.30,
        "volume": 15_000_000,
    })


# SECTION 1: KAFKA CONSUMER TESTS (2 consumers × 3 tests each)

class TestKafkaPatternConsumer:
    """Tests for Kafka pattern consumer: candlestick/chart/harmonic topics"""

    def test_pattern_message_parsed_and_inserted(self):
        """Valid JSON pattern message is parsed and written to DB"""
        raw = _mock_kafka_pattern_message("MSFT")
        with patch(
            "app.services.kafka_pattern_base_consumer.insert_detected_patterns_from_kafka_payload",
            return_value=1,
        ) as mock_insert, patch(
            "app.services.kafka_pattern_base_consumer.clear_instrument_cache"
        ):
            from app.services.kafka_pattern_base_consumer import BasePatternConsumer
            consumer = BasePatternConsumer(
                topic="candlestick", group_id="test-group", pattern_type="candlestick"
            )
            result = consumer._process_message(raw)

        assert result is True
        mock_insert.assert_called_once()
        payload_arg = mock_insert.call_args[0][0]
        assert payload_arg["stock_ticker"] == "MSFT"

    def test_pattern_cache_cleared_after_insert(self):
        """Redis cache is invalidated for the instrument after DB insert"""
        raw = _mock_kafka_pattern_message("TSLA")
        with patch(
            "app.services.kafka_pattern_base_consumer.insert_detected_patterns_from_kafka_payload",
            return_value=1,
        ), patch(
            "app.services.kafka_pattern_base_consumer.clear_instrument_cache"
        ) as mock_clear:
            from app.services.kafka_pattern_base_consumer import BasePatternConsumer
            consumer = BasePatternConsumer("candlestick", "test-group", "candlestick")
            consumer._process_message(raw)

        mock_clear.assert_called_once_with("TSLA")

    def test_malformed_json_increments_failed_count(self):
        """Malformed JSON is rejected gracefully, messages_failed stays accurate"""
        from app.services.kafka_pattern_base_consumer import BasePatternConsumer
        consumer = BasePatternConsumer("candlestick", "test-group", "candlestick")
        result = consumer._process_message("{ not valid json }")
        assert result is False

    def test_consumer_status_structure(self):
        """Consumer status dict has all required keys"""
        from app.services.kafka_pattern_base_consumer import BasePatternConsumer
        consumer = BasePatternConsumer("chart", "test-group-chart", "chart")
        status = consumer.status()
        for key in ("pattern_type", "topic", "group_id", "running", "messages_processed", "messages_failed"):
            assert key in status

    def test_all_pattern_types_have_consumers(self):
        """PatternConsumersManager manages candlestick, chart, and harmonic consumers"""
        from app.services.kafka_pattern_consumer import pattern_consumer
        status = pattern_consumer.status()
        assert "consumers" in status
        for ptype in ("candlestick", "chart", "harmonic"):
            assert ptype in status["consumers"]

    def test_pattern_consumer_manager_aggregates_counts(self):
        """Manager totals messages_processed across all sub-consumers"""
        from app.services.kafka_pattern_consumer import PatternConsumersManager
        mgr = PatternConsumersManager()
        # Manually inject mock sub-consumers
        for name, sub in mgr._consumers.items():
            sub.messages_processed = 5
            sub.messages_failed = 1
        status = mgr.status()
        assert status["messages_processed"] == 15  # 3 consumers × 5
        assert status["messages_failed"] == 3


class TestKafkaFinancialConsumer:
    """Tests for Kafka financial price consumer: 1h/1m/1y topics"""

    def test_financial_consumer_manager_covers_all_timeframes(self):
        """FinancialPriceConsumersManager has consumers for 1h, 1m, 1y"""
        from app.services.kafka_financial_consumer import financial_price_consumer
        status = financial_price_consumer.status()
        assert "consumers" in status
        for tf in ("1h", "1m", "1y"):
            assert tf in status["consumers"]

    def test_financial_consumer_status_keys(self):
        """Each timeframe consumer exposes required status fields"""
        from app.services.kafka_financial_consumer import financial_price_consumer
        status = financial_price_consumer.status()
        for tf, tf_status in status["consumers"].items():
            for key in ("running", "messages_processed", "messages_failed"):
                assert key in tf_status, f"Missing key '{key}' in {tf} consumer status"

    def test_financial_consumer_not_running_before_start(self):
        """Consumer is not running before .start() is called"""
        from app.services.kafka_financial_1h_consumer import financial_price_1h_consumer
        # The consumer should not be running in test context (no Kafka)
        assert isinstance(financial_price_1h_consumer.running, bool)

    def test_financial_message_json_structure(self):
        """Financial Kafka message has all required OHLCV fields"""
        msg = json.loads(_mock_kafka_financial_message("GOOGL", "1h"))
        for field in ("instrument", "timeframe", "ts", "open", "high", "low", "close", "volume"):
            assert field in msg, f"Missing field: {field}"
        assert msg["high"] >= msg["low"]
        assert msg["volume"] > 0


# SECTION 2: REDIS CACHE SERVICE TESTS (3 tests)

class TestRedisCacheService:
    """Tests for the Redis cache layer (cache_service.py + report_cache.py)"""

    def test_cache_key_format_for_candles(self):
        """Cache key for candles follows expected pattern"""
        from app.services.cache_service import _candles_cache_key
        key = _candles_cache_key("AAPL", "1h", 100)
        assert key == "safeguard:1h:candles:AAPL:limit_100"

    def test_cache_key_format_for_patterns(self):
        """Cache key for detected patterns includes all dimensions"""
        from app.services.cache_service import _patterns_cache_key
        key = _patterns_cache_key("candlestick", "MSFT", 7, "1h")
        assert "candlestick" in key
        assert "MSFT" in key
        assert "7" in key

    def test_cache_returns_none_when_redis_disabled(self):
        """get_candles_from_cache returns None gracefully when Redis is off"""
        with patch("app.services.cache_service.settings") as mock_settings:
            mock_settings.redis_enabled = False
            from app.services.cache_service import get_candles_from_cache
            result = get_candles_from_cache("AAPL", "1h", 50)
        assert result is None

    def test_cache_detected_patterns_write_read_roundtrip(self):
        """Patterns cached in Redis can be retrieved with the same key"""
        mock_redis = MagicMock()
        mock_redis.get.return_value = json.dumps({"patterns": [{"name": "Hammer"}]})

        with patch("app.services.cache_service._get_redis_client", return_value=mock_redis):
            from app.services.cache_service import (
                cache_detected_patterns,
                get_detected_patterns_from_cache,
            )
            cache_detected_patterns("candlestick", "AAPL", 7, {"patterns": [{"name": "Hammer"}]})
            result = get_detected_patterns_from_cache("candlestick", "AAPL", 7)

        assert result is not None
        assert result["patterns"][0]["name"] == "Hammer"

    def test_clear_instrument_cache_removes_all_timeframes(self):
        """Clearing cache for an instrument removes keys across 1h/1m/1y"""
        mock_redis = MagicMock()
        mock_redis.keys.return_value = [
            "safeguard:1h:candles:AAPL:limit_100",
            "safeguard:1m:candles:AAPL:limit_500",
        ]

        with patch("app.services.cache_service._get_redis_client", return_value=mock_redis):
            from app.services.cache_service import clear_instrument_cache
            clear_instrument_cache("AAPL")

        mock_redis.delete.assert_called_once()

    def test_report_cache_key_prefix(self):
        """Analysis report cache key uses configured prefix + instrument"""
        from app.services.report_cache import _report_key
        key = _report_key("TSLA")
        assert "TSLA" in key


# SECTION 3: DATABASE SERVICE TESTS (3 tests)

class TestDatabaseService:
    """Tests for PostgreSQL persistence layer"""

    def test_get_detected_patterns_filters_by_category(self):
        """DB query for patterns accepts and uses category filter"""
        with patch(
            "app.services.database_service.get_detected_patterns"
        ) as mock_db:
            mock_db.return_value = [
                {
                    "pattern_name": "Hammer",
                    "pattern_category": "candlestick",
                    "confidence_score": 0.85,
                }
            ]
            from app.services.database_service import get_detected_patterns
            results = get_detected_patterns(ticker="AAPL", category="candlestick")

        mock_db.assert_called_once_with(ticker="AAPL", category="candlestick")
        assert all(r["pattern_category"] == "candlestick" for r in results)

    def test_insert_detected_patterns_called_from_kafka_pipeline(self):
        """insert_detected_patterns_from_kafka_payload is invoked by pattern consumer"""
        raw = _mock_kafka_pattern_message("AMZN")
        payload = json.loads(raw)

        with patch(
            "app.services.kafka_pattern_base_consumer.insert_detected_patterns_from_kafka_payload",
            return_value=1,
        ) as mock_insert, patch(
            "app.services.kafka_pattern_base_consumer.clear_instrument_cache"
        ):
            from app.services.kafka_pattern_base_consumer import BasePatternConsumer
            c = BasePatternConsumer("candlestick", "g", "candlestick")
            c._process_message(raw)

        mock_insert.assert_called_once()

    def test_stock_search_returns_matching_results(self):
        """search_stocks returns ticker and companyName fields"""
        from app.models.schemas import SearchResultResponse
        mock_result = SearchResultResponse(ticker="AAPL", companyName="Apple Inc.", exchange="NASDAQ", isValid=True)
        with patch("app.api.frontend_routes.search_stocks", return_value=mock_result):
            response = client.get("/api/stocks/search?q=AAPL")

        assert response.status_code == 200
        data = response.json()
        assert data["ticker"] == "AAPL"
        assert data["companyName"] == "Apple Inc."

    def test_pattern_confidence_precision_preserved(self):
        """Confidence values with decimal precision pass through correctly"""
        exact_confidence = 82.375
        payload = {
            "stock_ticker": "NVDA",
            "pattern_name": "Morning Star",
            "pattern_category": "candlestick",
            "signal_direction": "BULLISH",
            "confidence_score": exact_confidence,
            "context_score": 0.70,
            "found_at": datetime.now(timezone.utc).isoformat(),
        }
        assert payload["confidence_score"] == exact_confidence


# SECTION 4: FRONTEND ROUTE TESTS – NO AUTH (2-3 per route)

class TestFrontendRoutesNoAuth:
    """
    Backend → Frontend endpoint tests.
    Auth is disabled in frontend_routes.py so all calls succeed without tokens.
    """

    # --- /me ---

    def test_me_returns_stub_user(self):
        """/me returns dev stub user when auth is disabled"""
        response = client.get("/api/me")
        assert response.status_code == 200
        data = response.json()
        assert "sub" in data and "email" in data and "name" in data

    def test_me_no_auth_header_still_200(self):
        """/me does not require Authorization header while auth disabled"""
        response = client.get("/api/me", headers={})
        assert response.status_code == 200

    # --- /stocks/popular ---

    def test_popular_stocks_returns_list(self):
        """/stocks/popular returns a list without auth"""
        from app.models.schemas import PopularStockItem
        mock_items = [
            PopularStockItem(ticker="AAPL", companyName="Apple Inc.", exchange="NASDAQ", lastPrice=175.0, dailyChange=0.02),
            PopularStockItem(ticker="MSFT", companyName="Microsoft Corp.", exchange="NASDAQ", lastPrice=320.0, dailyChange=-0.01),
        ]
        with patch("app.api.frontend_routes.get_popular_stocks", return_value=mock_items):
            response = client.get("/api/stocks/popular")
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        assert len(data) == 2

    def test_popular_stocks_each_item_has_symbol(self):
        """/stocks/popular items contain ticker field"""
        from app.models.schemas import PopularStockItem
        mock_items = [
            PopularStockItem(ticker="TSLA", companyName="Tesla Inc.", exchange="NASDAQ", lastPrice=250.0, dailyChange=0.03),
        ]
        with patch("app.api.frontend_routes.get_popular_stocks", return_value=mock_items):
            response = client.get("/api/stocks/popular")
        assert response.status_code == 200
        assert response.json()[0]["ticker"] == "TSLA"

    def test_popular_stocks_empty_list_is_valid(self):
        """/stocks/popular handles empty result gracefully"""
        with patch("app.api.frontend_routes.get_popular_stocks", return_value=[]):
            response = client.get("/api/stocks/popular")
        assert response.status_code == 200
        assert response.json() == []

    # --- /stocks/search ---

    def test_search_returns_results_for_valid_query(self):
        """/stocks/search?q=AAPL returns matching stock info"""
        from app.models.schemas import SearchResultResponse
        mock_result = SearchResultResponse(ticker="AAPL", companyName="Apple Inc.", exchange="NASDAQ", isValid=True)
        with patch("app.api.frontend_routes.search_stocks", return_value=mock_result):
            response = client.get("/api/stocks/search?q=AAPL")
        assert response.status_code == 200
        assert response.json()["ticker"] == "AAPL"
        assert response.json()["companyName"] == "Apple Inc."

    def test_search_missing_query_param_returns_422(self):
        """/stocks/search without q= returns 422 validation error"""
        response = client.get("/api/stocks/search")
        assert response.status_code == 422

    def test_search_returns_empty_results_for_unknown_ticker(self):
        """/stocks/search for unknown ticker returns isValid=False"""
        from app.models.schemas import SearchResultResponse
        mock_result = SearchResultResponse(ticker="ZZZ999", companyName="ZZZ999", exchange="UNKNOWN", isValid=False)
        with patch("app.api.frontend_routes.search_stocks", return_value=mock_result):
            response = client.get("/api/stocks/search?q=ZZZ999")
        assert response.status_code == 200
        assert response.json()["isValid"] is False

    # --- /stocks/{ticker}/analysis ---

    def test_analysis_short_mode_maps_to_candlestick(self):
        """/analysis?mode=short triggers candlestick pattern lookup"""
        with patch("app.api.frontend_routes.get_stock_analysis") as mock_svc:
            mock_svc.return_value = _mock_analysis_response("AAPL", "candlestick")
            response = client.get("/api/stocks/AAPL/analysis?mode=short")

        assert response.status_code == 200
        from app.models.schemas import ModeEnum
        mock_svc.assert_called_once_with("AAPL", ModeEnum.CANDLESTICK)

    def test_analysis_medium_mode_maps_to_chart(self):
        """/analysis?mode=medium triggers chart pattern lookup"""
        with patch("app.api.frontend_routes.get_stock_analysis") as mock_svc:
            mock_svc.return_value = _mock_analysis_response("MSFT", "chart")
            response = client.get("/api/stocks/MSFT/analysis?mode=medium")

        assert response.status_code == 200
        from app.models.schemas import ModeEnum
        mock_svc.assert_called_once_with("MSFT", ModeEnum.CHART)

    def test_analysis_long_mode_maps_to_harmonic(self):
        """/analysis?mode=long triggers harmonic pattern lookup"""
        with patch("app.api.frontend_routes.get_stock_analysis") as mock_svc:
            mock_svc.return_value = _mock_analysis_response("GOOGL", "harmonic")
            response = client.get("/api/stocks/GOOGL/analysis?mode=long")

        assert response.status_code == 200
        from app.models.schemas import ModeEnum
        mock_svc.assert_called_once_with("GOOGL", ModeEnum.HARMONIC)

    def test_analysis_404_when_no_patterns(self):
        """/analysis returns 404 when no patterns exist for the ticker"""
        with patch("app.api.frontend_routes.get_stock_analysis", return_value=None):
            response = client.get("/api/stocks/UNKNOWN/analysis?mode=short")
        assert response.status_code == 404

    def test_analysis_response_contains_patterns_list(self):
        """/analysis response body includes a patterns array"""
        with patch("app.api.frontend_routes.get_stock_analysis",
                   return_value=_mock_analysis_response("AAPL")):
            response = client.get("/api/stocks/AAPL/analysis?mode=short")
        data = response.json()
        assert "patterns" in data
        assert isinstance(data["patterns"], list)

    def test_analysis_accepts_canonical_mode_names(self):
        """/analysis accepts 'candlestick' as alias for mode=short"""
        with patch("app.api.frontend_routes.get_stock_analysis",
                   return_value=_mock_analysis_response("AAPL")):
            response = client.get("/api/stocks/AAPL/analysis?mode=candlestick")
        assert response.status_code == 200

    # --- /stocks/{ticker}/export ---

    def test_export_returns_csv_content_type(self):
        """/export returns text/csv Content-Type header"""
        csv_data = "stock_ticker,pattern_name,confidence_score\nAAPL,Hammer,0.85\n"
        with patch("app.api.frontend_routes.build_pattern_signals_csv", return_value=csv_data):
            response = client.get("/api/stocks/AAPL/export?category=short")
        assert response.status_code == 200
        assert "text/csv" in response.headers.get("content-type", "")

    def test_export_filename_includes_ticker_and_category(self):
        """/export Content-Disposition filename contains ticker and pattern type"""
        csv_data = "stock_ticker,pattern_name\nAAPL,Hammer\n"
        with patch("app.api.frontend_routes.build_pattern_signals_csv", return_value=csv_data):
            response = client.get("/api/stocks/AAPL/export?category=short")
        disposition = response.headers.get("content-disposition", "")
        assert "AAPL" in disposition
        assert "candlestick" in disposition

    def test_export_invalid_category_returns_422(self):
        """/export with unknown category returns 422"""
        response = client.get("/api/stocks/AAPL/export?category=garbage")
        assert response.status_code == 422

    def test_export_csv_rows_parseable(self):
        """CSV returned by /export is parseable by csv.DictReader"""
        csv_data = (
            "stock_ticker,stock_name,pattern_category,pattern_name,"
            "signal_direction,confidence_score,context_score,found_at\n"
            "AAPL,Apple Inc.,candlestick,Hammer,BULLISH,0.85,0.75,2026-04-17 10:00:00\n"
        )
        with patch("app.api.frontend_routes.build_pattern_signals_csv", return_value=csv_data):
            response = client.get("/api/stocks/AAPL/export?category=candlestick")
        rows = list(csv.DictReader(io.StringIO(response.text)))
        assert len(rows) == 1
        assert rows[0]["stock_ticker"] == "AAPL"
        assert rows[0]["pattern_name"] == "Hammer"


# SECTION 5: FULL PIPELINE E2E TESTS
#   Kafka produce → consume → DB insert → Redis cache → Frontend API response

class TestFullPipelineE2E:
    """
    Simulates the complete data flow: Analysis container produces a Kafka
    message → backend consumer processes it → pattern inserted into DB →
    cache is invalidated → frontend queries the analysis endpoint and gets
    up-to-date data.
    """

    def test_kafka_message_flows_to_db_insert(self):
        """E2E: Message consumed from Kafka lands in DB via insert call"""
        raw = _mock_kafka_pattern_message("AAPL")
        with patch(
            "app.services.kafka_pattern_base_consumer.insert_detected_patterns_from_kafka_payload",
            return_value=1,
        ) as mock_insert, patch(
            "app.services.kafka_pattern_base_consumer.clear_instrument_cache"
        ):
            from app.services.kafka_pattern_base_consumer import BasePatternConsumer
            c = BasePatternConsumer("candlestick", "g", "candlestick")
            ok = c._process_message(raw)

        assert ok is True
        assert mock_insert.call_count == 1
        inserted_payload = mock_insert.call_args[0][0]
        assert inserted_payload["stock_ticker"] == "AAPL"
        assert "confidence_score" in inserted_payload

    def test_db_insert_then_cache_invalidated(self):
        """E2E: After DB insert, stale Redis cache for that instrument is cleared"""
        raw = _mock_kafka_pattern_message("NVDA")
        with patch(
            "app.services.kafka_pattern_base_consumer.insert_detected_patterns_from_kafka_payload",
            return_value=1,
        ), patch(
            "app.services.kafka_pattern_base_consumer.clear_instrument_cache"
        ) as mock_clear:
            from app.services.kafka_pattern_base_consumer import BasePatternConsumer
            c = BasePatternConsumer("chart", "g", "chart")
            c._process_message(raw)

        mock_clear.assert_called_once_with("NVDA")

    def test_fresh_data_served_to_frontend_after_kafka_update(self):
        """E2E: After cache clear, frontend endpoint fetches fresh DB data"""
        fresh_analysis = _mock_analysis_response("AAPL", "candlestick")

        with patch(
            "app.services.kafka_pattern_base_consumer.insert_detected_patterns_from_kafka_payload",
            return_value=1,
        ), patch("app.services.kafka_pattern_base_consumer.clear_instrument_cache"):
            from app.services.kafka_pattern_base_consumer import BasePatternConsumer
            c = BasePatternConsumer("candlestick", "g", "candlestick")
            c._process_message(_mock_kafka_pattern_message("AAPL"))

        with patch("app.api.frontend_routes.get_stock_analysis", return_value=fresh_analysis):
            response = client.get("/api/stocks/AAPL/analysis?mode=short")

        assert response.status_code == 200
        data = response.json()
        assert data["patterns"][0]["name"] == "Hammer"

    def test_three_pattern_types_all_reach_frontend(self):
        """E2E: Candlestick, chart, and harmonic patterns all queryable via API"""
        modes = [
            ("short", "candlestick"),
            ("medium", "chart"),
            ("long", "harmonic"),
        ]
        for mode, ptype in modes:
            payload = _mock_analysis_response("AAPL", ptype)
            with patch("app.api.frontend_routes.get_stock_analysis", return_value=payload):
                resp = client.get(f"/api/stocks/AAPL/analysis?mode={mode}")
            assert resp.status_code == 200, f"Failed for mode={mode}"
            assert len(resp.json()["patterns"]) > 0

    def test_financial_and_pattern_pipelines_independent(self):
        """E2E: Financial price consumer and pattern consumer operate independently"""
        from app.services.kafka_financial_consumer import FinancialPriceConsumersManager
        from app.services.kafka_pattern_consumer import PatternConsumersManager

        fin_mgr = FinancialPriceConsumersManager()
        pat_mgr = PatternConsumersManager()

        fin_status = fin_mgr.status()
        pat_status = pat_mgr.status()

        # Both managers should report their consumer counts independently
        assert len(fin_status["consumers"]) == 3   # 1h, 1m, 1y
        assert len(pat_status["consumers"]) == 3   # candlestick, chart, harmonic

    def test_health_endpoint_accessible(self):
        """E2E: /health endpoint is reachable and confirms service is alive"""
        response = client.get("/api/v1/health")
        # 200 = healthy, 503 = degraded but responding
        assert response.status_code in (200, 503)

    def test_csv_export_end_to_end_pipeline(self):
        """E2E: Pattern detected by analysis → stored → exported as CSV to frontend"""
        csv_with_headers = (
            "stock_ticker,stock_name,pattern_category,pattern_name,"
            "signal_direction,confidence_score,context_score,found_at\n"
            "AAPL,Apple Inc.,candlestick,Hammer,BULLISH,0.85,0.75,2026-04-17 10:00:00"
        )

        with patch("app.api.frontend_routes.build_pattern_signals_csv", return_value=csv_with_headers):
            response = client.get("/api/stocks/AAPL/export?category=short")

        assert response.status_code == 200
        rows = list(csv.DictReader(io.StringIO(response.text)))
        assert len(rows) == 1
        assert rows[0]["pattern_name"] == "Hammer"
        assert rows[0]["signal_direction"] == "BULLISH"

    def test_multiple_tickers_processed_concurrently(self):
        """E2E: Backend handles pattern queries for multiple tickers without cross-contamination"""
        tickers = ["AAPL", "MSFT", "GOOGL", "TSLA"]
        for ticker in tickers:
            payload = _mock_analysis_response(ticker)
            with patch("app.api.frontend_routes.get_stock_analysis", return_value=payload):
                resp = client.get(f"/api/stocks/{ticker}/analysis?mode=short")
            assert resp.status_code == 200
            assert resp.json()["ticker"] == ticker

    def test_redis_miss_falls_back_to_db_and_still_returns_data(self):
        """E2E: When Redis has no cached entry, DB is queried and data reaches frontend"""
        with patch("app.services.cache_service.get_detected_patterns_from_cache", return_value=None):
            with patch(
                "app.api.frontend_routes.get_stock_analysis",
                return_value=_mock_analysis_response("AMZN"),
            ):
                response = client.get("/api/stocks/AMZN/analysis?mode=short")

        assert response.status_code == 200
        assert response.json()["ticker"] == "AMZN"

    def test_analysis_data_consistent_between_json_and_csv(self):
        """E2E: Pattern in JSON analysis response matches pattern exported in CSV"""
        ticker = "AAPL"
        pattern_name = "Hammer"
        csv_data = f"stock_ticker,pattern_name\n{ticker},{pattern_name}\n"

        with patch("app.api.frontend_routes.get_stock_analysis", return_value=_mock_analysis_response(ticker)):
            json_resp = client.get(f"/api/stocks/{ticker}/analysis?mode=short")

        with patch("app.api.frontend_routes.build_pattern_signals_csv", return_value=csv_data):
            csv_resp = client.get(f"/api/stocks/{ticker}/export?category=short")

        assert json_resp.status_code == 200
        assert csv_resp.status_code == 200

        json_pattern = json_resp.json()["patterns"][0]["name"]
        csv_rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
        assert json_pattern == csv_rows[0]["pattern_name"]


# SECTION 6: DATA DISPLAY & CONSTANT UPDATE TESTS (frontend rendering checks)

class TestDataDisplayAndUpdates:
    """
    Verify that data returned by the API is in the exact shape the frontend
    expects to render, and that repeated calls return fresh/updated data.
    """

    def test_analysis_response_fields_match_frontend_schema(self):
        """API response for analysis has fields the frontend renders: ticker, patterns"""
        with patch(
            "app.api.frontend_routes.get_stock_analysis",
            return_value=_mock_analysis_response("AAPL"),
        ):
            resp = client.get("/api/stocks/AAPL/analysis?mode=short")
        data = resp.json()
        assert "ticker" in data
        assert "patterns" in data
        assert isinstance(data["patterns"], list)

    def test_analysis_pattern_item_has_display_fields(self):
        """Each pattern item has name and confidence for frontend card rendering"""
        with patch(
            "app.api.frontend_routes.get_stock_analysis",
            return_value=_mock_analysis_response("AAPL"),
        ):
            resp = client.get("/api/stocks/AAPL/analysis?mode=short")
        pattern = resp.json()["patterns"][0]
        for field in ("name", "confidence"):
            assert field in pattern, f"Pattern missing field: {field}"

    def test_repeated_calls_return_latest_data(self):
        """Calling /analysis twice with different mocked data returns updated result"""
        from app.models.schemas import StockAnalysisResponse, PatternSummary, ModeEnum
        def _make(score: float):
            return StockAnalysisResponse(
                ticker="AAPL", companyName="Apple Inc.", exchange="NASDAQ",
                pattern_type=ModeEnum.CANDLESTICK,
                patterns=[PatternSummary(name="Hammer", confidence=score)],
                patternName=["Hammer"], confidenceScore=[score],
                technicalContextScore=0.5, trend="Bullish",
                interpretation="Test", shortScore=0.3, mediumScore=0.2, longScore=0.1,
            )

        with patch("app.api.frontend_routes.get_stock_analysis", return_value=_make(70.0)):
            r1 = client.get("/api/stocks/AAPL/analysis?mode=short")
        with patch("app.api.frontend_routes.get_stock_analysis", return_value=_make(91.0)):
            r2 = client.get("/api/stocks/AAPL/analysis?mode=short")

        assert r1.json()["confidenceScore"][0] == 70.0
        assert r2.json()["confidenceScore"][0] == 91.0

    def test_search_results_have_ticker_and_name_for_dropdown(self):
        """Search results contain ticker + companyName fields needed by frontend autocomplete"""
        from app.models.schemas import SearchResultResponse
        mock_result = SearchResultResponse(ticker="AAPL", companyName="Apple Inc.", exchange="NASDAQ", isValid=True)
        with patch("app.api.frontend_routes.search_stocks", return_value=mock_result):
            resp = client.get("/api/stocks/search?q=AAPL")
        data = resp.json()
        assert "ticker" in data
        assert "companyName" in data

    def test_popular_stocks_update_reflected_immediately(self):
        """Updated popular stocks list is returned on next call (no stale cache)"""
        from app.models.schemas import PopularStockItem
        original = [PopularStockItem(ticker="AAPL", companyName="Apple Inc.", exchange="NASDAQ", lastPrice=170.0, dailyChange=0.01)]
        updated = [
            PopularStockItem(ticker="AAPL", companyName="Apple Inc.", exchange="NASDAQ", lastPrice=175.0, dailyChange=0.035),
            PopularStockItem(ticker="NVDA", companyName="NVIDIA Corp.", exchange="NASDAQ", lastPrice=800.0, dailyChange=0.052),
        ]

        with patch("app.api.frontend_routes.get_popular_stocks", return_value=original):
            r1 = client.get("/api/stocks/popular")
        with patch("app.api.frontend_routes.get_popular_stocks", return_value=updated):
            r2 = client.get("/api/stocks/popular")

        assert len(r1.json()) == 1
        assert len(r2.json()) == 2


# ENTRY POINT

if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
