from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, Field


class PatternType(str, Enum):
    CANDLESTICK = "candlestick"
    CHART = "chart"
    HARMONIC = "harmonic"


class TechnicalContext(str, Enum):
    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"


class TrendDirection(str, Enum):
    UPTREND = "uptrend"
    DOWNTREND = "downtrend"
    SIDEWAYS = "sideways"


class Candle(BaseModel):
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: Optional[float] = None


class Pattern(BaseModel):
    name: str
    type: PatternType
    confidence: float = Field(ge=0, le=100)
    start_time: datetime
    end_time: datetime
    trend_alignment: int = Field(ge=-1, le=1)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class TrendAnalysis(BaseModel):
    pre_pattern: TrendDirection
    post_pattern: TrendDirection


class AnalyzeRequest(BaseModel):
    instrument: str = Field(min_length=1)
    timeframe: str = "1H"
    candles: List[Candle] = Field(default_factory=list)
    use_sample_data: bool = False
    sample_count: int = Field(default=50, ge=20, le=500)


class AnalysisResult(BaseModel):
    analysis_id: str
    instrument: str
    timestamp: datetime
    timeframe: str
    technical_context: TechnicalContext
    confidence: float = Field(ge=0, le=100)
    patterns_detected: List[Pattern]
    interpretation: str
    trend_analysis: TrendAnalysis


class BatchAnalyzeRequest(BaseModel):
    analyses: List[AnalyzeRequest] = Field(min_length=1, max_length=100)


class BatchAnalyzeResponse(BaseModel):
    results: List[AnalysisResult]


class TrendInfo(BaseModel):
    label: str
    strength: Optional[float] = None
    realized_move_pct: Optional[float] = None


class SignalInfo(BaseModel):
    confirmed: bool
    structure_detected: bool
    confidence: float
    confidence_breakdown: Dict[str, Union[float, str]] = Field(default_factory=dict)
    confidence_metadata: Dict[str, Union[float, str]] = Field(default_factory=dict)


class DetectedPatternResponse(BaseModel):
    id: int
    analysis_id: str
    instrument: str
    timeframe: str
    detected_at: datetime
    pattern: str
    category: str
    pattern_type: Optional[str] = None
    window_start: int
    window_end: int
    confidence: float
    confirmed: bool
    structure_detected: bool
    signal: SignalInfo
    pre_trend: TrendInfo
    post_trend: TrendInfo


class DetectedPatternsListResponse(BaseModel):
    instrument: str
    category: str
    lookback_days: int
    count: int
    patterns: List[DetectedPatternResponse]


class StockSearchResponse(BaseModel):
    ticker: str
    companyName: str
    exchange: str
    isValid: bool

