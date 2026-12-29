"""Apply an idempotent SQL migration to the database in DATABASE_URL (never drops anything).

    python scripts/apply_migration.py db/migrations/002_clinician_handoffs.sql
    python scripts/apply_migration.py db/migrations/002_clinician_handoffs.sql --url postgresql://...
"""
import argparse
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import settings  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("sql_file", type=Path)
parser.add_argument("--url", default=None, help="override DATABASE_URL")
args = parser.parse_args()

with psycopg.connect(args.url or settings.database_url) as conn:
    conn.execute(args.sql_file.read_text(encoding="utf-8-sig"))
print(f"Applied {args.sql_file.name}")
