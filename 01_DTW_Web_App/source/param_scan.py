"""参数敏感性扫描：阈值 × DTW 带宽。

Phase 1 只回答“信号是否存在”，不做参数优化；这里只是确认主结论
不是某个特定参数设置造成的偶然结果。

用法：python param_scan.py
输出：outputs/param_scan.csv 与屏幕表格（Group 0 - Group 2 的周均超额差）
"""
import os
import sys
import time

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config as C
from data_loader import load_prices
from preprocess import build_log_excess
from template_builder import build_templates
from validator import validate_signal, weekly_rebalance_dates

THRESHOLDS = [0.01, 0.02, 0.03, 0.05]
RADII = [3, 5, 8]


def main() -> None:
    os.makedirs(C.OUTPUT_DIR, exist_ok=True)
    df = build_log_excess(load_prices())
    weekly = weekly_rebalance_dates(df.index)

    rows = []
    for threshold in THRESHOLDS:
        meta, mat = build_templates(df, C.TEMPLATE_LENGTH, C.FUTURE_WINDOW, threshold)
        if len(meta) == 0:
            continue
        for radius in RADII:
            start = time.time()
            res = validate_signal(df, meta, mat, weekly, C.TEMPLATE_LENGTH,
                                  radius, C.N_GROUPS)
            if res.empty:
                continue
            mean = res.groupby("group")["group_return"].mean()
            oos = res[res["rebalance_date"] >= pd.Timestamp(C.OOS_START)]
            oos_mean = oos.groupby("group")["group_return"].mean()
            rows.append({
                "threshold": threshold,
                "radius": radius,
                "templates": len(meta),
                "g0": mean.get(0),
                "g2": mean.get(2),
                "diff": mean.get(0) - mean.get(2),
                "oos_diff": oos_mean.get(0) - oos_mean.get(2),
                "seconds": round(time.time() - start, 1),
            })
            print(f"阈值={threshold:.2f} 带宽={radius} 模板={len(meta)} "
                  f"差={rows[-1]['diff'] * 100:6.3f}%  样本外差={rows[-1]['oos_diff'] * 100:6.3f}% "
                  f"({rows[-1]['seconds']}s)")

    table = pd.DataFrame(rows)
    path = os.path.join(C.OUTPUT_DIR, "param_scan.csv")
    table.to_csv(path, index=False, encoding="utf-8-sig")
    print(f"\n已保存 {path}")
    print(f"全样本差异范围：{table['diff'].min() * 100:.3f}% ~ {table['diff'].max() * 100:.3f}% / 周")


if __name__ == "__main__":
    main()
