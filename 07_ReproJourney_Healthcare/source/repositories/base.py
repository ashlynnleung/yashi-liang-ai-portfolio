# repositories/base.py
import json
from contextlib import contextmanager
from typing import Any, Generator

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from db.connection import get_conn


def as_jsonb(value: Any) -> Any:
    """Wrap dict/list values so psycopg sends them as JSONB (never as an array).

    Scalars and None pass through unchanged. Non-JSON types (date, Decimal)
    are stringified instead of failing the whole write.
    """
    if isinstance(value, (dict, list)):
        return Jsonb(value, dumps=lambda o: json.dumps(o, default=str, ensure_ascii=False))
    return value


class BaseRepository:
    """所有 Repository 的基类，封装通用查询。

    约定：
    - query_*      只读，不改变数据
    - execute_*    写入，退出时自动 commit（由 get_conn 保证）

    事务：默认每次调用独立连接、独立提交。需要把多个仓储写入放进同一事务时，
    传入 conn（例如 ``ReportRepository(conn=conn)``）；此时不会自行提交或回滚，
    由持有该连接的调用方（见 repositories/confirmation_service.py）负责。
    """

    def __init__(self, conn: "psycopg.Connection | None" = None) -> None:
        self._conn = conn

    # ============================================
    # 内部：游标（dict_row，便于按列名访问）
    # ============================================
    @contextmanager
    def _cursor(self) -> Generator[psycopg.Cursor, None, None]:
        if self._conn is not None:
            with self._conn.cursor(row_factory=dict_row) as cur:
                yield cur
            return
        with get_conn() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                yield cur

    # ============================================
    # 读
    # ============================================
    def query_one(self, sql: str, params: tuple = ()) -> dict | None:
        with self._cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()

    def query_all(self, sql: str, params: tuple = ()) -> list[dict]:
        with self._cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def query_scalar(self, sql: str, params: tuple = ()) -> Any:
        """执行查询，返回第一行第一列的值。"""
        with self._cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return next(iter(row.values())) if row else None

    # ============================================
    # 写
    # ============================================
    def execute(self, sql: str, params: tuple = ()) -> None:
        """执行写入（INSERT/UPDATE/DELETE），无返回。"""
        with self._cursor() as cur:
            cur.execute(sql, params)

    def execute_returning_rowcount(self, sql: str, params: tuple = ()) -> int:
        """执行写入，返回受影响行数。"""
        with self._cursor() as cur:
            cur.execute(sql, params)
            return cur.rowcount

    def execute_returning_one(self, sql: str, params: tuple = ()) -> dict | None:
        """执行写入（如 INSERT ... RETURNING），返回一行 dict。"""
        with self._cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()
