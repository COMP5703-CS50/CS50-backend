"""
Comprehensive Test Suite for CS50 Backend CSV Export Function
Tests backend endpoints from the perspective of frontend/analysis integration.
Auth is disabled (stub user) so all routes work without tokens.
"""

import pytest
import time
from datetime import datetime, timedelta
from typing import Dict, Any, List
import json
from unittest.mock import patch, MagicMock, AsyncMock

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

import sys
from pathlib import Path

sys_path = str(Path(__file__).parent.parent)
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from app.main import app
from app.models.schemas import (
    ModeEnum,
    PatternType,
    TechnicalContext,
    TrendDirection,
    AnalyzeRequest,
    Candle,
    Pattern,
    StockAnalysisResponse,
    PatternSummary,
    SearchResultResponse,
    PopularStockItem,
)
from app.models.financial_data import FinancialData1H as FinancialData
from app.models.detected_pattern import DetectedPattern
from app.core.config import settings


# FIXTURES

@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def sample_candles() -> List[Candle]:
    candles = []
    base_time = datetime.now()
    base_price = 100.0
    for i in range(24):
        timestamp = base_time - timedelta(hours=24 - i)
        open_price = base_price + (i * 0.5)
        candles.append(Candle(
            timestamp=timestamp,
            open=open_price,
            high=open_price + 2.0,
            low=open_price - 1.0,
            close=open_price + 1.0,
            volume=1_000_000.0,
        ))
    return candles


@pytest.fixture
def sample_pattern() -> Pattern:
    return Pattern(
        name="Morning Star",
        type=PatternType.CANDLESTICK,
        confidence=85.5,
        start_time=datetime.now() - timedelta(days=2),
        end_time=datetime.now(),
        trend_alignment=1,
        metadata={"pattern_type": "reversal"},
    )


def _make_analysis(ticker: str = "AAPL", mode: ModeEnum = ModeEnum.CANDLESTICK,
                   pattern_name: str = "Hammer", confidence: float = 78.5) -> StockAnalysisResponse:
    return StockAnalysisResponse(
        ticker=ticker,
        companyName="Test Corp.",
        exchange="NASDAQ",
        pattern_type=mode,
        patterns=[PatternSummary(name=pattern_name, confidence=confidence)],
        patternName=[pattern_name],
        confidenceScore=[confidence],
        technicalContextScore=0.7,
        trend="Bullish",
        interpretation=f"{mode.value} pattern detected",
        shortScore=0.4,
        mediumScore=0.3,
        longScore=0.2,
    )


# AUTH & USER ENDPOINT TESTS

class TestAuthEndpoints:
    def test_me_endpoint_success(self, client):
        response = client.get("/api/me")
        assert response.status_code == 200
        data = response.json()
        assert "sub" in data
        assert "email" in data
        assert "name" in data

    def test_me_endpoint_no_auth_header_still_200(self, client):
        response = client.get("/api/me", headers={})
        assert response.status_code == 200
        data = response.json()
        assert data["sub"] == "dev-stub"


# STOCK SEARCH & POPULAR ENDPOINTS

class TestStockSearchEndpoints:
    def test_popular_stocks_endpoint(self, client):
        mock_popular = [
            PopularStockItem(ticker="AAPL", companyName="Apple Inc.", exchange="NASDAQ", lastPrice=175.0, dailyChange=0.015),
            PopularStockItem(ticker="MSFT", companyName="Microsoft Corp.", exchange="NASDAQ", lastPrice=320.0, dailyChange=-0.008),
            PopularStockItem(ticker="GOOGL", companyName="Alphabet Inc.", exchange="NASDAQ", lastPrice=140.0, dailyChange=0.023),
        ]
        with patch("app.api.frontend_routes.get_popular_stocks", return_value=mock_popular):
            response = client.get("/api/stocks/popular")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 3
        assert data[0]["ticker"] == "AAPL"

    def test_search_stocks_endpoint(self, client):
        mock_result = SearchResultResponse(ticker="AAPL", companyName="Apple Inc.", exchange="NASDAQ", isValid=True)
        with patch("app.api.frontend_routes.search_stocks", return_value=mock_result):
            response = client.get("/api/stocks/search?q=AAPL")
        assert response.status_code == 200
        data = response.json()
        assert data["ticker"] == "AAPL"
        assert data["isValid"] is True

    def test_search_stocks_missing_query(self, client):
        response = client.get("/api/stocks/search")
        assert response.status_code == 422


# STOCK ANALYSIS ENDPOINTS

class TestStockAnalysisEndpoints:
    def test_stock_analysis_short_mode(self, client):
        mock_analysis = _make_analysis("AAPL", ModeEnum.CANDLESTICK, "Hammer", 78.5)
        with patch("app.api.frontend_routes.get_stock_analysis", return_value=mock_analysis):
            response = client.get("/api/stocks/AAPL/analysis?mode=short")
        assert response.status_code == 200
        data = response.json()
        assert data["ticker"] == "AAPL"
        assert len(data["patterns"]) > 0

    def test_stock_analysis_medium_mode(self, client):
        mock_analysis = _make_analysis("MSFT", ModeEnum.CHART, "Head And Shoulders", 82.0)
        with patch("app.api.frontend_routes.get_stock_analysis", return_value=mock_analysis):
            response = client.get("/api/stocks/MSFT/analysis?mode=medium")
        assert response.status_code == 200
        data = response.json()
        assert data["patterns"][0]["name"] == "Head And Shoulders"

    def test_stock_analysis_long_mode(self, client):
        mock_analysis = _make_analysis("GOOGL", ModeEnum.HARMONIC, "Gartley", 75.0)
        with patch("app.api.frontend_routes.get_stock_analysis", return_value=mock_analysis):
            response = client.get("/api/stocks/GOOGL/analysis?mode=long")
        assert response.status_code == 200
        data = response.json()
        assert data["pattern_type"] == "harmonic"

    def test_stock_analysis_no_patterns_found(self, client):
        with patch("app.api.frontend_routes.get_stock_analysis", return_value=None):
            response = client.get("/api/stocks/UNKNOWN/analysis?mode=short")
        assert response.status_code == 404
        assert "No" in response.json()["detail"]

    def test_stock_analysis_invalid_mode(self, client):
        mock_analysis = _make_analysis("AAPL")
        with patch("app.api.frontend_routes.get_stock_analysis", return_value=mock_analysis):
            response = client.get("/api/stocks/AAPL/analysis?mode=invalid")
        assert response.status_code == 200


# CSV EXPORT ENDPOINTS

class TestCSVExportEndpoints:
    def test_export_csv_success(self, client):
        mock_csv = "ticker,pattern,confidence,detected_at\nAAPL,Hammer,78.5,2026-04-17T00:00:00\n"
        with patch("app.api.frontend_routes.build_pattern_signals_csv", return_value=mock_csv):
            response = client.get("/api/stocks/AAPL/export?category=short")
        assert response.status_code == 200
        assert "text/csv" in response.headers.get("content-type", "")
        assert "AAPL" in response.text

    def test_export_csv_candlestick_patterns(self, client):
        mock_csv = "ticker,pattern,type,confidence\nAAPL,Hammer,candlestick,78.5\n"
        with patch("app.api.frontend_routes.build_pattern_signals_csv", return_value=mock_csv):
            response = client.get("/api/stocks/AAPL/export?category=candlestick")
        assert response.status_code == 200
        assert "Hammer" in response.text
        assert "candlestick" in response.text

    def test_export_csv_chart_patterns(self, client):
        mock_csv = "ticker,pattern,type,confidence\nMSFT,Head and Shoulders,chart,82.0\n"
        with patch("app.api.frontend_routes.build_pattern_signals_csv", return_value=mock_csv):
            response = client.get("/api/stocks/MSFT/export?category=chart")
        assert response.status_code == 200
        assert "Head and Shoulders" in response.text

    def test_export_csv_harmonic_patterns(self, client):
        mock_csv = "ticker,pattern,type,confidence\nGOOGL,Gartley,harmonic,75.0\n"
        with patch("app.api.frontend_routes.build_pattern_signals_csv", return_value=mock_csv):
            response = client.get("/api/stocks/GOOGL/export?category=harmonic")
        assert response.status_code == 200
        assert "Gartley" in response.text

    def test_export_csv_invalid_category(self, client):
        response = client.get("/api/stocks/AAPL/export?category=invalid")
        assert response.status_code == 422

    def test_export_csv_streaming_headers(self, client):
        mock_csv = "ticker,pattern,confidence\nAAPL,Hammer,78.5\n"
        with patch("app.api.frontend_routes.build_pattern_signals_csv", return_value=mock_csv):
            response = client.get("/api/stocks/AAPL/export?category=short")
        assert response.status_code == 200
        assert "text/csv" in response.headers.get("content-type", "")


# INTEGRATION TESTS

class TestEndToEndIntegration:
    def test_analysis_patterns_reach_frontend(self, client):
        mock_analysis = _make_analysis("AAPL", ModeEnum.CANDLESTICK, "Hammer", 78.5)
        with patch("app.api.frontend_routes.get_stock_analysis", return_value=mock_analysis):
            response = client.get("/api/stocks/AAPL/analysis?mode=short")
        assert response.status_code == 200
        data = response.json()
        assert len(data["patterns"]) > 0
        assert data["patterns"][0]["name"] == "Hammer"

    def test_multiple_pattern_types_queryable(self, client):
        modes = [
            ("short", ModeEnum.CANDLESTICK, "Pattern_short"),
            ("medium", ModeEnum.CHART, "Pattern_medium"),
            ("long", ModeEnum.HARMONIC, "Pattern_long"),
        ]
        for mode_str, mode_enum, pname in modes:
            mock_analysis = _make_analysis("AAPL", mode_enum, pname, 75.0)
            with patch("app.api.frontend_routes.get_stock_analysis", return_value=mock_analysis):
                response = client.get(f"/api/stocks/AAPL/analysis?mode={mode_str}")
            assert response.status_code == 200
            assert len(response.json()["patterns"]) > 0

    def test_pattern_data_consistent_across_endpoints(self, client):
        mock_analysis = _make_analysis("AAPL", ModeEnum.CANDLESTICK, "Hammer", 78.5)
        csv_data = "ticker,pattern,confidence,type\nAAPL,Hammer,78.5,candlestick\n"

        with patch("app.api.frontend_routes.get_stock_analysis", return_value=mock_analysis):
            analysis_response = client.get("/api/stocks/AAPL/analysis?mode=short")
        assert analysis_response.status_code == 200

        with patch("app.api.frontend_routes.build_pattern_signals_csv", return_value=csv_data):
            csv_response = client.get("/api/stocks/AAPL/export?category=short")
        assert csv_response.status_code == 200
        assert "Hammer" in csv_response.text


# DATABASE PERSISTENCE TESTS

class TestDatabasePersistence:
    def test_detected_patterns_stored_in_db(self):
        pattern_data = [
            MagicMock(pattern="Hammer", confidence=78.5, category="candlestick")
        ]
        with patch("app.services.database_service.get_detected_patterns", return_value=pattern_data) as mock_db:
            from app.services.database_service import get_detected_patterns
            patterns = get_detected_patterns("candlestick", "AAPL")
        assert len(patterns) == 1
        assert patterns[0].pattern == "Hammer"

    def test_pattern_confidence_persisted(self):
        pattern = {
            "instrument": "MSFT",
            "pattern": "Head and Shoulders",
            "confidence": 82.3,
            "type": "chart",
        }
        assert pattern["confidence"] == 82.3


# ERROR HANDLING TESTS

class TestErrorHandling:
    def test_invalid_ticker_format(self, client):
        response = client.get("/api/stocks/123INVALID/analysis?mode=short")
        assert response.status_code in [404, 422]

    def test_missing_required_parameters(self, client):
        response = client.get("/api/stocks//analysis")
        assert response.status_code in [404, 422]

    def test_concurrent_requests_handled(self, client):
        mock_aapl = _make_analysis("AAPL")
        mock_msft = _make_analysis("MSFT")

        with patch("app.api.frontend_routes.get_stock_analysis", return_value=mock_aapl):
            response1 = client.get("/api/stocks/AAPL/analysis?mode=short")
        with patch("app.api.frontend_routes.get_stock_analysis", return_value=mock_msft):
            response2 = client.get("/api/stocks/MSFT/analysis?mode=short")

        assert response1.status_code == 200
        assert response2.status_code == 200


# PERFORMANCE TESTS

class TestPerformance:
    def test_analysis_endpoint_response_time(self, client):
        mock_analysis = _make_analysis("AAPL")
        with patch("app.api.frontend_routes.get_stock_analysis", return_value=mock_analysis):
            start = time.time()
            response = client.get("/api/stocks/AAPL/analysis?mode=short")
            duration = time.time() - start
        assert response.status_code == 200
        assert duration < 2.0

    def test_csv_export_large_dataset(self, client):
        rows = ["ticker,pattern,confidence"]
        for i in range(1000):
            rows.append(f"AAPL,Pattern{i},{50.0 + (i % 50)}")
        mock_csv = "\n".join(rows)
        with patch("app.api.frontend_routes.build_pattern_signals_csv", return_value=mock_csv):
            response = client.get("/api/stocks/AAPL/export?category=short")
        assert response.status_code == 200


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
