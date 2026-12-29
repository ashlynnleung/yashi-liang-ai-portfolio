"""验证计划三步走（第四步条件触发，见 README/报告）：

  第一步  相似度变换：分组依据从原始 DTW 距离换成 1/(1+距离) 的截面 Z-Score
          （太平洋证券研报口径），检验分组结构对距离单调变换是否稳健。
  第二步  时间尺度矩阵：模板长度 10/20/40 × 未来窗口 3/5/10 共 9 组，
          预处理统一 60 日波动率标准化，记录全样本/样本外 G0−G2 与同号性。
  第三步  分位数标签（前 20%）+ 滚动模板库（最近 5 年），在第二步确定的时间尺度上跑。

统一口径：
  - 匹配可以用标准化序列，未来收益一律用原始对数超额收益（return_df=raw）；
  - 波动率标准化改变量纲，固定阈值 0.02 不可跨口径比较，
    因此每个组合的阈值按“走强样本占比与该窗口原始口径一致”反推；
  - 模板一律 walk-forward（known_date < 调仓日）。

用法：python plan_steps.py            # 跑全部三步（约 4~6 分钟）
      python plan_steps.py --step1    # 只跑第一步
"""
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config as C
from data_loader import load_prices
from diagnostics import _forward_sums
from preprocess import build_log_excess, vol_normalize
from template_builder import build_templates, build_templates_quantile
from validator import summarize, validate_signal, weekly_rebalance_dates

RADIUS = C.DTW_RADIUS
N_GROUPS = C.N_GROUPS
OOS = C.OOS_START
ROLL_DAYS = 1826          # 滚动模板库：最近 5 年（含闰年）
LABEL_QUANTILE = 0.2      # 分位数标签：前 20%
REPORT = os.path.join(C.OUTPUT_DIR, "plan_steps_report.md")


def _diff(summary: pd.DataFrame) -> tuple[float, float]:
    full = summary[summary["sample"] == "全样本"].set_index("group")
    oos = summary[summary["sample"] == "样本外"].set_index("group")
    return (float(full.loc[0, "mean"] - full.loc[2, "mean"]),
            float(oos.loc[0, "mean"] - oos.loc[2, "mean"]))


def _run(label: str, match_df, meta, matrix, dates, L, return_df,
         score_mode="distance", max_age_days=None) -> dict:
    res = validate_signal(match_df, meta, matrix, dates, L, RADIUS, N_GROUPS,
                          return_df=return_df, score_mode=score_mode,
                          max_age_days=max_age_days)
    diff, oos_diff = _diff(summarize(res, OOS))
    return {"label": label, "templates": len(meta), "n_rebalance": res["rebalance_date"].nunique(),
            "diff": diff, "oos_diff": oos_diff, "results": res}


def step1(raw, dates) -> dict:
    print("== 第一步：相似度变换（1/(1+距离) 截面 Z-Score）==")
    L = C.TEMPLATE_LENGTH
    meta, matrix = build_templates(raw, L, C.FUTURE_WINDOW, C.STRONG_THRESHOLD)

    base = _run("原始距离", raw, meta, matrix, dates, L, raw, "distance")
    sim = _run("相似度 Z-Score", raw, meta, matrix, dates, L, raw, "similarity")

    # 逐（调仓日, 分组）比对两组结果
    m = base["results"].merge(sim["results"], on=["rebalance_date", "group"],
                              suffixes=("_base", "_sim"))
    max_gap = float((m["group_return_base"] - m["group_return_sim"]).abs().max())
    same_groups = bool(np.isclose(max_gap, 0.0, atol=1e-12))

    print(f"  原始距离     G0−G2 = {base['diff'] * 100:7.3f}%/周（样本外 {base['oos_diff'] * 100:7.3f}%）")
    print(f"  相似度分数   G0−G2 = {sim['diff'] * 100:7.3f}%/周（样本外 {sim['oos_diff'] * 100:7.3f}%）")
    print(f"  逐组收益最大差异 = {max_gap:.2e}  → 分组{'完全一致' if same_groups else '发生了变化'}")
    print("  说明：1/(1+d) 是 d 的严格单调递减变换，截面 Z-Score 是线性（保序）变换，")
    print("        因此按分数降序分组与按距离升序分组在数学上是同一个分组。")
    return {"base": base, "sim": sim, "max_gap": max_gap, "same_groups": same_groups}


def step2(raw, norm) -> pd.DataFrame:
    print("\n== 第二步：时间尺度矩阵（模板长度 × 未来窗口，60 日波动率标准化）==")
    rows = []
    for L in (10, 20, 40):
        for W in (3, 5, 10):
            t0 = time.time()
            rate = float((_forward_sums(raw, L, W) > C.STRONG_THRESHOLD).mean())
            norm_sums = _forward_sums(norm, L, W)
            if len(norm_sums) == 0 or rate <= 0 or rate >= 1:
                continue
            threshold = float(np.quantile(norm_sums, 1.0 - rate))
            meta, matrix = build_templates(norm, L, W, threshold)
            dates = weekly_rebalance_dates(norm.index)
            r = _run(f"L{L}/W{W}", norm, meta, matrix, dates, L, raw)
            same_sign = bool(np.sign(r["diff"]) == np.sign(r["oos_diff"])
                             and r["diff"] != 0 and r["oos_diff"] != 0)
            rows.append({"template_length": L, "future_window": W,
                         "threshold": round(threshold, 4), "strong_rate": round(rate, 4),
                         "templates": r["templates"], "n_rebalance": r["n_rebalance"],
                         "diff": r["diff"], "oos_diff": r["oos_diff"],
                         "same_sign": same_sign,
                         "seconds": round(time.time() - t0, 1)})
            print(f"  L{L:2d}/W{W:2d}  阈值={threshold:7.4f} 模板={r['templates']:5d} "
                  f"G0−G2={r['diff'] * 100:7.3f}%  样本外={r['oos_diff'] * 100:7.3f}%  "
                  f"同号={'是' if same_sign else '否'}  ({rows[-1]['seconds']}s)")

    table = pd.DataFrame(rows)
    path = os.path.join(C.OUTPUT_DIR, "time_scale_matrix.csv")
    table.to_csv(path, index=False, encoding="utf-8-sig")
    n_same = int(table["same_sign"].sum())
    print(f"  → 9 组中全样本/样本外同号：{n_same} 组；明细 {path}")
    return table


def step3(raw, norm, matrix_table: pd.DataFrame) -> pd.DataFrame:
    print("\n== 第三步：分位数标签（前 20%）+ 滚动模板库（最近 5 年）==")
    rows = []

    def _run3(label, L, W, max_age_days):
        t0 = time.time()
        meta, matrix = build_templates_quantile(norm, L, W, LABEL_QUANTILE)
        dates = weekly_rebalance_dates(norm.index)
        r = _run(f"{label} L{L}/W{W}", norm, meta, matrix, dates, L, raw,
                 max_age_days=max_age_days)
        rows.append({"variant": label, "template_length": L, "future_window": W,
                     "templates": r["templates"], "n_rebalance": r["n_rebalance"],
                     "diff": r["diff"], "oos_diff": r["oos_diff"],
                     "seconds": round(time.time() - t0, 1)})
        print(f"  {label:<14s} L{L:2d}/W{W:2d} 模板={r['templates']:5d} "
              f"G0−G2={r['diff'] * 100:7.3f}%  样本外={r['oos_diff'] * 100:7.3f}%  "
              f"({rows[-1]['seconds']}s)")

    # 基准时间尺度 20/5
    _run3("全量库", 20, 5, None)
    _run3("滚动5年库", 20, 5, ROLL_DAYS)

    # 第二步里全样本 G0−G2 最好的组合（若与 20/5 不同），补跑一次
    if not matrix_table.empty:
        best = matrix_table.loc[matrix_table["diff"].idxmax()]
        L, W = int(best["template_length"]), int(best["future_window"])
        if (L, W) != (20, 5):
            _run3("全量库", L, W, None)
            _run3("滚动5年库", L, W, ROLL_DAYS)

    table = pd.DataFrame(rows)
    path = os.path.join(C.OUTPUT_DIR, "step3_quantile_rolling.csv")
    table.to_csv(path, index=False, encoding="utf-8-sig")
    print(f"  → 明细 {path}")
    return table


def write_report(step1_res, matrix_table, step3_table) -> None:
    lines = [
        "# 验证计划执行报告（相似度变换 → 时间尺度 → 标签与模板库）",
        "",
        f"生成时间：{pd.Timestamp.now():%Y-%m-%d %H:%M}",
        "",
        "## 第一步：相似度变换",
        "",
    ]
    if step1_res:
        b, s = step1_res["base"], step1_res["sim"]
        lines += [
            "| 分组依据 | G0−G2（全样本） | 样本外 |",
            "| --- | --- | --- |",
            f"| 原始 DTW 距离 | {b['diff'] * 100:.3f}% | {b['oos_diff'] * 100:.3f}% |",
            f"| 1/(1+距离) 截面 Z-Score（研报口径） | {s['diff'] * 100:.3f}% | {s['oos_diff'] * 100:.3f}% |",
            "",
            f"逐（调仓日, 分组）收益最大差异 {step1_res['max_gap']:.1e}："
            f"{'分组完全一致。' if step1_res['same_groups'] else '分组发生了变化！'}",
            "",
            "原因：1/(1+d) 是 d 的严格单调递减变换，截面 Z-Score 是线性保序变换，"
            "两者复合仍单调，因此按分数降序分组与按距离升序分组是同一个分组。"
            "这确认了基线的干净性：后续改标签、改模板库时，任何变化都可归因于改动本身，"
            "而不是距离变换的副作用。",
            "",
        ]
    if not matrix_table.empty:
        lines += ["## 第二步：时间尺度矩阵（60 日波动率标准化）", "",
                  "| 模板长度 | 未来窗口 | 阈值 | 走强率 | 模板数 | G0−G2（全样本） | 样本外 | 同号 |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for _, r in matrix_table.iterrows():
            lines.append(
                f"| {int(r['template_length'])} | {int(r['future_window'])} | "
                f"{r['threshold']:.4f} | {r['strong_rate']:.1%} | {int(r['templates'])} | "
                f"{r['diff'] * 100:.3f}% | {r['oos_diff'] * 100:.3f}% | "
                f"{'是' if r['same_sign'] else '否'} |")
        n_same = int(matrix_table["same_sign"].sum())
        best = matrix_table.loc[matrix_table["diff"].idxmax()]
        lines += [
            "",
            f"9 组中全样本/样本外同号：**{n_same} 组**。"
            + ("没有任何时间尺度让信号方向稳定为正，时间尺度假说被干净排除。"
               if n_same == 0 and float(matrix_table["diff"].max()) <= 0.005 else
               f"全样本最好组合为 L{int(best['template_length'])}/W{int(best['future_window'])}"
               f"（{best['diff'] * 100:.3f}%/周）。"),
            "",
        ]
    if not step3_table.empty:
        lines += ["## 第三步：分位数标签（前 20%）+ 滚动模板库（最近 5 年）", "",
                  "| 变体 | 模板长度 | 未来窗口 | 模板数 | G0−G2（全样本） | 样本外 |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for _, r in step3_table.iterrows():
            lines.append(
                f"| {r['variant']} | {int(r['template_length'])} | {int(r['future_window'])} | "
                f"{int(r['templates'])} | {r['diff'] * 100:.3f}% | {r['oos_diff'] * 100:.3f}% |")
        best = step3_table.loc[step3_table["diff"].idxmax()]
        positive = bool(best["diff"] > 0.005 and best["oos_diff"] > 0)
        lines += [
            "",
            (f"最好的变体为「{best['variant']}」L{int(best['template_length'])}/"
             f"W{int(best['future_window'])}：{best['diff'] * 100:.3f}%/周"
             f"（样本外 {best['oos_diff'] * 100:.3f}%）。"
             + ("达到积极信号标准（>0.5%/周且样本外为正），第四步（换申万数据）条件触发——"
                "但申万一级行业数据暂无免费渠道，需先解决数据源。"
                if positive else
                "未达到积极信号标准（>0.5%/周且样本外为正）：模板库构建逻辑的修改救不活信号，"
                "第四步（换申万数据）不触发。")),
            "",
        ]
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    with open(REPORT, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    print(f"\n报告已保存：{REPORT}")


def main() -> None:
    only_step1 = "--step1" in sys.argv
    only_step3 = "--step3" in sys.argv
    os.makedirs(C.OUTPUT_DIR, exist_ok=True)
    t0 = time.time()

    raw = build_log_excess(load_prices())
    norm = vol_normalize(raw, C.VOL_NORM_WINDOW).dropna()
    dates = weekly_rebalance_dates(raw.index)

    if only_step3:
        path = os.path.join(C.OUTPUT_DIR, "time_scale_matrix.csv")
        matrix_table = pd.read_csv(path) if os.path.exists(path) else pd.DataFrame()
        step3_table = step3(raw, norm, matrix_table)
    else:
        step1_res = step1(raw, dates)
        matrix_table, step3_table = pd.DataFrame(), pd.DataFrame()
        if not only_step1:
            matrix_table = step2(raw, norm)
            step3_table = step3(raw, norm, matrix_table)
        else:
            step3_table = pd.DataFrame()
        if not only_step1 and not only_step3:
            write_report(step1_res, matrix_table, step3_table)
        elif only_step3:
            write_report(None, matrix_table, step3_table)
            return

    print(f"总耗时 {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
