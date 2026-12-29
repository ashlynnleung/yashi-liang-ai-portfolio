"""The clinician console is a separate static page (own folder, own mount) that only uses real endpoints,
keeps its token in sessionStorage only, and describes rule ids that exist in the rule table. No database needed."""
from __future__ import annotations

import os
import re
import unittest
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/unit_test")

from fastapi.testclient import TestClient

import main

ROOT = Path(main.__file__).parent
APP = ROOT / "frontend" / "clinician"
RULES_YAML = ROOT / "agents" / "agent4" / "risk" / "rules" / "risk_rules.yaml"


class ClinicianStaticTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)

    def test_page_and_assets_are_served(self):
        r = self.client.get("/clinician-app/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("ReproJourney Clinician View", r.text)
        for path in ("/clinician-app/js/main.js", "/clinician-app/js/api.js", "/clinician-app/js/rules.js",
                     "/clinician-app/styles.css", "/clinician-app/app.css"):
            self.assertEqual(self.client.get(path).status_code, 200, path)

    def test_only_its_own_folder_is_exposed_and_other_pages_unchanged(self):
        self.assertEqual(self.client.get("/clinician-app/../main.py").status_code, 404)
        self.assertEqual(self.client.get("/clinician-app/.env").status_code, 404)
        self.assertEqual(self.client.get("/clinician-app/sample/antenatal_check.pdf").status_code, 404)  # patient files not shared
        self.assertEqual(self.client.get("/app/").status_code, 200)
        self.assertEqual(self.client.get("/clinician/handoffs").status_code in (401, 503), True)  # API still role-gated

    def test_no_third_party_scripts(self):
        html = (APP / "index.html").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r'<script[^>]+src="([^"]+)"', html), ["/shared/demo-nav.js", "/clinician-app/js/main.js"])

    def test_token_is_session_only_and_never_in_urls(self):
        code = "\n".join((APP / "js" / n).read_text(encoding="utf-8") for n in ("api.js", "main.js"))
        self.assertNotIn("localStorage", code)
        self.assertIn("sessionStorage", code)
        self.assertNotRegex(code, r"\?token=|&token=")

    def test_frontend_only_calls_endpoints_that_exist(self):
        api = (APP / "js" / "api.js").read_text(encoding="utf-8")
        paths = {re.sub(r"\{[^}]+\}", "{x}", p) for p in main.app.openapi()["paths"]}
        found = re.findall(r"`(/clinician[^`]*)`|'(/clinician[^']*)'", api)
        self.assertGreaterEqual(len(found), 4)
        for a, b in found:
            raw = (a or b).split("?")[0]
            self.assertIn(re.sub(r"\$\{[^}]+\}", "{x}", raw), paths, raw)

    def test_rule_descriptions_exist_in_the_rule_table(self):
        yaml_text = RULES_YAML.read_text(encoding="utf-8")
        ids = re.findall(r"'(R-[A-Z]+-\d+)':", (APP / "js" / "rules.js").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(ids), 10)
        for rule_id in ids:
            self.assertIn(rule_id, yaml_text, rule_id)


if __name__ == "__main__":
    unittest.main()
