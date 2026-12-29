# db/connection.py
"""
数据库连接管理。

职责：
- 提供进程级连接池（从 config.settings 读配置）
- 提供上下文管理器 get_conn()，自动 commit / rollback

用法：
    from db.connection import get_conn

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT ...")
"""
import contextlib
import logging
from typing import Iterator

import psycopg
from psycopg_pool import ConnectionPool

from config import settings


logger = logging.getLogger(__name__)

# 进程级连接池（惰性创建，模块级单例）
_pool: ConnectionPool | None = None


def get_pool() -> ConnectionPool:
    """获取（或惰性创建）连接池。"""
    global _pool
    if _pool is None:
        logger.info(
            "Creating connection pool: min=%d, max=%d",
            settings.db_pool_min_size,
            settings.db_pool_max_size,
        )
        _pool = ConnectionPool(
            conninfo=settings.database_url,
            min_size=settings.db_pool_min_size,
            max_size=settings.db_pool_max_size,
            open=True,
        )
    return _pool


@contextlib.contextmanager
def get_conn() -> Iterator[psycopg.Connection]:
    """
    获取一个连接，作为上下文管理器使用。

    - 正常退出：commit
    - 异常退出：rollback，异常继续向上抛

    注意：get_pool() 里的 ConnectionPool 本身也提供事务语义，
    这里的显式 commit/rollback 是双保险，行为幂等。
    """
    pool = get_pool()
    with pool.connection() as conn:
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def close_pool() -> None:
    """进程退出时调用，释放连接池。"""
    global _pool
    if _pool is not None:
        logger.info("Closing connection pool")
        _pool.close()
        _pool = None


def healthcheck() -> bool:
    """连接池健康检查。返回 True 表示能正常连库。"""
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                row = cur.fetchone()
                return row is not None and row[0] == 1
    except Exception as e:
        logger.error("DB healthcheck failed: %s", e)
        return False