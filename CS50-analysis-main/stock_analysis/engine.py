import importlib
import pkgutil
from concurrent.futures import ThreadPoolExecutor, as_completed
import pandas as pd
import logging
from itertools import groupby

import stock_analysis.chart_patterns as chart_pg
import stock_analysis.candlestick_patterns as candlestick_pg
import stock_analysis.harmonic_patterns as harmonic_pg
from stock_analysis.base import BasePattern
import stock_analysis.config as config
from Utilities.window_registry import registry
from stock_analysis.trendanalysis import TrendAnalysis

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

trend_analysis = TrendAnalysis()

def _get_pattern_windows(pattern: BasePattern) -> int:
    try:
        return registry.get(pattern.__class__.__name__)
    except:
        logger.error(f"Failure to load the window size for the pattern: {pattern.__class__.__name__}")
    return 0

def _single_pattern_exec(df: pd.DataFrame, 
                         pattern: BasePattern, 
                         start: int, 
                         end: int,
                         pre_df: pd.DataFrame,
                         post_df: pd.DataFrame) -> dict | None:
    try:
       result = pattern.execute(df)

       if not result.confirmed: 
           return None

       return {
                'pattern': pattern.__class__.__name__,
                'category': pattern.category,
                'window_start': start, 
                'window_end': end,
                'confidence': result.confidence,
                'confirmed': result.confirmed,
                'signal': result.model_dump(),
                'pre_trend': trend_analysis.pre_trend_analysis(pre_df),
                'post_trend': trend_analysis.post_trend_analysis(post_df, result.model_dump())
       }
    except Exception as e:
        logger.error(f"Pattern {pattern.__class__.__name__} failed: {e}")
        return None

def _group_pattern_exec(df: pd.DataFrame, 
                        patterns: list, 
                        max_workers: int = 8) -> list:
    results = []
    sorted_sizes = sorted(patterns, key = _get_pattern_windows)
    size_groups = groupby(sorted_sizes, key=_get_pattern_windows)
    
    for window_size, batch_no in size_groups:
        batch = list(batch_no)
        batch_names = [p.__class__.__name__ for p in batch]
        logger.info(
            f"Running window_size={window_size} batch"
        )
        try:
            for window_ctx in sliding_window(df, window_size):
                window_df = window_ctx['window_df']
                pre_df = window_ctx['pre_trend_df']
                post_df = window_ctx['post_trend_df']
                start = window_ctx['start']
                end = window_ctx['end']

                with ThreadPoolExecutor(max_workers = max_workers) as executor:
                    futures = {
                        executor.submit(
                            _single_pattern_exec,
                            window_df, pattern, start, end, pre_df, post_df,
                        ): pattern
                        for pattern in batch
                    }

                    for future in as_completed(futures):
                        result = future.result()
                        if result is not None:
                            results.append(result)
            logger.info("Successfully completed the group pattern execution")
        except Exception as e:
            logger.error(f"Unable to execute the list of patterns. \n Reason of failure: {e}")
            continue
    return results

def sliding_window(df: pd.DataFrame, window_size: int, step: int = 1):
    """
    A generator to generate the starting, ending and the dataframe for the sliding window
    """
    window_upper_bound = total - config.POST_TREND_WINDOW
    for start in range(config.PRE_TREND_WINDOW, window_upper_bound - window_size + 1, step):
        end = start + window_size
        pre_trend_start = start - config.PRE_TREND_WINDOW
        post_trend_end = end + config.POST_TREND_WINDOW

        if pre_trend_start < 0 or post_trend_end > total:
            continue

        yield { 
            "start": start, 
            "end": end, 
            "window_df": df.iloc[start: end].reset_index(drop=True),
            "pre_trend_df": df.iloc[pre_trend_start: start].reset_index(drop=True),
            "post_trend_df": df.iloc[end: post_trend_end].reset_index(drop=True)
        }
        
def get_patterns(pkg) -> list:
    patterns = []
    try:
        logger.info(f"Loading the algorithms for {pkg.__name__}")
        for _, module_name, _ in pkgutil.iter_modules(pkg.__path__):
            module = importlib.import_module(f"{pkg.__name__}.{module_name}")
            for attribute in dir(module):
                attr = getattr(module, attribute)
                if (
                    isinstance(attr, type)
                    and issubclass(attr, BasePattern)
                    and attr is not BasePattern
                    and attr.enabled
                ):
                    patterns.append(attr())
                    logger.info(f"Got the following pattern: {attr.__name__}")
    except Exception as e:
        logger.error(f"Unable to load pattern detection algorithms due to : {e}")
        logger.info(f"Unable to get all patterns - total number of patterns loaded : {len(patterns)}/40")
    return patterns

CHART_PATTERNS = get_patterns(chart_pg)
CANDLESTICK_PATTERNS = get_patterns(candlestick_pg)
HARMONIC_PATTERNS = get_patterns(harmonic_pg)

def get_last_n_formations(patterns: list, n: int = config.NO_OF_PATTERNS) -> list:
    best_window_formations = {}
    for formation in patterns:
        ws = formation['window_start']
        if ws not in best_window_formations:
            best_window_formations[ws] = formation
        else:
            if formation['confidence'] > best_window_formations[ws]['confidence']:
                best_window_formations[ws] = formation
                
    formations = sorted(best_window_formations.values(), 
                        key = lambda x: x['window_start'], 
                        reverse=True)
    return formations[:n]

def chart_patterns_exec(df: pd.DataFrame) -> list[dict]:
    logger.info("Running chart patterns")
    chart_config = config.SLD_WINDOW_CONFIG['chart_patterns']

    if len(df) < chart_config['min_candles']:
        logger.warning(
            f"Not enough candles for chart patterns: "
            f"{len(df)} < {chart_config['min_candles']}"
        )
        return []

    formations = _group_pattern_exec(df, CHART_PATTERNS)
    return get_last_n_formations(formations)

def candlestick_patterns_exec(df: pd.DataFrame) -> list[dict]:
    logger.info("Running candlestick patterns")
    candlestick_config = config.SLD_WINDOW_CONFIG['candlestick_patterns']

    if len(df) < candlestick_config['min_candles']:
        logger.warning(
            f"Not enough candles for candlestick patterns: "
            f"{len(df)} < {candlestick_config['min_candles']}"
        )
        return []

    formations = _group_pattern_exec(df, CANDLESTICK_PATTERNS)
    return get_last_n_formations(formations)

def harmonic_patterns_exec(df: pd.DataFrame) -> list[dict]:
    logger.info("Running harmonic patterns")
    harmonic_config = config.SLD_WINDOW_CONFIG['harmonic_patterns']

    if len(df) < harmonic_config['min_candles']:
        logger.warning(
            f"Not enough candles for harmonic patterns: "
            f"{len(df)} < {harmonic_config['min_candles']}"
        )
        return []

    formations = _group_pattern_exec(df, HARMONIC_PATTERNS)
    return get_last_n_formations(formations)

def exec_all_patterns(df:pd.DataFrame) -> dict:
    results = {}
    try:
        with ThreadPoolExecutor(max_workers = 3) as executor:
            futures = {
                    executor.submit(chart_patterns_exec, df): 'chart_patterns',
                    executor.submit(candlestick_patterns_exec, df): 'candlestick_patterns',
                    executor.submit(harmonic_patterns_exec, df): 'harmonic_patterns',
            }
            for future in as_completed(futures):
                category = futures[future]
                results[category] = future.result()
        logger.info("Successfully executed all the patterns for charts + candlestick ratios + harmonic patterns")
    except Exception as e:
        logger.error(f"Failure to execute all the patterns for charts + candlestick ratios + harmonic patterns. \n Reason of Failure: {e}")
    return results

def exec_pattern(df:pd.DataFrame, pattern: BasePattern, start: int):
    if start <=0:
        logger.warning("Leave some data for pre-trend analysis")
        return
    ws = _get_pattern_windows(pattern)
    end = start + ws
    if end >= len(df):
        logger.warning("Leave some data for post-trend analysis")
        return
    _single_pattern_exec(df,pattern, start, end, None, None)