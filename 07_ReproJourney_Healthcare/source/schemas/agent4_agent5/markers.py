"""Shared vocabulary for "marker values" (Guide §3.5 fix log).

Why this file exists
------------------
Both the rule engine (``agents/risk/engine.py``) and the tool layer (``tools/registry.py``) need to answer
the same question: **"Is this value a legitimate indicator that may take part in the judgment?"**

Historical bug: each side wrote its own filter, and both wrote ``if value is not True: continue``.
As a result the OCR output ``{"systolic_bp": 168, "diastolic_bp": 112}`` was skipped entirely because
``168 is not True`` -- a severe hypertension reading produced **zero evidence** and
was finally graded MODERATE. The lesson is written as two rules:

1. **Every field that enters the engine must have an explicit outcome**: matched evidence / explicitly not applicable / explicitly cannot be judged.
   "Producing nothing" is not safe, it is a bug.
2. **The rule table owns the judgment, not the upstream**: the tool layer only records the raw reading faithfully (``systolic_bp: 168``),
   and upstream must not precompute "is it abnormal" into ``bp_high: true`` and pass that in.

So "what is a legitimate value" is defined only here and both sides import it from here; when changing it, run both sides' tests together.
This file lives under ``schemas/`` (a neutral location) on purpose: the tool layer does not depend on Agents (Standard rule 8),
so it cannot import the internals of ``agents/risk`` in the other direction.

Standard library only, no pydantic -- Agent 4 / Agent 5 must run completely
in an environment where only PyYAML is installed.
"""

from __future__ import annotations

import math
from typing import Any, Tuple

#: The three outcomes of ``classify_marker_value`` (they correspond to evidence kinds).
MARKER_BOOLEAN = "boolean"
MARKER_NUMERIC = "numeric"
MARKER_INVALID = "invalid"


def classify_marker_value(value: Any) -> Tuple[str, Any]:
    """Classify an indicator value as boolean / numeric / invalid.

    Returns ``(kind, normalised_value)``:

    * ``("boolean", True/False)``  -- a factual statement ("did this phenomenon occur?");
    * ``("numeric", float)``       -- a numeric reading, handed to the threshold table for grading;
    * ``("invalid", value)``       -- a string, ``None``, ``NaN``, ``inf``,
      or any other type: **not silently dropped**; the caller emits ``kind="invalid_input"`` evidence.

    Key trap (bool must be excluded before checking for numbers)::

        isinstance(True, int) is True     # bool is a subclass of int
        classify_marker_value(True)       # -> ("boolean", True), not the number 1

    ``NaN`` / ``inf`` are excluded too: they pass ``isinstance(x, float)``,
    but compare ``False`` against every threshold and would quietly "disappear" in grading.
    """

    if isinstance(value, bool):  # must come before the int branch
        return MARKER_BOOLEAN, value
    if isinstance(value, int):
        return MARKER_NUMERIC, float(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return MARKER_INVALID, value
        return MARKER_NUMERIC, value
    return MARKER_INVALID, value


def is_supported_marker_value(value: Any) -> bool:
    """Whether the value may take part in the judgment (a boolean fact or a finite number).

    The rule engine and ``tools.registry.record_user_facts`` share this one check,
    so the two places cannot quietly drift apart on "what is a legitimate value".
    """

    kind, _ = classify_marker_value(value)
    return kind in (MARKER_BOOLEAN, MARKER_NUMERIC)


def describe_value_type(value: Any) -> str:
    """**Type** description for evidence / logs (contains no concrete reading, which helps redaction)."""

    if isinstance(value, bool):
        return "boolean"
    if value is None:
        return "null"
    if isinstance(value, float) and math.isnan(value):
        return "NaN"
    if isinstance(value, float) and math.isinf(value):
        return "Infinity"
    if isinstance(value, (int, float)):
        return "number"
    return type(value).__name__


def safe_observed(value: Any, max_text: int = 40) -> Any:
    """Turn an observed value into a form that is safe to put in JSON.

    ``NaN`` / ``inf`` are not legal JSON, and an over-long string may be a whole original text stuffed in.
    """

    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return describe_value_type(value)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, (int, float)):
        return value
    text = str(value)
    return text if len(text) <= max_text else text[: max_text - 3] + "..."


__all__ = [
    "MARKER_BOOLEAN",
    "MARKER_INVALID",
    "MARKER_NUMERIC",
    "classify_marker_value",
    "describe_value_type",
    "is_supported_marker_value",
    "safe_observed",
]
