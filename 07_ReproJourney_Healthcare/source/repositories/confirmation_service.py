# repositories/confirmation_service.py
"""
确认提案（pending_updates）并把变更写入业务表 —— 单事务、带归属与有效期校验。

保证：
- 同一批提案在一个数据库事务内完成：业务写入 + 提案置为 confirmed 要么全部成功，
  要么全部回滚（失败时提案保持 pending，可重试）。
- 提案行用 SELECT ... FOR UPDATE 加锁：重复点击 / 并发确认时第二个请求会等待，
  随后看到 status != 'pending'，不会重复写入。
- 只处理属于当前 user_id 的提案；他人的提案 id 会整体拒绝（零写入）。
- 过期提案不写业务表，只在同一事务里标记 expired。
- 新建的 reports / symptoms 在同一事务内同步 user_confirmation_status 与
  user_confirmed_at；提案中预填的确认状态、临床核验、风险字段一律忽略。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Optional
from uuid import UUID

from psycopg.rows import dict_row

from db.connection import get_conn
from repositories.medical_history_repo import MedicalHistoryRepository
from repositories.pregnancy_repo import PregnancyRepository
from repositories.report_repo import ReportRepository
from repositories.symptom_repo import SymptomRepository
from repositories.user_repo import UserRepository

logger = logging.getLogger(__name__)


class ConfirmationForbidden(ValueError):
    """请求触及了不属于当前用户的提案或记录。"""


@dataclass
class ConfirmOutcome:
    applied: list[tuple[dict, Any]] = field(default_factory=list)
    expired_ids: list[str] = field(default_factory=list)
    already_processed: dict[str, str] = field(default_factory=dict)  # id -> status
    not_found_ids: list[str] = field(default_factory=list)


# 提案可作用的 (表, 操作)；其余组合一律拒绝，不静默忽略
SUPPORTED_OPERATIONS = {
    ("users", "update"),
    ("pregnancy_status", "update"),
    ("medical_history", "insert"),
    ("medical_history", "update"),
    ("reports", "insert"),
    ("symptoms", "insert"),
}

# 这些字段由系统或其他 Agent 决定，不允许由提案内容预填
_REPORT_SERVER_FIELDS = (
    "user_confirmation_status", "user_confirmed_at",
    "verified_by_clinician", "verified_at", "verified_by", "clinician_notes",
)
_REPORT_PROPOSAL_ONLY = ("user_edited",)   # bookkeeping on the proposal, not a column of reports
_SYMPTOM_SERVER_FIELDS = (
    "user_confirmation_status", "user_confirmed_at",
    "is_red_flag", "red_flag_reason", "risk_level", "requires_human",
    "escalated_at", "escalation_reason",
)
_FLOAT_FIELDS = {
    "height_cm", "weight_kg", "pre_pregnancy_weight_kg",
    "current_weight_kg", "confidence",
}


def _is_date_field(name: str) -> bool:
    return name.endswith("_date") or name in {"estimated_due_date", "last_menstrual_period"}


def _coerce_value(table: str, field_name: str, value: Any) -> Any:
    """pending_updates.new_value 来自 JSONB：把 ISO 日期串/整数还原成仓储要求的类型。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and table != "users" and _is_date_field(field_name):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"{field_name} must be an ISO date (YYYY-MM-DD)") from exc
    if isinstance(value, int) and field_name in _FLOAT_FIELDS:
        return float(value)
    return value


def _parse_uuid(value: Any, label: str) -> str:
    try:
        return str(UUID(str(value)))
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError(f"{label} is not a valid UUID: {value!r}") from exc


def _owner_of(conn, table: str, id_column: str, record_id: str) -> Optional[str]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(f"SELECT user_id FROM {table} WHERE {id_column} = %s", (record_id,))
        row = cur.fetchone()
    return str(row["user_id"]) if row else None


def _require_owner(conn, user_id: str, table: str, id_column: str, record_id: Any) -> str:
    record_id = _parse_uuid(record_id, f"{table}.{id_column}")
    owner = _owner_of(conn, table, id_column, record_id)
    if owner is None:
        raise ValueError(f"Target record not found: {table}.{record_id}")
    if owner != user_id:
        raise ConfirmationForbidden(f"Target record does not belong to this user: {table}")
    return record_id


def _prepare_insert(conn, user_id: str, new_value: Any, server_fields: tuple) -> dict:
    if not isinstance(new_value, dict):
        raise ValueError("Insert proposal new_value must be an object")
    payload = {k: v for k, v in new_value.items() if k not in server_fields}
    claimed = payload.get("user_id")
    if claimed is not None and str(claimed) != user_id:
        raise ConfirmationForbidden("Proposed record names a different user")
    payload["user_id"] = user_id
    if payload.get("pregnancy_id"):
        _require_owner(conn, user_id, "pregnancy_status", "pregnancy_id", payload["pregnancy_id"])
    return payload


def apply_pending(conn, user_id: str, pending: dict) -> Any:
    """把一条已加锁、未过期的提案写入业务表（使用调用方的事务连接）。"""
    table = pending["target_table"]
    op = pending["operation_type"]
    new_value = pending["new_value"]
    if (table, op) not in SUPPORTED_OPERATIONS:
        raise ValueError(f"Unsupported apply operation: target={table}, op={op}")

    if op == "update":
        field_name = pending.get("target_field")
        if not field_name:
            raise ValueError("update proposal is missing target_field")
        value = _coerce_value(table, field_name, new_value)

        if table == "users":
            record_id = str(pending["target_record_id"])
            if record_id != user_id:
                raise ConfirmationForbidden("Cannot update another user's profile")
            UserRepository(conn).update_profile_field(record_id, field_name, value)
            return {"user_id": record_id, field_name: new_value}
        if table == "pregnancy_status":
            record_id = _require_owner(
                conn, user_id, "pregnancy_status", "pregnancy_id", pending["target_record_id"]
            )
            PregnancyRepository(conn).update_field(record_id, field_name, value)
            return {"pregnancy_id": record_id, field_name: new_value}
        record_id = _require_owner(
            conn, user_id, "medical_history", "history_id", pending["target_record_id"]
        )
        repo = MedicalHistoryRepository(conn)
        repo.update_field(record_id, field_name, value)
        return repo.get_by_id(record_id)

    if table == "medical_history":
        payload = _prepare_insert(conn, user_id, new_value, ())
        repo = MedicalHistoryRepository(conn)
        return repo.get_by_id(repo.insert(payload))

    if table == "reports":
        edited = bool(isinstance(new_value, dict) and new_value.get("user_edited"))
        payload = _prepare_insert(conn, user_id, new_value, _REPORT_SERVER_FIELDS + _REPORT_PROPOSAL_ONLY)
        repo = ReportRepository(conn)
        report_id = repo.insert(payload)
        repo.confirm_by_user(report_id, edited=edited)
        row = repo.get_by_id(report_id)
        row.pop("ocr_raw_text", None)  # 大段原文不回传
        return row

    payload = _prepare_insert(conn, user_id, new_value, _SYMPTOM_SERVER_FIELDS)
    repo = SymptomRepository(conn)
    symptom_id = repo.insert(payload)
    repo.confirm_by_user(symptom_id)
    return repo.get_by_id(symptom_id)


def confirm_pending(
    user_id: str,
    *,
    request_id: Optional[str] = None,
    pending_ids: Optional[list[str]] = None,
) -> ConfirmOutcome:
    """确认当前用户的一批提案并写入业务表（单事务）。

    Raises:
        ConfirmationForbidden: 任一 pending_id 属于别的用户，或写入触及他人记录（零写入）。
        ValueError: 参数非法 / 校验失败 / 业务写入失败（整批回滚，提案仍为 pending）。
    """
    user_id = _parse_uuid(user_id, "user_id")
    if (request_id is None) == (pending_ids is None):
        raise ValueError("Provide exactly one of request_id or pending_ids")

    outcome = ConfirmOutcome()
    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            if request_id is not None:
                cur.execute(
                    """
                    SELECT *, clock_timestamp() AS db_now FROM pending_updates
                    WHERE request_id = %s AND user_id = %s
                    ORDER BY pending_id FOR UPDATE
                    """,
                    (request_id, user_id),
                )
                rows = cur.fetchall()
            else:
                ids = [_parse_uuid(p, "pending_id") for p in pending_ids]
                cur.execute(
                    """
                    SELECT *, clock_timestamp() AS db_now FROM pending_updates
                    WHERE pending_id = ANY(%s::uuid[])
                    ORDER BY pending_id FOR UPDATE
                    """,
                    (ids,),
                )
                rows = cur.fetchall()
                found = {str(r["pending_id"]) for r in rows}
                if any(str(r["user_id"]) != user_id for r in rows):
                    raise ConfirmationForbidden("Pending update belongs to another user")
                outcome.not_found_ids = [i for i in ids if i not in found]

            for row in sorted(rows, key=lambda r: (r["created_at"], str(r["pending_id"]))):
                pid = str(row["pending_id"])
                if row["status"] != "pending":
                    outcome.already_processed[pid] = row["status"]
                    continue
                if row["expires_at"] <= row["db_now"]:
                    cur.execute(
                        """
                        UPDATE pending_updates
                        SET status = 'expired', expired_at = clock_timestamp()
                        WHERE pending_id = %s AND status = 'pending'
                        """,
                        (pid,),
                    )
                    outcome.expired_ids.append(pid)
                    continue

                result = apply_pending(conn, user_id, row)
                cur.execute(
                    """
                    UPDATE pending_updates
                    SET status = 'confirmed', confirmed_at = clock_timestamp()
                    WHERE pending_id = %s AND status = 'pending'
                    """,
                    (pid,),
                )
                if cur.rowcount != 1:
                    raise ValueError(f"Confirm failed due to concurrent update: {pid}")
                outcome.applied.append((row, result))
    return outcome
