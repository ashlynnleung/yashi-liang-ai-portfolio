# repositories/pending_update_repo.py
from datetime import datetime
from typing import Optional
import json

from psycopg.types.json import Jsonb

from repositories.base import BaseRepository


class PendingUpdateRepository(BaseRepository):
    # ============================================
    # 查询
    # ============================================

    def get_by_id(self, pending_id: str) -> dict | None:
        return self.query_one(
            "SELECT * FROM pending_updates WHERE pending_id = %s",
            (pending_id,),
        )

    def get_pending_by_user(self, user_id: str) -> list[dict]:
        """用户所有待确认提案。"""
        return self.query_all(
            """
            SELECT * FROM pending_updates
            WHERE user_id = %s AND status = 'pending'
            ORDER BY created_at DESC
            """,
            (user_id,),
        )

    def get_pending_by_session(self, session_id: str) -> list[dict]:
        """会话内待确认提案。"""
        return self.query_all(
            """
            SELECT * FROM pending_updates
            WHERE session_id = %s AND status = 'pending'
            ORDER BY created_at DESC
            """,
            (session_id,),
        )

    def get_pending_by_target(
        self, target_table: str, target_record_id: str
    ) -> list[dict]:
        """按目标记录查所有待确认提案。"""
        return self.query_all(
            """
            SELECT * FROM pending_updates
            WHERE target_table = %s AND target_record_id = %s AND status = 'pending'
            ORDER BY created_at DESC
            """,
            (target_table, target_record_id),
        )

    def get_high_impact_pending(self, user_id: str) -> list[dict]:
        """高影响待确认提案（需要更醒目的 UI）。"""
        return self.query_all(
            """
            SELECT * FROM pending_updates
            WHERE user_id = %s AND status = 'pending' AND is_high_impact = TRUE
            ORDER BY created_at DESC
            """,
            (user_id,),
        )
    # ============================================
    # 补 1：按 request_id 查
    # ============================================
    def get_pending_by_request_id(
        self, request_id: str, user_id: Optional[str] = None
    ) -> list[dict]:
        """按 request_id 查所有待确认提案（用于批量确认）。

        传入 user_id 时只返回该用户自己的提案。
        """
        return self.query_all(
            """
            SELECT * FROM pending_updates
            WHERE request_id = %s AND status = 'pending'
              AND (%s::uuid IS NULL OR user_id = %s::uuid)
            ORDER BY created_at ASC
            """,
            (request_id, user_id, user_id),
        )

    def get_pending_by_request_id_any_status(self, request_id: str) -> list[dict]:
        """一次请求产生的所有提案（任何状态），仅供审计视图使用（调用方只取状态字段，不取内容）。"""
        return self.query_all(
            """
            SELECT target_table, operation_type, status, created_at, confirmed_at, change_category
            FROM pending_updates
            WHERE request_id = %s
            ORDER BY created_at ASC
            """,
            (request_id,),
        )

    # ============================================
    # 补 2：按 pending_ids 批量查
    # ============================================
    def get_pending_by_ids(
        self, pending_ids: list[str], user_id: Optional[str] = None
    ) -> list[dict]:
        """按 pending_ids 列表查（用于精确确认）。只返回 pending 状态的。

        传入 user_id 时只返回该用户自己的提案。
        """
        if not pending_ids:
            return []
        return self.query_all(
            """
            SELECT * FROM pending_updates
            WHERE pending_id = ANY(%s::uuid[]) AND status = 'pending'
              AND (%s::uuid IS NULL OR user_id = %s::uuid)
            ORDER BY created_at ASC
            """,
            (pending_ids, user_id, user_id),
        )

    # ============================================
    # 补 3：按 target 自动 supersede
    # ============================================
    def supersede_pending_on_same_target(
        self,
        target_table: str,
        target_record_id: Optional[str],
        target_field: Optional[str],
        exclude_pending_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> list[str]:
        """查出同一用户、同一 target 上所有 pending 的旧提案 ID。
        调用方随后用 supersede(old_id, new_id) 逐个标记。

        没有具体 target_record_id 的提案是新建记录（insert），彼此独立：
        两份新报告、两条新症状不能互相覆盖，因此直接返回空列表。
        """
        if target_record_id is None:
            return []
        rows = self.query_all(
            """
            SELECT pending_id FROM pending_updates
            WHERE target_table = %s
            AND target_record_id = %s::uuid
            AND target_field IS NOT DISTINCT FROM %s
            AND status = 'pending'
            AND (%s::uuid IS NULL OR user_id = %s::uuid)
            AND (%s::uuid IS NULL OR pending_id != %s::uuid)
            ORDER BY created_at ASC
            """,
            (target_table, target_record_id, target_field,
             user_id, user_id,
             exclude_pending_id, exclude_pending_id),
        )
        return [str(r["pending_id"]) for r in rows]



    def get_expiring_soon(self, minutes: int = 5) -> list[dict]:
        """即将过期的提案（用于发提醒）。"""
        return self.query_all(
            """
            SELECT * FROM pending_updates
            WHERE status = 'pending'
              AND expires_at < clock_timestamp() + (%s || ' minutes')::interval
            ORDER BY expires_at ASC
            """,
            (minutes,),
        )

    def get_for_shared_state(self, user_id: str) -> list[dict]:
        """SharedUserState 需要的字段。"""
        return self.query_all(
            """
            SELECT pending_id, target_table, target_record_id, target_field,
                   operation_type, change_category, is_high_impact,
                   source_span, expires_at, created_at
            FROM pending_updates
            WHERE user_id = %s AND status = 'pending'
            ORDER BY created_at DESC
            """,
            (user_id,),
        )

    # ============================================
    # 写入：生成提案（核心）
    # ============================================
    def propose(self, proposal: dict) -> str:
        """Agent 2 生成提案。

        必填：user_id, session_id, request_id, target_table,
              operation_type, new_value
        可选：其他
        """
        # 必填校验
        required = ("user_id", "session_id", "request_id",
                    "target_table", "operation_type", "new_value")
        for k in required:
            if k not in proposal or proposal[k] is None:
                raise ValueError(f"Missing required field: {k}")

        # 约束 chk_update_target 的主动校验
        op = proposal["operation_type"]
        target_record_id = proposal.get("target_record_id")
        target_field = proposal.get("target_field")
        if op == "update":
            if target_record_id is None or target_field is None:
                raise ValueError("update requires target_record_id and target_field")
        elif op == "insert":
            if target_record_id is not None:
                raise ValueError("insert requires target_record_id IS NULL")
        elif op == "delete":
            if target_record_id is None:
                raise ValueError("delete requires target_record_id")
        elif op == "batch_update":
            if target_record_id is None:
                raise ValueError("batch_update requires target_record_id")
        else:
            raise ValueError(f"Invalid operation_type: {op}")

        # target_table 校验
        allowed_tables = {"users", "pregnancy_status", "medical_history",
                          "reports", "symptoms"}
        if proposal["target_table"] not in allowed_tables:
            raise ValueError(f"Invalid target_table: {proposal['target_table']}")

        # proposed_by 校验
        proposed_by = proposal.get("proposed_by", "agent_2")
        if proposed_by not in {"agent_2", "user", "clinician"}:
            raise ValueError(f"Invalid proposed_by: {proposed_by}")

        # 默认值
        defaults = {
            "target_record_id": None,
            "target_field": None,
            "old_value": None,
            "confidence": None,
            "source_file": None,
            "source_span": None,
            "extraction_tool": None,
            "change_category": None,
            "is_high_impact": False,
            "proposed_by": "agent_2",
            "agent_version": "v1.0",
            "audit_event_id": None,
        }
        params = {**defaults, **proposal}

        # old_value / new_value 是 JSONB：标量（数字/字符串/布尔）同样要按 JSON 绑定，
        # 否则 Profile 手动编辑（如 new_value=22）会因类型不匹配而写入失败
        for jsonb_field in ("old_value", "new_value"):
            if params.get(jsonb_field) is not None:
                params[jsonb_field] = Jsonb(
                    params[jsonb_field],
                    dumps=lambda o: json.dumps(o, default=str, ensure_ascii=False),
                )

        sql = """
        INSERT INTO pending_updates (
            user_id, session_id, request_id,
            target_table, target_record_id, target_field, operation_type,
            old_value, new_value, confidence,
            source_file, source_span, extraction_tool,
            change_category, is_high_impact,
            status, expires_at,
            proposed_by, agent_version, audit_event_id
        ) VALUES (
            %(user_id)s, %(session_id)s, %(request_id)s,
            %(target_table)s, %(target_record_id)s, %(target_field)s, %(operation_type)s,
            %(old_value)s, %(new_value)s, %(confidence)s,
            %(source_file)s, %(source_span)s, %(extraction_tool)s,
            %(change_category)s, %(is_high_impact)s,
            'pending',
            clock_timestamp() + INTERVAL '30 minutes',
            %(proposed_by)s, %(agent_version)s, %(audit_event_id)s
        ) RETURNING pending_id
        """
        row = self.execute_returning_one(sql, params)
        return str(row["pending_id"])

    # ============================================
    # 写入：状态机（核心）
    # ============================================
    def edit_symptom_proposal(self, pending_id: str, user_id: str, *, severity: Optional[str] = None,
                              description: Optional[str] = None) -> Optional[dict]:
        """Change what a still-pending SYMPTOM proposal will save (its severity and her words). Returns the row, or None
        if it is not hers, not a symptom, or no longer pending."""
        patch = {}
        if severity is not None:
            patch["severity"] = severity
        if description is not None:
            patch["user_description"] = description
        if not patch:
            return self.get_by_id(pending_id)
        return self.execute_returning_one(
            """UPDATE pending_updates SET new_value = new_value || %s::jsonb
               WHERE pending_id = %s AND user_id = %s AND target_table = 'symptoms' AND status = 'pending'
               RETURNING *""",
            (json.dumps(patch), pending_id, user_id))

    def replace_new_value(self, pending_id: str, user_id: str, table: str, new_value: dict) -> Optional[dict]:
        """Swap the content of a still-pending proposal of this user (used when she corrects a card). None if it is not hers / not pending."""
        return self.execute_returning_one(
            """UPDATE pending_updates SET new_value = %s::jsonb
               WHERE pending_id = %s AND user_id = %s AND target_table = %s AND status = 'pending'
               RETURNING *""",
            (json.dumps(new_value), pending_id, user_id, table))

    def confirm(self, pending_id: str) -> dict:
        """用户确认。
        
        - 未过期：pending → confirmed
        - 已过期：pending → expired（自动标记），抛错
        """
        row = self.get_by_id(pending_id)
        if row is None:
            raise ValueError(f"Pending update not found: {pending_id}")

        if row["status"] != "pending":
            raise ValueError(
                f"Cannot confirm: status is '{row['status']}', expected 'pending'"
            )

        # 判断是否过期（防止后台任务还没跑）
        from datetime import datetime
        now = datetime.now(tz=row["expires_at"].tzinfo)
        if row["expires_at"] < now:
            # 自动标记为 expired
            self.execute_returning_rowcount(
                """
                UPDATE pending_updates
                SET status = 'expired', expired_at = clock_timestamp()
                WHERE pending_id = %s AND status = 'pending'
                """,
                (pending_id,),
            )
            raise ValueError(
                f"Cannot confirm: expired at {row['expires_at'].isoformat()}"
            )

        # 正常确认
        rc = self.execute_returning_rowcount(
            """
            UPDATE pending_updates
            SET status = 'confirmed', confirmed_at = clock_timestamp()
            WHERE pending_id = %s AND status = 'pending'
            """,
            (pending_id,),
        )
        if rc == 0:
            # 极小概率 race condition
            raise ValueError(f"Confirm failed due to concurrent update: {pending_id}")

        return self.get_by_id(pending_id)

    def reject(
        self, pending_id: str, reason: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> None:
        """用户拒绝。传入 user_id 时只能拒绝自己的提案。"""
        rc = self.execute_returning_rowcount(
            """
            UPDATE pending_updates
            SET status = 'rejected',
                rejected_at = clock_timestamp(),
                rejection_reason = %s
            WHERE pending_id = %s AND status = 'pending'
              AND (%s::uuid IS NULL OR user_id = %s::uuid)
            """,
            (reason, pending_id, user_id, user_id),
        )
        if rc == 0:
            row = self.get_by_id(pending_id)
            if row is None or (user_id and str(row["user_id"]) != str(user_id)):
                # 不向其他用户泄露提案是否存在
                raise ValueError(f"Pending update not found: {pending_id}")
            raise ValueError(
                f"Cannot reject: status is '{row['status']}', expected 'pending'"
            )

    def cancel(self, pending_id: str, user_id: Optional[str] = None) -> None:
        """用户主动取消。传入 user_id 时只能取消自己的提案。"""
        rc = self.execute_returning_rowcount(
            """
            UPDATE pending_updates
            SET status = 'cancelled'
            WHERE pending_id = %s AND status = 'pending'
              AND (%s::uuid IS NULL OR user_id = %s::uuid)
            """,
            (pending_id, user_id, user_id),
        )
        if rc == 0:
            row = self.get_by_id(pending_id)
            if row is None or (user_id and str(row["user_id"]) != str(user_id)):
                raise ValueError(f"Pending update not found: {pending_id}")
            raise ValueError(
                f"Cannot cancel: status is '{row['status']}', expected 'pending'"
            )

    def supersede(self, old_id: str, new_id: str) -> None:
        """旧提案被新提案替代。"""
        rc = self.execute_returning_rowcount(
            """
            UPDATE pending_updates
            SET status = 'superseded', superseded_by = %s
            WHERE pending_id = %s AND status = 'pending'
            """,
            (new_id, old_id),
        )
        if rc == 0:
            row = self.get_by_id(old_id)
            if row is None:
                raise ValueError(f"Pending update not found: {old_id}")
            raise ValueError(
                f"Cannot supersede: status is '{row['status']}', expected 'pending'"
            )

    def expire_stale(self) -> int:
        """后台任务：清理过期提案。返回受影响行数。"""
        return self.execute_returning_rowcount(
            """
            UPDATE pending_updates
            SET status = 'expired', expired_at = clock_timestamp()
            WHERE status = 'pending' AND expires_at < clock_timestamp()
            """
        )

    # ============================================
    # 写入：通知与提醒
    # ============================================
    def mark_notified(self, pending_id: str) -> None:
        """标记已通知用户。"""
        rc = self.execute_returning_rowcount(
            """
            UPDATE pending_updates
            SET user_notified_at = clock_timestamp()
            WHERE pending_id = %s
            """,
            (pending_id,),
        )
        if rc == 0:
            raise ValueError(f"Pending update not found: {pending_id}")

    def record_reminder(self, pending_id: str) -> None:
        """记录一次提醒（用于统计）。"""
        rc = self.execute_returning_rowcount(
            """
            UPDATE pending_updates
            SET reminder_sent_count = reminder_sent_count + 1,
                last_reminder_at = clock_timestamp()
            WHERE pending_id = %s
            """,
            (pending_id,),
        )
        if rc == 0:
            raise ValueError(f"Pending update not found: {pending_id}")

    # ============================================
    # 写入：审计关联
    # ============================================
    def link_audit_event(self, pending_id: str, audit_event_id: str) -> None:
        rc = self.execute_returning_rowcount(
            """
            UPDATE pending_updates
            SET audit_event_id = %s
            WHERE pending_id = %s
            """,
            (audit_event_id, pending_id),
        )
        if rc == 0:
            raise ValueError(f"Pending update not found: {pending_id}")


        # repositories/pending_update_repo.py
    def count_pending(self, user_id: str) -> int:
        return self.query_scalar(
            """
            SELECT COUNT(*) FROM pending_updates
            WHERE user_id = %s AND status = 'pending'
            AND expires_at > clock_timestamp()
            """,
            (user_id,),
        ) or 0