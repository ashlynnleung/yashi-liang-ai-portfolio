"""Create an extra, empty `<DB_NAME>_test` database (full schema incl. pgvector) on the
same PostgreSQL server as DATABASE_URL, for the real-database tests. Refuses if it exists.

    python scripts/create_test_db.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # run from any folder, without PYTHONPATH

import psycopg  # noqa: E402
from psycopg import sql  # noqa: E402
from psycopg.conninfo import conninfo_to_dict, make_conninfo  # noqa: E402

from config import settings  # noqa: E402

base = conninfo_to_dict(settings.database_url)
test_name = f"{base['dbname']}_test"
SCHEMA = Path(__file__).resolve().parents[1] / "db" / "migrations" / "schema.sql"

with psycopg.connect(make_conninfo(settings.database_url, dbname="postgres"), autocommit=True) as c:
    if c.execute("select 1 from pg_database where datname=%s", (test_name,)).fetchone():
        raise SystemExit(f"{test_name} already exists; not touching it.")
    c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(test_name)))
with psycopg.connect(make_conninfo(settings.database_url, dbname=test_name)) as c:
    c.execute(SCHEMA.read_text(encoding="utf-8"))
print(f"Created {test_name}")
# Value for REPROJOURNEY_TEST_DATABASE_URL: same URL as DATABASE_URL with the database name above.
