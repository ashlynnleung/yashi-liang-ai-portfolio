"""SQL for the patient's "My records" page: list everything she saved (also what she withdrew), edit, withdraw, restore."""
from __future__ import annotations

from typing import Optional

from repositories.base import BaseRepository, as_jsonb

_REPORT_COLS = """report_id, report_type, report_date, report_title, source_file, file_format, extracted_data, ocr_confidence,
                  ocr_engine, user_confirmation_status, verified_by_clinician, created_at, withdrawn_at,
                  gestational_week_at_report"""
_SYMPTOM_COLS = """symptom_id, symptom, severity, timestamp, user_description, data_source, user_confirmation_status,
                   created_at, withdrawn_at"""
# a record the patient confirmed. Pending proposals are not records yet; rejected ones were never saved.
_REPORT_OK = "user_confirmation_status IN ('confirmed','edited')"
_SYMPTOM_OK = "user_confirmation_status IN ('confirmed','auto_confirmed')"


class RecordsRepository(BaseRepository):
    # ---- reads (always scoped to the user) ----
    def list_reports(self, user_id: str, limit: int = 200) -> list[dict]:
        return self.query_all(
            f"SELECT {_REPORT_COLS} FROM reports WHERE user_id = %s AND {_REPORT_OK} "
            "ORDER BY report_date DESC, created_at DESC LIMIT %s", (user_id, limit))

    def list_symptoms(self, user_id: str, limit: int = 200) -> list[dict]:
        return self.query_all(
            f"SELECT {_SYMPTOM_COLS} FROM symptoms WHERE user_id = %s AND {_SYMPTOM_OK} "
            "ORDER BY timestamp DESC LIMIT %s", (user_id, limit))

    def get_report(self, user_id: str, report_id: str) -> Optional[dict]:
        return self.query_one(
            f"SELECT {_REPORT_COLS} FROM reports WHERE report_id = %s AND user_id = %s AND {_REPORT_OK}", (report_id, user_id))

    def get_symptom(self, user_id: str, symptom_id: str) -> Optional[dict]:
        return self.query_one(
            f"SELECT {_SYMPTOM_COLS} FROM symptoms WHERE symptom_id = %s AND user_id = %s AND {_SYMPTOM_OK}", (symptom_id, user_id))

    def latest_change_at(self, user_id: str):
        """The most recent time a saved report or symptom of hers was added, corrected, withdrawn or restored (None if she has none)."""
        row = self.query_one(
            f"""SELECT GREATEST(
                  (SELECT max(updated_at) FROM reports  WHERE user_id = %s AND {_REPORT_OK}),
                  (SELECT max(updated_at) FROM symptoms WHERE user_id = %s AND {_SYMPTOM_OK})) AS t""", (user_id, user_id))
        return row["t"] if row else None

    # ---- writes ----
    def update_report(self, user_id: str, report_id: str, *, extracted_data: dict, title: Optional[str], report_date: str,
                      reset_week: bool, fetal_heart_rate: Optional[int], fetal_count: Optional[int],
                      estimated_fetal_weight_g: Optional[int]) -> Optional[dict]:
        """The patient's corrected version replaces the stored one; the report counts as 'edited' by her."""
        return self.execute_returning_one(
            f"""UPDATE reports
                SET extracted_data = %s, report_title = %s, report_date = %s,
                    gestational_week_at_report = CASE WHEN %s THEN NULL ELSE gestational_week_at_report END,
                    fetal_heart_rate = %s, fetal_count = %s, estimated_fetal_weight_g = %s,
                    user_confirmation_status = 'edited', user_confirmed_at = NOW()
                WHERE report_id = %s AND user_id = %s AND withdrawn_at IS NULL AND {_REPORT_OK}
                RETURNING {_REPORT_COLS}""",
            (as_jsonb(extracted_data), title, report_date, reset_week, fetal_heart_rate, fetal_count,
             estimated_fetal_weight_g, report_id, user_id))

    def update_symptom_severity(self, user_id: str, symptom_id: str, severity: str) -> Optional[dict]:
        return self.execute_returning_one(
            f"""UPDATE symptoms SET severity = %s
                WHERE symptom_id = %s AND user_id = %s AND withdrawn_at IS NULL AND {_SYMPTOM_OK}
                RETURNING {_SYMPTOM_COLS}""", (severity, symptom_id, user_id))

    def set_withdrawn(self, kind: str, user_id: str, record_id: str, withdrawn: bool) -> Optional[dict]:
        if kind == "report":
            table, key, cols, ok = "reports", "report_id", _REPORT_COLS, _REPORT_OK
        else:
            table, key, cols, ok = "symptoms", "symptom_id", _SYMPTOM_COLS, _SYMPTOM_OK
        stamp = "COALESCE(withdrawn_at, NOW())" if withdrawn else "NULL"
        return self.execute_returning_one(
            f"UPDATE {table} SET withdrawn_at = {stamp} WHERE {key} = %s AND user_id = %s AND {ok} RETURNING {cols}",
            (record_id, user_id))
