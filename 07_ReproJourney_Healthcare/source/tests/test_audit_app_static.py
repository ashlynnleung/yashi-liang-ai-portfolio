"""The audit console is a separate static page (own folder and mount), read-only, token kept in sessionStorage,
and only uses real audit endpoints and valid filter values. No database needed."""
from __future__ import annotations

import os
import re
import unittest
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/unit_test")

from fastapi.testclient import TestClient

import main
from schemas.agent4_agent5.output_contract import AGENT_VALUES

APP = Path(main.__file__).parent / "frontend" / "audit"


class AuditStaticTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)

    def test_page_and_assets_are_served(self):
        r = self.client.get("/audit-app/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("ReproJourney Audit Console", r.text)
        for path in ("/audit-app/js/main.js", "/audit-app/js/api.js", "/audit-app/styles.css", "/audit-app/app.css"):
            self.assertEqual(self.client.get(path).status_code, 200, path)

    def test_isolated_from_other_apps_and_the_api_stays_role_gated(self):
        self.assertEqual(self.client.get("/audit-app/../main.py").status_code, 404)
        self.assertEqual(self.client.get("/audit-app/.env").status_code, 404)
        self.assertEqual(self.client.get("/audit-app/js/rules.js").status_code, 404)           # clinician file
        self.assertEqual(self.client.get("/clinician-app/js/main.js").status_code, 200)
        self.assertIn(self.client.get("/audit/events").status_code, (401, 503))               # API still needs the token

    def test_no_third_party_scripts_and_token_is_session_only(self):
        html = (APP / "index.html").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r'<script[^>]+src="([^"]+)"', html), ["/shared/demo-nav.js", "/audit-app/js/main.js"])
        code = "\n".join((APP / "js" / n).read_text(encoding="utf-8") for n in ("api.js", "main.js"))
        self.assertNotIn("localStorage", code)
        self.assertIn("sessionStorage", code)
        self.assertNotRegex(code, r"\?token=|&token=")

    def test_only_get_requests_so_the_console_cannot_change_anything(self):
        code = (APP / "js" / "api.js").read_text(encoding="utf-8")
        self.assertNotRegex(code, r"method:\s*['\"](POST|PUT|PATCH|DELETE)")

    def test_frontend_only_calls_endpoints_that_exist(self):
        api = (APP / "js" / "api.js").read_text(encoding="utf-8")
        paths = {re.sub(r"\{[^}]+\}", "{x}", p) for p in main.app.openapi()["paths"]}
        found = re.findall(r"get\('(/audit[^']*)'|get\(`(/audit[^`]*)`", api)
        self.assertGreaterEqual(len(found), 5)
        for a, b in found:
            raw = a or b
            self.assertIn(re.sub(r"\$\{[^}]+\}", "{x}", raw), paths, raw)

    def test_filter_values_are_valid(self):
        html = (APP / "index.html").read_text(encoding="utf-8")
        agent_block = re.search(r'id="fAgent">(.*?)</select>', html, re.S).group(1)
        agents = re.findall(r"<option>([a-z_]+)</option>", agent_block)
        self.assertTrue(agents)
        for agent in agents:
            self.assertIn(agent, AGENT_VALUES)
        level_block = re.search(r'id="fLvl">(.*?)</select>', html, re.S).group(1)
        self.assertEqual(set(re.findall(r"<option>([A-Z]+)</option>", level_block)), {"HIGH", "MODERATE", "LOW", "UNKNOWN"})
        limits = re.findall(r"<option[^>]*>(\d+)</option>", re.search(r'id="fLimit">(.*?)</select>', html, re.S).group(1))
        self.assertTrue(all(1 <= int(x) <= 500 for x in limits))  # API allows 1..500


if __name__ == "__main__":
    unittest.main()
