"""数据库层：项目自建的 Postgres（Docker 容器 familyfinance-pg）。

四张表：
  index_daily  行业指数日线（主键 index_code + trade_date，天然去重）
  sync_log     每次拉取的记录，方便定位“拉到哪天、新增多少行”
  runs         每次回测的参数与指标
  run_groups   每次回测的分组结果（逐调仓日 × 分组）
"""
import json
from contextlib import contextmanager
from datetime import date

import pandas as pd
import psycopg

from config import DB, UNIVERSE

SCHEMA = """
CREATE TABLE IF NOT EXISTS index_daily (
    index_code TEXT        NOT NULL,
    trade_date DATE        NOT NULL,
    close      DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (index_code, trade_date)
);

CREATE TABLE IF NOT EXISTS sync_log (
    id         SERIAL PRIMARY KEY,
    index_code TEXT        NOT NULL,
    synced_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    start_date DATE,
    end_date   DATE,
    rows_added INT         NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id         SERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    status     TEXT        NOT NULL DEFAULT 'running',
    params     JSONB       NOT NULL,
    metrics    JSONB,
    error      TEXT
);

CREATE TABLE IF NOT EXISTS run_groups (
    run_id         INT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    rebalance_date DATE NOT NULL,
    grp            INT  NOT NULL,
    group_return   DOUBLE PRECISION NOT NULL,
    n_industries   INT,
    PRIMARY KEY (run_id, rebalance_date, grp)
);
"""


@contextmanager
def connect():
    """每次调用一个连接，退出即关闭（Phase 1 的量级不需要连接池）。"""
    conn = psycopg.connect(**DB, connect_timeout=5, autocommit=True)
    try:
        yield conn
    finally:
        conn.close()


def init_schema() -> None:
    with connect() as conn:
        conn.execute(SCHEMA)


def ping() -> bool:
    try:
        with connect() as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


# ---------------- 行情 ----------------

def latest_dates() -> dict:
    """各指数在库中的最新日期。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT index_code, MAX(trade_date) AS d, COUNT(*) AS n "
            "FROM index_daily GROUP BY index_code"
        ).fetchall()
    return {r[0]: {"last": r[1], "rows": r[2]} for r in rows}


def upsert_series(code: str, series: pd.Series) -> int:
    """写入/更新一个指数的日线，返回实际写入的行数。"""
    if series is None or len(series) == 0:
        return 0
    rows = [(code, ts.date() if hasattr(ts, "date") else ts, float(v))
            for ts, v in series.items()]
    with connect() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO index_daily (index_code, trade_date, close) VALUES (%s, %s, %s) "
                "ON CONFLICT (index_code, trade_date) DO UPDATE SET close = EXCLUDED.close",
                rows,
            )
    return len(rows)


def load_prices(start: str | None = None, end: str | None = None) -> pd.DataFrame:
    """从库中读宽表 price_df：index=交易日，columns=行业名，values=收盘价。"""
    sql = ("SELECT index_code, trade_date, close FROM index_daily "
           "WHERE (%s::date IS NULL OR trade_date >= %s::date) "
           "AND (%s::date IS NULL OR trade_date <= %s::date) "
           "ORDER BY trade_date")
    with connect() as conn:
        rows = conn.execute(sql, (start, start, end, end)).fetchall()
    if not rows:
        return pd.DataFrame()
    raw = pd.DataFrame(rows, columns=["index_code", "trade_date", "close"])
    raw["industry"] = raw["index_code"].map(UNIVERSE).fillna(raw["index_code"])
    price_df = raw.pivot_table(index="trade_date", columns="industry", values="close")
    price_df.index = pd.to_datetime(price_df.index)
    order = [v for v in UNIVERSE.values() if v in price_df.columns]
    return price_df[order]


def log_sync(code: str, start, end, rows_added: int) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO sync_log (index_code, start_date, end_date, rows_added) "
            "VALUES (%s, %s, %s, %s)",
            (code, start, end, rows_added),
        )


def last_sync() -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT MAX(synced_at), SUM(rows_added) FROM sync_log WHERE synced_at > now() - interval '1 hour'"
        ).fetchone()
    return {"synced_at": row[0].isoformat() if row[0] else None,
            "rows_added": int(row[1] or 0)}


# ---------------- 回测 ----------------

def create_run(params: dict) -> int:
    with connect() as conn:
        row = conn.execute(
            "INSERT INTO runs (params) VALUES (%s) RETURNING id",
            (json.dumps(params, ensure_ascii=False),),
        ).fetchone()
    return row[0]


def finish_run(run_id: int, metrics: dict | None = None, error: str | None = None) -> None:
    status = "error" if error else "done"
    with connect() as conn:
        conn.execute(
            "UPDATE runs SET status=%s, metrics=%s, error=%s, finished_at=now() WHERE id=%s",
            (status, json.dumps(metrics, ensure_ascii=False) if metrics else None,
             error, run_id),
        )


def save_groups(run_id: int, results: pd.DataFrame) -> None:
    if results is None or results.empty:
        return
    rows = [(run_id, pd.Timestamp(r.rebalance_date).date(), int(r.group),
             float(r.group_return), int(r.n_industries))
            for r in results.itertuples()]
    with connect() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO run_groups (run_id, rebalance_date, grp, group_return, n_industries) "
                "VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                rows,
            )


def list_runs(limit: int = 30) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, created_at, finished_at, status, params, metrics, error "
            "FROM runs ORDER BY id DESC LIMIT %s", (limit,)
        ).fetchall()
    out = []
    for r in rows:
        out.append({
            "id": r[0],
            "created_at": r[1].isoformat(),
            "finished_at": r[2].isoformat() if r[2] else None,
            "status": r[3],
            "params": r[4],
            "metrics": r[5],
            "error": r[6],
        })
    return out


def get_run(run_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT id, created_at, finished_at, status, params, metrics, error "
            "FROM runs WHERE id=%s", (run_id,)
        ).fetchone()
        if not row:
            return None
        groups = conn.execute(
            "SELECT rebalance_date, grp, group_return, n_industries FROM run_groups "
            "WHERE run_id=%s ORDER BY rebalance_date, grp", (run_id,)
        ).fetchall()
    return {
        "id": row[0],
        "created_at": row[1].isoformat(),
        "finished_at": row[2].isoformat() if row[2] else None,
        "status": row[3],
        "params": row[4],
        "metrics": row[5],
        "error": row[6],
        "groups": [
            {"rebalance_date": g[0].isoformat(), "group": g[1],
             "group_return": g[2], "n_industries": g[3]}
            for g in groups
        ],
    }


def today_str() -> str:
    return date.today().isoformat()
