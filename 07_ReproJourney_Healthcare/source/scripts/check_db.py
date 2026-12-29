"""Print non-secret facts about the database configured in .env / DATABASE_URL."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # run from any folder, without PYTHONPATH

import psycopg  # noqa: E402

from config import settings  # noqa: E402

with psycopg.connect(settings.database_url) as c:
    print("psycopg libpq impl:", psycopg.pq.__impl__)
    print("extensions:", [r[0] for r in c.execute("select extname from pg_extension order by 1")])
    print("knowledge_chunks:", c.execute("select count(*) from knowledge_chunks").fetchone()[0])
    print("users:", c.execute("select count(*) from users").fetchone()[0])
    print("embedding column:", c.execute(
        "select format_type(atttypid, atttypmod) from pg_attribute "
        "where attrelid = 'public.knowledge_chunks'::regclass and attname = 'embedding'"
    ).fetchone()[0])
    print("dims stored:", c.execute(
        "select vector_dims(embedding), count(*) from knowledge_chunks group by 1").fetchall())
