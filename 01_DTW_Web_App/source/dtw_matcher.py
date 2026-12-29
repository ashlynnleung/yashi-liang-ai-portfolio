"""DTW 匹配层：计算当前行业序列与模板库的最小 DTW 距离。

说明：设计文档建议用 fastdtw，但本机 pip 安装被环境挡住，这里用 numpy 实现了
带 Sakoe-Chiba 带宽约束的 DTW，并对“一个当前序列 × 全部模板”做向量化，
相比逐对调用 fastdtw 更快，且是精确解（fastdtw 是多分辨率近似）。
距离定义（绝对差 + 累积最小值）与 fastdtw(dist=euclidean, radius=r) 一致。

关键点：Walk-forward。只用“走强标签已在调仓日之前兑现”的模板
（known_date < rebalance_date），避免标签窗口覆盖被测未来一周造成前视偏差。
"""
import numpy as np
import pandas as pd


def dtw_distances(current_seq: np.ndarray, templates: np.ndarray, radius: int) -> np.ndarray:
    """当前序列与一批模板的 DTW 距离。

    current_seq: (n,)；templates: (m, n)；返回 (m,) 距离。
    带宽约束 |i - j| <= radius。
    """
    n = current_seq.shape[0]
    m = templates.shape[0]
    acc = {}  # (i, j) -> (m,) 累积代价，仅在带宽内分配

    for i in range(n):
        j_lo = max(0, i - radius)
        j_hi = min(n - 1, i + radius)
        for j in range(j_lo, j_hi + 1):
            cost = np.abs(current_seq[i] - templates[:, j])
            if i == 0 and j == 0:
                acc[(0, 0)] = cost
                continue
            best = np.full(m, np.inf)
            if (i - 1, j) in acc:
                np.minimum(best, acc[(i - 1, j)], out=best)
            if (i, j - 1) in acc:
                np.minimum(best, acc[(i, j - 1)], out=best)
            if (i - 1, j - 1) in acc:
                np.minimum(best, acc[(i - 1, j - 1)], out=best)
            acc[(i, j)] = cost + best

    return acc[(n - 1, n - 1)]


def _zscore(matrix: np.ndarray, axis: int) -> np.ndarray:
    """逐行/逐列标准化，消除“波动大 → 距离大”的量纲偏差。"""
    mu = matrix.mean(axis=axis, keepdims=True)
    sd = matrix.std(axis=axis, keepdims=True)
    sd = np.where(sd == 0, 1.0, sd)
    return (matrix - mu) / sd


def get_dtw_scores(
    log_excess_df: pd.DataFrame,
    template_meta: pd.DataFrame,
    template_matrix: np.ndarray,
    rebalance_date: pd.Timestamp,
    template_length: int,
    radius: int,
    normalize: bool = False,
    max_age_days: int | None = None,
) -> pd.Series:
    """返回 Series：index=行业名，values=该行业与模板库的最小 DTW 距离。

    max_age_days：滚动模板库。给定时不只用“标签已兑现”的模板，还要求
    known_date 在调仓日前 max_age_days 天以内（5 年 ≈ 1826 天），
    用来检验“模板库陈旧”对信号的影响。
    """
    known = template_meta["known_date"].to_numpy()
    cutoff_hi = np.datetime64(rebalance_date, "ns")
    usable = known < cutoff_hi
    if max_age_days is not None:
        usable &= known >= cutoff_hi - np.timedelta64(max_age_days, "D")
    if not usable.any():
        return pd.Series(dtype=float)
    templates = template_matrix[usable]
    if normalize:
        templates = _zscore(templates, axis=1)

    scores = {}
    for industry in log_excess_df.columns:
        series = log_excess_df[industry].dropna()
        if len(series) == 0:
            continue
        pos = series.index.get_indexer([rebalance_date])[0]
        if pos < 0 or pos < template_length:
            continue
        current_seq = series.to_numpy(dtype=float)[pos - template_length : pos]
        if normalize:
            current_seq = _zscore(current_seq, axis=0)
        scores[industry] = float(dtw_distances(current_seq, templates, radius).min())

    return pd.Series(scores, dtype=float)
