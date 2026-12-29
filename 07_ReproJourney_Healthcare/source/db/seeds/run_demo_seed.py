"""Apply, verify, or clean the fixed demo seed using the project's .env config.

From the project root:
    python db/seeds/run_demo_seed.py seed
    python db/seeds/run_demo_seed.py verify
    python db/seeds/run_demo_seed.py clean
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from config import settings
import psycopg


SEED_DIR = Path(__file__).resolve().parent
SCRIPTS = {
    "seed": SEED_DIR / "seed.sql",
    "verify": SEED_DIR / "verify.sql",
    "clean": SEED_DIR / "clean.sql",
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage ReproJourney's synthetic demo seed")
    parser.add_argument("action", choices=sorted(SCRIPTS))
    args = parser.parse_args()

    if args.action != "verify":
        operation = (
            "reset the fixed demo account and insert fresh synthetic demo rows"
            if args.action == "seed"
            else "remove the fixed demo account and demo knowledge chunks"
        )
        print(f"This will {operation}. Other users' rows are preserved.")
        if input("Continue? [y/N]: ").strip().lower() != "y":
            print("Cancelled.")
            return 0

    sql = SCRIPTS[args.action].read_text(encoding="utf-8")
    # SQL files include their own BEGIN/COMMIT where writes are performed.
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        with conn.cursor() as cursor:
            cursor.execute(sql, prepare=False)
            if args.action in {"verify", "clean"}:
                for name, count in cursor.fetchall():
                    print(f"{name}: {count}")

    if args.action == "seed":
        print("Demo seed applied. Run 'python db/seeds/run_demo_seed.py verify' to inspect row counts.")
    elif args.action == "verify":
        print("Verification complete.")
    else:
        print("Demo user data cleaned. knowledge_chunks and Agent 5's append-only JSONL audit file were kept.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
