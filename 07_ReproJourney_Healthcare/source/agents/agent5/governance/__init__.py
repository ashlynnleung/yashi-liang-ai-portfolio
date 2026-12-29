"""Agent 5 -- Governance & Audit Agent.

Standard entry point::

    from agents.agent5.governance.agent import run
    output = run(agent_input, state)

Three tasks: ``record_audit`` / ``check_and_execute`` / ``query_audit``,
each of which can run on its own without the orchestrator.
"""

from __future__ import annotations

from .agent import AGENT_NAME, TASKS, run

__all__ = ["AGENT_NAME", "TASKS", "run"]
