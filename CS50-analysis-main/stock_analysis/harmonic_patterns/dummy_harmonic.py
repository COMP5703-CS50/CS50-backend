from stock_analysis.base import BasePattern
import pandas as pd
from stock_analysis.Enums.category import Category

class DummyHarmonicPattern(BasePattern):
    enabled  = True
    category = Category.HARMONIC.value

    def _run(self, df: pd.DataFrame) -> dict:
        return {
            'confirmed':  True,
            'confidence': 0.80,
        }