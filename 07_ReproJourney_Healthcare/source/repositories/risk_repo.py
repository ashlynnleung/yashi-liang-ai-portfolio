# repositories/risk_repo.py
from datetime import datetime
from typing import Optional

from repositories.base import BaseRepository
import json
from uuid import UUID

class RiskRepository(BaseRepository):
    # ============================================
    # 查询
    # ============================================
    def get_by_id(self, risk_status_id: str) -> dict | None:
        return self.query_one(
            "SELECT * FROM risk_status WHERE risk_status_id = %s",
            (risk_status_id,),
        )

    def get_current(self, user_id: str) -> dict | None:
        return self.query_one(
            """
            SELECT * FROM risk_status
            WHERE user_id = %s AND is_current = TRUE
            LIMIT 1
            """,
            (user_id,),
        )

    def get_history(self, user_id: str, limit: int = 20) -> list[dict]:
        """历史风险记录（按时间倒序）。"""
        return self.query_all(
            """
            SELECT * FROM risk_status
            WHERE user_id = %s
            ORDER BY assessed_at DESC
            LIMIT %s
            """,
            (user_id, limit),
        )

    def get_high_risk_users(self) -> list[dict]:
        """所有当前高风险用户。用于后台监控。"""
        return self.query_all(
            """
            SELECT * FROM risk_status
            WHERE is_current = TRUE AND level = 'HIGH'
            ORDER BY assessed_at DESC
            """
        )

    def get_requiring_human(self) -> list[dict]:
        """所有当前需人工介入的风险。"""
        return self.query_all(
            """
            SELECT * FROM risk_status
            WHERE is_current = TRUE AND requires_human = TRUE
            ORDER BY assessed_at DESC
            """
        )

    def get_pending_escalations(self) -> list[dict]:
        """待升级的风险列表。"""
        return self.query_all(
            """
            SELECT * FROM risk_status
            WHERE escalation_status = 'pending'
            ORDER BY assessed_at DESC
            """
        )

    def get_for_shared_state(self, user_id: str) -> dict | None:
        """SharedUserState 需要的字段。"""
        return self.query_one(
            """
            SELECT risk_status_id, level, reasons, requires_human,
                   risk_category, urgency, clinical_summary,
                   escalation_status, assessed_at, is_current
            FROM risk_status
            WHERE user_id = %s AND is_current = TRUE
            LIMIT 1
            """,
            (user_id,),
        )

    # ============================================
    # 写入：新建（核心）
    # ============================================
    def insert_new(self, risk: dict) -> str:
        """插入新风险记录，并将旧记录 is_current 设为 FALSE。

        必填：user_id
        建议必填：level, reasons, requires_human, assessed_by
        其他字段走默认值。
        """
        allowed_levels = {"LOW", "MODERATE", "HIGH", "UNKNOWN"}
        if risk.get("level", "UNKNOWN") not in allowed_levels:
            raise ValueError(f"Invalid level: {risk.get('level')}")

        # 约束：level=HIGH 必须 requires_human=TRUE
        level = risk.get("level", "UNKNOWN")
        requires_human = risk.get("requires_human", False)
        if level == "HIGH" and not requires_human:
            raise ValueError("level='HIGH' requires requires_human=True")

        defaults = {
            "pregnancy_id": None,
            "level": "UNKNOWN",
            "reasons": [],
            "requires_human": False,
            "trigger_type": None,
            "related_symptom_ids": [],
            "related_report_ids": [],
            "rule_id": None,
            "rule_version": None,
            "risk_category": None,
            "urgency": "routine",
            "severity_score": None,
            "confidence": None,
            "clinical_summary": None,
            "escalation_status": "not_required",
            "escalated_at": None,
            "escalation_target": None,
            "escalation_reason": None,
            "escalation_notes": None,
            "acknowledged_at": None,
            "resolved_at": None,
            "resolution_notes": None,
            "human_review_required": False,
            "human_review_status": "not_required",
            "human_reviewer_id": None,
            "human_reviewed_at": None,
            "human_review_notes": None,
            "previous_level": None,
            "level_change_direction": "new",
            "is_current": True,
            "user_notified": False,
            "notification_method": None,
            "notified_at": None,
            "notification_content": None,
            "assessed_by": "agent_4",
            "agent_version": "v1.0",
            "rule_engine_version": None,
            "data_source": "system",
            "retention_until": None,
        }
        params = {**defaults, **risk}

        # psycopg adapts Python lists as PostgreSQL arrays. Serialize the JSONB
        # reasons field explicitly; related_*_ids remain native UUID arrays.
        params["reasons"] = json.dumps(params["reasons"])
        for field in ("related_symptom_ids", "related_report_ids"):
            params[field] = [UUID(str(value)) for value in params[field]]

        sql = """
        INSERT INTO risk_status (
            user_id, pregnancy_id,
            level, reasons, requires_human,
            trigger_type, related_symptom_ids, related_report_ids,
            rule_id, rule_version,
            risk_category, urgency, severity_score, confidence, clinical_summary,
            escalation_status, escalated_at, escalation_target,
            escalation_reason, escalation_notes,
            acknowledged_at, resolved_at, resolution_notes,
            human_review_required, human_review_status,
            human_reviewer_id, human_reviewed_at, human_review_notes,
            previous_level, level_change_direction, is_current,
            user_notified, notification_method, notified_at, notification_content,
            assessed_by, agent_version, rule_engine_version,
            data_source, retention_until
        ) VALUES (
            %(user_id)s, %(pregnancy_id)s,
            %(level)s, %(reasons)s, %(requires_human)s,
            %(trigger_type)s, %(related_symptom_ids)s, %(related_report_ids)s,
            %(rule_id)s, %(rule_version)s,
            %(risk_category)s, %(urgency)s, %(severity_score)s, %(confidence)s, %(clinical_summary)s,
            %(escalation_status)s, %(escalated_at)s, %(escalation_target)s,
            %(escalation_reason)s, %(escalation_notes)s,
            %(acknowledged_at)s, %(resolved_at)s, %(resolution_notes)s,
            %(human_review_required)s, %(human_review_status)s,
            %(human_reviewer_id)s, %(human_reviewed_at)s, %(human_review_notes)s,
            %(previous_level)s, %(level_change_direction)s, %(is_current)s,
            %(user_notified)s, %(notification_method)s, %(notified_at)s, %(notification_content)s,
            %(assessed_by)s, %(agent_version)s, %(rule_engine_version)s,
            %(data_source)s, %(retention_until)s
        ) RETURNING risk_status_id
        """

        # 用同一事务：先置旧记录 is_current=FALSE，再插新记录
        with self._cursor() as cur:
            cur.execute(
                """
                UPDATE risk_status SET is_current = FALSE
                WHERE user_id = %s AND is_current = TRUE
                """,
                (params["user_id"],),
            )
            cur.execute(sql, params)
            row = cur.fetchone()
            return str(row["risk_status_id"])

    # ============================================
    # 写入：升级（Agent 4 触发）
    # ============================================
    def escalate(
        self,
        risk_status_id: str,
        target: str,
        reason: str,
        notes: Optional[str] = None,
    ) -> None:
        """触发升级。"""
        allowed_targets = {
            "clinician", "emergency_services", "family", "user_self", "none"
        }
        if target not in allowed_targets:
            raise ValueError(f"Invalid escalation_target: {target}")

        rc = self.execute_returning_rowcount(
            """
            UPDATE risk_status
            SET escalation_status = 'escalated',
                escalated_at = NOW(),
                escalation_target = %s,
                escalation_reason = %s,
                escalation_notes = %s
            WHERE risk_status_id = %s
            """,
            (target, reason, notes, risk_status_id),
        )
        if rc == 0:
            raise ValueError(f"Risk not found: {risk_status_id}")

    def acknowledge(self, risk_status_id: str, reviewer_id: str) -> None:
        """医生已接收。"""
        rc = self.execute_returning_rowcount(
            """
            UPDATE risk_status
            SET escalation_status = 'acknowledged',
                acknowledged_at = NOW(),
                human_reviewer_id = %s
            WHERE risk_status_id = %s
            """,
            (reviewer_id, risk_status_id),
        )
        if rc == 0:
            raise ValueError(f"Risk not found: {risk_status_id}")

    def resolve(self, risk_status_id: str, notes: Optional[str] = None) -> None:
        """风险已解决。"""
        rc = self.execute_returning_rowcount(
            """
            UPDATE risk_status
            SET escalation_status = 'resolved',
                resolved_at = NOW(),
                resolution_notes = %s
            WHERE risk_status_id = %s
            """,
            (notes, risk_status_id),
        )
        if rc == 0:
            raise ValueError(f"Risk not found: {risk_status_id}")

    # ============================================
    # 写入：用户通知
    # ============================================
    def mark_notified(
        self,
        risk_status_id: str,
        method: str,
        content: str,
    ) -> None:
        allowed_methods = {
            "in_app", "email", "sms", "push", "phone_call", "none"
        }
        if method not in allowed_methods:
            raise ValueError(f"Invalid notification_method: {method}")

        rc = self.execute_returning_rowcount(
            """
            UPDATE risk_status
            SET user_notified = TRUE,
                notification_method = %s,
                notified_at = NOW(),
                notification_content = %s
            WHERE risk_status_id = %s
            """,
            (method, content, risk_status_id),
        )
        if rc == 0:
            raise ValueError(f"Risk not found: {risk_status_id}")

    # ============================================
    # 写入：人工复核
    # ============================================
    def request_human_review(self, risk_status_id: str) -> None:
        rc = self.execute_returning_rowcount(
            """
            UPDATE risk_status
            SET human_review_required = TRUE,
                human_review_status = 'pending'
            WHERE risk_status_id = %s
            """,
            (risk_status_id,),
        )
        if rc == 0:
            raise ValueError(f"Risk not found: {risk_status_id}")

    # repositories/risk_repo.py
    def count_pending_human_review(self, user_id: str) -> int:
        return self.query_scalar(
            """
            SELECT COUNT(*) FROM risk_status
            WHERE user_id = %s AND is_current = TRUE
            AND human_review_status = 'pending'
            """,
            (user_id,),
        ) or 0
