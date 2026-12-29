"""Phase 1 主入口：数据 → 预处理 → 模板库 → DTW 匹配 → 分组验证 → 报告。"""
import os
import sys
import time

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config as C
import db
from data_loader import load_prices, sync_latest
from dtw_matcher import get_dtw_scores  # noqa: F401  (供调试/复用)
from preprocess import build_log_excess
from template_builder import build_templates, template_stats
from validator import (
    plot_cumulative,
    summarize,
    validate_signal,
    weekly_rebalance_dates,
    write_report,
)


def threshold_sensitivity(log_excess_df: pd.DataFrame, thresholds) -> pd.DataFrame:
    """只统计模板数量，跑一遍看看阈值是否过严（不跑回测）。"""
    rows = []
    for threshold in thresholds:
        meta, _ = build_templates(
            log_excess_df, C.TEMPLATE_LENGTH, C.FUTURE_WINDOW, threshold
        )
        counts = meta.groupby("industry").size().reindex(log_excess_df.columns, fill_value=0)
        rows.append({
            "threshold": threshold,
            "total": int(counts.sum()),
            "min_per_industry": int(counts.min()),
        })
    return pd.DataFrame(rows)


def main(skip_sync: bool = False) -> None:
    start = time.time()
    os.makedirs(C.OUTPUT_DIR, exist_ok=True)

    # 1. 数据层：增量拉取最新 → 落库 → 从库读宽表
    db.init_schema()
    if not skip_sync:
        sync_latest()
    price_df = load_prices()
    print(f"[数据] 覆盖 {price_df.index.min().date()} ~ {price_df.index.max().date()}，"
          f"{price_df.shape[1]} 个行业，缺失值 {int(price_df.isna().sum().sum())}")

    # 2. 预处理层
    log_excess_df = build_log_excess(price_df)
    print(f"[预处理] log_excess_df 形状={log_excess_df.shape}，"
          f"日收益标准差均值={log_excess_df.std().mean():.5f}")

    # 3. 模板库层
    template_meta, template_matrix = build_templates(
        log_excess_df, C.TEMPLATE_LENGTH, C.FUTURE_WINDOW, C.STRONG_THRESHOLD
    )
    counts = template_stats(template_meta, log_excess_df.columns)
    print(f"[模板] 共 {len(template_meta)} 个模板（阈值 {C.STRONG_THRESHOLD}）")
    print(counts.T.to_string())
    if counts["templates"].min() < C.MIN_TEMPLATES_PER_INDUSTRY:
        print(f"[模板] 警告：有行业模板数 < {C.MIN_TEMPLATES_PER_INDUSTRY}，阈值可能过严")

    sensitivity = threshold_sensitivity(log_excess_df, [0.01, 0.02, 0.03, 0.05, 0.08])
    print("[模板] 阈值敏感性：")
    print(sensitivity.to_string(index=False))

    # 4~5. DTW 匹配 + 分组验证
    weekly_dates = weekly_rebalance_dates(log_excess_df.index)
    print(f"[验证] 调仓日 {len(weekly_dates)} 个，"
          f"{weekly_dates[0].date()} ~ {weekly_dates[-1].date()}")

    results = validate_signal(
        log_excess_df, template_meta, template_matrix, weekly_dates,
        C.TEMPLATE_LENGTH, C.DTW_RADIUS, C.N_GROUPS,
    )
    if results.empty:
        raise SystemExit("没有产生任何有效的调仓日结果：模板或数据不足。")

    # 稳健性检验：序列 z-score 标准化后重跑（排除“距离只是波动率代理”）
    robust_results = validate_signal(
        log_excess_df, template_meta, template_matrix, weekly_dates,
        C.TEMPLATE_LENGTH, C.DTW_RADIUS, C.N_GROUPS, normalize=True,
    )
    robust_summary = summarize(robust_results, C.OOS_START)
    robust_full = robust_summary[robust_summary["sample"] == "全样本"].set_index("group")
    robust_oos = robust_summary[robust_summary["sample"] == "样本外"].set_index("group")
    robustness = {
        "diff": float(robust_full.loc[0, "mean"] - robust_full.loc[2, "mean"]),
        "oos_diff": float(robust_oos.loc[0, "mean"] - robust_oos.loc[2, "mean"]),
    }

    # 对照实验：只用“结束日早于调仓日”过滤（标签窗口可能压进被测未来一周）
    leaky_meta = template_meta.assign(known_date=template_meta["end_date"])
    leaky_results = validate_signal(
        log_excess_df, leaky_meta, template_matrix, weekly_dates,
        C.TEMPLATE_LENGTH, C.DTW_RADIUS, C.N_GROUPS,
    )
    leaky_summary = summarize(leaky_results, C.OOS_START)
    leaky_full = leaky_summary[leaky_summary["sample"] == "全样本"].set_index("group")
    leaky_oos = leaky_summary[leaky_summary["sample"] == "样本外"].set_index("group")
    robustness["leaky_diff"] = float(leaky_full.loc[0, "mean"] - leaky_full.loc[2, "mean"])
    robustness["leaky_oos_diff"] = float(leaky_oos.loc[0, "mean"] - leaky_oos.loc[2, "mean"])

    # 6. 输出报告
    n_rebalance = int(results["rebalance_date"].nunique())
    results_path = os.path.join(C.OUTPUT_DIR, "group_results.csv")
    summary_path = os.path.join(C.OUTPUT_DIR, "group_summary.csv")
    chart_path = os.path.join(C.OUTPUT_DIR, "cumulative_returns.png")
    report_path = os.path.join(C.OUTPUT_DIR, "validation_report.md")

    results.to_csv(results_path, index=False, encoding="utf-8-sig")
    summary = summarize(results, C.OOS_START)
    summary.to_csv(summary_path, index=False, encoding="utf-8-sig")
    plot_cumulative(results, chart_path)

    params = {
        "START_DATE": C.START_DATE,
        "END_DATE": price_df.index.max().date().isoformat(),
        "TEMPLATE_LENGTH": C.TEMPLATE_LENGTH,
        "FUTURE_WINDOW": C.FUTURE_WINDOW,
        "STRONG_THRESHOLD": C.STRONG_THRESHOLD,
        "DTW_RADIUS": C.DTW_RADIUS,
        "N_GROUPS": C.N_GROUPS,
        "OOS_START": C.OOS_START,
    }
    metrics = write_report(
        summary, results, counts["templates"], sensitivity, params, report_path, robustness
    )

    # 7. 结果落库（页面上可以按 id 回看任意一次回测）
    run_payload = {**params, **metrics, "robustness": robustness,
                   "templates": int(len(template_meta)), "n_rebalance": int(n_rebalance)}
    run_id = db.create_run(run_payload)
    db.save_groups(run_id, results)
    db.finish_run(run_id, metrics)

    print("\n===== 分组汇总（周均超额收益）=====")
    print(summary.to_string(index=False))
    print("\n===== 验收指标 =====")
    print(f"Group 0 周均超额：{metrics['group0_mean'] * 100:.3f}%")
    print(f"Group 2 周均超额：{metrics['group2_mean'] * 100:.3f}%")
    print(f"Group 0 - Group 2：{metrics['diff_0_2'] * 100:.3f}% / 周")
    print(f"样本外 Group 0 - Group 2：{metrics['oos_diff_0_2'] * 100:.3f}% / 周")
    print(f"对照（有前视偏差口径）：{robustness['leaky_diff'] * 100:.3f}% / 周")
    print(f"稳健性（z-score 标准化）：{robustness['diff'] * 100:.3f}% / 周")
    print(f"通过：标准1={metrics['passed_1']}  标准2={metrics['passed_2']}  "
          f"标准3={metrics['passed_3']}")
    print(f"\n输出文件：\n  {results_path}\n  {summary_path}\n  {chart_path}\n  {report_path}")
    print(f"回测结果已存库，run_id={run_id}")
    print(f"耗时 {time.time() - start:.1f}s")


if __name__ == "__main__":
    main(skip_sync="--no-sync" in sys.argv)
