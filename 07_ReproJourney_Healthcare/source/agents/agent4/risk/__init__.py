"""Agent 4 -- Risk Assessment Agent.

Standard entry point::

    from agents.agent4.risk.agent import run
    output = run(agent_input, state)

Three-layer structure (Guide §3.2): ``engine`` ① rule engine → ``aggregate`` ② aggregation decision →
``explain`` ③ explanation layer. The level is decided only by ① and ②; ③ writes text only.
"""

from __future__ import annotations

from .agent import AGENT_NAME, SUPPORTED_TASKS, run

__all__ = ["AGENT_NAME", "SUPPORTED_TASKS", "run"]
