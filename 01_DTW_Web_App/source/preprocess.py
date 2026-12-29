"""预处理层：计算行业对数超额收益。

基准 = 当期所有候选行业的等权收益（不是沪深 300），
超额收益 = 行业收益 - 等权基准收益，再取 log(1 + excess)。
"""
import numpy as np
import pandas as pd


def build_log_excess(price_df: pd.DataFrame) -> pd.DataFrame:
    """返回 log_excess_df，与 price_df 同形状。"""
    returns_df = price_df.pct_change()
    benchmark_returns = returns_df.mean(axis=1)
    excess_returns_df = returns_df.sub(benchmark_returns, axis=0)
    log_excess_df = np.log1p(excess_returns_df)
    log_excess_df = log_excess_df.replace([np.inf, -np.inf], np.nan)
    return log_excess_df.iloc[1:]


def vol_normalize(log_excess_df: pd.DataFrame, window: int = 60) -> pd.DataFrame:
    """波动率标准化：每个点除以该行业自身的滚动标准差。

    用于修正“DTW 距离只是波动率代理”的问题：先压掉幅度差异，
    再让 DTW 只比较涨跌节奏（模板与当前窗口用同一口径，无前视）。
    """
    rolling_sd = log_excess_df.rolling(window, min_periods=window // 2).std()
    rolling_sd = rolling_sd.replace(0, np.nan)
    return (log_excess_df / rolling_sd).replace([np.inf, -np.inf], np.nan)
