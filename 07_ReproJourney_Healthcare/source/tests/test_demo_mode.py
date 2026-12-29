"""Opt-in demo mode: off by default, loopback only, no cross-site use, tokens only when configured and
every hand-out audited. Plus the portal / shared demo bar files. No database needed (audit and user creation mocked)."""
from __future__ import annotations

import os
import re
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/unit_test")

from fastapi.testclient import TestClient

import main
from config import settings

ROOT = Path(main.__file__).parent
LOCAL = ("127.0.0.1", 50000)


def client(host=LOCAL):
    return TestClient(main.app, client=host)


class DemoModeOffTests(unittest.TestCase):
    def test_off_by_default(self):
        # the shipped default, whatever this computer's .env says (the team package turns quick access ON there)
        self.assertIs(type(settings).model_fields["demo_autologin"].default, False)
        with mock.patch.object(settings, "demo_autologin", False):
            self.assertFalse(client().get("/demo/status").json()["enabled"])
            self.assertEqual(client().post("/demo/login", json={"role": "clinician"}).status_code, 404)
            self.assertEqual(client().post("/demo/new-user", json={}).status_code, 404)


class DemoModeOnTests(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(settings, "demo_autologin", True),
                  mock.patch.object(settings, "clinician_token", "doc-token-abc"),
                  mock.patch.object(settings, "auditor_token", None)):
            p.start()
            self.addCleanup(p.stop)

    def test_status_is_true_only_from_this_computer(self):
        self.assertTrue(client().get("/demo/status").json()["enabled"])
        self.assertFalse(client(("203.0.113.9", 4000)).get("/demo/status").json()["enabled"])

    def test_remote_and_cross_site_requests_are_refused(self):
        remote = client(("203.0.113.9", 4000)).post("/demo/login", json={"role": "clinician"})
        self.assertEqual(remote.status_code, 403)
        cross = client().post("/demo/login", json={"role": "clinician"}, headers={"Origin": "https://evil.example"})
        self.assertEqual(cross.status_code, 403)
        with mock.patch("services.audit_view.record_event"):
            same = client().post("/demo/login", json={"role": "clinician"}, headers={"Origin": "http://testserver"})
        self.assertEqual(same.status_code, 200)

    def test_login_hands_out_a_configured_token_and_audits_it(self):
        with mock.patch("services.audit_view.record_event") as rec:
            r = client().post("/demo/login", json={"role": "clinician"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.json()["role"], r.json()["token"]), ("clinician", "doc-token-abc"))
        rec.assert_called_once()
        self.assertEqual(rec.call_args.args[0], "demo_login")
        self.assertIn("role=clinician", rec.call_args.args[1])
        self.assertNotIn("doc-token-abc", str(rec.call_args))

    def test_unconfigured_role_is_503_and_unknown_role_is_422(self):
        self.assertEqual(client().post("/demo/login", json={"role": "auditor"}).status_code, 503)
        self.assertEqual(client().post("/demo/login", json={"role": "root"}).status_code, 422)

    def test_no_audit_record_means_no_token(self):
        from services.audit_view import AuditViewError
        with mock.patch("services.audit_view.record_event", side_effect=AuditViewError("audit_unavailable", "x", 503)):
            r = client().post("/demo/login", json={"role": "clinician"})
        self.assertEqual(r.status_code, 503)
        self.assertNotIn("doc-token-abc", r.text)

    def test_new_user_validates_input_and_returns_the_app_address(self):
        with mock.patch("api.demo_routes.create_demo_user", return_value="u-1") as make:
            ok = client().post("/demo/new-user", json={"consent": False, "name": "Mei", "week": 30})
        self.assertEqual(ok.json(), {"user_id": "u-1", "consent_to_share": False, "app_url": "/app/?user=u-1"})
        make.assert_called_once_with("Mei", 30, False)
        self.assertEqual(client().post("/demo/new-user", json={"week": 99}).status_code, 422)
        self.assertEqual(client(("203.0.113.9", 1)).post("/demo/new-user", json={}).status_code, 403)


class PortalAndSharedFilesTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)

    def test_portal_and_shared_script_are_served(self):
        r = self.client.get("/portal/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Welcome to ReproJourney", r.text)
        for path in ("/portal/js/main.js", "/portal/portal.css", "/shared/demo-nav.js"):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertEqual(self.client.get("/shared/../main.py").status_code, 404)
        self.assertEqual(self.client.get("/portal/.env").status_code, 404)

    def test_every_role_page_loads_the_shared_bar_and_names_its_role(self):
        for folder, role in (("app", "patient"), ("clinician", "clinician"), ("audit", "auditor"), ("portal", "portal")):
            html = (ROOT / "frontend" / folder / "index.html").read_text(encoding="utf-8")
            self.assertIn(f'data-role="{role}"', html, folder)
            if folder != "portal":      # the welcome page shows no role switcher at all: a patient never sees the other roles
                self.assertIn('src="/shared/demo-nav.js"', html, folder)

    def test_shared_script_only_uses_demo_endpoints_and_session_storage(self):
        code = (ROOT / "frontend" / "shared" / "demo-nav.js").read_text(encoding="utf-8")
        paths = set(main.app.openapi()["paths"])
        for url in re.findall(r"fetch\('(/demo[^']*)'", code):
            self.assertIn(url, paths)
        self.assertNotIn("localStorage", code)
        self.assertNotRegex(code, r"console\.(log|info)")

    def test_no_script_has_a_doubled_apostrophe_inside_a_word(self):
        # `patient''s` inside a '...' string is a syntax error: the whole page script stops and the page looks empty
        for js in (ROOT / "frontend").glob("*/js/*.js"):
            self.assertNotRegex(js.read_text(encoding="utf-8"), r"[A-Za-z]''[A-Za-z]", js.name)
        self.assertNotRegex((ROOT / "frontend" / "shared" / "demo-nav.js").read_text(encoding="utf-8"), r"[A-Za-z]''[A-Za-z]")

    def test_welcome_page_calls_only_real_endpoints_and_offers_no_other_role(self):
        code = (ROOT / "frontend" / "portal" / "js" / "main.js").read_text(encoding="utf-8")
        html = (ROOT / "frontend" / "portal" / "index.html").read_text(encoding="utf-8")
        paths = set(main.app.openapi()["paths"])
        for url in re.findall(r"(?:fetch|post)\('(/(?:demo|auth)[^']*)'", code):
            self.assertIn(url, paths)
        for page in (code, html):
            self.assertNotIn("/clinician-app/", page)
            self.assertNotIn("/audit-app/", page)
        for tab in ("Home", "Chat", "My journey", "My records"):       # no app section is shown before someone is signed in
            self.assertNotIn(f">{tab}<", html)

    def test_the_patient_app_does_not_link_to_the_other_roles_without_demo_mode(self):
        html = (ROOT / "frontend" / "app" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("/clinician-app/", html)
        self.assertNotIn("/audit-app/", html)


if __name__ == "__main__":
    unittest.main()
