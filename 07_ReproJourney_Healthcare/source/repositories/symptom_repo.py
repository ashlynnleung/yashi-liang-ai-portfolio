# repositories/symptom_repo.py
from datetime import datetime, timedelta
from typing import Optional

from repositories.base import BaseRepository, as_jsonb

class SymptomRepository(BaseRepository):
    # ============================================
    # 查询：单条 / 列表
    # ============================================
    def get_by_id(self, symptom_id: str) -> dict | None:
        return self.query_one(
            "SELECT * FROM symptoms WHERE symptom_id = %s", (symptom_id,)
        )

    def get_recent(self, user_id: str, limit: int = 50) -> list[dict]:
        return self.query_all(
            """
            SELECT * FROM symptoms
            WHERE user_id = %s
            ORDER BY timestamp DESC
            LIMIT %s
            """,
            (user_id, limit),
        )

    def get_recent_by_days(self, user_id: str, days: int = 30) -> list[dict]:
        """最近 N 天的症状。"""
        return self.query_all(
            """
            SELECT * FROM symptoms
            WHERE user_id = %s AND timestamp > NOW() - (%s || ' days')::interval
            ORDER BY timestamp DESC
            """,
            (user_id, days),
        )

    def get_by_pregnancy(self, pregnancy_id: str) -> list[dict]:
        return self.query_all(
            """
            SELECT * FROM symptoms
            WHERE pregnancy_id = %s
            ORDER BY timestamp DESC
            """,
            (pregnancy_id,),
        )

    def get_by_date_range(
        self, user_id: str, start: datetime, end: datetime
    ) -> list[dict]:
        return self.query_all(
            """
            SELECT * FROM symptoms
            WHERE user_id = %s AND timestamp >= %s AND timestamp < %s
            ORDER BY timestamp DESC
            """,
            (user_id, start, end),
        )

    # ============================================
    # 查询：风险相关
    # ============================================
    def get_red_flags(self, user_id: str, limit: int = 20) -> list[dict]:
        """查所有未解决的红旗症状。Agent 4 用。"""
        return self.query_all(
            """
            SELECT * FROM symptoms
            WHERE user_id = %s AND is_red_flag = TRUE
            ORDER BY timestamp DESC
            LIMIT %s
            """,
            (user_id, limit),
        )

    def get_requiring_human(self, user_id: str) -> list[dict]:
        """查所有需人工介入的症状。"""
        return self.query_all(
            """
            SELECT * FROM symptoms
            WHERE user_id = %s AND requires_human = TRUE
            ORDER BY timestamp DESC
            """,
            (user_id,),
        )

    def get_pending_confirmation(self, user_id: str) -> list[dict]:
        """待用户确认的症状列表。"""
        return self.query_all(
            """
            SELECT * FROM symptoms
            WHERE user_id = %s AND user_confirmation_status = 'pending'
            ORDER BY timestamp DESC
            """,
            (user_id,),
        )

    # ============================================
    # 查询：给 state_loader 用
    # ============================================
    def get_for_shared_state(self, user_id: str, limit: int = 30) -> list[dict]:
        """返回 SharedUserState 需要的字段（去掉过长 JSONB）。"""
        return self.query_all(
            """
            SELECT symptom_id, symptom, severity, timestamp,
                   symptom_category, body_location,
                   is_red_flag, red_flag_reason, risk_level, requires_human,
                   gestational_week_at_onset, is_pregnancy_related, user_description,
                   user_confirmation_status, user_confirmed_at
            FROM symptoms
            WHERE user_id = %s AND withdrawn_at IS NULL
            ORDER BY timestamp DESC
            LIMIT %s
            """,
            (user_id, limit),
        )

    # ============================================
    # 写入：插入
    # ============================================
    def insert(self, symptom: dict) -> str:
        """插入症状，返回 symptom_id。

        必填：user_id, symptom, severity, timestamp
        可选：其他所有字段（None 即用数据库默认值）
        """

        sql = """
        INSERT INTO symptoms (
            user_id, pregnancy_id, report_id,
            symptom, severity, timestamp,
            symptom_category, symptom_type,
            duration_minutes, duration_text,
            frequency, onset_pattern, body_location, laterality,
            character, intensity_scale,
            triggers, relieving_factors, aggravating_factors,
            associated_symptoms,
            user_description, source_message_id,
            gestational_week_at_onset, is_pregnancy_related, pregnancy_trimester,
            is_red_flag, red_flag_reason,
            risk_level, requires_human,
            escalated_at, escalation_reason,
            data_source, confidence,
            user_confirmation_status, user_confirmed_at
        ) VALUES (
            %(user_id)s, %(pregnancy_id)s, %(report_id)s,
            %(symptom)s, %(severity)s, %(timestamp)s,
            %(symptom_category)s, %(symptom_type)s,
            %(duration_minutes)s, %(duration_text)s,
            %(frequency)s, %(onset_pattern)s, %(body_location)s, %(laterality)s,
            %(character)s, %(intensity_scale)s,
            %(triggers)s, %(relieving_factors)s, %(aggravating_factors)s,
            %(associated_symptoms)s,
            %(user_description)s, %(source_message_id)s,
            %(gestational_week_at_onset)s, %(is_pregnancy_related)s, %(pregnancy_trimester)s,
            %(is_red_flag)s, %(red_flag_reason)s,
            %(risk_level)s, %(requires_human)s,
            %(escalated_at)s, %(escalation_reason)s,
            %(data_source)s, %(confidence)s,
            %(user_confirmation_status)s, %(user_confirmed_at)s
        ) RETURNING symptom_id
        """
        # 补全缺省键，避免 KeyError
        defaults = {
            "pregnancy_id": None,
            "report_id": None,
            "symptom_category": None,
            "symptom_type": "physical",
            "duration_minutes": None,
            "duration_text": None,
            "frequency": "unknown",
            "onset_pattern": "unknown",
            "body_location": None,
            "laterality": "unknown",
            "character": None,
            "intensity_scale": None,
            "triggers": [],
            "relieving_factors": [],
            "aggravating_factors": [],
            "associated_symptoms": [],
            "user_description": None,
            "source_message_id": None,
            "gestational_week_at_onset": None,
            "is_pregnancy_related": False,
            "pregnancy_trimester": "unknown",
            "is_red_flag": False,
            "red_flag_reason": None,
            "risk_level": "UNKNOWN",
            "requires_human": False,
            "escalated_at": None,
            "escalation_reason": None,
            "data_source": "user_input",
            "confidence": None,
            "user_confirmation_status": "pending",
            "user_confirmed_at": None,
        }
        for required in ("user_id", "symptom", "severity", "timestamp"):
            if symptom.get(required) is None:
                raise ValueError(f"Missing required field: {required}")
        params = {**defaults, **symptom}

        # JSONB 列必须显式适配：空 list 否则会被当成 Postgres 数组而写入失败
        for f in ("triggers", "relieving_factors", "aggravating_factors",
                  "associated_symptoms"):
            params[f] = as_jsonb(params.get(f) or [])

        row = self.execute_returning_one(sql, params)
        return str(row["symptom_id"])

    # ============================================
    # 写入：Agent 4 更新风险
    # ============================================
    def update_risk(
        self,
        symptom_id: str,
        risk_level: str,
        requires_human: bool,
        escalated_at: Optional[datetime] = None,
        escalation_reason: Optional[str] = None,
    ) -> None:
        """Agent 4 更新风险等级。必须一起更新，因为约束要求
        risk_level=HIGH 时 requires_human=TRUE。"""
        allowed = {"LOW", "MODERATE", "HIGH", "UNKNOWN"}
        if risk_level not in allowed:
            raise ValueError(f"Invalid risk_level: {risk_level}")

        rc = self.execute_returning_rowcount(
            """
            UPDATE symptoms
            SET risk_level = %s,
                requires_human = %s,
                escalated_at = %s,
                escalation_reason = %s
            WHERE symptom_id = %s
            """,
            (risk_level, requires_human, escalated_at, escalation_reason, symptom_id),
        )
        if rc == 0:
            raise ValueError(f"Symptom not found: {symptom_id}")

    # ============================================
    # 写入：用户确认 / 拒绝
    # ============================================
    def confirm_by_user(self, symptom_id: str, edited: bool = False) -> None:
        """用户确认。edited=True 表示用户修改后确认。"""
        status = "confirmed"
        rc = self.execute_returning_rowcount(
            """
            UPDATE symptoms
            SET user_confirmation_status = %s, user_confirmed_at = NOW()
            WHERE symptom_id = %s
            """,
            (status, symptom_id),
        )
        if rc == 0:
            raise ValueError(f"Symptom not found: {symptom_id}")

    def reject_by_user(self, symptom_id: str, reason: Optional[str] = None) -> None:
        rc = self.execute_returning_rowcount(
            """
            UPDATE symptoms
            SET user_confirmation_status = 'rejected'
            WHERE symptom_id = %s
            """,
            (symptom_id,),
        )
        if rc == 0:
            raise ValueError(f"Symptom not found: {symptom_id}")

    def auto_confirm(self, symptom_id: str) -> None:
        """系统自动确认（如用户直接输入）。"""
        rc = self.execute_returning_rowcount(
            """
            UPDATE symptoms
            SET user_confirmation_status = 'auto_confirmed',
                user_confirmed_at = NOW()
            WHERE symptom_id = %s
            """,
            (symptom_id,),
        )
        if rc == 0:
            raise ValueError(f"Symptom not found: {symptom_id}")