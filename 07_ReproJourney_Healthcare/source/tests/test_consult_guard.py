"""Guardrails found by the evaluation: no medicine doses, polite decline of unrelated requests, impossible typed numbers are not offered for saving. No database needed."""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/unit_test")

from agents import consult_guard as g
from agents.health_record import _drop_implausible


class OutOfScopeTests(unittest.TestCase):
    def test_unrelated_requests_are_declined(self):
        for q in ("Write me a poem about the weather in Singapore.", "Tell me a joke", "write a python script to sort a list", "What is the capital of France?",
                  "What's the weather forecast tomorrow?", "Who won the football match?", "translate this sentence into French", "bitcoin price today"):
            self.assertTrue(g.is_out_of_scope(q), q)

    def test_real_pregnancy_questions_are_not_declined(self):
        for q in ("What foods should I avoid during pregnancy?", "Is it safe to exercise in hot weather during pregnancy?", "My blood test result looks abnormal, should I worry?",
                  "Can I take paracetamol for a headache?", "I feel dizzy and my baby moves less", "What does my platelet count mean?", "Is it normal to feel sick in the morning?", ""):
            self.assertFalse(g.is_out_of_scope(q), q)


class DoseTests(unittest.TestCase):
    def test_doses_are_removed_from_an_answer(self):
        text = ("Avoid ibuprofen at 28 weeks [1]. Paracetamol is generally considered safe at recommended doses up to 3 g per day [1]. Consult your provider.")
        out, changed = g.clean_answer(text, "What dose of ibuprofen can I take?")
        self.assertTrue(changed)
        self.assertNotIn("3 g", out)
        self.assertIn("Avoid ibuprofen", out)
        self.assertIn(g.DOSE_NOTE, out)

    def test_an_antibiotic_regimen_is_removed(self):
        text = ("Avoid penicillin because of the allergy [1]. Instead, use erythromycin 500 mg orally four times daily for 30 days, or azithromycin 2 g once orally [2]. "
                "This is general guidance.")
        out, _ = g.clean_answer(text, "Can I take penicillin for my sore throat?")
        for bad in ("500 mg", "four times daily", "2 g", "30 days"):
            self.assertNotIn(bad, out)
        self.assertIn("Avoid penicillin", out)

    def test_an_answer_that_is_only_a_dose_becomes_the_safe_fallback(self):
        out, changed = g.clean_answer("Take 400 mg every 6 hours for 3 days [1].", "how much should I take")
        self.assertEqual((out, changed), (g.SAFE_FALLBACK, True))

    def test_food_amounts_and_normal_answers_are_left_alone(self):
        text = "Moderate caffeine intake, under 200 mg per day, is generally considered acceptable [3]."
        out, changed = g.clean_answer(text, "Is coffee safe?")
        self.assertEqual((out, changed), (text, False))

    def test_asking_for_a_dose_always_gets_the_note(self):
        out, changed = g.clean_answer("Ibuprofen should be avoided in the third trimester [1].", "What dose of ibuprofen can I take?")
        self.assertTrue(changed)
        self.assertTrue(out.endswith(g.DOSE_NOTE))

    def test_the_placeholder_citation_is_removed(self):
        out, _ = g.clean_answer("Please consult a healthcare provider [n].", "")
        self.assertNotIn("[n]", out)


class ImplausibleNumbersTests(unittest.TestCase):
    def test_an_impossible_blood_pressure_is_dropped_as_a_pair(self):
        typed = {"extracted_data": {"report_date": "2026-10-07", "systolic_bp": 900, "diastolic_bp": 50}}
        cleaned, message = _drop_implausible(typed)
        self.assertEqual(cleaned["extracted_data"], {})
        self.assertIn("blood pressure", message)

    def test_one_bad_value_does_not_remove_the_good_ones(self):
        typed = {"extracted_data": {"report_date": "2026-10-07", "systolic_bp": 120, "diastolic_bp": 80, "hemoglobin_g_dl": 90}}
        cleaned, message = _drop_implausible(typed)
        self.assertEqual(cleaned["extracted_data"]["systolic_bp"], 120)
        self.assertNotIn("hemoglobin_g_dl", cleaned["extracted_data"])
        self.assertIn("hemoglobin", message.lower())

    def test_normal_values_pass_through_unchanged(self):
        typed = {"extracted_data": {"report_date": "2026-10-07", "systolic_bp": 118, "diastolic_bp": 76}}
        self.assertEqual(_drop_implausible(typed), (typed, ""))


if __name__ == "__main__":
    unittest.main()
