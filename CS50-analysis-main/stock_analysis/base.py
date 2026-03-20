from abc import ABC, abstractmethod
import pandas as pd
from pydantic import ValidationError
from stock_analysis.models import PatternResult
import logging

logger = logging.getLogger(__name__)

class BasePattern(ABC):
    enabled = True
    category = "unknown"
    confidence = 0

    @abstractmethod
    def _run(self, df:pd.DataFrame) -> dict:
        pass

    def execute(self, df: pd.DataFrame) -> PatternResult:
        try:
            base_result = self._run(df)
            return PatternResult(**base_result)
        except ValidationError as e:
            logger.warning(f"{self.__class__.__name__} returned invalid data: {e}")
            return PatternResult(confirmed=False, confidence=0)
        except Exception as e:
            logger.error(f"{self.__class__.__name__}._run failed: {e}")
            return PatternResult(confirmed=False, confidence=0)

