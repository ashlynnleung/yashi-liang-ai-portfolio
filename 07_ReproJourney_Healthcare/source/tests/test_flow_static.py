"""The step-by-step care flow in the patient page, and the small text helper behind the explanation. No database needed."""
from __future__ import annotations

import os
import re
import unittest
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/unit_test")

import main
from agents.interpret import _clean_citations

APP = Path(main.__file__).parent / "frontend" / "app"


class FlowPageTests(unittest.TestCase):
    def setUp(self):
        self.js = (APP / "js" / "main.js").read_text(encoding="utf-8")
        self.api = (APP / "js" / "api.js").read_text(encoding="utf-8")
        self.html = (APP / "index.html").read_text(encoding="utf-8")

    def test_saving_does_not_assess_and_each_step_asks(self):
        self.assertIn("api.confirm(USER, ids, false)", self.js)             # save only
        for name in ("afterSave", "riskOfferCard", "runRiskCheck", "doctorOfferCard"):
            self.assertIn(f"function {name}", self.js)
        self.assertIn("Yes, check my risk", self.js)
        self.assertIn("Yes, send a summary", self.js)
        self.assertIn("Nothing is sent unless you say yes now.", self.js)
        # order inside afterSave: explanation first, then the offer
        body = self.js[self.js.index("async function afterSave"):self.js.index("/** Step 2")]
        self.assertLess(body.index("api.interpret"), body.index("riskOfferCard()"))

    def test_the_card_can_be_edited_instead_of_only_rejected(self):
        for label in ("Yes, save", "Edit values", "Discard", "Use these values"):
            self.assertIn(label, self.js)
        self.assertNotIn("Something is wrong", self.js)
        self.assertIn("api.editPending(USER, p.pending_id, body)", self.js)

    def test_nothing_in_the_page_still_promises_automatic_sending(self):
        for text in (self.js, self.html):
            self.assertNotRegex(text, r"(?i)shared (with a doctor )?automatically|goes to a doctor automatically|I share a short summary with a doctor automatically")
        self.assertNotIn("handleConfirm", self.js)

    def test_a_reminder_when_records_changed_and_a_way_back_to_my_records(self):
        self.assertIn('id="staleBar"', self.html)
        self.assertIn("RISK_DUE", self.js)
        self.assertIn("data-back-records", self.js)
        self.assertIn("Back to My records", self.js)
        self.assertIn("data-rr=\"yes\"", self.js)                           # "your records changed: check again?" asks first

    def test_every_new_endpoint_exists(self):
        paths = set(main.app.openapi()["paths"])
        for p in ("/users/{user_id}/interpret", "/users/{user_id}/risk/assess", "/users/{user_id}/risk/status", "/pending/{user_id}/{pending_id}"):
            self.assertIn(p, paths)
        for call in ("interpret:", "assessRisk:", "riskStatus:", "editPending:"):
            self.assertIn(call, self.api)


class CitationCleaningTests(unittest.TestCase):
    def test_only_real_citation_numbers_survive(self):
        self.assertEqual(_clean_citations("It matters [1] and more [7] and [n] done [ab].", 2), "It matters [1] and more and done.")
        self.assertEqual(_clean_citations("No citations here.", 0), "No citations here.")
        self.assertEqual(_clean_citations("A [1][2] B", 2), "A [1][2] B")


class NoDuplicateTopLevelNamesTests(unittest.TestCase):
    """A name declared twice at the top of a page script is a SyntaxError that leaves the whole page blank (it happened once with `me`)."""

    def test_page_scripts_declare_each_top_level_name_once(self):
        for js in (Path(main.__file__).parent / "frontend").glob("*/js/*.js"):
            names = re.findall(r"^(?:async\s+)?(?:function\*?\s+|const\s+|let\s+|var\s+)([A-Za-z_$][\w$]*)", js.read_text(encoding="utf-8"), re.M)
            dupes = {n for n in names if names.count(n) > 1}
            self.assertFalse(dupes, f"{js.parent.parent.name}/{js.name}: {dupes}")

if __name__ == "__main__":
    unittest.main()
