from stock_analysis.base import BasePattern
import pandas as pd
from stock_analysis.Enums.category import Category

class DummyCandlestickPattern(BasePattern):
    enabled  = True
    category = Category.CANDLESTICK.value

    def _run(self, df: pd.DataFrame) -> dict:
        return {
            'confirmed':  True,
            'confidence': 0.60,
        }