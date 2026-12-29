"""Database rows -> rule-engine internal shape (Agent 4, gaps G1 / G2 / G7).

Why this file exists
--------------------
Agent 4's rule engine (``agents/risk/engine.py``) was written against the
``SharedUserState`` shape used by the standard: ``medical_history`` is a list of
plain strings, ``pregnancy.gestational_week`` is one number, and no OCR metadata
is present.

Real inputs come from the PostgreSQL tables (``pregnancy_status``, ``symptoms``,
``reports``, ``medical_history``) whose row shapes differ:

* ``medical_history`` is a list of *rows* (``record_type``, ``condition_name``,
  ``status`` ...). Feeding a row to the engine produced ``invalid_input`` and the
  history rule ``R-HX-01`` never matched, so a user with pre-eclampsia in her
  history was reported as LOW (G1).
* Gestational age lives in two columns (``gestational_week`` +
  ``gestational_day``). The engine only read the integer week, so ``R-GA-01``
  (threshold 42.1) could never fire (G2).
* ``previous_preterm_births`` is a column, not a history row.
* The OCR trust signals (``ocr_status`` / ``ocr_confidence`` /
  ``user_confirmation_status``) live on ``reports`` (G3).
* ``users.consent_given_at`` is what separates "never asked" from "answered
  FALSE" (G7).

This module is the single, pure, testable translation layer between those two
shapes. Two hard rules:

1. **Never mutate the caller's state.** A new dict is always returned, because
   ``run()`` must leave the shared state untouched (it only returns a
   ``state_update`` patch).
2. **Never let upstream compute the judgement.** Only the fields the engine is
   allowed to read are copied forward, so pre-computed columns such as
   ``symptoms.risk_level`` / ``symptoms.requires_human`` /
   ``reports.abnormal_findings`` can never leak into the rule engine (same
   principle as ``schemas/markers.py``). ``reports.ocr_raw_text`` is dropped
   outright: raw OCR text is never needed for grading and is not a field the
   engine should hold.

The adapter is tolerant: input that is already in engine shape (or missing a
table's columns entirely) is passed through unchanged, and every step is
idempotent, so applying it twice yields the same result.

Standard library only -- Agent 4 must run with nothing but PyYAML installed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

#: ``pregnancy_status`` columns read by Agent 4.
PREGNANCY_WEEK_FIELD = "gestational_week"
PREGNANCY_DAY_FIELD = "gestational_day"
PRETERM_BIRTHS_FIELD = "previous_preterm_births"

#: DB check constraint: ``gestational_day`` is 0..6.
VALID_GESTATIONAL_DAY_RANGE = (0, 6)

#: Name used by ``risk_rules.yaml::history_rules.items`` for a preterm history.
#: Kept in sync with the rule table on purpose: the rules own the vocabulary.
PRETERM_HISTORY_NAME = "previous preterm birth"

#: ``record_type`` -> candidate columns holding the human readable name, in
#: priority order. ``record_type`` values come from the data dictionary.
_HISTORY_NAME_FIELDS: Dict[str, Tuple[str, ...]] = {
    "condition": ("condition_name",),
    # Data dictionary v1.0 (medical_history 5.1): a family_history row's name
    # lives in ``family_condition``, not ``condition_name`` -- that column is
    # never populated for this record_type. ``condition_name`` is kept only as
    # a defensive fallback (e.g. hand-built test/demo rows), never as the
    # primary source.
    "family_history": ("family_condition", "condition_name"),
    "surgery": ("surgery_name", "condition_name"),
    "allergy": ("allergen", "condition_name"),
    "medication": ("medication_name", "condition_name"),
    # The data dictionary's record_type enum has no dedicated field for
    # "immunization" (no ``vaccine_name`` column exists), so it falls back to
    # the generic ``condition_name`` like "lifestyle"/"other".
    "immunization": ("condition_name",),
    "lifestyle": ("condition_name",),
    "other": ("condition_name",),
}
#: record_type has exactly these 8 values (data dictionary 5.2); "obstetric" is
#: not one of them (it is a value of the unrelated risk_status.risk_category
#: enum) and was removed from this table -- it never matched a real row.

#: Used when ``record_type`` is absent or unknown. ``vaccine_name`` was removed:
#: the data dictionary has no such column anywhere in ``medical_history``.
_HISTORY_NAME_FALLBACK: Tuple[str, ...] = (
    "condition_name",
    "surgery_name",
    "allergen",
    "medication_name",
    "family_condition",
)

#: ``symptoms`` columns the engine is allowed to see. Anything else (for example
#: the upstream-computed ``risk_level`` / ``requires_human`` columns, or the raw
#: ``user_description`` text) is deliberately dropped.
_SYMPTOM_FIELDS: Tuple[str, ...] = (
    "symptom_id",
    "symptom",
    "severity",
    "timestamp",
    "is_red_flag",
    "red_flag_reason",
    "user_confirmation_status",
)

#: ``reports`` columns the engine is allowed to see.
_REPORT_FIELDS: Tuple[str, ...] = (
    "report_id",
    "report_type",
    "report_date",
    "extracted_data",
    "ocr_status",
    "ocr_confidence",
    "user_confirmation_status",
)

#: The three high-impact consent fields of the ``users`` table.
CONSENT_FIELDS: Tuple[str, ...] = (
    "allow_record_storage",
    "allow_external_escalation",
    "allow_family_notification",
)

#: ``users`` column that tells us whether consent was ever answered (G7).
CONSENT_GIVEN_AT_FIELD = "consent_given_at"


@dataclass(frozen=True)
class AdaptedState:
    """Engine-ready state plus the raw DB paths the adapter actually consumed.

    ``data_accessed`` holds **field paths only, never values**, so it can be
    merged into the audit event of ``run()`` without weakening the privacy
    invariant (``tests/risk/test_llm_isolation.py::test_t4_25``).
    """

    state: Dict[str, Any]
    data_accessed: Tuple[str, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        """The engine-facing dict (kept for symmetry with the other schemas)."""

        return self.state


# --------------------------------------------------------------------------- helpers
def gestational_age_weeks(week: Any, day: Any = None) -> Optional[float]:
    """Gestational age in weeks as ``week + day / 7`` (G2).

    Returns ``None`` when the week itself is not a usable number, so the engine
    can report ``invalid_input`` instead of guessing. ``0`` weeks **is** valid:
    the data dictionary allows ``gestational_week = 0``.

    A missing or out-of-range ``gestational_day`` is ignored (the week alone is
    still a usable value); ``bool`` is rejected even though
    ``isinstance(True, int)`` is ``True``.
    """

    if day is not None and isinstance(day, bool):
        day = None
    if isinstance(week, bool) or week is None:
        return None
    if not isinstance(week, (int, float)):
        return None

    base = float(week)
    if day is None or not isinstance(day, (int, float)):
        return round(base, 4)
    low, high = VALID_GESTATIONAL_DAY_RANGE
    if not low <= float(day) <= high:
        return round(base, 4)
    return round(base + float(day) / 7.0, 4)


def _first_text(row: Dict[str, Any], fields: Sequence[str]) -> Optional[str]:
    for name in fields:
        value = row.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


# --------------------------------------------------------------------------- pregnancy
def adapt_pregnancy(raw: Any) -> Tuple[Any, List[str]]:
    """``pregnancy`` row -> engine shape, folding ``gestational_day`` into weeks."""

    if not isinstance(raw, dict):
        return raw, []

    adapted = dict(raw)
    accessed: List[str] = []

    if PREGNANCY_WEEK_FIELD in raw:
        accessed.append(f"pregnancy.{PREGNANCY_WEEK_FIELD}")
    if PREGNANCY_DAY_FIELD in raw:
        accessed.append(f"pregnancy.{PREGNANCY_DAY_FIELD}")
    if PRETERM_BIRTHS_FIELD in raw:
        accessed.append(f"pregnancy.{PRETERM_BIRTHS_FIELD}")

    combined = gestational_age_weeks(
        raw.get(PREGNANCY_WEEK_FIELD), raw.get(PREGNANCY_DAY_FIELD)
    )
    if combined is not None:
        adapted[PREGNANCY_WEEK_FIELD] = combined
    if PREGNANCY_DAY_FIELD in adapted:
        # ``day`` has been consumed by the combination above. Clearing it keeps
        # the adapter idempotent: running it twice must not add the day twice.
        adapted[PREGNANCY_DAY_FIELD] = None
    return adapted, accessed


# --------------------------------------------------------------------------- medical_history
def adapt_medical_history(rows: Any) -> Tuple[Any, List[str]]:
    """``medical_history`` rows -> the engine's list of names (G1).

    ``None`` is preserved on purpose: it means "history unknown", which the
    engine records as ``unassessed`` rather than as "no history".

    A row is reduced to one readable name, chosen from the column that matches
    its ``record_type`` (``condition_name`` / ``surgery_name`` / ``allergen`` /
    ``medication_name`` / ``family_condition``). Rows that carry no usable name are
    passed through untouched so the engine can record an explicit
    ``invalid_input`` outcome -- **no row is ever silently dropped**.

    Rows are *not* filtered by ``status`` / ``is_ongoing``: every entry in
    ``risk_rules.yaml::history_rules`` is explicitly a *historical* risk factor,
    so dropping "resolved" rows would remove exactly the signal the rule table
    is looking for.
    """

    if rows is None:
        return None, []
    if not isinstance(rows, list):
        return rows, []

    adapted: List[Any] = []
    accessed: List[str] = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            adapted.append(row)
            continue

        record_type = row.get("record_type")
        key = str(record_type).strip().lower() if isinstance(record_type, str) else ""
        fields = _HISTORY_NAME_FIELDS.get(key, _HISTORY_NAME_FALLBACK)
        name = _first_text(row, fields)

        if name is None:
            adapted.append(row)
            continue
        adapted.append(name)
        used = next(field for field in fields if row.get(field) == name)
        accessed.append(f"medical_history[{index}].{used}")
    return adapted, accessed


# --------------------------------------------------------------------------- symptoms
def adapt_symptoms(rows: Any) -> Tuple[Any, List[str]]:
    """``symptoms`` rows -> engine shape, adding the red-flag columns (G4).

    Only ``_SYMPTOM_FIELDS`` survive, so the upstream-computed
    ``risk_level`` / ``requires_human`` / ``escalation_*`` columns can never
    reach the rule engine: the engine decides, not the caller.
    """

    if rows is None or not isinstance(rows, list):
        return rows, []

    adapted: List[Any] = []
    accessed: List[str] = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            adapted.append(row)
            continue
        kept: Dict[str, Any] = {}
        for name in _SYMPTOM_FIELDS:
            if name in row:
                kept[name] = row[name]
                accessed.append(f"symptoms[{index}].{name}")
        adapted.append(kept)
    return adapted, accessed


# --------------------------------------------------------------------------- reports
def adapt_reports(rows: Any) -> Tuple[Any, List[str]]:
    """``reports`` rows -> engine shape, keeping the OCR trust signals (G3).

    ``ocr_raw_text`` is dropped: grading never needs it and it is the kind of
    free text that must not travel into the rule engine. ``abnormal_findings``
    is dropped too -- it is an upstream *conclusion*, and the rule table is the
    only thing allowed to decide whether a reading is abnormal.
    """

    if rows is None or not isinstance(rows, list):
        return rows, []

    adapted: List[Any] = []
    accessed: List[str] = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            adapted.append(row)
            continue
        report_id = row.get("report_id")
        label = str(report_id) if report_id else f"index_{index}"
        kept: Dict[str, Any] = {}
        for name in _REPORT_FIELDS:
            if name in row:
                kept[name] = row[name]
                accessed.append(f"reports[{label}].{name}")
        adapted.append(kept)
    return adapted, accessed


# --------------------------------------------------------------------------- consent
def adapt_consent(raw: Any) -> Tuple[Any, List[str]]:
    """``users`` consent row -> the shape Agent 5's Consent Gate expects (G7).

    The data dictionary stores the three ``allow_*`` flags as ``NOT NULL DEFAULT
    FALSE`` plus ``consent_given_at``. Read without the adapter, "never asked" is
    indistinguishable from "answered no", so the "ask the user first" branch
    could never be reached. Here an empty ``consent_given_at`` maps all three
    flags to ``None`` (= not asked yet), while a populated one keeps the real
    booleans.
    """

    if raw is None or not isinstance(raw, dict):
        return raw, []

    accessed: List[str] = []
    if CONSENT_GIVEN_AT_FIELD in raw:
        # ``consent_given_at`` is authoritative when it is present: the row came
        # from ``users``, where the three flags are NOT NULL DEFAULT FALSE, so
        # boolean values alone cannot tell "never asked" from "answered no".
        accessed.append(f"consent.{CONSENT_GIVEN_AT_FIELD}")
        given_at = raw.get(CONSENT_GIVEN_AT_FIELD)
        answered = given_at is not None and str(given_at).strip() != ""
        if not answered:
            return {name: None for name in CONSENT_FIELDS}, accessed
        return {name: bool(raw.get(name)) for name in CONSENT_FIELDS}, accessed

    # Already in the shape the Consent Gate expects (tests, other agents).
    for name in CONSENT_FIELDS:
        if name in raw:
            accessed.append(f"consent.{name}")
    return dict(raw), accessed


# --------------------------------------------------------------------------- entry point
def adapt_state(state: Any) -> AdaptedState:
    """Translate one database-shaped shared state into the engine's shape.

    Never mutates ``state``. Unknown / already-adapted fields are passed through
    untouched, so the pure ``SharedUserState`` shape used by the tests and by the
    standard keeps working unchanged.
    """

    if not isinstance(state, dict):
        return AdaptedState(state=state, data_accessed=())

    adapted: Dict[str, Any] = dict(state)
    accessed: List[str] = []

    pregnancy, paths = adapt_pregnancy(state.get("pregnancy"))
    adapted["pregnancy"] = pregnancy
    accessed.extend(paths)

    history, paths = adapt_medical_history(state.get("medical_history"))
    accessed.extend(paths)

    # G2: ``previous_preterm_births > 0`` is a history fact, so it is merged into
    # the history list and graded by the existing history rule (R-HX-01).
    # ``previous_c_sections`` is deliberately *not* mapped: a caesarean section
    # and a scarred uterus are not the same clinical concept.
    preterm = pregnancy.get(PRETERM_BIRTHS_FIELD) if isinstance(pregnancy, dict) else None
    if isinstance(preterm, (int, float)) and not isinstance(preterm, bool) and preterm > 0:
        if isinstance(history, list):
            if PRETERM_HISTORY_NAME not in history:
                history = list(history) + [PRETERM_HISTORY_NAME]
        elif history is None:
            history = [PRETERM_HISTORY_NAME]
    adapted["medical_history"] = history

    symptoms, paths = adapt_symptoms(state.get("symptoms"))
    adapted["symptoms"] = symptoms
    accessed.extend(paths)

    reports, paths = adapt_reports(state.get("reports"))
    adapted["reports"] = reports
    accessed.extend(paths)

    consent, paths = adapt_consent(state.get("consent"))
    adapted["consent"] = consent
    accessed.extend(paths)

    return AdaptedState(state=adapted, data_accessed=tuple(dict.fromkeys(accessed)))


__all__ = [
    "AdaptedState",
    "CONSENT_FIELDS",
    "CONSENT_GIVEN_AT_FIELD",
    "PRETERM_BIRTHS_FIELD",
    "PRETERM_HISTORY_NAME",
    "PREGNANCY_DAY_FIELD",
    "PREGNANCY_WEEK_FIELD",
    "VALID_GESTATIONAL_DAY_RANGE",
    "adapt_consent",
    "adapt_medical_history",
    "adapt_pregnancy",
    "adapt_reports",
    "adapt_state",
    "adapt_symptoms",
    "gestational_age_weeks",
]
