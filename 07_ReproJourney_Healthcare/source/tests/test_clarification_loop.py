"""Agent 3 clarification loop: a medication question without an allergy on file makes Pip ask first;
the reply is read as temporary context (never saved) and the Orchestrator routes it back to Agent 3.
LLM, retrieval and the consultation table are mocked."""
from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/unit_test")

from agents import consultant, orchestrator
from schemas.agent_io import AgentInput
from schemas.shared_state import MedicalHistoryItem, Pregnancy, SharedUserState

Q = "Can I take ibuprofen for my headache?"
CHUNKS = [{"chunk_id": "c1", "source_doc": "WHO antenatal care.md", "section": "Remarks",
           "content": "Avoid NSAIDs in pregnancy.", "relevance_score": 0.8, "page": None, "metadata": {}}]


def state(week=26, allergy=False):
    hist = [MedicalHistoryItem(history_id="h1", record_type="allergy", allergen="penicillin")] if allergy else []
    return SharedUserState(user_id="u1", pregnancy=Pregnancy(gestational_week=week) if week else None, medical_history=hist)


class FakeRepo:
    """Stands in for ConsultationRepository: remembers the last ask_clarification row."""
    rows: list = []

    def get_clarification_pending(self, session_id, user_id):
        last = self.rows[-1] if self.rows else None            # same rule as the SQL: only the session's latest row counts
        if last and last["reasoning_path"] == "ask_clarification" \
                and last["clarification_round"] < consultant.settings.agent3_max_clarification_rounds:
            return last
        return None


def fake_record(**kw):
    FakeRepo.rows.append({"query": kw["query"], "response": kw["response"], "reasoning_path": kw["reasoning_path"],
                          "clarification_round": kw["clarification_round"], "consultation_id": f"c{len(FakeRepo.rows)}"})
    return "cid"


def call(task, message, st, rounds=None):
    ai = AgentInput(request_id="r", user_id="u1", task=task, user_message=message, state=st,
                    context={"session_id": "s1"}, requested_by="user")
    with mock.patch.object(consultant, "ConsultationRepository", FakeRepo), \
            mock.patch.object(consultant, "_record_consultation", side_effect=fake_record), \
            mock.patch.object(consultant, "_generate_clarification_question",
                              side_effect=lambda **k: k["template_fallback"]), \
            mock.patch.object(consultant, "retrieve", return_value=CHUNKS), \
            mock.patch.object(consultant, "chat", return_value="Paracetamol is preferred [1]."):
        return consultant.run(ai, st)


class ClarificationLoopTests(unittest.TestCase):
    def setUp(self):
        FakeRepo.rows = []

    def test_missing_allergy_triggers_a_question(self):
        out = call("consult", Q, state())
        self.assertEqual(out.status, "needs_info")
        self.assertEqual(out.next_action, ["ask_user: allergies"])
        self.assertIn("allerg", out.summary.lower())

    def test_allergy_on_file_answers_directly(self):
        self.assertEqual(call("consult", Q, state(allergy=True)).status, "success")

    def test_reply_is_used_and_not_saved(self):
        call("consult", Q, state())
        st = state()
        out = call("follow_up", "No, none", st)
        self.assertEqual(out.status, "success")
        self.assertIn("Paracetamol", out.summary)
        self.assertEqual(st.medical_history, [])  # nothing written to the caller's record

    def test_round_counter_counts_up_and_stops_at_the_limit(self):
        call("consult", Q, state(week=None))                      # round 0: asks for the week
        self.assertEqual(FakeRepo.rows[-1]["clarification_round"], 0)
        out = call("follow_up", "hmm not sure", state(week=None))  # still no week: asks again, round 1
        self.assertEqual(out.status, "needs_info")
        self.assertEqual(FakeRepo.rows[-1]["clarification_round"], 1)
        out = call("follow_up", "no idea", state(week=None))      # limit of 2 questions reached: no third question
        self.assertEqual(out.next_action, ["suggest_consult_doctor"])
        self.assertEqual(len([r for r in FakeRepo.rows if r["clarification_round"] < 2]), 2)
        self.assertIsNone(FakeRepo().get_clarification_pending("s1", "u1"))  # limit reached: no more pending

    def test_parse_allergy_reply(self):
        p = consultant._parse_allergy_reply
        for no in ("no", "None", "No known allergies", "I am not allergic to anything", "没有过敏"):
            self.assertEqual(p(no), "none reported", no)
        self.assertEqual(p("I'm allergic to penicillin"), "penicillin")
        self.assertEqual(p("Yes, aspirin"), "aspirin")
        self.assertIsNone(p("  "))


class RoutingTests(unittest.TestCase):
    def test_reply_to_a_pending_question_goes_to_follow_up(self):
        with mock.patch("repositories.consultation_repo.ConsultationRepository.get_clarification_pending",
                        return_value={"query": Q}):
            self.assertTrue(orchestrator.is_clarification_reply("u1", "s1", "No, none"))
            self.assertFalse(orchestrator.is_clarification_reply("u1", "s1", "What about coffee?"))  # a new question
            self.assertFalse(orchestrator.is_clarification_reply("u1", "s1", "No", has_file=True))
            self.assertFalse(orchestrator.is_clarification_reply("u1", None, "No"))

    def test_nothing_pending_means_normal_routing(self):
        with mock.patch("repositories.consultation_repo.ConsultationRepository.get_clarification_pending",
                        return_value=None):
            self.assertFalse(orchestrator.is_clarification_reply("u1", "s1", "No, none"))

    def test_follow_up_is_an_agent3_task(self):
        self.assertIn("follow_up", orchestrator.AGENT3_TASKS)


if __name__ == "__main__":
    unittest.main()
