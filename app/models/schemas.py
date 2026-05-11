from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Union
from uuid import UUID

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
    label: str = "sideways"
    strength: Optional[float] = None
    realized_move_pct: Optional[float] = None


class SignalInfo(BaseModel):
    confirmed: bool = False
    structure_detected: Optional[bool] = None
    confidence: float = 0.0
    confidence_breakdown: Dict[str, Any] = Field(default_factory=dict)
    confidence_metadata: Dict[str, Any] = Field(default_factory=dict)
    pivots: Optional[Any] = None
    direction: Optional[str] = None


class DetectedPatternResponse(BaseModel):
    id: Optional[UUID] = None
    analysis_id: Optional[str] = None
    instrument: Optional[str] = None
    timeframe: Optional[str] = None
    detected_at: Optional[datetime] = None
    pattern: str
    category: str
    pattern_type: Optional[str] = None
    window_start: Optional[int] = None
    window_end: Optional[int] = None
    confidence: float
    confirmed: bool
    structure_detected: Optional[bool] = None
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


# Alias for frontend routes
SearchResultResponse = StockSearchResponse


class ModeEnum(str, Enum):
    CANDLESTICK = "candlestick"
    CHART = "chart"
    HARMONIC = "harmonic"


class PopularStockItem(BaseModel):
    ticker: str
    companyName: str
    exchange: str
    lastPrice: float = 0.0
    dailyChange: float = 0.0


class StockDirectoryItem(BaseModel):
    ticker: str
    name: str
    exchange: str
    assetClass: Optional[str] = None


class PatternSummary(BaseModel):
    name: str
    confidence: float
    contextScore: Optional[float] = None
    contextBias: Optional[str] = None
    signal: Optional[Dict[str, Any]] = None
    pre_trend: Optional[Dict[str, Any]] = None
    post_trend: Optional[Dict[str, Any]] = None
    detected_at: Optional[datetime] = None


class TechnicalContextScoreResponse(BaseModel):
    ticker: str
    technicalContextScore: float
    shortScore: float
    mediumScore: float
    longScore: float
    shortTechnicalAnalysis: Optional[dict] = None
    mediumTechnicalAnalysis: Optional[dict] = None
    longTechnicalAnalysis: Optional[dict] = None


class StockAnalysisResponse(BaseModel):
    ticker: str
    companyName: str
    exchange: str
    pattern_type: ModeEnum
    patterns: List[PatternSummary] = Field(default_factory=list)
    patternName: List[str] = Field(default_factory=list)
    confidenceScore: List[float] = Field(default_factory=list)
    trend: str = "neutral"
    interpretation: str = ""
    shortScore: float = 0.0
    mediumScore: float = 0.0
    longScore: float = 0.0


class PatternSummaryItem(BaseModel):
    pattern_name: str
    summary: str


class StockSummaryResponse(BaseModel):
    ticker: str
    category: ModeEnum
    summaries: List[PatternSummaryItem]
