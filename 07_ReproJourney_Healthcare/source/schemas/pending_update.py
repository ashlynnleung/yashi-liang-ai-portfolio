from pydantic import BaseModel, Field
from typing import Optional, Literal
from datetime import datetime


class PendingUpdate(BaseModel):
    """对齐 pending_updates 表结构"""
    pending_id: Optional[str] = None
    user_id: str
    session_id: str
    request_id: str
    target_table: Literal[
        "users", "pregnancy_status", "medical_history", "reports", "symptoms"
    ]
    target_record_id: Optional[str] = None
    target_field: Optional[str] = None
    operation_type: Literal["insert", "update", "delete", "batch_update"]
    old_value: Optional[dict | list | str | int | float] = None
    new_value: dict | list | str | int | float
    confidence: Optional[float] = None
    source_file: Optional[str] = None
    source_span: Optional[str] = None
    extraction_tool: Optional[str] = None
    change_category: Optional[str] = None
    is_high_impact: bool = False
    status: Literal[
        "pending", "confirmed", "rejected", "expired", "superseded", "cancelled"
    ] = "pending"
    expires_at: Optional[datetime] = None
    proposed_by: Literal["agent_2", "user", "clinician"] = "agent_2"