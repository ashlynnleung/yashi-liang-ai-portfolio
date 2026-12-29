# repositories/audit_repo.py
from datetime import datetime
from typing import Optional

from repositories.base import BaseRepository
import json

class AuditRepository(BaseRepository):
    # ============================================
    # 查询：单条 / 列表
    # ============================================
    def get_by_id(self, event_id: str) -> dict | None:
        return self.query_one(
            "SELECT * FROM audit_events WHERE event_id = %s", (event_id,)
        )

    def get_by_request_id(self, request_id: str) -> list[dict]:
        """一次请求的所有审计事件，按时间升序。

        Agent 1 处理一次用户请求会产生多条事件，这是核心追溯方法。
        """
        return self.query_all(
            """
            SELECT * FROM audit_events
            WHERE request_id = %s
            ORDER BY timestamp ASC
            """,
            (request_id,),
        )

    def get_by_user(
        self, user_id: str, limit: int = 100
    ) -> list[dict]:
        return self.query_all(
            """
            SELECT * FROM audit_events
            WHERE user_id = %s
            ORDER BY timestamp DESC
            LIMIT %s
            """,
            (user_id, limit),
        )

    def get_by_session(self, session_id: str) -> list[dict]:
        return self.query_all(
            """
            SELECT * FROM audit_events
            WHERE session_id = %s
            ORDER BY timestamp ASC
            """,
            (session_id,),
        )

    def get_by_agent(
        self, agent: str, limit: int = 100
    ) -> list[dict]:
        return self.query_all(
            """
            SELECT * FROM audit_events
            WHERE agent = %s
            ORDER BY timestamp DESC
            LIMIT %s
            """,
            (agent, limit),
        )

    def get_by_action(self, action: str, limit: int = 100) -> list[dict]:
        return self.query_all(
            """
            SELECT * FROM audit_events
            WHERE action = %s
            ORDER BY timestamp DESC
            LIMIT %s
            """,
            (action, limit),
        )

    def get_by_entity(
        self, entity_type: str, entity_id: str
    ) -> list[dict]:
        """从业务数据反查审计事件。"""
        return self.query_all(
            """
            SELECT * FROM audit_events
            WHERE related_entity_type = %s AND related_entity_id = %s
            ORDER BY timestamp ASC
            """,
            (entity_type, entity_id),
        )

    def get_recent(self, limit: int = 50) -> list[dict]:
        return self.query_all(
            """
            SELECT * FROM audit_events
            ORDER BY timestamp DESC
            LIMIT %s
            """,
            (limit,),
        )

    def get_by_time_range(
        self, start: datetime, end: datetime, limit: int = 1000
    ) -> list[dict]:
        return self.query_all(
            """
            SELECT * FROM audit_events
            WHERE timestamp >= %s AND timestamp < %s
            ORDER BY timestamp ASC
            LIMIT %s
            """,
            (start, end, limit),
        )

    # ============================================
    # 查询：事件链
    # ============================================
    def get_event_chain(self, root_event_id: str) -> list[dict]:
        """从根事件递归拉出所有子孙事件。用递归 CTE。

        场景：Agent 1 的 'orchestrate' 事件是根，它下面有
        health_record_query → consultant_answer → risk_assess 等子事件。
        """
        return self.query_all(
            """
            WITH RECURSIVE chain AS (
                SELECT * FROM audit_events WHERE event_id = %s
                UNION ALL
                SELECT e.* FROM audit_events e
                INNER JOIN chain c ON e.parent_event_id = c.event_id
            )
            SELECT * FROM chain ORDER BY timestamp ASC
            """,
            (root_event_id,),
        )

    # ============================================
    # 查询：监控
    # ============================================
    def get_pending_high_risk(self, limit: int = 100) -> list[dict]:
        """未处理的高风险事件。后台监控用。"""
        return self.query_all(
            """
            SELECT * FROM audit_events
            WHERE risk_level = 'HIGH' AND human_required = TRUE
              AND is_archived = FALSE
            ORDER BY timestamp DESC
            LIMIT %s
            """,
            (limit,),
        )

    def get_requiring_human(self, limit: int = 100) -> list[dict]:
        """所有需人工介入的事件。"""
        return self.query_all(
            """
            SELECT * FROM audit_events
            WHERE human_required = TRUE AND is_archived = FALSE
            ORDER BY timestamp DESC
            LIMIT %s
            """,
            (limit,),
        )

    # ============================================
    # 查询：统计
    # ============================================
    def count_by_agent(
        self, start: datetime, end: datetime
    ) -> list[dict]:
        return self.query_all(
            """
            SELECT agent, COUNT(*) AS event_count
            FROM audit_events
            WHERE timestamp >= %s AND timestamp < %s
            GROUP BY agent
            ORDER BY event_count DESC
            """,
            (start, end),
        )

    def count_by_action(
        self, start: datetime, end: datetime
    ) -> list[dict]:
        return self.query_all(
            """
            SELECT agent, action, COUNT(*) AS event_count
            FROM audit_events
            WHERE timestamp >= %s AND timestamp < %s
            GROUP BY agent, action
            ORDER BY event_count DESC
            """,
            (start, end),
        )

    # ============================================
    # 写入：插入（核心）
    # ============================================
    def insert(self, event: dict) -> str:
        """插入审计事件。

        必填：request_id, agent, action, decision
        可选：其他
        """
        for required in ("request_id", "agent", "action", "decision"):
            if required not in event or event[required] is None:
                raise ValueError(f"Missing required field: {required}")

        # 校验 agent
        allowed_agents = {
            "orchestrator", "health_record", "consultant",
            "risk", "governance", "system", "frontend"
        }
        if event["agent"] not in allowed_agents:
            raise ValueError(f"Invalid agent: {event['agent']}")

        # 校验 risk_level
        risk_level = event.get("risk_level", "UNKNOWN")
        allowed_levels = {"LOW", "MODERATE", "HIGH", "UNKNOWN"}
        if risk_level not in allowed_levels:
            raise ValueError(f"Invalid risk_level: {risk_level}")

        defaults = {
            "data_accessed": [],
            "tool_used": None,
            "source": [],
            "risk_level": "UNKNOWN",
            "human_required": False,
            "user_id": None,
            "pregnancy_id": None,
            "session_id": None,
            "parent_event_id": None,
            "related_entity_type": None,
            "related_entity_id": None,
            "retention_until": None,
            "agent_version": None,
        }
        params = {**defaults, **event}

        # ★ JSONB 字段：dict/list → JSON 字符串
        for f in ("data_accessed", "source"):
            v = params.get(f)
            if isinstance(v, (dict, list)):
                params[f] = json.dumps(v)

        sql = """
        INSERT INTO audit_events (
            request_id, agent, action,
            data_accessed, tool_used, source, decision,
            risk_level, human_required,
            user_id, pregnancy_id, session_id,
            parent_event_id, related_entity_type, related_entity_id,
            retention_until, agent_version
        ) VALUES (
            %(request_id)s, %(agent)s, %(action)s,
            %(data_accessed)s, %(tool_used)s, %(source)s, %(decision)s,
            %(risk_level)s, %(human_required)s,
            %(user_id)s, %(pregnancy_id)s, %(session_id)s,
            %(parent_event_id)s, %(related_entity_type)s, %(related_entity_id)s,
            %(retention_until)s, %(agent_version)s
        ) RETURNING event_id
        """
        row = self.execute_returning_one(sql, params)
        return str(row["event_id"])

    # ============================================
    # 写入：批量插入（性能优化）
    # ============================================
    def insert_many(self, events: list[dict]) -> list[str]:
        """批量插入审计事件。

        用 COPY 或 executemany 更快。这里用 executemany。
        场景：一次请求产生多条事件，一次写库。
        """
        if not events:
            return []

        ids = []
        sql = """
        INSERT INTO audit_events (
            request_id, agent, action,
            data_accessed, tool_used, source, decision,
            risk_level, human_required,
            user_id, pregnancy_id, session_id,
            parent_event_id, related_entity_type, related_entity_id,
            retention_until, agent_version
        ) VALUES (
            %(request_id)s, %(agent)s, %(action)s,
            %(data_accessed)s, %(tool_used)s, %(source)s, %(decision)s,
            %(risk_level)s, %(human_required)s,
            %(user_id)s, %(pregnancy_id)s, %(session_id)s,
            %(parent_event_id)s, %(related_entity_type)s, %(related_entity_id)s,
            %(retention_until)s, %(agent_version)s
        ) RETURNING event_id
        """
        defaults = {
            "data_accessed": [], "tool_used": None, "source": [],
            "risk_level": "UNKNOWN", "human_required": False,
            "user_id": None, "pregnancy_id": None, "session_id": None,
            "parent_event_id": None,
            "related_entity_type": None, "related_entity_id": None,
            "retention_until": None, "agent_version": None,
        }
        for e in events:
            params = {**defaults, **e}
            row = self.execute_returning_one(sql, params)
            ids.append(str(row["event_id"]))
        return ids

    # ============================================
    # 写入：归档
    # ============================================
    def archive_old(self, before: datetime) -> int:
        """归档 before 之前的旧事件（合规保留后清理）。"""
        return self.execute_returning_rowcount(
            """
            UPDATE audit_events
            SET is_archived = TRUE, archived_at = clock_timestamp()
            WHERE timestamp < %s AND is_archived = FALSE
            """,
            (before,),
        )

    def archive_by_retention(self) -> int:
        """按 retention_until 归档。后台任务用。"""
        return self.execute_returning_rowcount(
            """
            UPDATE audit_events
            SET is_archived = TRUE, archived_at = clock_timestamp()
            WHERE retention_until IS NOT NULL
              AND retention_until < CURRENT_DATE
              AND is_archived = FALSE
            """
        )