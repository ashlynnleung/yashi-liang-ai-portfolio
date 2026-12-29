# repositories/consultation_repo.py
from typing import Optional
from datetime import datetime

from repositories.base import BaseRepository
import json
import uuid


def normalize_session_id(session_id) -> str:
    """consultation_history.session_id is a UUID: a UUID string is kept, any other text maps to a stable UUID.
    Used both when a row is written and when it is looked up, so the two always agree."""
    if not session_id:
        return str(uuid.uuid4())
    try:
        return str(uuid.UUID(str(session_id)))
    except ValueError:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"reprojourney-session:{session_id}"))


class ConsultationRepository(BaseRepository):
    # ============================================
    # 查询：单条 / 列表
    # ============================================
    def get_by_id(self, consultation_id: str) -> dict | None:
        return self.query_one(
            "SELECT * FROM consultation_history WHERE consultation_id = %s",
            (consultation_id,),
        )

    def get_recent(self, user_id: str, limit: int = 20) -> list[dict]:
        """最近 N 条问答（不含超大字段，用于列表展示）。"""
        return self.query_all(
            """
            SELECT consultation_id, query, response, evidence, timestamp,
                   reasoning_path, clarification_round, is_fallback,
                   referenced_unconfirmed_fields, related_symptom_ids,
                   risk_level_snapshot, turn_index, context_window
            FROM consultation_history
            WHERE user_id = %s
            ORDER BY timestamp DESC
            LIMIT %s
            """,
            (user_id, limit),
        )

    def get_by_session(self, session_id: str, user_id: str) -> list[dict]:
        """会话内该用户的所有 Q&A，按轮次升序。会话编号只在用户范围内有意义。"""
        return self.query_all(
            """
            SELECT consultation_id, query, response, evidence, timestamp,
                   reasoning_path, clarification_round, is_fallback,
                   turn_index, parent_consultation_id
            FROM consultation_history
            WHERE session_id = %s AND user_id = %s
            ORDER BY turn_index ASC, timestamp ASC
            """,
            (normalize_session_id(session_id), user_id),
        )

    def get_last_turn(self, session_id: str, user_id: str) -> dict | None:
        """该用户在会话内的最后一轮。Agent 3 追问机制用。"""
        return self.query_one(
            """
            SELECT * FROM consultation_history
            WHERE session_id = %s AND user_id = %s
            ORDER BY turn_index DESC, timestamp DESC
            LIMIT 1
            """,
            (normalize_session_id(session_id), user_id),
        )

    def get_next_turn_index(self, session_id: str, user_id: str) -> int:
        """该用户在会话内的下一轮 turn_index。无记录时返回 0。"""
        return self.query_scalar(
            """
            SELECT COALESCE(MAX(turn_index), -1) + 1
            FROM consultation_history
            WHERE session_id = %s AND user_id = %s
            """,
            (normalize_session_id(session_id), user_id),
        ) or 0

    def get_by_parent(self, parent_consultation_id: str, user_id: str) -> list[dict]:
        """某条咨询的所有追问（只返回同一用户的）。"""
        return self.query_all(
            """
            SELECT * FROM consultation_history
            WHERE parent_consultation_id = %s AND user_id = %s
            ORDER BY turn_index ASC
            """,
            (parent_consultation_id, user_id),
        )

    def get_clarification_pending(self, session_id: str, user_id: str) -> dict | None:
        """该用户在此会话内等待回答的追问（只有该用户在会话里的最新一行是追问且未超限时才算）。
        session_id 和 user_id 必须同时匹配：别人的会话编号对当前用户不产生任何结果。"""
        return self.query_one(
            """
            SELECT * FROM (
                SELECT * FROM consultation_history
                WHERE session_id = %s AND user_id = %s
                ORDER BY turn_index DESC, timestamp DESC
                LIMIT 1
            ) latest
            WHERE reasoning_path = 'ask_clarification'
              AND clarification_round < max_clarification_round
            """,
            (normalize_session_id(session_id), user_id),
        )

    def get_fallbacks(self, user_id: str, limit: int = 20) -> list[dict]:
        """所有兜底回答。用于分析知识库覆盖不足。"""
        return self.query_all(
            """
            SELECT consultation_id, query, fallback_reason, timestamp
            FROM consultation_history
            WHERE user_id = %s AND is_fallback = TRUE
            ORDER BY timestamp DESC
            LIMIT %s
            """,
            (user_id, limit),
        )

    def get_escalated(self, user_id: str, limit: int = 20) -> list[dict]:
        """所有升级的咨询。"""
        return self.query_all(
            """
            SELECT consultation_id, query, response,
                   risk_level_snapshot, escalation_reason, timestamp
            FROM consultation_history
            WHERE user_id = %s AND escalated = TRUE
            ORDER BY timestamp DESC
            LIMIT %s
            """,
            (user_id, limit),
        )

    def get_by_symptom_ids(self, symptom_ids: list[str]) -> list[dict]:
        """按关联症状查问答。"""
        if not symptom_ids:
            return []
        return self.query_all(
            """
            SELECT consultation_id, query, response, timestamp
            FROM consultation_history
            WHERE related_symptom_ids && %s::uuid[]
            ORDER BY timestamp DESC
            """,
            (symptom_ids,),
        )

    def get_for_shared_state(self, user_id: str, limit: int = 10) -> list[dict]:
        """SharedUserState 需要的字段（不含 evidence 全文）。"""
        return self.query_all(
            """
            SELECT consultation_id, query, response,
                   jsonb_array_length(evidence) AS evidence_count,
                   timestamp, reasoning_path, risk_level_snapshot
            FROM consultation_history
            WHERE user_id = %s
            ORDER BY timestamp DESC
            LIMIT %s
            """,
            (user_id, limit),
        )

    # ============================================
    # 查询：向量检索（相似问题）
    # ============================================
    def search_similar_queries(
        self,
        query_embedding: list[float],
        user_id: Optional[str] = None,
        top_k: int = 5,
        min_similarity: float = 0.85,
    ) -> list[dict]:
        """按 query_embedding 找相似的历史问题。

        用途：去重、聚类、给 Agent 3 提供"类似问题曾怎么回答"。
        """
        if user_id:
            return self.query_all(
                """
                SELECT consultation_id, query, response, timestamp,
                       1 - (query_embedding <=> %s::vector) AS similarity
                FROM consultation_history
                WHERE user_id = %s AND query_embedding IS NOT NULL
                ORDER BY query_embedding <=> %s::vector
                LIMIT %s
                """,
                (query_embedding, user_id, query_embedding, top_k),
            )
        return self.query_all(
            """
            SELECT consultation_id, query, response, timestamp,
                   1 - (query_embedding <=> %s::vector) AS similarity
            FROM consultation_history
            WHERE query_embedding IS NOT NULL
            ORDER BY query_embedding <=> %s::vector
            LIMIT %s
            """,
            (query_embedding, query_embedding, top_k),
        )

    # ============================================
    # 写入：插入（核心）
    # ============================================
    def insert(self, consultation: dict) -> str:
        """插入一条问答记录。

        必填：user_id, session_id, query, response
        可选：其他（走默认值）
        """
        for required in ("user_id", "session_id", "query", "response"):
            if required not in consultation or consultation[required] is None:
                raise ValueError(f"Missing required field: {required}")

        # 约束主动校验
        reasoning_path = consultation.get("reasoning_path")
        allowed_paths = {
            "direct_answer", "ask_clarification", "insufficient_evidence",
            "fallback_general", "suggest_doctor", "out_of_scope", "error"
        }
        if reasoning_path and reasoning_path not in allowed_paths:
            raise ValueError(f"Invalid reasoning_path: {reasoning_path}")

        is_fallback = consultation.get("is_fallback", False)
        fallback_reason = consultation.get("fallback_reason")
        if is_fallback and not fallback_reason:
            raise ValueError("is_fallback=TRUE requires fallback_reason")

        escalated = consultation.get("escalated", False)
        escalation_reason = consultation.get("escalation_reason")
        if escalated and not escalation_reason:
            raise ValueError("escalated=TRUE requires escalation_reason")

        defaults = {
            "pregnancy_id": None,
            "parent_consultation_id": None,
            # 证据
            "evidence": [],
            "evidence_count": 0,
            "has_unconfirmed_evidence": False,
            "chunk_ids": [],
            "evidence_embeddings": [],
            # 向量
            "query_embedding": None,
            # 推理
            "required_variables": [],
            "reasoning_path": None,
            # 追问
            "clarification_round": 0,
            "max_clarification_round": 2,
            "clarification_fields": [],
            "is_fallback": False,
            "fallback_reason": None,
            # 未确认
            "referenced_unconfirmed_fields": [],
            # 用户反馈
            "user_feedback_rating": None,
            "user_feedback_text": None,
            "user_feedback_at": None,
            "was_helpful": None,
            # 风险
            "related_symptom_ids": [],
            "risk_level_snapshot": "UNKNOWN",
            "escalated": False,
            "escalation_reason": None,
            # 会话
            "turn_index": 0,
            "context_window": {},
            "prompt_tokens": None,
            "completion_tokens": None,
            "total_tokens": None,
            # 审计
            "agent_version": "v1.0",
            "model_name": None,
            "embedding_model": None,
            "retrieval_tool_version": None,
            "knowledge_base_version": None,
            "data_source": "user_input",
            "retention_until": None,
        }
        params = {**defaults, **consultation}

        # 算 evidence_count
        if not params.get("evidence_count"):
            ev = params.get("evidence")
            if isinstance(ev, list):
                params["evidence_count"] = len(ev)

        # ★ JSONB 字段转换
        for f in (
            "evidence",
            "required_variables",
            "clarification_fields",
            "referenced_unconfirmed_fields",
            "context_window",
        ):
            v = params.get(f)
            if isinstance(v, (dict, list)):
                params[f] = json.dumps(v, ensure_ascii=False)


        sql = """
        INSERT INTO consultation_history (
            user_id, pregnancy_id, session_id, parent_consultation_id,
            query, response,
            evidence, evidence_count, has_unconfirmed_evidence,
            chunk_ids, evidence_embeddings, query_embedding,
            required_variables, reasoning_path,
            clarification_round, max_clarification_round, clarification_fields,
            is_fallback, fallback_reason,
            referenced_unconfirmed_fields,
            user_feedback_rating, user_feedback_text, user_feedback_at, was_helpful,
            related_symptom_ids, risk_level_snapshot, escalated, escalation_reason,
            turn_index, context_window,
            prompt_tokens, completion_tokens, total_tokens,
            agent_version, model_name, embedding_model,
            retrieval_tool_version, knowledge_base_version,
            data_source, retention_until
        ) VALUES (
            %(user_id)s, %(pregnancy_id)s, %(session_id)s, %(parent_consultation_id)s,
            %(query)s, %(response)s,
            %(evidence)s, %(evidence_count)s, %(has_unconfirmed_evidence)s,
            %(chunk_ids)s, %(evidence_embeddings)s, %(query_embedding)s,
            %(required_variables)s, %(reasoning_path)s,
            %(clarification_round)s, %(max_clarification_round)s, %(clarification_fields)s,
            %(is_fallback)s, %(fallback_reason)s,
            %(referenced_unconfirmed_fields)s,
            %(user_feedback_rating)s, %(user_feedback_text)s, %(user_feedback_at)s, %(was_helpful)s,
            %(related_symptom_ids)s, %(risk_level_snapshot)s, %(escalated)s, %(escalation_reason)s,
            %(turn_index)s, %(context_window)s,
            %(prompt_tokens)s, %(completion_tokens)s, %(total_tokens)s,
            %(agent_version)s, %(model_name)s, %(embedding_model)s,
            %(retrieval_tool_version)s, %(knowledge_base_version)s,
            %(data_source)s, %(retention_until)s
        ) RETURNING consultation_id
        """
        row = self.execute_returning_one(sql, params)
        return str(row["consultation_id"])

    # ============================================
    # 写入：用户反馈
    # ============================================
    def record_feedback(
        self,
        consultation_id: str,
        rating: Optional[int] = None,
        text: Optional[str] = None,
        was_helpful: Optional[bool] = None,
    ) -> None:
        """用户对某条回答的反馈。"""
        if rating is not None and not (1 <= rating <= 5):
            raise ValueError(f"rating must be 1-5, got {rating}")

        rc = self.execute_returning_rowcount(
            """
            UPDATE consultation_history
            SET user_feedback_rating = %s,
                user_feedback_text = %s,
                user_feedback_at = clock_timestamp(),
                was_helpful = %s
            WHERE consultation_id = %s
            """,
            (rating, text, was_helpful, consultation_id),
        )
        if rc == 0:
            raise ValueError(f"Consultation not found: {consultation_id}")

    # ============================================
    # 写入：升级
    # ============================================
    def mark_escalated(
        self,
        consultation_id: str,
        reason: str,
        risk_level: str,
    ) -> None:
        """标记某条咨询升级。"""
        allowed = {"LOW", "MODERATE", "HIGH", "UNKNOWN"}
        if risk_level not in allowed:
            raise ValueError(f"Invalid risk_level: {risk_level}")

        rc = self.execute_returning_rowcount(
            """
            UPDATE consultation_history
            SET escalated = TRUE,
                escalation_reason = %s,
                risk_level_snapshot = %s
            WHERE consultation_id = %s
            """,
            (reason, risk_level, consultation_id),
        )
        if rc == 0:
            raise ValueError(f"Consultation not found: {consultation_id}")

    # ============================================
    # 写入：追问轮次
    # ============================================
    def increment_clarification(self, consultation_id: str) -> None:
        """追问轮次 +1。约束要求不超过 max_clarification_round + 1。"""
        row = self.get_by_id(consultation_id)
        if row is None:
            raise ValueError(f"Consultation not found: {consultation_id}")

        new_round = row["clarification_round"] + 1
        if new_round > row["max_clarification_round"] + 1:
            raise ValueError(
                f"Cannot increment: {new_round} > "
                f"max_clarification_round + 1 ({row['max_clarification_round'] + 1})"
            )
        self.execute_returning_rowcount(
            """
            UPDATE consultation_history
            SET clarification_round = %s
            WHERE consultation_id = %s
            """,
            (new_round, consultation_id),
        )

    # repositories/consultation_repo.py
    def count_recent_clarifications(self, user_id: str, hours: int = 24) -> int:
        return self.query_scalar(
            """
            SELECT COUNT(*) FROM consultation_history
            WHERE user_id = %s
            AND reasoning_path = 'ask_clarification'
            AND timestamp > clock_timestamp() - (%s || ' hours')::interval
            """,
            (user_id, hours),
        ) or 0