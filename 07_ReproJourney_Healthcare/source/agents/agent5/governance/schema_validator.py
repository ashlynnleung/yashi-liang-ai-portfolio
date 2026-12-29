"""Agent 5 · audit event validation (Guide §4.4, based on Standard rule 6).

**Pure function**: takes one event, returns a list of violations. Reads no files, writes no files, calls no LLM.

A violation contains only the **field name and violation type, never the field value** -- Agent 5 writes it into
an ``audit_format_violation`` event, so the offending original text never appears in the log.

Four kinds of problems are checked:

1. **All fields present**: none of the 10 fields may be missing; **extra undeclared fields also count as violations**
   (to stop someone from stuffing in a full prompt or personal original text). To add a field, change the standard first.
2. **Correct types**: timestamp must parse as ISO-8601; ``data_accessed`` / ``source``
   are lists of strings; ``tool_used`` is a string or null; ``human_required`` is a real boolean
   (``"true"`` and ``1`` do not work -- same origin as the bool/int trap in Guide §3.5).
3. **``risk_level`` is strictly one of four**, case-sensitive.
4. **``agent`` is strictly one of the 7 data-dictionary enum values**:
   ``orchestrator`` / ``health_record`` / ``consultant`` / ``risk`` / ``governance``
   / ``system`` / ``frontend``. The constant is :data:`AUDIT_AGENT_VALUES` and the
   predicate is :func:`is_standard_agent`.
5. **``data_accessed`` may only hold field paths, never field values**;
   **sensitive content is rejected**: keys such as prompt / password / api_key / secret / token,
   key-like strings, and an over-long ``decision`` (usually means a whole original text was written in).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List

from schemas.agent4_agent5.output_contract import AGENT_VALUES, validate_audit_event

#: The 7 values the data dictionary allows in ``audit_events.agent``. Re-exported
#: from the shared contract on purpose: the authoritative check lives in one
#: place (``output_contract.validate_audit_event``) so Agent 5 and every other
#: event producer cannot drift apart. This alias is the name Agent 5 code and
#: tests should use.
AUDIT_AGENT_VALUES = AGENT_VALUES

#: Violation type reported for an ``agent`` value outside :data:`AUDIT_AGENT_VALUES`.
VIOLATION_AGENT_ENUM = "not_a_standard_agent"

#: Length limit for text fields such as ``decision`` (configurable, Guide §4.4).
DEFAULT_MAX_TEXT_LENGTH = 200

#: Any event containing one of these key names is rejected entirely.
FORBIDDEN_KEYS = ("prompt", "password", "api_key", "apikey", "secret", "token", "credential")

#: Key-like strings (OpenAI / Anthropic / generic token prefix + long random string).
SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{12,}"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{20,}"),
)

#: Valid field paths: ``pregnancy.gestational_week``,
#: ``reports[rep_001].extracted_data.systolic_bp``, ``consent.allow_external_escalation``.
FIELD_PATH = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\[[^\]\s]+\])?(\.[A-Za-z_][A-Za-z0-9_]*(\[[^\]\s]+\])?)*$")


@dataclass(frozen=True)
class Violation:
    """One violation. Field name and type only, no value."""

    field: str
    type: str

    def to_dict(self) -> Dict[str, str]:
        return {"field": self.field, "type": self.type}


def max_text_length() -> int:
    """Length limit for text fields; can be overridden with ``AUDIT_MAX_TEXT_LENGTH``."""

    raw = (os.environ.get("AUDIT_MAX_TEXT_LENGTH") or "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    return DEFAULT_MAX_TEXT_LENGTH


def event_digest(event: Any) -> str:
    """sha256 digest of one event.

    It serves two purposes: idempotency (submitting the same event again does not write it again, Guide §4.6),
    and a fingerprint of a violating event that **does not contain the original text**.
    ``sort_keys`` guarantees the same content always yields the same digest.
    """

    try:
        payload = json.dumps(event, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        payload = repr(event)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _looks_like_secret(text: str) -> bool:
    return any(pattern.search(text) for pattern in SECRET_PATTERNS)


def _scan_sensitive(node: Any, path: str, out: List[Violation]) -> None:
    """Recursively find sensitive key names and key-like values."""

    if isinstance(node, dict):
        for key, value in node.items():
            key_text = str(key)
            if key_text.lower() in FORBIDDEN_KEYS:
                out.append(Violation(f"{path}.{key_text}" if path else key_text, "forbidden_key"))
            _scan_sensitive(value, f"{path}.{key_text}" if path else key_text, out)
    elif isinstance(node, list):
        for index, item in enumerate(node):
            _scan_sensitive(item, f"{path}[{index}]", out)
    elif isinstance(node, str) and _looks_like_secret(node):
        out.append(Violation(path or "event", "secret_like_value"))


def is_standard_agent(value: Any) -> bool:
    """Is ``value`` one of the 7 ``agent`` values allowed by the data dictionary?

    Only a real string counts: ``None``, numbers and anything else are rejected,
    which matches the ``agent VARCHAR(50) CHECK`` column of ``audit_events``.
    """

    return isinstance(value, str) and value in AUDIT_AGENT_VALUES


def validate_event(event: Any, *, index: int = 0) -> List[Violation]:
    """Validate one audit event and return the violation list (empty list = compliant)."""

    # The shared contract already enforces the field set, the value types, the
    # risk_level enum and the agent enum (``AUDIT_AGENT_VALUES``); its violations
    # are field/type pairs only, so they can be forwarded as-is. Anything the
    # shared layer has to say about ``agent`` therefore arrives here as
    # ``Violation("agent", VIOLATION_AGENT_ENUM)``.
    problems = [
        Violation(item["field"], item["type"]) for item in validate_audit_event(event, index=index)
    ]
    if not isinstance(event, dict):
        return problems

    # data_accessed may only hold field paths, never field values.
    for position, item in enumerate(event.get("data_accessed") or []):
        if not isinstance(item, str):
            continue
        if not FIELD_PATH.match(item.strip()):
            problems.append(Violation(f"data_accessed[{position}]", "not_a_field_path"))

    # Text field length: an over-long value usually means a whole original text was written in.
    limit = max_text_length()
    for name in ("decision", "action", "summary"):
        value = event.get(name)
        if isinstance(value, str) and len(value) > limit:
            problems.append(Violation(name, "text_too_long"))

    _scan_sensitive(event, "", problems)

    # De-duplicate (one field may be hit by multiple rules)
    seen: Dict[tuple, Violation] = {}
    for problem in problems:
        seen.setdefault((problem.field, problem.type), problem)
    return list(seen.values())


def is_valid(event: Any) -> bool:
    return not validate_event(event)


__all__ = [
    "AUDIT_AGENT_VALUES",
    "DEFAULT_MAX_TEXT_LENGTH",
    "FORBIDDEN_KEYS",
    "SECRET_PATTERNS",
    "VIOLATION_AGENT_ENUM",
    "Violation",
    "event_digest",
    "is_standard_agent",
    "is_valid",
    "max_text_length",
    "validate_event",
]
