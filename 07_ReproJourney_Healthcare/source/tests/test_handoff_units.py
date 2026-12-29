"""FHIR hand-off bundle, mock gateway and role gate. Deterministic: no database, no network."""
from __future__ import annotations

import ast
import json
import os
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/unit_test")

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from api.roles import require_role
from config import settings
from schemas.fhir_handoff import build_bundle, pseudonym, reply_communication, shared_items, summarize_bundle
from schemas.shared_state import Pregnancy, ReportItem, SharedUserState, SymptomItem
from tools import clinician_gateway as gw

UID = "11111111-2222-3333-4444-555555555555"
NOW = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)
RISK = {"level": "HIGH", "reasons": ["R-RP-06", "R-RP-07"], "assessed_at": NOW, "risk_status_id": "r1"}


def report(rid, status, day, **data):
    return ReportItem(report_id=rid, report_type="other", report_date=date(2026, 10, day), extracted_data=data,
                      user_confirmation_status=status, ocr_status="completed", ocr_confidence=0.9)


def symptom(sid, name, status):
    return SymptomItem(symptom_id=sid, symptom=name, severity="mild", timestamp=NOW, user_confirmation_status=status)


def state():
    return SharedUserState(
        user_id=UID, pregnancy=Pregnancy(gestational_week=26),
        reports=[
            report("a", "confirmed", 1, systolic_bp=168, diastolic_bp=112, fasting_glucose=5.6,
                   hemoglobin_g_dl=10.2, report_date="2026-10-01", fasting_glucose_unit_unknown=4.9),
            report("b", "pending", 2, systolic_bp=190, diastolic_bp=120),
            report("c", "rejected", 2, hemoglobin_g_dl=3.3)],
        symptoms=[symptom("s1", "dizziness", "confirmed"), symptom("s2", "headache", "pending")])


def bundle():
    return build_bundle(state(), RISK, handoff_id="h-1", salt="salt", now=NOW)


def by_type(b, t):
    return [e["resource"] for e in b["entry"] if e["resource"]["resourceType"] == t]


class BundleTests(unittest.TestCase):
    def test_structure_and_privacy(self):
        b = bundle()
        self.assertEqual((b["resourceType"], b["type"], b["id"]), ("Bundle", "collection", "h-1"))
        text = json.dumps(b)
        patient = by_type(b, "Patient")[0]
        self.assertTrue(patient["id"].startswith("pt-"))
        for forbidden in ("name", "telecom", "birthDate", "address"):
            self.assertNotIn(forbidden, patient)
        self.assertNotIn(UID, text)
        self.assertNotIn("11111111", text)

    def test_only_user_confirmed_data_is_shared(self):
        text = json.dumps(bundle())
        self.assertNotIn("190", text)   # pending report
        self.assertNotIn("3.3", text)   # rejected report
        self.assertNotIn("headache", text)  # pending symptom
        conds = by_type(bundle(), "Condition")
        self.assertEqual([c["code"]["text"] for c in conds], ["dizziness"])
        self.assertEqual(conds[0]["verificationStatus"]["coding"][0]["code"], "unconfirmed")

    def test_blood_pressure_panel_glucose_and_units(self):
        obs = by_type(bundle(), "Observation")
        panel = next(o for o in obs if o.get("code", {}).get("coding", [{}])[0].get("code") == "85354-9")
        values = {c["code"]["coding"][0]["code"]: c["valueQuantity"] for c in panel["component"]}
        self.assertEqual((values["8480-6"]["value"], values["8480-6"]["code"]), (168, "mm[Hg]"))
        self.assertEqual(values["8462-4"]["value"], 112)
        glucose = next(o for o in obs if o["code"].get("coding", [{}])[0].get("code") == "14771-0")
        self.assertEqual((glucose["valueQuantity"]["value"], glucose["valueQuantity"]["unit"]), (5.6, "mmol/L"))
        hb = next(o for o in obs if o["code"].get("coding", [{}])[0].get("code") == "718-7")
        self.assertEqual(hb["valueQuantity"]["unit"], "g/dL")

    def test_unknown_unit_is_text_never_a_guessed_number_with_unit(self):
        obs = by_type(bundle(), "Observation")
        unk = next(o for o in obs if o["code"].get("text") == "fasting glucose")
        self.assertNotIn("valueQuantity", unk)
        self.assertEqual(unk["valueString"], "4.9")
        self.assertIn("no unit assumed", unk["note"][0]["text"])

    def test_risk_assessment_service_request_and_references(self):
        b = bundle()
        ra = by_type(b, "RiskAssessment")[0]
        self.assertEqual(ra["prediction"][0]["qualitativeRisk"]["coding"][0]["code"], "high")
        self.assertIn("R-RP-06", ra["note"][0]["text"])
        self.assertIn("Not a diagnosis", ra["note"][0]["text"])
        self.assertEqual(by_type(b, "ServiceRequest")[0]["priority"], "urgent")
        urls = {e["fullUrl"] for e in b["entry"]}
        refs = [r["reference"] for r in ra["basis"]]
        self.assertTrue(refs and all(r in urls for r in refs))
        for e in b["entry"]:
            self.assertEqual(e["fullUrl"], f"{e['resource']['resourceType']}/{e['resource']['id']}")

    def test_gestational_age_observation(self):
        ga = next(o for o in by_type(bundle(), "Observation") if o["id"] == "obs-ga")
        self.assertEqual((ga["valueQuantity"]["value"], ga["valueQuantity"]["unit"]), (26, "wk"))

    def test_summary_round_trip_matches_what_was_sent(self):
        s = summarize_bundle(bundle())
        self.assertEqual((s["gestational_week"], s["risk_level"]), (26, "HIGH"))
        self.assertEqual(s["rule_ids"], ["R-RP-06", "R-RP-07"])
        bp = next(o for o in s["observations"] if o["indicator"] == "Blood pressure")
        self.assertEqual((bp["value"], bp["unit"]), ("168/112", "mmHg"))
        items = shared_items(bundle())
        self.assertIn("Week 26 of pregnancy", items)
        self.assertTrue(any("(unit not stated)" in i for i in items))
        self.assertTrue(items[-1].startswith("Risk rating: HIGH"))

    def test_pseudonym_is_stable_salted_and_opaque(self):
        self.assertEqual(pseudonym(UID, "s"), pseudonym(UID, "s"))
        self.assertNotEqual(pseudonym(UID, "s"), pseudonym(UID, "other"))
        self.assertNotIn("1111", pseudonym(UID, "s"))

    def test_reply_communication(self):
        c = reply_communication("h-1", bundle(), "Please come in today.", "Dr Lim", NOW)
        self.assertEqual(c["resourceType"], "Communication")
        self.assertEqual(c["payload"][0]["contentString"], "Please come in today.")
        self.assertEqual(c["basedOn"][0]["reference"], "ServiceRequest/req-1")


class GatewayTests(unittest.TestCase):
    def test_module_imports_no_network_library(self):
        tree = ast.parse(Path(gw.__file__).read_text(encoding="utf-8"))
        names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        names |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        self.assertFalse(names & {"socket", "requests", "httpx", "urllib", "http", "smtplib", "aiohttp"})

    def test_only_mock_backend_is_accepted(self):
        with mock.patch.dict(os.environ, {"CLINICIAN_GATEWAY": "https://real.example"}):
            with self.assertRaises(gw.GatewayError):
                gw.get_gateway()

    def test_mock_returns_simulated_receipt_and_rejects_non_bundles(self):
        g = gw.MockGateway()
        receipt = g.send_bundle(bundle())
        self.assertTrue(receipt["simulated"])
        self.assertIn("no clinician was actually contacted", receipt["message"])
        self.assertEqual(g.call_count, 1)
        with self.assertRaises(gw.GatewayError):
            g.send_bundle({"resourceType": "Patient"})


class RoleGateTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.get("/c", dependencies=[Depends(require_role("clinician"))])(lambda: {"ok": 1})
        app.get("/a", dependencies=[Depends(require_role("auditor"))])(lambda: {"ok": 1})
        self.client = TestClient(app)

    def hdr(self, token):
        return {"Authorization": f"Bearer {token}"}

    def test_unconfigured_role_fails_closed(self):
        with mock.patch.object(settings, "clinician_token", None):
            self.assertEqual(self.client.get("/c", headers=self.hdr("x")).status_code, 503)

    def test_missing_wrong_and_right_tokens(self):
        with mock.patch.object(settings, "clinician_token", "doc-secret-123"):
            self.assertEqual(self.client.get("/c").status_code, 401)
            self.assertEqual(self.client.get("/c", headers={"Authorization": "Basic abc"}).status_code, 401)
            self.assertEqual(self.client.get("/c", headers=self.hdr("nope")).status_code, 403)
            self.assertEqual(self.client.get("/c", headers=self.hdr("doc-secret-123")).status_code, 200)

    def test_roles_are_separate(self):
        with mock.patch.object(settings, "clinician_token", "doc-secret-123"), \
                mock.patch.object(settings, "auditor_token", "aud-secret-456"):
            self.assertEqual(self.client.get("/a", headers=self.hdr("doc-secret-123")).status_code, 403)
            self.assertEqual(self.client.get("/c", headers=self.hdr("aud-secret-456")).status_code, 403)
            self.assertEqual(self.client.get("/a", headers=self.hdr("aud-secret-456")).status_code, 200)


if __name__ == "__main__":
    unittest.main()
