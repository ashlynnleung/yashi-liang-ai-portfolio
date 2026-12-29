"""Create a fresh demo patient (used by scripts/new_demo_user.py and the opt-in demo mode API).

Only INSERTS rows for a new random user: an active pregnancy, a penicillin allergy, and the consent answer
(`consent_given_at` is set either way, so "no" is a real answer and not "never asked").
"""
from __future__ import annotations

import uuid

from db.connection import get_conn

MAX_NAME = 60


def create_demo_user(name: str = "Demo Mum", week: int = 26, consent: bool = True) -> str:
    name = (name or "Demo Mum").strip()[:MAX_NAME] or "Demo Mum"
    week = max(4, min(40, int(week)))
    uid, pid = str(uuid.uuid4()), str(uuid.uuid4())
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO users (user_id, email, preferred_language, timezone, age, display_name, height_cm, weight_kg,
                   allow_record_storage, allow_external_escalation, allow_family_notification,
                   consent_given_at, consent_version)
               VALUES (%s, %s, 'en', 'Asia/Singapore', 30, %s, 165, 62, TRUE, %s, FALSE, NOW(), 'v1')""",
            (uid, f"{uid}@demo.local", name, bool(consent)))
        conn.execute(
            """INSERT INTO pregnancy_status (pregnancy_id, user_id, gestational_week, gestational_day,
                   estimated_due_date, last_menstrual_period, is_active, pregnancy_type, gravida, para, is_high_risk)
               VALUES (%s, %s, %s, 0, CURRENT_DATE + (40 - %s) * 7, CURRENT_DATE - %s * 7, TRUE, 'singleton', 1, 0, FALSE)""",
            (pid, uid, week, week, week))
        conn.execute(
            """INSERT INTO medical_history (user_id, record_type, allergen, allergen_type, reaction_type,
                   reaction_severity, data_source)
               VALUES (%s, 'allergy', 'penicillin', 'drug', 'rash', 'mild', 'demo_seed')""", (uid,))
    return uid
