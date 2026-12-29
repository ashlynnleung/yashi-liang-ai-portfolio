"""The login pieces that need no database: password hashing, signed sessions, input checks, the pregnancy dates, the guessing slow-down."""
from __future__ import annotations

import os
import unittest
from datetime import date, timedelta
from unittest import mock

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/unit_test")

from config import settings
from services import auth_service as a


class PasswordTests(unittest.TestCase):
    def test_hash_is_salted_and_verifies(self):
        h1, h2 = a.hash_password("correct horse"), a.hash_password("correct horse")
        self.assertNotEqual(h1, h2)                                   # a new salt each time
        self.assertTrue(h1.startswith("scrypt$"))
        self.assertNotIn("correct horse", h1)
        self.assertTrue(a.verify_password("correct horse", h1))
        self.assertFalse(a.verify_password("correct horsf", h1))
        self.assertFalse(a.verify_password("", h1))

    def test_no_stored_hash_or_garbage_never_verifies(self):
        for stored in (None, "", "plaintext", "scrypt$x$y", "md5$1$2$3$4$5"):
            self.assertFalse(a.verify_password("anything", stored), stored)

    def test_email_and_password_rules(self):
        self.assertEqual(a.normalise_email("  Mei@Example.COM "), "mei@example.com")
        for bad in ("", "no-at-sign", "a@b", "a b@c.com", "x" * 300 + "@y.com"):
            with self.assertRaises(a.AuthError) as ctx:
                a.normalise_email(bad)
            self.assertEqual(ctx.exception.code, "bad_email")
        self.assertEqual(a.check_password("longenough1", "x@y.com"), "longenough1")
        for bad in ("short", "x" * 73, "mei@example.com"):
            with self.assertRaises(a.AuthError):
                a.check_password(bad, "mei@example.com")


class SessionTests(unittest.TestCase):
    UID = "3f2b8c1e-9a44-4f0e-8a51-0d7b6c2e9a10"

    def test_round_trip_expiry_and_tampering(self):
        token = a.issue_session(self.UID, now=1000)
        self.assertEqual(a.read_session(token, now=1500), self.UID)
        self.assertIsNone(a.read_session(token, now=1000 + a.SESSION_SECONDS + 1))          # expired
        body, sig = token.rsplit(".", 1)
        self.assertIsNone(a.read_session(body + "." + "0" * len(sig), now=1500))            # wrong signature
        other = a.issue_session("11111111-1111-1111-1111-111111111111", now=1000).split(".")[0]
        self.assertIsNone(a.read_session(other + "." + sig, now=1500))                      # another user's body with my signature
        for junk in (None, "", "abc", "a.b", "....", "e30.e30"):
            self.assertIsNone(a.read_session(junk, now=1500))

    def test_a_different_secret_does_not_validate(self):
        with mock.patch.object(settings, "session_secret", "secret-one"):
            token = a.issue_session(self.UID)
        with mock.patch.object(settings, "session_secret", "secret-two"):
            self.assertIsNone(a.read_session(token))
        with mock.patch.object(settings, "session_secret", "secret-one"):
            self.assertEqual(a.read_session(token), self.UID)


class ProfileInputTests(unittest.TestCase):
    TODAY = date(2026, 10, 6)

    def test_week_gives_due_date_and_last_period_consistently(self):
        d = a.pregnancy_dates(26, None, today=self.TODAY)
        self.assertEqual((d["week"], d["day"]), (26, 0))
        self.assertEqual(d["due"], d["lmp"] + timedelta(days=280))
        self.assertEqual(d["due"], self.TODAY + timedelta(days=14 * 7))

    def test_due_date_gives_the_week(self):
        d = a.pregnancy_dates(None, "2027-01-08", today=self.TODAY)
        self.assertEqual((d["week"], d["day"]), (26, 4))                  # 94 days to go = 186 days in = 26 weeks 4 days
        self.assertEqual(d["due"], date(2027, 1, 8))

    def test_not_a_current_pregnancy_is_refused(self):
        for week, due in ((2, None), (60, None), (None, "2025-01-01"), (None, "2028-06-01"), (None, "not a date"), (None, None)):
            with self.assertRaises(a.AuthError, msg=(week, due)):
                a.pregnancy_dates(week, due, today=self.TODAY)

    def test_profile_is_cleaned_and_bounded(self):
        c = a.validate_profile({"display_name": "  Mei   Lin ", "age": "29", "height_cm": 162, "weight_kg": 58, "gestational_week": 24,
                                "allergies": [{"allergen": "Penicillin", "allergen_type": "drug", "reaction_severity": "mild"},
                                              {"allergen": "  ", "allergen_type": "food"}, {"allergen": "Nuts", "allergen_type": "weird"}],
                                "allow_external_escalation": True})
        self.assertEqual((c["display_name"], c["age"], c["preg"]["week"]), ("Mei Lin", 29, 24))
        self.assertEqual([x["allergen"] for x in c["allergies"]], ["Penicillin", "Nuts"])          # the empty one is dropped
        self.assertEqual(c["allergies"][1]["allergen_type"], "other")                                # unknown type -> other
        self.assertTrue(c["allow_external_escalation"])
        for bad in ({"display_name": "", "age": 29, "gestational_week": 20}, {"display_name": "x", "age": 5, "gestational_week": 20},
                    {"display_name": "x" * 61, "age": 29, "gestational_week": 20}, {"display_name": "x", "age": 29, "gestational_week": 20, "height_cm": 20},
                    {"display_name": "x", "age": "abc", "gestational_week": 20}):
            with self.assertRaises(a.AuthError, msg=bad):
                a.validate_profile(bad)


class SlowDownTests(unittest.TestCase):
    def setUp(self):
        a.reset_failures()
        self.addCleanup(a.reset_failures)

    def test_repeated_failures_lock_the_address_for_a_while(self):
        for i in range(a.LOCK_AFTER):
            a._failures.setdefault("x@y.com", []).append(100.0 + i)
        with self.assertRaises(a.AuthError) as ctx:
            a._check_not_locked("x@y.com", 200.0)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (429, "too_many_attempts"))
        a._check_not_locked("x@y.com", 100.0 + a.LOCK_SECONDS + 10)                                    # a few minutes later it is allowed again


class SamplesTests(unittest.TestCase):
    def test_every_sample_profile_is_complete_and_valid(self):
        from services.sample_profiles import SAMPLES
        names = set()
        for s in SAMPLES:
            c = a.validate_profile({"display_name": s["display_name"], "age": s["age"], "height_cm": s["height_cm"], "weight_kg": s["weight_kg"],
                                    "gestational_week": s["week"], "gravida": s["gravida"], "para": s["para"],
                                    "allergies": [{"allergen": s["allergy"][0], "allergen_type": s["allergy"][1], "reaction_type": s["allergy"][2],
                                                   "reaction_severity": s["allergy"][3]}]})
            self.assertTrue(all([c["display_name"], c["age"], c["height_cm"], c["weight_kg"], c["allergies"]]), s)
            names.add(s["display_name"])
        self.assertEqual(len(names), len(SAMPLES))
        self.assertGreaterEqual(len(SAMPLES), 4)


if __name__ == "__main__":
    unittest.main()
