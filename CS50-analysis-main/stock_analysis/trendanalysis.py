from pydantic import BaseModel
import pandas as pd

class TrendAnalysis(BaseModel):
    def pre_trend_analysis(self, df: pd.DataFrame) -> dict | None:
        pass

    def post_trend_analysis(self, df: pd.DataFrame, signal: dict) -> dict | None:
        pass
