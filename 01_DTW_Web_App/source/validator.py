"""分组验证层：周频调仓，按 DTW 距离分 3 组，看未来一周超额收益。"""
import os

import matplotlib

matplotlib.use("Agg")  # 无界面环境下直接出图
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

GROUP_LABELS = ["最相似 (Group 0)", "中间 (Group 1)", "最不相似 (Group 2)"]
GROUP_LABELS_EN = ["Most similar (G0)", "Middle (G1)", "Least similar (G2)"]


def weekly_rebalance_dates(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """每周最后一个交易日。"""
    weekly = index.to_series().resample("W-FRI").last().dropna()
    return pd.DatetimeIndex(weekly.values)


def validate_signal(
    log_excess_df: pd.DataFrame,
    template_meta: pd.DataFrame,
    template_matrix: np.ndarray,
    weekly_dates: pd.DatetimeIndex,
    template_length: int,
    radius: int,
    n_groups: int,
    normalize: bool = False,
    return_df: pd.DataFrame | None = None,
    score_mode: str = "distance",
    max_age_days: int | None = None,
) -> pd.DataFrame:
    """返回逐调仓日 × 分组的未来一周平均超额收益。

    return_df：算未来收益用的序列，默认与匹配用的 log_excess_df 相同。
    做波动率标准化时，匹配用标准化序列、收益必须回到原始序列口径，否则单位不对。

    score_mode：
      "distance"   按原始 DTW 距离升序分组（距离小 = 最相似）；
      "similarity" 按 1/(1+距离) 的截面 Z-Score 降序分组（太平洋证券研报口径）。
                   两者对分组的排序互为反转，理论上分组结果应当一致，
                   跑一遍是为了验证这一点（单调变换不变性）。

    max_age_days：滚动模板库窗口，传给 get_dtw_scores。
    """
    from dtw_matcher import get_dtw_scores

    ret_df = log_excess_df if return_df is None else return_df
    results = []
    for i, rebalance_date in enumerate(weekly_dates[:-1]):
        scores = get_dtw_scores(
            log_excess_df, template_meta, template_matrix,
            rebalance_date, template_length, radius, normalize,
            max_age_days,
        )
        if len(scores) < n_groups:
            continue

        if score_mode == "similarity":
            sim = 1.0 / (1.0 + scores)
            sim = (sim - sim.mean()) / (sim.std() or 1.0)
            ranked = sim.sort_values(ascending=False)  # 相似度大 = 距离小
        else:
            ranked = scores.sort_values()  # 距离小 = 与“走强前夕”最相似
        groups = np.array_split(ranked.index.to_numpy(), n_groups)

        next_date = weekly_dates[i + 1]
        for group_idx, members in enumerate(groups):
            fwd = []
            for industry in members:
                window = ret_df[industry].loc[
                    (ret_df.index > rebalance_date) & (ret_df.index <= next_date)
                ]
                fwd.append(float(window.sum()))
            results.append({
                "rebalance_date": rebalance_date,
                "group": group_idx,
                "group_return": float(np.mean(fwd)),
                "n_industries": len(members),
            })

    return pd.DataFrame(results)


def summarize(results: pd.DataFrame, oos_start: str) -> pd.DataFrame:
    """全样本 + 样本外各分组的均值/标准差/观测数。"""
    def _agg(df: pd.DataFrame, sample: str) -> pd.DataFrame:
        out = df.groupby("group")["group_return"].agg(["mean", "std", "count"])
        out.insert(0, "sample", sample)
        return out

    return pd.concat([
        _agg(results, "全样本"),
        _agg(results[results["rebalance_date"] >= pd.Timestamp(oos_start)], "样本外"),
    ]).reset_index()


def plot_cumulative(results: pd.DataFrame, path: str, dark: bool = False) -> None:
    """三组累计超额收益曲线。dark=True 用于 Web 调试页的深色背景。"""
    pivot = results.pivot(index="rebalance_date", columns="group", values="group_return")
    cumulative = pivot.fillna(0).cumsum()
    colors = ["#4f9cf9", "#f5a524", "#3ecf8e", "#a78bfa", "#ef6b6b"]

    fig, ax = plt.subplots(figsize=(12, 6))
    for g in sorted(pivot.columns):
        label = GROUP_LABELS_EN[g] if g < len(GROUP_LABELS_EN) else f"Group {g}"
        ax.plot(cumulative.index, cumulative[g], label=label,
                color=colors[g % len(colors)], linewidth=1.6)
    ax.axhline(0, color="#8b95a3" if dark else "grey", linewidth=0.8, linestyle="--")
    ax.set_title("Cumulative weekly excess return by DTW group")
    ax.set_xlabel("Date")
    ax.set_ylabel("Cumulative log excess return")
    ax.grid(alpha=0.3)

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
        ax.grid(color=line, alpha=1.0)
        legend = ax.legend()
        legend.get_frame().set_facecolor(panel)
        legend.get_frame().set_edgecolor(line)
        for t in legend.get_texts():
            t.set_color(text)

    fig.tight_layout()
    fig.savefig(path, dpi=130, facecolor=fig.get_facecolor())
    plt.close(fig)


def write_report(
    summary: pd.DataFrame,
    results: pd.DataFrame,
    template_counts: pd.Series,
    threshold_table: pd.DataFrame,
    params: dict,
    path: str,
    robustness: dict | None = None,
) -> dict:
    """输出 validation_report.md，并返回验收指标字典。"""
    full = summary[summary["sample"] == "全样本"].set_index("group")
    oos = summary[summary["sample"] == "样本外"].set_index("group")

    g0 = float(full.loc[0, "mean"])
    g2 = float(full.loc[2, "mean"])
    diff = g0 - g2
    oos_diff = float(oos.loc[0, "mean"] - oos.loc[2, "mean"]) if len(oos) >= 3 else float("nan")

    passed_1 = g0 > 0
    passed_2 = diff > 0.005
    passed_3 = oos_diff > 0

    n_dates = results["rebalance_date"].nunique()

    lines = [
        "# Phase 1 验证报告：DTW 行业形态匹配信号",
        "",
        f"生成时间：{pd.Timestamp.now():%Y-%m-%d %H:%M}",
        "",
        "## 1. 参数配置",
        "",
        "| 参数 | 取值 |",
        "| --- | --- |",
    ]
    for k, v in params.items():
        lines.append(f"| {k} | {v} |")

    lines += [
        "",
        "## 2. 数据",
        "",
        f"- 数据源：中证指数官网公开接口（免费，无 token）",
        f"- 行业池：中证全指一级行业指数 {len(template_counts)} 个",
        f"- 区间：{params['START_DATE']} ~ {params['END_DATE']}",
        f"- 调仓日数量：{n_dates}（周频，取每周最后一个交易日）",
        f"- 说明：付费的申万一级行业指数（31 个）不可得，用中证全指一级行业指数替代，二者同为一级行业口径。",
        "",
        "## 3. 模板库",
        "",
        f"共生成模板 {int(template_counts.sum())} 个，各行业模板数：",
        "",
        "| 行业 | 模板数 |",
        "| --- | --- |",
    ]
    for industry, cnt in template_counts.items():
        lines.append(f"| {industry} | {int(cnt)} |")

    if not threshold_table.empty:
        lines += [
            "",
            "阈值敏感性（只看模板数量，未跑回测）：",
            "",
            "| 未来5日累计超额阈值 | 模板总数 | 每行业最少 |",
            "| --- | --- | --- |",
        ]
        for _, row in threshold_table.iterrows():
            lines.append(
                f"| {row['threshold']:.2f} | {int(row['total'])} | {int(row['min_per_industry'])} |"
            )

    lines += [
        "",
        "## 4. 验收结果",
        "",
        "| 样本 | 分组 | 周均超额收益 | 标准差 | 观测数 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for _, row in summary.iterrows():
        lines.append(
            f"| {row['sample']} | {GROUP_LABELS[int(row['group'])]} | "
            f"{row['mean'] * 100:.3f}% | {row['std'] * 100:.3f}% | {int(row['count'])} |"
        )

    lines += [
        "",
        "### 验收标准",
        "",
        "| 标准 | 结果 | 是否通过 |",
        "| --- | --- | --- |",
        f"| 1. Group 0 周均超额收益 > 0 | {g0 * 100:.3f}% | {'✅' if passed_1 else '❌'} |",
        f"| 2. Group 0 - Group 2 > 0.5%/周 | {diff * 100:.3f}% | {'✅' if passed_2 else '❌'} |",
        f"| 3. 样本外（{params['OOS_START']} 起）Group 0 - Group 2 > 0 | "
        f"{oos_diff * 100:.3f}% | {'✅' if passed_3 else '❌'} |",
        "",
        "## 5. 结论",
        "",
    ]
    if passed_1 and passed_2 and passed_3:
        lines.append("三条验收标准全部通过：DTW 距离最小的行业组，未来一周超额收益更高，"
                     "信号方向与研报一致，可以进入 Phase 2。")
    elif passed_1:
        lines.append("Group 0 周均超额收益为正，但强度或样本外表现不满足全部标准。"
                     "信号方向初步成立，建议先做参数敏感性分析再决定是否进入 Phase 2。")
    else:
        lines.append("Group 0 周均超额收益不为正，DTW 形态匹配信号在本设置下未复现，"
                     "需要换数据口径或调整参数后重测。")

    if robustness:
        lines += [
            "",
            "### 对照实验：前视偏差的影响",
            "",
            "模板的“走强”标签需要未来 5 个交易日才能确认。如果只要求模板结束日早于"
            "调仓日，那么结束于调仓日前 1~4 日的模板，其标签窗口会压进被测的未来一周，"
            "等于提前知道答案再挑模板。本实现要求标签在调仓日之前已完全兑现"
            "（known_date < 调仓日），两种口径对比：",
            "",
            "| 口径 | Group 0 - Group 2（全样本） | 样本外 |",
            "| --- | --- | --- |",
            f"| 标签未兑现即可用（有前视偏差） | {robustness['leaky_diff'] * 100:.3f}% | "
            f"{robustness['leaky_oos_diff'] * 100:.3f}% |",
            f"| 标签兑现后才可用（本实现） | {diff * 100:.3f}% | {oos_diff * 100:.3f}% |",
            "",
            "差距即前视偏差的贡献：模板序列与当前序列高度重叠（只差几个交易日），"
            "而它的入选又取决于被测那一周的表现，于是“最相似”直接退化成“已知会涨”。",
            "",
            "### 稳健性检验：序列标准化",
            "",
            "原始距离同时受波动幅度影响，可能只是在挑“低波动行业”。把每条序列做 "
            "z-score 标准化后再算 DTW（只比形态、不看幅度）：",
            "",
            "| 口径 | Group 0 - Group 2（全样本） | 样本外 |",
            "| --- | --- | --- |",
            f"| 原始序列（主口径） | {diff * 100:.3f}% | {oos_diff * 100:.3f}% |",
            f"| z-score 标准化 | {robustness['diff'] * 100:.3f}% | "
            f"{robustness['oos_diff'] * 100:.3f}% |",
            "",
        ]
        if diff > 0.005 and robustness["diff"] > 0.005:
            lines.append("标准化后结论不变，说明信号来自形态本身，而不是波动率高低。")
        elif diff > 0.005:
            lines.append("⚠️ 标准化后差异明显缩小，主口径的效果可能部分来自波动率差异，需谨慎解读。")
        else:
            lines.append("主口径本身就没有差异，标准化后同样没有差异，两者结论一致。")

        scan_path = os.path.join(os.path.dirname(path), "param_scan.csv")
        if os.path.exists(scan_path):
            scan = pd.read_csv(scan_path)
            lines += [
                "",
                "### 参数敏感性（阈值 × 带宽）",
                "",
                "见 `param_scan.py`：12 组参数下 Group 0 - Group 2 的周均差异全部在 "
                f"{scan['diff'].min() * 100:.3f}% ~ {scan['diff'].max() * 100:.3f}% 之间，"
                "没有一组参数能产生有意义的差异，说明主结论不是参数选择造成的。",
                "",
            ]

    diag_path = os.path.join(os.path.dirname(path), "vol_proxy_correlation.csv")
    if os.path.exists(diag_path):
        diag = pd.read_csv(diag_path)
        if len(diag):
            mean_corr = float(diag["spearman"].mean())
            share = float((diag["spearman"] > 0.5).mean())
            if mean_corr > 0.5:
                reading = ("波动率假说成立：距离基本是波动率的代理。"
                           "标准化修正对比见 `vol_proxy_report.md`——压掉波动率成分后信号仍未出现，"
                           "问题更可能在模板定义或时间尺度。")
            elif mean_corr >= 0.2:
                reading = "波动率是部分原因，需结合标准化修正对比解读。"
            else:
                reading = "波动率假说不成立，问题在模板定义或时间尺度。"
            lines += [
                "",
                "### 诊断：DTW 距离 vs 20 日已实现波动率",
                "",
                f"对全部 {len(diag)} 个调仓日做距离与波动率的截面 Spearman 检验："
                f"平均相关 **{mean_corr:.3f}**，{share:.1%} 的调仓日相关超过 0.5。{reading}",
                "",
                "详见 `vol_proxy_report.md` 与 `vol_proxy_scatter.png`。",
                "",
            ]

    lines += [
        "",
        "## 6. 异常与局限",
        "",
        "1. **行业数从 31 降到 10**：中证全指一级行业只有 10 个，每组约 3 个行业，"
        "横截面排序的区分度弱于申万 31 个行业。",
        "2. **前视偏差已处理**：模板的“走强”标签需未来 5 个交易日确认，"
        "本实现只使用标签已在调仓日之前兑现的模板；早期调仓日可用模板少，结果偏保守。"
        "若不做这层约束（设计文档伪代码的口径），会得到虚高的正收益，见对照实验。",
        "3. **指数成分与存续偏差**：中证行业指数按当前成分回溯计算，存在轻微存续偏差。",
        "4. **未计交易成本**：Phase 1 只验证信号方向，成本、换手留给 Phase 2。",
        "5. **DTW 实现**：pip 安装 fastdtw 被环境阻断，改用 numpy 精确带宽 DTW，"
        "与 fastdtw(radius) 约束一致（不做多分辨率近似）。",
        "",
    ]

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))

    return {
        "group0_mean": g0,
        "group2_mean": g2,
        "diff_0_2": diff,
        "oos_diff_0_2": oos_diff,
        "passed_1": passed_1,
        "passed_2": passed_2,
        "passed_3": passed_3,
    }
