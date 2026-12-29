"""Create a fresh demo patient who can LOG IN (email + password) and print the address.

Use before a demo run so earlier high-risk results do not carry over. Only INSERTS rows for a new random user.
(Quick access in the app can also do this with the "Use a sample profile" button on the welcome page.)

    python scripts/new_demo_user.py                 # consent to doctor hand-off ON
    python scripts/new_demo_user.py --no-consent    # sharing with a doctor OFF (consent answered "no")
    python scripts/new_demo_user.py --name "Mei" --week 28
The email ends in @demo.local, so 4_cleanup_test_patients.bat removes these patients again.
"""
import argparse
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import auth_service  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--name", default="Demo Mum")
ap.add_argument("--week", type=int, default=26)
ap.add_argument("--no-consent", action="store_true")
ap.add_argument("--base", default="http://localhost:8000")
args = ap.parse_args()

email, password = f"demo-{secrets.token_hex(4)}@demo.local", secrets.token_urlsafe(9)
uid = auth_service.register({
    "email": email, "password": password, "display_name": args.name, "age": 30, "height_cm": 165, "weight_kg": 62,
    "gestational_week": max(4, min(40, args.week)), "gravida": 1, "para": 0,
    "allergies": [{"allergen": "Penicillin", "allergen_type": "drug", "reaction_type": "rash", "reaction_severity": "mild"}],
    "allow_external_escalation": not args.no_consent})
print(f"Created demo user {uid} (doctor hand-off consent: {'OFF' if args.no_consent else 'ON'})")
print(f"Open {args.base}/  ->  Log in  ->  email: {email}   password: {password}")
