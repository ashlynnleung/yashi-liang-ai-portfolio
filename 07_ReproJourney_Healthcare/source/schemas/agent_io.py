from pydantic import BaseModel, Field
from typing import Optional, Literal
from schemas.shared_state import SharedUserState


class AgentInput(BaseModel):
    request_id: str
    user_id: str
    task: str
    user_message: Optional[str] = None
    state: SharedUserState
    context: dict = Field(default_factory=dict)
    requested_by: Literal["user", "orchestrator", "agent_name"]


class AuditEvent(BaseModel):
    timestamp: str
    request_id: str
    agent: str
    action: str
    data_accessed: list = Field(default_factory=list)
    tool_used: Optional[str] = None
    source: list = Field(default_factory=list)
    decision: str
    risk_level: Literal["LOW", "MODERATE", "HIGH", "UNKNOWN"] = "UNKNOWN"
    human_required: bool = False


class AgentOutput(BaseModel):
    agent: str
    status: Literal["success", "needs_info", "escalate", "error"]
    summary: str
    evidence: list = Field(default_factory=list)
    next_action: list = Field(default_factory=list)
    risk_level: Literal["LOW", "MODERATE", "HIGH", "UNKNOWN"] = "UNKNOWN"
    requires_human: bool = False
    state_update: dict = Field(default_factory=dict)
    audit_events: list[AuditEvent] = Field(default_factory=list)
    error: Optional[str] = None
    # Orchestrator-only, additive: which steps actually ran and their outcome
    # (see docs/API_WORKFLOW.md). Sub-agents leave it empty.
    workflow: dict = Field(default_factory=dict)