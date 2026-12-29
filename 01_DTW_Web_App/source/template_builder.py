"""模板库层：抽取“走强前夕”的历史片段。

对每个行业、每个时点 t：若未来 FUTURE_WINDOW 日的累计对数超额收益
> STRONG_THRESHOLD，则把 t 之前 TEMPLATE_LENGTH 日的序列存为模板。
（模板区间为 [t-L, t)，未来区间为 [t, t+W)，两者不重叠。）
"""
import numpy as np
import pandas as pd


def build_templates(
    log_excess_df: pd.DataFrame,
    template_length: int,
    future_window: int,
    strong_threshold: float,
):
    """返回 (模板表, 模板矩阵)。

    模板表列：industry / end_date / known_date；
    模板矩阵形状 (模板数, template_length)。

    known_date 是该模板“走强”标签兑现的日期（未来窗口的最后一个交易日）。
    回测时只能用 known_date 早于调仓日的模板，否则标签窗口会压进被测的未来一周，
    等于提前知道答案再挑模板（前视偏差）。
    """
    industries, end_dates, known_dates, sequences = [], [], [], []

    for industry in log_excess_df.columns:
        series = log_excess_df[industry].dropna()
        n = len(series)
        if n < template_length + future_window + 1:
            continue
        values = series.to_numpy(dtype=float)
        # future_sum[t] = values[t : t + future_window] 之和
        future_sum = np.convolve(values, np.ones(future_window), mode="valid")
        last_t = n - future_window  # 保证 t + future_window <= n
        for t in range(template_length, last_t + 1):
            if future_sum[t] > strong_threshold:
                industries.append(industry)
                end_dates.append(series.index[t])
                known_dates.append(series.index[t + future_window - 1])
                sequences.append(values[t - template_length : t])

    if not sequences:
        empty_meta = pd.DataFrame({
            "industry": [], "end_date": pd.to_datetime([]), "known_date": pd.to_datetime([])
        })
        return empty_meta, np.empty((0, template_length))

    meta = pd.DataFrame({
        "industry": industries,
        "end_date": pd.to_datetime(end_dates),
        "known_date": pd.to_datetime(known_dates),
    })
    return meta, np.vstack(sequences)


def build_templates_quantile(
    log_excess_df: pd.DataFrame,
    template_length: int,
    future_window: int,
    top_quantile: float = 0.2,
):
    """截面分位数标签的模板库：每个时点取“未来窗口表现前 top_quantile”的行业。

    与固定阈值标签的区别：阈值随每个时点的截面分布自动调整，
    解决“固定阈值在牛熊市不等价”的问题。
    同样带 known_date（标签兑现日），供 walk-forward 过滤。
    """
    df = log_excess_df.dropna()
    n = len(df)
    if n < template_length + future_window + 1:
        empty = pd.DataFrame({"industry": [], "end_date": pd.to_datetime([]),
                              "known_date": pd.to_datetime([])})
        return empty, np.empty((0, template_length))

    # sums[t] = sum(values[t : t+W])，index 与 df 对齐（df 无缺失，位置一致）
    sums = {}
    for industry in df.columns:
        values = df[industry].to_numpy(dtype=float)
        fs = np.convolve(values, np.ones(future_window), mode="valid")
        sums[industry] = fs
    sums_df = pd.DataFrame(sums, index=df.index[: n - future_window + 1])

    n_valid = sums_df.notna().sum(axis=1)
    k = (n_valid * top_quantile).round().clip(lower=1).astype(int)
    ranks = sums_df.rank(axis=1, ascending=False, na_option="keep")
    # k 按行（每个时点）变化，用 axis=0 对齐广播到各列
    mask = ranks.le(k, axis=0) & sums_df.notna()

    industries, end_dates, known_dates, sequences = [], [], [], []
    positions = np.arange(len(sums_df))
    for industry in df.columns:
        values = df[industry].to_numpy(dtype=float)
        idx = positions[mask[industry].to_numpy()]
        idx = idx[(idx >= template_length) & (idx + future_window - 1 <= n - 1)]
        for pos in idx:
            industries.append(industry)
            end_dates.append(df.index[pos])
            known_dates.append(df.index[pos + future_window - 1])
            sequences.append(values[pos - template_length : pos])

    if not sequences:
        empty = pd.DataFrame({"industry": [], "end_date": pd.to_datetime([]),
                              "known_date": pd.to_datetime([])})
        return empty, np.empty((0, template_length))

    meta = pd.DataFrame({
        "industry": industries,
        "end_date": pd.to_datetime(end_dates),
        "known_date": pd.to_datetime(known_dates),
    })
    return meta, np.vstack(sequences)


def template_stats(meta: pd.DataFrame, industries) -> pd.DataFrame:
    """统计每个行业的模板数量，用于判断阈值是否过严。"""
    counts = meta.groupby("industry").size().reindex(industries, fill_value=0)
    return counts.rename("templates").to_frame()
