"""波动率假说诊断：DTW 距离到底是在匹配形态，还是在挑低波动行业？

做法（对每个调仓日）：
  1. 取当前每个行业的 DTW 距离（walk-forward，与回测口径完全一致）；
  2. 取同一日每个行业的 20 日已实现波动率（对数超额收益的滚动标准差）；
  3. 两者做截面 Spearman 相关；
  4. 对所有调仓日取平均。

判读：
  > 0.5      波动率假说成立：距离基本是波动率的代理，应先做波动率标准化再匹配
  0.2 ~ 0.5  部分原因，需继续看距离与未来收益的关系
  < 0.2      波动率假说不成立，问题在模板定义 / 预处理 / 时间尺度

用法：
    python diagnostics.py
输出：
    outputs/vol_proxy_correlation.csv   逐调仓日相关系数
    outputs/vol_proxy_scatter.png       距离 vs 波动率散点（按日标准化后汇总）
"""
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config as C
from data_loader import load_prices
from dtw_matcher import get_dtw_scores
from preprocess import build_log_excess
from template_builder import build_templates
from validator import weekly_rebalance_dates

CHART_PATH = os.path.join(C.OUTPUT_DIR, "vol_proxy_scatter.png")
CSV_PATH = os.path.join(C.OUTPUT_DIR, "vol_proxy_correlation.csv")


def verdict(mean_corr: float) -> dict:
    if mean_corr > 0.5:
        return {
            "level": "strong",
            "title": "波动率假说成立",
            "detail": "DTW 距离很大程度上就是 20 日波动率的代理，形态匹配的成分很少。",
            "action": "先对序列做波动率标准化（除以自身滚动标准差，或整段 z-score）再送进 DTW，"
                      "然后重跑看 G0−G2 是否翻正。",
        }
    if mean_corr >= 0.2:
        return {
            "level": "partial",
            "title": "波动率是部分原因",
            "detail": "距离里既有形态信息也有幅度信息，两者混在一起。",
            "action": "看标准化前后 G0−G2 的变化；并检查 DTW 距离与未来收益的相关性。",
        }
    return {
        "level": "none",
        "title": "波动率假说不成立",
        "detail": "距离与波动率基本无关，问题不在幅度上。",
        "action": "回头查模板定义（“走强前夕”标签本身有没有预测力）、对数超额收益的预处理、"
                  "以及周频调仓与 20 日模板的时间尺度是否匹配。",
    }


def compute(
    log_excess_df: pd.DataFrame,
    template_meta: pd.DataFrame,
    template_matrix: np.ndarray,
    weekly_dates: pd.DatetimeIndex,
    template_length: int,
    radius: int,
    vol_window: int = 20,
    min_industries: int = 5,
    normalize: bool = False,
    vol_source: pd.DataFrame | None = None,
) -> dict:
    """逐调仓日计算 距离 vs 波动率 的截面 Spearman 相关。

    vol_source：算波动率用的序列，默认与匹配序列相同。做标准化对照时传原始序列，
    否则“波动率”也会被标准化，前后不可比。
    """
    vol = (vol_source if vol_source is not None else log_excess_df).rolling(vol_window).std()

    rows, points = [], []
    for date in weekly_dates[:-1]:
        scores = get_dtw_scores(
            log_excess_df, template_meta, template_matrix,
            date, template_length, radius, normalize,
        )
        if scores.empty or date not in vol.index:
            continue
        v = vol.loc[date].reindex(scores.index)
        common = v.dropna().index.intersection(scores.index)
        if len(common) < min_industries:
            continue

        corr = scores[common].corr(v[common], method="spearman")
        rows.append({
            "rebalance_date": date,
            "n_industries": len(common),
            "spearman": float(corr),
            "dist_mean": float(scores[common].mean()),
            "vol_mean": float(v[common].mean()),
        })

        # 按当日截面标准化，便于把所有调仓日画在同一张散点图上
        z_dist = (scores[common] - scores[common].mean()) / (scores[common].std() or 1.0)
        z_vol = (v[common] - v[common].mean()) / (v[common].std() or 1.0)
        points.append(pd.DataFrame({
            "rebalance_date": date,
            "industry": common,
            "z_dist": z_dist.values,
            "z_vol": z_vol.values,
        }))

    per_date = pd.DataFrame(rows)
    pts = pd.concat(points, ignore_index=True) if points else pd.DataFrame(
        columns=["rebalance_date", "industry", "z_dist", "z_vol"])

    if per_date.empty:
        summary = {"mean": float("nan"), "median": float("nan"), "n_dates": 0,
                   "share_above_0.5": float("nan"), "share_positive": float("nan")}
    else:
        summary = {
            "mean": float(per_date["spearman"].mean()),
            "median": float(per_date["spearman"].median()),
            "std": float(per_date["spearman"].std()),
            "n_dates": int(len(per_date)),
            "share_above_0.5": float((per_date["spearman"] > 0.5).mean()),
            "share_positive": float((per_date["spearman"] > 0).mean()),
        }

    summary.update(verdict(summary.get("mean", float("nan"))))
    return {"per_date": per_date, "points": pts, "summary": summary}


def plot_scatter(points: pd.DataFrame, summary: dict, path: str, dark: bool = False) -> None:
    fig, ax = plt.subplots(figsize=(9, 5.6))

    if not points.empty:
        ax.scatter(points["z_vol"], points["z_dist"], s=7, alpha=0.30,
                   color="#4f9cf9", edgecolors="none")
        # 分箱均值：看单调性更直观
        bins = np.quantile(points["z_vol"], np.linspace(0, 1, 11))
        bins = np.unique(bins)
        if len(bins) > 2:
            group = pd.cut(points["z_vol"], bins)
            binned = points.groupby(group, observed=True).agg(
                x=("z_vol", "mean"), y=("z_dist", "mean"))
            ax.plot(binned["x"], binned["y"], color="#f5a524", linewidth=2,
                    marker="o", markersize=4, label="binned mean")
        coef = np.polyfit(points["z_vol"], points["z_dist"], 1)
        xs = np.linspace(points["z_vol"].min(), points["z_vol"].max(), 50)
        ax.plot(xs, np.polyval(coef, xs), color="#ef6b6b", linewidth=1.4,
                linestyle="--", label=f"fit (slope {coef[0]:.2f})")
        ax.legend()

    ax.set_xlabel("20d realized volatility (z-scored within date)")
    ax.set_ylabel("DTW distance (z-scored within date)")
    ax.set_title(f"DTW distance vs volatility — mean cross-sectional Spearman = "
                 f"{summary.get('mean', float('nan')):.2f}")

    if dark:
        panel, line, text, muted = "#171b21", "#262c35", "#d7dde5", "#8b95a3"
        fig.patch.set_facecolor(panel)
        ax.set_facecolor(panel)
        ax.tick_params(colors=muted)
        ax.xaxis.label.set_color(muted)
        ax.yaxis.label.set_color(muted)
        ax.title.set_color(text)
        for spine in ax.spines.values():
            spine.set_color(line)
        ax.grid(color=line)
        legend = ax.legend()
        if legend:
            legend.get_frame().set_facecolor(panel)
            legend.get_frame().set_edgecolor(line)
            for t in legend.get_texts():
                t.set_color(text)

    fig.tight_layout()
    fig.savefig(path, dpi=130, facecolor=fig.get_facecolor())
    plt.close(fig)


def diagnose(dark: bool = False, plot_path: str = CHART_PATH) -> dict:
    """从库里读数据跑一遍完整诊断（Web 与命令行共用）。"""
    log_excess_df = build_log_excess(load_prices())
    meta, matrix = build_templates(
        log_excess_df, C.TEMPLATE_LENGTH, C.FUTURE_WINDOW, C.STRONG_THRESHOLD)
    weekly = weekly_rebalance_dates(log_excess_df.index)

    result = compute(log_excess_df, meta, matrix, weekly,
                     C.TEMPLATE_LENGTH, C.DTW_RADIUS, C.VOL_WINDOW)
    plot_scatter(result["points"], result["summary"], plot_path, dark=dark)
    os.makedirs(C.OUTPUT_DIR, exist_ok=True)
    if not result["per_date"].empty:
        result["per_date"].to_csv(CSV_PATH, index=False, encoding="utf-8-sig")
    return result


def write_markdown(summary: dict, table: pd.DataFrame | None, path: str) -> None:
    lines = [
        "# 波动率假说诊断",
        "",
        f"生成时间：{pd.Timestamp.now():%Y-%m-%d %H:%M}",
        "",
        "## 结论",
        "",
        f"**{summary['title']}**",
        "",
        f"- 截面 Spearman 均值：**{summary['mean']:.3f}**（中位数 {summary['median']:.3f}，"
        f"标准差 {summary.get('std', float('nan')):.3f}）",
        f"- 调仓日数量：{summary['n_dates']}",
        f"- 相关系数 > 0.5 的占比：{summary['share_above_0.5']:.1%}",
        f"- 相关系数为正的占比：{summary['share_positive']:.1%}",
        "",
        f"{summary['detail']}",
        "",
        f"建议：{summary['action']}",
        "",
    ]
    if table is not None:
        lines += [
            "## 标准化修正后的效果",
            "",
            "| 口径 | 阈值 | 模板数 | 距离~波动率相关 | G0-G2（全样本） | G0-G2（样本外） |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for _, r in table.iterrows():
            lines.append(
                f"| {r['口径']} | {r['阈值']:.4f} | {int(r['模板数'])} | "
                f"{r['距离~波动率相关']:.3f} | {r['G0-G2(全样本)']*100:.3f}% | "
                f"{r['G0-G2(样本外)']*100:.3f}% |")
        lines += [
            "",
            "说明：标准化只作用于匹配，收益一律回到原始对数超额收益口径；"
            "波动率标准化的阈值按“模板占比与原始口径一致”反推，避免量纲变化导致选样范围变化。",
            "",
        ]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def main() -> None:
    os.makedirs(C.OUTPUT_DIR, exist_ok=True)
    result = diagnose()
    s = result["summary"]
    table = None

    print(f"[诊断] 调仓日 {s['n_dates']} 个，波动率窗口 {C.VOL_WINDOW} 日")
    print(f"[诊断] 截面 Spearman 均值 = {s['mean']:.3f}  中位数 = {s['median']:.3f}  "
          f"标准差 = {s.get('std', float('nan')):.3f}")
    print(f"[诊断] 相关系数 > 0.5 的调仓日占比 = {s['share_above_0.5']:.1%}，"
          f"为正的占比 = {s['share_positive']:.1%}")
    print()
    print(f"结论：{s['title']}")
    print(f"  {s['detail']}")
    print(f"  下一步：{s['action']}")
    print()
    print(f"逐日明细：{CSV_PATH}")
    print(f"散点图：  {CHART_PATH}")

    if "--fix" in sys.argv:
        table = compare_fixes()

    report_path = os.path.join(C.OUTPUT_DIR, "vol_proxy_report.md")
    write_markdown(s, table, report_path)
    print(f"诊断报告：{report_path}")


def _diff(summary: pd.DataFrame) -> tuple[float, float]:
    full = summary[summary["sample"] == "全样本"].set_index("group")
    oos = summary[summary["sample"] == "样本外"].set_index("group")
    return (float(full.loc[0, "mean"] - full.loc[2, "mean"]),
            float(oos.loc[0, "mean"] - oos.loc[2, "mean"]))


def _forward_sums(df: pd.DataFrame, template_length: int, future_window: int) -> np.ndarray:
    """所有行业、所有时点的“未来 N 日累计”分布，用于按比例选阈值。"""
    out = []
    for industry in df.columns:
        values = df[industry].dropna().to_numpy(dtype=float)
        if len(values) < template_length + future_window + 1:
            continue
        sums = np.convolve(values, np.ones(future_window), mode="valid")
        out.append(sums[template_length : len(values) - future_window + 1])
    return np.concatenate(out) if out else np.array([])


def _threshold_for_rate(df: pd.DataFrame, template_length: int, future_window: int,
                        rate: float) -> float:
    """取一个阈值，使“走强”样本占比与原始口径相同（标准化会改变数值量纲）。"""
    sums = _forward_sums(df, template_length, future_window)
    if len(sums) == 0:
        return 0.0
    return float(np.quantile(sums, 1.0 - rate))


def compare_fixes() -> pd.DataFrame:
    """按判读标准，把三种口径都跑一遍：原始 / 窗口内 z-score / 滚动波动率标准化。

    两个公平性处理：
      1. 收益一律用原始对数超额收益计算（标准化只作用于匹配，不改变收益口径）；
      2. 波动率标准化会改变序列量纲，固定阈值 0.02 会选走大半样本，
         因此按“模板占比与原始口径相同”反推阈值。
    """
    from preprocess import build_log_excess, vol_normalize
    from validator import summarize, validate_signal
    from data_loader import load_prices

    L, W, R, G = C.TEMPLATE_LENGTH, C.FUTURE_WINDOW, C.DTW_RADIUS, C.N_GROUPS
    raw = build_log_excess(load_prices())
    weekly = weekly_rebalance_dates(raw.index)
    base_sums = _forward_sums(raw, L, W)
    rate = float((base_sums > C.STRONG_THRESHOLD).mean())
    print(f"\n[修正对比] 三种口径重跑（原始阈值 {C.STRONG_THRESHOLD} 选出 {rate:.1%} 的窗口）")

    rows = []

    def _run(label: str, match_df: pd.DataFrame, threshold: float, normalize: bool) -> None:
        dates = weekly_rebalance_dates(match_df.index)
        meta, matrix = build_templates(match_df, L, W, threshold)
        corr = compute(match_df, meta, matrix, dates, L, R, C.VOL_WINDOW,
                       normalize=normalize, vol_source=raw)["summary"]["mean"]
        res = validate_signal(match_df, meta, matrix, dates, L, R, G,
                              normalize, return_df=raw)
        diff, oos_diff = _diff(summarize(res, C.OOS_START))
        rows.append({"口径": label, "阈值": round(threshold, 4), "模板数": len(meta),
                     "距离~波动率相关": corr,
                     "G0-G2(全样本)": diff, "G0-G2(样本外)": oos_diff})
        print(f"  {label:<20s} 阈值={threshold:7.4f} 模板={len(meta):5d} "
              f"相关={corr:5.3f}  G0-G2={diff*100:7.3f}%  样本外={oos_diff*100:7.3f}%")

    _run("原始（无标准化）", raw, C.STRONG_THRESHOLD, normalize=False)
    _run("z-score（序列内）", raw, C.STRONG_THRESHOLD, normalize=True)

    norm = vol_normalize(raw, C.VOL_NORM_WINDOW).dropna()
    norm_threshold = _threshold_for_rate(norm, L, W, rate)
    _run(f"波动率标准化({C.VOL_NORM_WINDOW}日)", norm, norm_threshold, normalize=False)

    table = pd.DataFrame(rows)
    path = os.path.join(C.OUTPUT_DIR, "vol_proxy_fix_comparison.csv")
    table.to_csv(path, index=False, encoding="utf-8-sig")
    print(f"\n对比结果已保存：{path}")

    best = table.loc[table["G0-G2(全样本)"].idxmax()]
    if best["G0-G2(全样本)"] > 0.005:
        print(f"修正后最好口径为「{best['口径']}」，G0-G2 = "
              f"{best['G0-G2(全样本)'] * 100:.3f}%/周，样本外 "
              f"{best['G0-G2(样本外)'] * 100:.3f}%/周。")
    else:
        print("三种口径的 G0-G2 都接近 0，标准化救不活这个信号："
              "问题不在幅度，更可能在模板定义或时间尺度。")
    return table


if __name__ == "__main__":
    main()
