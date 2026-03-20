from stock_analysis.base import BasePattern
import pandas as pd
from stock_analysis.Enums.category import Category

class DummyChartPattern(BasePattern):
    enabled  = True
    category = Category.CHART.value

    def _run(self, df: pd.DataFrame) -> dict:
        close = float(df['close'].iloc[-1])
        return {
            'confirmed':  True,
            'confidence': 0.75,
        }