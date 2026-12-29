"""Delete the test patients created with quick access ("Use a sample profile") or new_demo_user.py (email ending @demo.local). Their records, summaries and hand-offs go with them.
The guideline knowledge base and the audit log are not touched. Run through 4_cleanup_test_patients.bat."""
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import settings  # noqa: E402

with psycopg.connect(settings.database_url) as conn:
    removed = conn.execute("DELETE FROM users WHERE email LIKE '%@demo.local'").rowcount
    left = conn.execute("SELECT count(*) FROM users").fetchone()[0]
print(f"Removed {removed} test patient(s). Users left in the database: {left}.")
