# repositories/handoff_repo.py
"""clinician_handoffs: what a patient shared with a clinician, and the clinician's short reply.

Every write that changes the hand-off also keeps the existing risk_status workflow columns
(escalation_* / human_review_*) in step, inside ONE transaction.
"""
from __future__ import annotations

from typing import Optional

from repositories.base import BaseRepository, as_jsonb


class HandoffNotFound(ValueError):
    pass


class HandoffAlreadyReplied(ValueError):
    pass


class HandoffRepository(BaseRepository):
    # ---- reads ---------------------------------------------------------------------------------
    def get(self, handoff_id: str) -> dict | None:
        return self.query_one("SELECT * FROM clinician_handoffs WHERE handoff_id = %s", (handoff_id,))

    def get_for_assessment(self, risk_status_id: str) -> dict | None:
        return self.query_one(
            "SELECT * FROM clinician_handoffs WHERE risk_status_id = %s", (risk_status_id,))

    def list_for_user(self, user_id: str, limit: int = 20) -> list[dict]:
        return self.query_all(
            "SELECT * FROM clinician_handoffs WHERE user_id = %s ORDER BY sent_at DESC LIMIT %s",
            (user_id, limit))

    def list_queue(self, status: Optional[str] = None, limit: int = 50) -> list[dict]:
        """Clinician queue. Newest first; HIGH before MODERATE is left to the caller (all are HIGH today)."""
        return self.query_all(
            """SELECT * FROM clinician_handoffs
               WHERE (%s::text IS NULL OR status = %s::text)
               ORDER BY sent_at DESC LIMIT %s""",
            (status, status, limit))

    # ---- writes --------------------------------------------------------------------------------
    def create(self, *, handoff_id: str, user_id: str, risk_status_id: str, request_id: str,
               pseudonym: str, risk_level: str, week: Optional[int], rule_ids: list,
               bundle: dict, trigger: str = "patient") -> tuple[dict, bool]:
        """Insert the hand-off and flag the risk row, atomically. Returns (row, created).

        A second call for the same assessment returns the existing row (created=False)."""
        from db.connection import get_conn
        from psycopg.rows import dict_row

        with get_conn() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """INSERT INTO clinician_handoffs
                         (handoff_id, user_id, risk_status_id, request_id, patient_pseudonym,
                          risk_level, gestational_week, rule_ids, bundle, trigger_source)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (risk_status_id) DO NOTHING RETURNING *""",
                    (handoff_id, user_id, risk_status_id, request_id, pseudonym,
                     risk_level, week, as_jsonb(list(rule_ids)), as_jsonb(bundle), trigger))
                row = cur.fetchone()
                if row is None:  # lost the race / repeated tap
                    cur.execute("SELECT * FROM clinician_handoffs WHERE risk_status_id = %s", (risk_status_id,))
                    return cur.fetchone(), False
                cur.execute(
                    """UPDATE risk_status
                       SET escalation_status = 'escalated', escalated_at = NOW(),
                           escalation_target = 'clinician',
                           escalation_reason = 'Patient shared a summary with a clinician',
                           human_review_required = TRUE, human_review_status = 'pending'
                       WHERE risk_status_id = %s""", (risk_status_id,))
                return row, True

    def set_receipt(self, handoff_id: str, receipt: str) -> None:
        self.execute("UPDATE clinician_handoffs SET gateway_receipt = %s WHERE handoff_id = %s",
                     (receipt, handoff_id))

    def reply(self, handoff_id: str, reviewer_id: str, note: str) -> dict:
        """Record the clinician's short reply once, and complete the human-review columns."""
        from db.connection import get_conn
        from psycopg.rows import dict_row

        with get_conn() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """UPDATE clinician_handoffs
                       SET status = 'replied', reply_note = %s, reviewer_id = %s, replied_at = NOW()
                       WHERE handoff_id = %s AND status = 'pending' RETURNING *""",
                    (note, reviewer_id, handoff_id))
                row = cur.fetchone()
                if row is None:
                    cur.execute("SELECT status FROM clinician_handoffs WHERE handoff_id = %s", (handoff_id,))
                    existing = cur.fetchone()
                    if existing is None:
                        raise HandoffNotFound(f"Hand-off not found: {handoff_id}")
                    raise HandoffAlreadyReplied(f"Hand-off already has a reply: {handoff_id}")
                cur.execute(
                    """UPDATE risk_status
                       SET human_review_status = 'completed', human_reviewer_id = %s,
                           human_reviewed_at = NOW(), human_review_notes = %s,
                           escalation_status = 'acknowledged', acknowledged_at = NOW()
                       WHERE risk_status_id = %s""",
                    (reviewer_id, note, row["risk_status_id"]))
                return row
