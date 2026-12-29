"""Sample patients for demonstrations: complete profiles (name, age, height, weight, week, history, an allergy) plus one earlier normal
check-up, picked at random so a demo does not always start with the same person. Each click creates a NEW patient (no leftovers from earlier
demos). Each gets a made-up email and the default demo password (DEMO_PASSWORD), so it can be logged in to again; the session is issued when it is created.

The data is invented and labelled `demo_seed`. Only available while quick access (DEMO_AUTOLOGIN) is on.
"""
from __future__ import annotations

import random
import uuid
from datetime import date, timedelta
from typing import Optional

from repositories.report_repo import ReportRepository
from services import auth_service

DEMO_PASSWORD = "Demo-Pass-2026"      # the default login of every sample patient (demo only; quick access is loopback-only)

SAMPLES = [
    dict(display_name="Mei Lin Tan", age=29, height_cm=162, weight_kg=58, week=24, gravida=1, para=0,
         allergy=("Penicillin", "drug", "rash", "mild")),
    dict(display_name="Priya Nair", age=33, height_cm=158, weight_kg=66, week=30, gravida=2, para=1,
         allergy=("Shellfish", "food", "hives", "moderate")),
    dict(display_name="Sarah Johnson", age=27, height_cm=170, weight_kg=64, week=18, gravida=1, para=0,
         allergy=("Sulfa drugs", "drug", "rash", "mild")),
    dict(display_name="Aisha Rahman", age=31, height_cm=160, weight_kg=70, week=34, gravida=3, para=2,
         allergy=("Peanuts", "food", "swelling", "moderate")),
    dict(display_name="Emily Wong", age=35, height_cm=165, weight_kg=61, week=27, gravida=2, para=1,
         allergy=("Aspirin", "drug", "wheeze", "mild")),
]
# an ordinary antenatal check a few weeks ago: nothing in it needs action
EARLIER_CHECK = {"systolic_bp": 116, "diastolic_bp": 72, "fasting_glucose": 4.5, "hemoglobin_g_dl": 12.3, "platelet_count_k_ul": 245}


def create_sample(sharing: bool = True, rng: Optional[random.Random] = None) -> dict:
    """Create one sample patient (random template). Returns {"user_id", "display_name"}."""
    s = (rng or random).choice(SAMPLES)
    name, kind, reaction, severity = s["allergy"]
    clean = auth_service.validate_profile({
        "display_name": s["display_name"], "age": s["age"], "height_cm": s["height_cm"], "weight_kg": s["weight_kg"],
        "gestational_week": s["week"], "gravida": s["gravida"], "para": s["para"],
        "allergies": [{"allergen": name, "allergen_type": kind, "reaction_type": reaction, "reaction_severity": severity}],
        "allow_external_escalation": sharing})
    email = f"sample-{uuid.uuid4().hex[:10]}@demo.local"
    uid = auth_service.create_profile(email, auth_service.hash_password(DEMO_PASSWORD), clean, data_source="demo_seed")
    repo = ReportRepository()
    rid = repo.insert({
        "user_id": uid, "report_type": "blood_test", "report_date": (date.today() - timedelta(days=21)).isoformat(),
        "report_title": "Routine antenatal check", "extracted_data": EARLIER_CHECK, "ocr_status": "not_applicable", "ocr_engine": "sample",
        "data_source": "demo_seed", "gestational_week_at_report": max(4, s["week"] - 3)})
    repo.confirm_by_user(rid)
    from services import records_service
    records_service.reassess(uid, "sample_profile")          # a fresh sample starts with a checked, Low level, not a blank one
    return {"user_id": uid, "display_name": s["display_name"], "email": email, "password": DEMO_PASSWORD}
