"""Agent 3 now emits a standard audit event (paths, document names, decision; never question/answer text)
and the Orchestrator forwards it through Agent 5. LLM, retrieval and Agent 5 are mocked."""
from __future__ import annotations

import json
import os
import unittest
from datetime import date
from unittest import mock

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/unit_test")

from agents import consultant, orchestrator
from agents.agent5.governance.schema_validator import validate_event
from schemas.agent_io import AgentInput, AgentOutput
from schemas.shared_state import Pregnancy, ReportItem, SharedUserState

Q = "My blood test result looks abnormal, should I worry?"
CHUNKS = [
    {"chunk_id": "c1", "source_doc": "WHO antenatal care.md", "section": "Remarks",
     "content": "Haemoglobin below 11 g/dL warrants review.", "relevance_score": 0.81, "page": None, "metadata": {}},
    {"chunk_id": "c2", "source_doc": "NICE antenatal care.md", "section": "Anaemia",
     "content": "Offer testing.", "relevance_score": 0.64, "page": None, "metadata": {}}]


def rep(rid, status, **data):
    return ReportItem(report_id=rid, report_type="blood_test", report_date=date(2026, 9, 1), extracted_data=data,
                      user_confirmation_status=status, ocr_status="completed", ocr_confidence=0.9)


def state():
    return SharedUserState(user_id="u1", pregnancy=Pregnancy(gestational_week=26),
                           reports=[rep("aaaa1111", "confirmed", hemoglobin_g_dl=10.2),
                                    rep("bbbb2222", "pending", systolic_bp=190)])


def run(question=Q, chunks=CHUNKS, required=None):
    agent_input = AgentInput(request_id="req_a3", user_id="u1", task="consult", user_message=question,
                             state=state(), context={"session_id": None}, requested_by="user")
    with mock.patch.object(consultant, "_get_required_info", return_value=required or []), \
            mock.patch.object(consultant, "retrieve", return_value=chunks), \
            mock.patch.object(consultant, "chat", return_value="It depends [1]."), \
            mock.patch.object(consultant, "_record_consultation", return_value="cid-123"):
        return consultant.run(agent_input, state())


class ConsultAuditEventTests(unittest.TestCase):
    def test_answer_event_is_standard_and_content_free(self):
        out = run()
        self.assertEqual(len(out.audit_events), 1)
        event = out.audit_events[0].model_dump(mode="json")
        self.assertEqual(validate_event(event), [])  # Agent 5's own validator accepts it
        self.assertEqual((event["agent"], event["action"], event["request_id"]), ("consultant", "consult_answer", "req_a3"))
        self.assertIn("reports[aaaa1111].extracted_data.hemoglobin_g_dl", event["data_accessed"])
        self.assertIn("pregnancy.gestational_week", event["data_accessed"])
        self.assertEqual(event["source"], ["WHO antenatal care.md", "NICE antenatal care.md"])
        self.assertIn("consultation_id=cid-123", event["decision"])
        self.assertIn("chunks=2", event["decision"])
        self.assertEqual((event["risk_level"], event["human_required"]), ("UNKNOWN", False))
        text = json.dumps(event)
        for private in ("abnormal", "worry", "It depends", "10.2", "Haemoglobin below"):
            self.assertNotIn(private, text)

    def test_unconfirmed_reports_are_not_listed_as_accessed(self):
        text = json.dumps(run().audit_events[0].model_dump(mode="json")["data_accessed"])
        self.assertNotIn("bbbb2222", text)

    def test_low_evidence_and_fallback_actions(self):
        weak = [dict(CHUNKS[0], relevance_score=0.52)]
        self.assertEqual(run(chunks=weak).audit_events[0].action, "consult_low_evidence")
        self.assertEqual(run(chunks=[]).audit_events[0].action, "consult_fallback")

    def test_clarification_action(self):
        out = run(required=[{"field": "gestational_week", "priority": "critical", "why": "x",
                             "question_template": "How many weeks pregnant are you?"}])
        # state already has the week, so no clarification: answer path
        self.assertEqual(out.audit_events[0].action, "consult_answer")
        direct = consultant._ask_clarification(
            AgentInput(request_id="req_a3", user_id="u1", task="consult", user_message=Q, state=state(),
                       context={}, requested_by="user"),
            state(), None, Q, "gestational_week", 0, "How many weeks?")
        self.assertEqual(consultant._audit_action(direct), "consult_clarification")

    def test_event_building_failure_never_breaks_the_answer(self):
        with mock.patch.object(consultant, "_audit_paths", side_effect=RuntimeError("boom")):
            out = run()
        self.assertEqual(out.status, "success")
        self.assertEqual(out.audit_events, [])


class OrchestratorForwardingTests(unittest.TestCase):
    def go(self, governance):
        agent_input = AgentInput(request_id="req_a3", user_id="u1", task="consult", user_message=Q,
                                 state=state(), context={"session_id": None}, requested_by="user")
        with mock.patch("agents.governance.run", governance), \
                mock.patch.object(consultant, "_get_required_info", return_value=[]), \
                mock.patch.object(consultant, "retrieve", return_value=CHUNKS), \
                mock.patch.object(consultant, "chat", return_value="It depends [1]."), \
                mock.patch.object(consultant, "_record_consultation", return_value="cid-123"):
            return orchestrator._route_and_run("consult", agent_input, state())

    def test_events_go_through_agent5_record_audit(self):
        seen = []

        def governance(agent_input, state):
            seen.append((agent_input.task, agent_input.context["audit_events"]))
            return AgentOutput(agent="governance", status="success", summary="ok")

        out = self.go(governance)
        self.assertEqual(seen[0][0], "record_audit")
        self.assertEqual(seen[0][1][0]["agent"], "consultant")
        self.assertTrue(out.workflow["audit_recorded"])

    def test_audit_failure_keeps_the_answer_and_says_so(self):
        def governance(agent_input, state):
            return AgentOutput(agent="governance", status="error", summary="x", error="audit_write_failed")

        out = self.go(governance)
        self.assertEqual(out.status, "success")
        self.assertIn("It depends", out.summary)
        self.assertFalse(out.workflow["audit_recorded"])


if __name__ == "__main__":
    unittest.main()
