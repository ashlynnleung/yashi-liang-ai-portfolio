"""The chat survives leaving the page: what the script must do (checked on the source; the behaviour was verified in a browser)."""
from __future__ import annotations

import os
import re
import unittest
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/unit_test")

import main

APP = Path(main.__file__).parent / "frontend" / "app"


class ChatHistoryStaticTests(unittest.TestCase):
    def setUp(self):
        self.js = (APP / "js" / "main.js").read_text(encoding="utf-8")
        self.html = (APP / "index.html").read_text(encoding="utf-8")

    def test_history_is_kept_per_patient_and_replayed_read_only(self):
        self.assertIn("rj_chat_${USER}", self.js)                          # one history per patient, never shared between users
        self.assertIn("replayChat(earlier)", self.js)
        self.assertRegex(self.js, r"querySelectorAll\('button, input, textarea, select'\)\.forEach\(\(x\) => x\.remove\(\)\)")   # no dead buttons

    def test_the_typing_dots_and_card_intros_are_not_remembered(self):
        self.assertRegex(self.js, r"typing[^`]*</div>',\s*'happy',\s*false\)")
        self.assertIn("${esc(intro)}</div>`, 'happy', false)", self.js)

    def test_a_reply_that_came_while_away_is_shown_once(self):
        self.assertIn("function announceReplies(", self.js)
        self.assertIn("rj_ann_${USER}", self.js)
        self.assertEqual(len(re.findall(r"announceReplies\(", self.js)), 3)    # definition, start-up, polling

    def test_pending_cards_come_back_and_the_history_can_be_cleared(self):
        self.assertIn("proposalCard(PENDING, 'You have changes waiting for your OK.", self.js)
        self.assertIn('id="clearChat"', self.html)
        self.assertIn("localStorage.removeItem(CHAT_KEY)", self.js)

    def test_storage_is_bounded_and_failures_are_swallowed(self):
        self.assertIn("CHAT_MAX = 60", self.js)
        self.assertIn("storage full: drop the oldest", self.js)


if __name__ == "__main__":
    unittest.main()
