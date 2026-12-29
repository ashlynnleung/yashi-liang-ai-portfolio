"""Project-contract adapter for the deterministic Agent 4 implementation."""
from __future__ import annotations

from typing import Any

from agents.agent4.risk.agent import run as assess_risk
from schemas.agent_io import AgentInput, AgentOutput
from schemas.shared_state import SharedUserState


def _as_dict(value: Any) -> dict:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return dict(value or {})


def run(agent_input: AgentInput, state: SharedUserState) -> AgentOutput:
    """Translate the main application's Pydantic models to Agent 4's dict contract."""
    raw_input = agent_input.model_dump(mode="json")
    raw_state = _as_dict(state)
    result = assess_risk(raw_input, raw_state)
    return AgentOutput.model_validate(result)
