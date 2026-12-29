"""数据层：从中证指数官网增量拉取行业指数日线，直接写入 Postgres。

每次只拉“库里最新日期往前 7 天”到今天的区间：
  - 日常调试时通常只新增 0~5 行，秒级完成；
  - 往前多取 7 天用于覆盖数据修订和“非交易日回填”的假行。
"""
import time
from datetime import date, datetime, timedelta

import pandas as pd
import requests

import db
from config import END_DATE, START_DATE, UNIVERSE

API_URL = "https://www.csindex.com.cn/csindex-home/perf/index-perf"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.csindex.com.cn/",
}
OVERLAP_DAYS = 7


def end_date() -> str:
    return END_DATE or date.today().isoformat()


def _fetch_one(code: str, start: str, end: str, retries: int = 3, pause: float = 1.5) -> pd.Series:
    """拉取单个指数在 [start, end] 的日收盘价，失败重试。"""
    params = {"indexCode": code,
              "startDate": start.replace("-", ""),
              "endDate": end.replace("-", "")}
    last_err = None
    for attempt in range(retries):
        try:
            resp = requests.get(API_URL, params=params, headers=HEADERS, timeout=30)
            resp.raise_for_status()
            data = resp.json().get("data") or []
            if not data:
                return pd.Series(dtype=float)
            df = pd.DataFrame(data)
            df["date"] = pd.to_datetime(df["tradeDate"], format="%Y%m%d")
            return df.set_index("date")["close"].astype(float).sort_index()
        except Exception as exc:  # noqa: BLE001 - 网络接口异常统一重试
            last_err = exc
            if attempt < retries - 1:
                time.sleep(pause * (attempt + 1))
    raise RuntimeError(f"获取指数 {code} 失败: {last_err}")


def sync_latest(verbose: bool = True) -> dict:
    """增量同步：返回每个行业的 {新增行数, 最新日期}。"""
    db.init_schema()
    latest = db.latest_dates()

    if len(latest) == len(UNIVERSE):
        from_date = min(v["last"] for v in latest.values()) - timedelta(days=OVERLAP_DAYS)
    else:
        from_date = datetime.strptime(START_DATE, "%Y-%m-%d").date()

    to_date = datetime.strptime(end_date(), "%Y-%m-%d").date()
    if from_date > to_date:
        return {}

    if verbose:
        print(f"[同步] 拉取区间 {from_date} ~ {to_date}")

    frames, errors = {}, {}
    for code, name in UNIVERSE.items():
        try:
            series = _fetch_one(code, from_date.isoformat(), to_date.isoformat())
            frames[code] = series
        except Exception as exc:  # noqa: BLE001
            errors[name] = str(exc)
        time.sleep(0.2)

    # 接口在非交易日会回填上一交易日收盘价：整行都没变则丢弃
    wide = pd.DataFrame(frames).sort_index() if frames else pd.DataFrame()
    if not wide.empty:
        wide = wide[~(wide.diff().abs().sum(axis=1) == 0)]

    result = {}
    for code, name in UNIVERSE.items():
        if code not in wide.columns:
            result[name] = {"added": 0, "rows": 0, "error": errors.get(name)}
            continue
        series = wide[code].dropna()
        prev_last = latest.get(code, {}).get("last")
        added = int((series.index.date > prev_last).sum()) if prev_last else len(series)
        try:
            written = db.upsert_series(code, series)
            db.log_sync(code,
                        series.index.min().date() if len(series) else None,
                        series.index.max().date() if len(series) else None,
                        added)
            result[name] = {"added": added, "rows": written,
                            "last": series.index.max().date().isoformat() if len(series) else None}
            if verbose:
                print(f"[同步] {name}  新增 {added} 行（写入 {written}）")
        except Exception as exc:  # noqa: BLE001
            result[name] = {"added": 0, "rows": 0, "error": str(exc)}
            if verbose:
                print(f"[同步] {name} 失败：{exc}")
    return result


def load_prices(start: str | None = None, end: str | None = None) -> pd.DataFrame:
    """从库里读宽表 price_df。"""
    price_df = db.load_prices(start, end)
    if price_df.empty:
        raise RuntimeError("数据库里还没有行情数据，请先调用 sync_latest() 或点页面上的“拉取最新”。")
    return price_df


def data_status() -> dict:
    """给前端用的数据概览。"""
    latest = db.latest_dates()
    prices = db.load_prices()
    return {
        "industries": [
            {"code": code, "name": name,
             "last": latest.get(code, {}).get("last").isoformat()
                     if latest.get(code, {}).get("last") else None,
             "rows": latest.get(code, {}).get("rows", 0)}
            for code, name in UNIVERSE.items()
        ],
        "first_date": prices.index.min().date().isoformat() if not prices.empty else None,
        "last_date": prices.index.max().date().isoformat() if not prices.empty else None,
        "trading_days": int(len(prices)),
        "total_rows": int(prices.notna().sum().sum()),
        "missing": int(prices.isna().sum().sum()),
        "last_sync": db.last_sync(),
    }
