"""① Rule engine: ``state + rule table -> Evidence[]`` (Guide §3.2, layer 1).

Pure Python, **no LLM**, no randomness: the same state always yields the same evidence.

One hard rule that runs through this whole file (Guide §3.5 fix log):

    Every field that enters the engine must have an explicit outcome:
    hit (matched a rule) / no_hit (assessed, below every threshold) /
    unassessed (not covered by the rule table) / invalid_input (cannot be judged).
    **"Producing nothing" is not safe, it is a bug.**

``no_hit`` is a fourth kind added on top of the three kinds listed in the Guide. It tells
"looked at it, normal" apart from "the rule table does not cover it at all" -- the two mean
completely different things in an audit, and merging them would make "was this indicator ever examined?" unanswerable. The other three kinds keep their meaning.
The evidence fields must eventually align with the other Agents (Consultant will also put RAG citations into evidence).

Database alignment (see ``schemas/state_adapter.py``):

* The adapter folds ``gestational_day`` into ``gestational_week`` (``week + day/7``)
  and turns ``medical_history`` rows into names, so this file keeps grading the
  engine shape only.
* ``follow_up.overdue_days`` is **for demo data use only**: the data dictionary has
  no follow-up source, so that rule can only fire on demo / test data (G8 / Q3).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from schemas.agent4_agent5.markers import (
    MARKER_BOOLEAN,
    MARKER_INVALID,
    MARKER_NUMERIC,
    classify_marker_value,
    describe_value_type,
)
from schemas.agent4_agent5.output_contract import parse_iso8601

from .models import (
    KIND_HIT,
    KIND_INVALID,
    KIND_UNASSESSED,
    Evidence,
    RuleLoadError,
    RuleTable,
    StateContractError,
)

KIND_NO_HIT = "no_hit"

#: Default rule table location: resolved relative to this file, **never an absolute path**.
#: The ``RISK_RULES_PATH`` environment variable overrides it (relative to the project root).
_DEFAULT_RULES_RELATIVE = Path("rules") / "risk_rules.yaml"

_LEVEL_RANK = {"UNKNOWN": 0, "LOW": 1, "MODERATE": 2, "HIGH": 3}


# --------------------------------------------------------------------------- rule table loading
def default_rules_path() -> Path:
    """Rule table path: the environment variable wins, otherwise the default table in this package."""

    configured = (os.environ.get("RISK_RULES_PATH") or "").strip()
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parent / _DEFAULT_RULES_RELATIVE


def load_rules(path: Optional[Path | str] = None) -> RuleTable:
    """Read and validate the rule table.

    Any failure raises :class:`RuleLoadError` -- the caller turns it into
    ``status="error" / risk_level="UNKNOWN"``. **It must never degrade to LOW**:
    when the rule table cannot be read, "no rule hit" does not mean "no risk" (fail closed).
    """

    rules_path = Path(path) if path is not None else default_rules_path()
    try:
        import yaml  # PyYAML is the only third-party dependency of this Agent
    except ImportError as exc:  # pragma: no cover - fallback when the dependency is missing
        raise RuleLoadError("rule_table_dependency_missing: PyYAML") from exc

    try:
        text = rules_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuleLoadError(f"rule_table_unreadable: {type(exc).__name__}") from exc

    try:
        raw = yaml.safe_load(text)
    except Exception as exc:  # yaml.YAMLError and its subclasses
        raise RuleLoadError(f"rule_table_malformed: {type(exc).__name__}") from exc

    if not isinstance(raw, dict):
        raise RuleLoadError("rule_table_malformed: top level is not a mapping")
    version = raw.get("version")
    if version != 1:
        raise RuleLoadError(f"rule_table_version_unsupported: {version!r}")
    # ``ocr`` and ``output`` are required as well: the OCR trust thresholds and
    # the risk_status defaults are safety relevant, so a rule table that lacks
    # them must fail closed (error / UNKNOWN) instead of silently grading without
    # them. Keep this list in sync with risk_rules.yaml.
    for section in (
        "vital_thresholds",
        "symptom_rules",
        "templates",
        "ocr",
        "output",
        "assessable_input",
    ):
        if section not in raw:
            raise RuleLoadError(f"rule_table_incomplete: missing {section}")

    vitals = raw.get("vital_thresholds") or {}
    watched = tuple(name for name, spec in vitals.items() if (spec or {}).get("watched"))
    return RuleTable(
        version=int(version),
        disclaimer=str(raw.get("disclaimer") or ""),
        source_ref=f"{rules_path.name}@v{version}",
        required_inputs=tuple(raw.get("required_inputs") or ()),
        watched_fields=watched,
        raw=raw,
    )


# --------------------------------------------------------------------------- state shape validation
_LIST_FIELDS = ("medical_history", "reports", "symptoms", "appointments", "consultation_history")
_DICT_FIELDS = ("profile", "pregnancy", "risk_status", "follow_up", "consent")


def validate_state_shape(state: Any) -> None:
    """Shape violation -> :class:`StateContractError` (aggregation priority 1 -> error).

    Only the **types** are checked, not the content: content-level problems (missing
    gestational week, abnormal readings) are needs_info, not error.
    """

    if not isinstance(state, dict):
        raise StateContractError("state_not_a_mapping")
    for name in _LIST_FIELDS:
        value = state.get(name)
        if value is not None and not isinstance(value, list):
            raise StateContractError(f"state_field_type: {name} must be a list")
    for name in _DICT_FIELDS:
        value = state.get(name)
        if value is not None and not isinstance(value, dict):
            raise StateContractError(f"state_field_type: {name} must be a mapping")


@dataclass(frozen=True)
class _Reading:
    """Bookkeeping for one valid numeric vital reading (report recency)."""

    out_index: int
    canonical: str
    moment: Optional[datetime]
    trusted: bool


def _comparable(value: Optional[datetime]) -> Optional[datetime]:
    """Make aware / naive datetimes comparable: aware -> naive UTC, naive kept as is."""

    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


# --------------------------------------------------------------------------- engine
class RuleEngine:
    """Translate the state into ``Evidence[]``. No aggregation, no conclusion, no prose."""

    def __init__(self, rules: RuleTable) -> None:
        self.rules = rules
        self._vitals: Dict[str, Dict[str, Any]] = dict(rules.section("vital_thresholds") or {})
        self._vital_alias = self._build_alias_map(self._vitals)
        catalog = rules.section("symptom_catalog") or {}
        self._symptom_known: Dict[str, Dict[str, Any]] = dict(catalog.get("known") or {})
        self._symptom_alias = self._build_alias_map(self._symptom_known)
        self._severity_values = {
            str(value).lower() for value in (catalog.get("severity_values") or ())
        }
        self._persistence = dict(catalog.get("persistence") or {})
        # Severities for which an *unrecognised* symptom name must block a LOW
        # result (fail closed). A missing severity counts as "unknown".
        self._unknown_symptom_blocking = {
            str(value).strip().lower()
            for value in (catalog.get("unknown_symptom_blocking_severities") or ("moderate", "severe", "unknown"))
        }
        self._recency = rules.section("report_recency") or {}
        self._catalog = catalog
        self._markers = rules.section("marker_rules") or {}
        self._numeric_fallback = rules.section("numeric_fallback") or {}
        self._report_metadata = frozenset(
            str(k).strip().lower() for k in (rules.section("report_metadata_keys") or ())
        )
        self._ocr = rules.section("ocr") or {}
        self._assessable = rules.section("assessable_input") or {}

    # -- public entry points ---------------------------------------------
    def evaluate(self, state: Dict[str, Any]) -> List[Evidence]:
        validate_state_shape(state)
        evidence: List[Evidence] = []
        week, week_evidence = self._evaluate_gestational_week(state)
        evidence.extend(week_evidence)
        symptoms, symptom_ids, symptom_evidence = self._read_symptoms(state)
        evidence.extend(symptom_evidence)
        evidence.extend(self._evaluate_gestational_rules(week))
        evidence.extend(self._evaluate_symptom_rules(symptoms, symptom_ids, week))
        evidence.extend(self._evaluate_reports(state))
        evidence.extend(self._evaluate_history(state))
        evidence.extend(self._evaluate_follow_up(state))
        evidence.extend(self._missing_assessable_input(state, evidence))
        return evidence

    # -- minimum assessable input (Prompt section 7) -------------------------
    #: Configured ``assessable_input.fields`` path -> "was this kind of input at
    #: least provided?" This is deliberately about *provided input that the engine
    #: inspected*, not about hits: a report whose readings are all unknown to the
    #: rule table still counts, otherwise real OCR reports (dozens of unwatched
    #: markers) would make every assessment "needs_info" and the demo unusable.
    #: A bare ``gestational_week`` is not here on purpose -- the week is context
    #: for the rules, not a reading.
    #: Plain callables (not ``staticmethod``) so the mapping works on Python 3.9.
    _ASSESSABLE_CHECKS: Dict[str, Any] = {
        "reports.extracted_data": lambda state: any(
            isinstance(report, dict)
            and isinstance(report.get("extracted_data"), dict)
            and bool(report.get("extracted_data"))
            for report in (state.get("reports") or [])
        ),
        "symptoms": lambda state: any(
            isinstance(row, dict)
            and isinstance(row.get("symptom"), str)
            and bool(str(row.get("symptom")).strip())
            for row in (state.get("symptoms") or [])
        ),
        "medical_history": lambda state: bool(state.get("medical_history")),
        # For demo data use only: the database schema has no follow-up source
        # (alignment doc G8 / Q3).
        "follow_up.overdue_days": lambda state: (state.get("follow_up") or {}).get(
            "overdue_days"
        )
        is not None,
    }

    def _provided_assessable_inputs(self, state: Dict[str, Any]) -> List[str]:
        """Which configured input kinds the caller actually provided (if any)."""

        fields = [str(name) for name in (self._assessable.get("fields") or ())]
        provided: List[str] = []
        for name in fields:
            check = self._ASSESSABLE_CHECKS.get(name)
            # A path the engine does not know can never be satisfied, so it can
            # never unlock a LOW on its own (fail closed).
            if check is not None and check(state):
                provided.append(name)
        return provided

    def _missing_assessable_input(
        self, state: Dict[str, Any], evidence: Sequence[Evidence]
    ) -> List[Evidence]:
        """Blocking evidence when there was nothing to judge (Prompt §7).

        "no reliable evidence must not be forced to LOW": with zero assessable input the honest
        answer is needs_info / UNKNOWN. The aggregation table already turns a
        blocking ``invalid_input`` with no hit into exactly that, so this rule
        needs no new priority and a HIGH hit is still never downgraded.
        """

        if not self._assessable:
            return []
        fields = [str(name) for name in (self._assessable.get("fields") or ())]
        if not fields or self._provided_assessable_inputs(state):
            return []
        # A ``hit`` / explicit ``no_hit`` already proves the engine had something
        # reliable to judge (for example the gestational rules on a 43-week
        # pregnancy). §7 is not violated then, and an extra "please provide more
        # input" item would only dilute an urgent escalation.
        if any(item.kind in (KIND_HIT, KIND_NO_HIT) for item in evidence):
            return []
        return [
            Evidence(
                rule_id=str(self._assessable.get("rule_id", "R-INFO-02")),
                kind=KIND_INVALID,
                field=" / ".join(fields),
                observed=None,
                threshold="at least one of the listed inputs",
                rationale=str(
                    self._assessable.get("rationale")
                    or "No assessable input was provided"
                ),
                blocking=True,
            )
        ]

    def data_accessed(self, state: Dict[str, Any]) -> List[str]:
        """The **field paths** actually read this time (paths only, never values)."""

        paths = ["pregnancy.gestational_week", "symptoms", "medical_history"]
        for report in state.get("reports") or []:
            if not isinstance(report, dict):
                continue
            report_id = str(report.get("report_id") or "unknown")
            for key in (report.get("extracted_data") or {}):
                paths.append(f"reports[{report_id}].extracted_data.{key}")
            # OCR trust signals (gap G3) are read by _evaluate_reports().
            for key in ("ocr_status", "ocr_confidence", "user_confirmation_status"):
                if key in report:
                    paths.append(f"reports[{report_id}].{key}")
        if state.get("follow_up"):
            # For demo data use only: the database schema has no follow-up
            # source, so this path only ever exists in demo / test data
            # (alignment doc gap G8 / question Q3).
            paths.append("follow_up.overdue_days")
        return list(dict.fromkeys(paths))

    # -- gestational week -------------------------------------------------
    def _evaluate_gestational_week(
        self, state: Dict[str, Any]
    ) -> Tuple[Optional[float], List[Evidence]]:
        spec = self.rules.section("gestational_week") or {}
        field = "pregnancy.gestational_week"
        required = field in self.rules.required_inputs
        pregnancy = state.get("pregnancy") or {}
        raw = pregnancy.get("gestational_week")

        if raw is None:
            if required:
                return None, [
                    Evidence(
                        rule_id=str(
                            (self.rules.section("templates") or {}).get(
                                "info_missing_rule_id", "R-INFO-01"
                            )
                        ),
                        kind=KIND_INVALID,
                        field=field,
                        observed=None,
                        rationale="Gestational week is missing, so a complete assessment is not possible",
                        blocking=True,
                    )
                ]
            return None, []

        kind, value = classify_marker_value(raw)
        invalid_id = str(spec.get("rule_id_invalid", "R-GA-04"))
        if kind is not MARKER_NUMERIC:
            return None, [
                Evidence(
                    rule_id=invalid_id,
                    kind=KIND_INVALID,
                    field=field,
                    observed=raw,
                    rationale=f"Gestational week is not a valid number ({describe_value_type(raw)}); excluded from grading",
                    blocking=True,
                )
            ]
        # Fallback only applies when the rule table omits the key; it mirrors the
        # shipped value so gestational_week = 0 is never rejected by default
        # (the data dictionary allows 0-45).
        low, high = self._range(spec.get("plausible_range"), (0.0, 45.0))
        if not low <= value <= high:
            return None, [
                Evidence(
                    rule_id=invalid_id,
                    kind=KIND_INVALID,
                    field=field,
                    observed=value,
                    threshold=f"[{low}, {high}]",
                    rationale="Gestational week is outside the plausible range (likely a data-entry error); excluded from grading",
                    blocking=True,
                )
            ]
        return value, []

    def _evaluate_gestational_rules(self, week: Optional[float]) -> List[Evidence]:
        if week is None:
            return []
        out: List[Evidence] = []
        for rule in self.rules.section("gestational_rules") or []:
            if not self._applies(rule.get("applies_if"), week):
                continue
            out.append(
                Evidence(
                    rule_id=str(rule.get("id")),
                    kind=KIND_HIT,
                    level=str(rule.get("level", "UNKNOWN")),
                    field="pregnancy.gestational_week",
                    observed=week,
                    threshold=self._describe_applies(rule.get("applies_if")),
                    rationale=str(rule.get("rationale") or ""),
                    entity_type="pregnancy",
                )
            )
        return out

    # -- symptoms ----------------------------------------------------------
    def _read_symptoms(
        self, state: Dict[str, Any]
    ) -> Tuple[Dict[str, List[Optional[datetime]]], Dict[str, List[str]], List[Evidence]]:
        """Return ``{canonical_name: [timestamps]}``, ``{canonical_name: [ids]}``
        and the structural evidence.

        The red flag is evaluated **before** the name / severity checks (gap G4):
        an upstream red flag must never be lost because another column of the
        same row happens to be malformed. A block of red-flag handling here is
        what keeps an unmapped symptom away from LOW.
        """

        invalid_id = str(self._catalog.get("rule_id_invalid_symptom", "R-SY-04"))
        unknown_id = str(self._catalog.get("rule_id_unknown_symptom", "R-SY-03"))
        occurrences: Dict[str, List[Optional[datetime]]] = {}
        ids_by_name: Dict[str, List[str]] = {}
        evidence: List[Evidence] = []

        for index, item in enumerate(state.get("symptoms") or []):
            field = f"symptoms[{index}]"
            if not isinstance(item, dict):
                evidence.append(
                    Evidence(
                        rule_id=invalid_id,
                        kind=KIND_INVALID,
                        field=field,
                        observed=describe_value_type(item),
                        rationale="Symptom record is not an object and cannot be parsed",
                        blocking=True,
                        entity_type="symptom",
                    )
                )
                continue

            symptom_id = self._entity_id(item.get("symptom_id"))
            red_flag = self._red_flag_evidence(field, item, symptom_id)
            if red_flag is not None:
                evidence.append(red_flag)

            name = item.get("symptom")
            if not isinstance(name, str) or not name.strip():
                evidence.append(
                    Evidence(
                        rule_id=invalid_id,
                        kind=KIND_INVALID,
                        field=f"{field}.symptom",
                        observed=describe_value_type(name),
                        rationale="Symptom record has no name",
                        blocking=True,
                        entity_type="symptom",
                    )
                )
                continue
            severity = item.get("severity")
            if severity is not None and (
                not isinstance(severity, str) or severity.strip().lower() not in self._severity_values
            ):
                evidence.append(
                    Evidence(
                        rule_id=invalid_id,
                        kind=KIND_INVALID,
                        field=f"{field}.severity",
                        observed=severity,
                        threshold="/".join(sorted(self._severity_values)),
                        rationale="Severity value is not allowed by the rule table, so it cannot be judged",
                        blocking=True,
                        entity_type="symptom",
                    )
                )
                continue

            canonical = self._symptom_alias.get(name.strip().lower())
            if canonical is None:
                if red_flag is not None:
                    # Already escalated by the red-flag hit; a second
                    # "unassessed" entry for the same row would only add noise.
                    continue
                severity_key = severity.strip().lower() if isinstance(severity, str) else "unknown"
                if severity_key in self._unknown_symptom_blocking:
                    # Fail closed: a symptom we cannot recognise but that the
                    # user reports as more than mild must never end in LOW.
                    # It blocks reassurance (-> needs_info) but, like every
                    # blocking evidence, never downgrades an already matched HIGH.
                    evidence.append(
                        Evidence(
                            rule_id=unknown_id,
                            kind=KIND_INVALID,
                            field=f"{field}.symptom",
                            observed=name.strip(),
                            threshold=f"severity in {sorted(self._unknown_symptom_blocking)}",
                            rationale=(
                                "Symptom name is not in the rule table and its severity is not mild, "
                                "so it cannot be ruled out as low risk"
                            ),
                            blocking=True,
                            entity_type="symptom",
                            entity_ids=(symptom_id,) if symptom_id else (),
                        )
                    )
                    continue
                evidence.append(
                    Evidence(
                        rule_id=unknown_id,
                        kind=KIND_UNASSESSED,
                        field=f"{field}.symptom",
                        observed=name.strip(),
                        rationale="Symptom name is not in the rule table; not used for grading (not silently dropped)",
                        entity_type="symptom",
                        entity_ids=(symptom_id,) if symptom_id else (),
                    )
                )
                continue
            occurrences.setdefault(canonical, []).append(parse_iso8601(item.get("timestamp")))
            if symptom_id:
                ids_by_name.setdefault(canonical, []).append(symptom_id)
        return occurrences, ids_by_name, evidence

    @staticmethod
    def _entity_id(value: Any) -> Optional[str]:
        """Database id as a string, or ``None`` (ids are never invented)."""

        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return str(value)
        return None

    def _red_flag_evidence(
        self, field: str, item: Dict[str, Any], symptom_id: Optional[str]
    ) -> Optional[Evidence]:
        """Turn an upstream red flag into a HIGH hit (gap G4 / open question Q2).

        Only a real ``True`` counts. ``red_flag_reason`` is put in ``observed``
        and **never** in ``rationale``: ``rationale`` is the only evidence text
        that reaches the LLM prompt, so upstream free text must not travel there.
        """

        if item.get("is_red_flag") is not True:
            return None
        reason = item.get("red_flag_reason")
        observed: Any = reason.strip()[:100] if isinstance(reason, str) and reason.strip() else True
        return Evidence(
            rule_id=str(self._catalog.get("red_flag_rule_id", "R-SY-05")),
            kind=KIND_HIT,
            level=str(self._catalog.get("red_flag_level", "HIGH")),
            field=f"{field}.is_red_flag",
            observed=observed,
            threshold="is_red_flag is true",
            rationale=str(
                self._catalog.get("red_flag_rationale")
                or "Upstream flagged this symptom as a red flag"
            ),
            entity_type="symptom",
            entity_ids=(symptom_id,) if symptom_id else (),
        )

    def _is_persistent(self, stamps: Sequence[Optional[datetime]]) -> bool:
        """The definition of "persistent" comes from the rule table, not from magic numbers in code."""

        min_occurrences = int(self._persistence.get("min_occurrences", 2))
        if len(stamps) < min_occurrences:
            return False
        known = [stamp for stamp in stamps if stamp is not None]
        if len(known) < 2:
            # Enough occurrences but no usable timestamps: still treated as "persistent", but the window is ignored.
            return True
        window = float(self._persistence.get("within_hours", 24))
        known.sort()
        return (known[-1] - known[0]) <= timedelta(hours=window)

    def _evaluate_symptom_rules(
        self,
        occurrences: Dict[str, List[Optional[datetime]]],
        ids_by_name: Dict[str, List[str]],
        week: Optional[float],
    ) -> List[Evidence]:
        out: List[Evidence] = []
        for rule in self.rules.section("symptom_rules") or []:
            applies_if = rule.get("applies_if")
            if applies_if and week is None:
                # A rule with a gestational-window condition cannot be assumed to
                # apply when the week is unknown -> skip. The missing week already
                # produced blocking evidence through required_inputs.
                continue
            if not self._applies(applies_if, week):
                continue
            matched = self._match_conditions(rule, occurrences)
            if not matched:
                continue
            # ``related_symptom_ids`` of the data dictionary: the ids of the rows
            # this rule actually matched (a combination rule can span several).
            entity_ids = tuple(
                dict.fromkeys(
                    entity_id for name in matched for entity_id in (ids_by_name.get(name) or [])
                )
            )
            out.append(
                Evidence(
                    rule_id=str(rule.get("id")),
                    kind=KIND_HIT,
                    level=str(rule.get("level", "UNKNOWN")),
                    field="symptoms",
                    observed="+".join(matched),
                    threshold=self._describe_applies(applies_if),
                    rationale=str(rule.get("rationale") or ""),
                    entity_type="symptom",
                    entity_ids=entity_ids,
                )
            )
        return out

    def _match_conditions(
        self, rule: Dict[str, Any], occurrences: Dict[str, List[Optional[datetime]]]
    ) -> List[str]:
        """Names of the symptoms that satisfied the rule (empty list = no match)."""

        def satisfied(condition: Dict[str, Any]) -> bool:
            name = str(condition.get("symptom"))
            stamps = occurrences.get(name)
            if not stamps:
                return False
            if condition.get("persistent") and not self._is_persistent(stamps):
                return False
            return True

        all_of = rule.get("all_of") or []
        if all_of:
            names = [str(condition.get("symptom")) for condition in all_of]
            return names if all(satisfied(condition) for condition in all_of) else []
        for condition in rule.get("any_of") or []:
            if satisfied(condition):
                return [str(condition.get("symptom"))]
        return []

    # -- reports -----------------------------------------------------------
    def _evaluate_reports(self, state: Dict[str, Any]) -> List[Evidence]:
        out: List[Evidence] = []
        readings: List[_Reading] = []
        no_data_id = str(self._markers.get("rule_id_no_data", "R-RP-04"))
        for index, report in enumerate(state.get("reports") or []):
            if not isinstance(report, dict):
                out.append(
                    Evidence(
                        rule_id=no_data_id,
                        kind=KIND_INVALID,
                        field=f"reports[{index}]",
                        observed=describe_value_type(report),
                        rationale="Report record is not an object and cannot be parsed",
                        blocking=True,
                        entity_type="report",
                    )
                )
                continue
            report_id = str(report.get("report_id") or f"index_{index}")

            # OCR trust comes first (gap G3): an extraction we cannot trust must
            # not be used to conclude "no risk", so it contributes blocking
            # evidence. The readings are still graded below -- that is exactly
            # what stops an already triggered HIGH from being downgraded, because
            # the aggregation table checks HIGH before it looks at blocking
            # evidence.
            untrusted = self._ocr_untrusted(report)
            if untrusted is not None:
                out.append(
                    Evidence(
                        rule_id=str(self._ocr.get("rule_id_untrusted", "R-OCR-01")),
                        kind=KIND_INVALID,
                        field=f"reports[{report_id}].{untrusted['field']}",
                        observed=untrusted["observed"],
                        threshold=untrusted["threshold"],
                        rationale=untrusted["rationale"],
                        blocking=True,
                        entity_type="report",
                        entity_ids=(report_id,),
                    )
                )

            extracted = report.get("extracted_data")
            if not isinstance(extracted, dict) or not extracted:
                out.append(
                    Evidence(
                        rule_id=no_data_id,
                        kind=KIND_INVALID,
                        field=f"reports[{report_id}].extracted_data",
                        observed=None,
                        rationale="Report has no structured extraction result, so it cannot be judged",
                        blocking=True,
                        entity_type="report",
                        entity_ids=(report_id,),
                    )
                )
                continue
            report_moment = _comparable(parse_iso8601(report.get("report_date")))
            for key, value in extracted.items():
                if str(key).strip().lower() in self._report_metadata:
                    continue  # describes the report (e.g. its date), not a reading
                marker = self._evaluate_marker(report_id, str(key), value)
                # Stamp the source entity once, here, so no branch of the marker
                # evaluation can forget it (feeds risk_status.related_report_ids).
                out.append(replace(marker, entity_type="report", entity_ids=(report_id,)))
                canonical = self._vital_alias.get(str(key).strip().lower())
                if canonical and marker.kind in (KIND_HIT, KIND_NO_HIT):
                    readings.append(
                        _Reading(
                            out_index=len(out) - 1,
                            canonical=canonical,
                            moment=report_moment,
                            trusted=untrusted is None,
                        )
                    )
        self._apply_recency(out, readings)
        return out

    def _apply_recency(self, out: List[Evidence], readings: List["_Reading"]) -> None:
        """Demote older readings that a newer trusted reading of the same indicator supersedes.

        Configured by the ``report_recency`` table; needs no clock (only the
        ``report_date`` values of the reports themselves), so it is deterministic.
        """

        spec = self._recency
        if not spec or spec.get("enabled") is False:
            return
        demoted_level = str(spec.get("superseded_high_level", "MODERATE")).upper()
        rule_id = str(spec.get("rule_id", "R-RP-12"))

        newest: Dict[str, datetime] = {}
        for reading in readings:
            if reading.moment is None or not reading.trusted:
                continue
            current = newest.get(reading.canonical)
            if current is None or reading.moment > current:
                newest[reading.canonical] = reading.moment

        for reading in readings:
            latest = newest.get(reading.canonical)
            if reading.moment is None or latest is None or reading.moment >= latest:
                continue
            evidence = out[reading.out_index]
            if evidence.kind != KIND_HIT:
                continue
            if evidence.level == "HIGH" and demoted_level != "HIGH":
                if demoted_level == "MODERATE":
                    out[reading.out_index] = replace(
                        evidence,
                        rule_id=rule_id,
                        level="MODERATE",
                        rationale=str(spec.get("rationale_high") or "Superseded severe reading; recheck advised"),
                    )
                else:
                    out[reading.out_index] = self._superseded_history(evidence, rule_id, spec)
            elif evidence.level == "MODERATE":
                out[reading.out_index] = self._superseded_history(evidence, rule_id, spec)

    @staticmethod
    def _superseded_history(evidence: Evidence, rule_id: str, spec: Dict[str, Any]) -> Evidence:
        return replace(
            evidence,
            rule_id=rule_id,
            kind=KIND_NO_HIT,
            level="UNKNOWN",
            rationale=str(spec.get("rationale_moderate") or "Superseded by a newer reading; history only"),
        )

    def _ocr_untrusted(self, report: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Why this report's extraction cannot be trusted, or ``None`` (gap G3).

        A report that carries none of the OCR columns counts as trusted, which is
        what keeps the plain ``SharedUserState`` shape (tests, other agents)
        working unchanged. ``ocr_confidence = NULL`` means "not measured" and is
        treated the same way; a *present* confidence that is not a number cannot
        be verified, so it fails closed.
        """

        spec = self._ocr
        if not spec:
            return None

        status = report.get("ocr_status")
        untrusted_statuses = {
            str(item).strip().lower() for item in (spec.get("untrusted_statuses") or ())
        }
        if isinstance(status, str) and status.strip().lower() in untrusted_statuses:
            return {
                "field": "ocr_status",
                "observed": status.strip(),
                "threshold": "/".join(sorted(untrusted_statuses)),
                "rationale": str(
                    spec.get("rationale_status") or "OCR status is not trustworthy"
                ),
            }

        confidence = report.get("ocr_confidence")
        if confidence is not None:
            kind, value = classify_marker_value(confidence)
            minimum = float(spec.get("min_confidence", 0.7))
            if kind is MARKER_NUMERIC:
                if value < minimum:
                    return {
                        "field": "ocr_confidence",
                        "observed": value,
                        "threshold": f"<{minimum}",
                        "rationale": str(
                            spec.get("rationale_confidence") or "OCR confidence is too low"
                        ),
                    }
            else:
                return {
                    "field": "ocr_confidence",
                    "observed": confidence,
                    "threshold": f">={minimum}",
                    "rationale": str(
                        spec.get("rationale_confidence") or "OCR confidence is unusable"
                    ),
                }

        confirmation = report.get("user_confirmation_status")
        untrusted_confirmation = {
            str(item).strip().lower()
            for item in (spec.get("untrusted_confirmation_statuses") or ())
        }
        if (
            isinstance(confirmation, str)
            and confirmation.strip().lower() in untrusted_confirmation
        ):
            return {
                "field": "user_confirmation_status",
                "observed": confirmation.strip(),
                "threshold": "/".join(sorted(untrusted_confirmation)),
                "rationale": str(
                    spec.get("rationale_confirmation") or "The extraction was rejected"
                ),
            }
        return None

    def _evaluate_marker(self, report_id: str, key: str, value: Any) -> Evidence:
        field = f"reports[{report_id}].extracted_data.{key}"
        canonical = self._vital_alias.get(key.strip().lower())
        spec = self._vitals.get(canonical) if canonical else None
        kind, normalised = classify_marker_value(value)
        fallback = self._numeric_fallback

        # 1) Numeric fields: must be graded against the threshold table, **never skipped because "the value is not True"** (168/112 regression)
        if spec is not None:
            watched = bool(spec.get("watched"))
            if kind is not MARKER_NUMERIC:
                return Evidence(
                    rule_id=str(fallback.get("rule_id_invalid_type", "R-RP-09")),
                    kind=KIND_INVALID,
                    field=field,
                    observed=value,
                    threshold=f"{spec.get('unit', '')} numeric value",
                    rationale=(
                        f"{canonical} needs a numeric reading, received {describe_value_type(value)}; cannot be judged"
                    ),
                    blocking=watched,
                )
            low, high = self._range(spec.get("plausible_range"), (float("-inf"), float("inf")))
            if not low <= normalised <= high:
                return Evidence(
                    rule_id=str(fallback.get("rule_id_out_of_range", "R-RP-10")),
                    kind=KIND_INVALID,
                    field=field,
                    observed=normalised,
                    threshold=f"[{low}, {high}] {spec.get('unit', '')}".strip(),
                    rationale="Reading is outside the physiological plausible range (likely an extraction error or a unit mismatch); excluded from grading",
                    blocking=watched,
                )
            for tier, level in (("high", "HIGH"), ("moderate", "MODERATE")):
                bound = spec.get(tier)
                if not isinstance(bound, dict):
                    continue
                if self._crosses(normalised, bound):
                    return Evidence(
                        rule_id=str(bound.get("rule_id", "R-RP-00")),
                        kind=KIND_HIT,
                        level=level,
                        field=field,
                        observed=normalised,
                        threshold=self._describe_bound(bound, spec.get("unit")),
                        rationale=str(
                            spec.get(f"rationale_{tier}") or f"{canonical} reached the {level} threshold"
                        ),
                    )
            return Evidence(
                rule_id=str(fallback.get("rule_id_assessed_normal", "R-RP-11")),
                kind=KIND_NO_HIT,
                field=field,
                observed=normalised,
                threshold=self._describe_all_bounds(spec),
                rationale="Assessed against the threshold table; no risk threshold reached",
            )

        # 2) Boolean fact markers
        if kind is MARKER_BOOLEAN:
            return self._evaluate_boolean_marker(field, key, bool(normalised))

        # 3) Numeric values the rule table does not cover: emit unassessed, **without blocking** the overall decision
        if kind is MARKER_NUMERIC:
            return Evidence(
                rule_id=str(fallback.get("rule_id_unassessed", "R-RP-08")),
                kind=KIND_UNASSESSED,
                field=field,
                observed=normalised,
                rationale="The rule table declares no threshold for this indicator; not assessed by this system",
            )

        # 4) Any other type: cannot be judged, but never silently dropped
        return Evidence(
            rule_id=str(fallback.get("rule_id_invalid_type", "R-RP-09")),
            kind=KIND_INVALID,
            field=field,
            observed=value,
            rationale=f"Indicator value type cannot be parsed ({describe_value_type(value)})",
            blocking=self._is_known_marker(key),
        )

    def _evaluate_boolean_marker(self, field: str, key: str, value: bool) -> Evidence:
        high = self._markers.get("high") or {}
        moderate = self._markers.get("moderate") or {}
        for spec, level in ((high, "HIGH"), (moderate, "MODERATE")):
            markers = spec.get("markers") or {}
            if key in markers:
                if not value:
                    return Evidence(
                        rule_id=str(spec.get("rule_id", "R-RP-00")),
                        kind=KIND_NO_HIT,
                        field=field,
                        observed=False,
                        rationale="Marker is false (the fact did not occur); not risk evidence",
                    )
                return Evidence(
                    rule_id=str(spec.get("rule_id", "R-RP-00")),
                    kind=KIND_HIT,
                    level=level,
                    field=field,
                    observed=True,
                    threshold="marker is true",
                    rationale=str(markers[key]),
                )
        return Evidence(
            rule_id=str(self._markers.get("rule_id_unassessed", "R-RP-03")),
            kind=KIND_UNASSESSED,
            field=field,
            observed=value,
            rationale="Marker is not in the rule table; not assessed by this system (not silently dropped)",
        )

    def _is_known_marker(self, key: str) -> bool:
        for tier in ("high", "moderate"):
            if key in ((self._markers.get(tier) or {}).get("markers") or {}):
                return True
        return False

    # -- medical history / follow-up ----------------------------------------
    def _evaluate_history(self, state: Dict[str, Any]) -> List[Evidence]:
        spec = self.rules.section("history_rules") or {}
        items = spec.get("items") or {}
        history = state.get("medical_history")
        if history is None:
            # Guide §3.3: null means **unknown**, not "no medical history". Record one unassessed item,
            # but do not block -- otherwise every user who left the history empty would be stuck in needs_info.
            return [
                Evidence(
                    rule_id=str(spec.get("rule_id_unassessed", "R-HX-02")),
                    kind=KIND_UNASSESSED,
                    field="medical_history",
                    observed=None,
                    rationale="Medical history is unknown (not provided); this assessment does not include history factors",
                    entity_type="medical_history",
                )
            ]
        out: List[Evidence] = []
        for index, item in enumerate(history):
            if not isinstance(item, str) or not item.strip():
                out.append(
                    Evidence(
                        rule_id=str(spec.get("rule_id_unassessed", "R-HX-02")),
                        kind=KIND_INVALID,
                        field=f"medical_history[{index}]",
                        observed=describe_value_type(item),
                        rationale="Medical history entry is not text and cannot be judged",
                        entity_type="medical_history",
                    )
                )
                continue
            name = item.strip()
            if name in items:
                out.append(
                    Evidence(
                        rule_id=str(spec.get("rule_id", "R-HX-01")),
                        kind=KIND_HIT,
                        level=str(spec.get("level", "MODERATE")),
                        field=f"medical_history[{index}]",
                        observed=name,
                        threshold="High-risk history listed in the rule table",
                        rationale=str(items[name]),
                        entity_type="medical_history",
                    )
                )
            else:
                out.append(
                    Evidence(
                        rule_id=str(spec.get("rule_id_unassessed", "R-HX-02")),
                        kind=KIND_UNASSESSED,
                        field=f"medical_history[{index}]",
                        observed=name,
                        rationale="Medical history entry is not in the rule table; not assessed by this system",
                        entity_type="medical_history",
                    )
                )
        return out

    def _evaluate_follow_up(self, state: Dict[str, Any]) -> List[Evidence]:
        spec = self.rules.section("follow_up_rules") or {}
        # For demo data use only: ``follow_up.overdue_days`` has no source table in
        # the data dictionary, so this rule only ever fires on demo / test data
        # (alignment doc gap G8 / question Q3). The rule is kept in the table so
        # the demo stays complete, and is flagged here so nobody reads it as a
        # production signal.
        follow_up = state.get("follow_up") or {}
        raw = follow_up.get("overdue_days")
        if raw is None:
            return []
        kind, value = classify_marker_value(raw)
        if kind is not MARKER_NUMERIC:
            return [
                Evidence(
                    rule_id=str(spec.get("rule_id", "R-FU-01")),
                    kind=KIND_INVALID,
                    field="follow_up.overdue_days",
                    observed=raw,
                    rationale="Follow-up overdue days is not a number and cannot be judged",
                    entity_type="follow_up",
                )
            ]
        threshold = float(spec.get("overdue_days_gte", 14))
        if value >= threshold:
            return [
                Evidence(
                    rule_id=str(spec.get("rule_id", "R-FU-01")),
                    kind=KIND_HIT,
                    level=str(spec.get("level", "MODERATE")),
                    field="follow_up.overdue_days",
                    observed=value,
                    threshold=f">={threshold} days",
                    rationale=str(spec.get("rationale") or "Prenatal follow-up overdue"),
                    entity_type="follow_up",
                )
            ]
        return [
            Evidence(
                rule_id=str(spec.get("rule_id", "R-FU-01")),
                kind=KIND_NO_HIT,
                field="follow_up.overdue_days",
                observed=value,
                threshold=f">={threshold} days",
                rationale="Follow-up is not overdue",
                entity_type="follow_up",
            )
        ]

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _build_alias_map(specs: Dict[str, Any]) -> Dict[str, str]:
        alias: Dict[str, str] = {}
        for canonical, spec in (specs or {}).items():
            alias[str(canonical).lower()] = str(canonical)
            for name in ((spec or {}).get("aliases") or ()):
                alias[str(name).strip().lower()] = str(canonical)
        return alias

    @staticmethod
    def _range(raw: Any, default: Tuple[float, float]) -> Tuple[float, float]:
        if isinstance(raw, (list, tuple)) and len(raw) == 2:
            try:
                return float(raw[0]), float(raw[1])
            except (TypeError, ValueError):
                return default
        return default

    @staticmethod
    def _crosses(value: float, bound: Dict[str, Any]) -> bool:
        if "gte" in bound and value >= float(bound["gte"]):
            return True
        if "gt" in bound and value > float(bound["gt"]):
            return True
        if "lte" in bound and value <= float(bound["lte"]):
            return True
        if "lt" in bound and value < float(bound["lt"]):
            return True
        return False

    @staticmethod
    def _describe_bound(bound: Dict[str, Any], unit: Any = None) -> str:
        parts = [
            f"{symbol}{bound[key]}"
            for key, symbol in (("gte", ">="), ("gt", ">"), ("lte", "<="), ("lt", "<"))
            if key in bound
        ]
        text = " ".join(parts)
        return f"{text} {unit}".strip() if unit else text

    def _describe_all_bounds(self, spec: Dict[str, Any]) -> str:
        parts = [
            self._describe_bound(spec[tier], spec.get("unit"))
            for tier in ("moderate", "high")
            if isinstance(spec.get(tier), dict)
        ]
        return " / ".join(parts)

    @staticmethod
    def _applies(applies_if: Any, week: Optional[float]) -> bool:
        if not applies_if:
            return True
        if week is None:
            return False
        minimum = applies_if.get("gestational_week_min")
        maximum = applies_if.get("gestational_week_max")
        if minimum is not None and week < float(minimum):
            return False
        if maximum is not None and week > float(maximum):
            return False
        return True

    @staticmethod
    def _describe_applies(applies_if: Any) -> Optional[str]:
        if not applies_if:
            return None
        bits = []
        if applies_if.get("gestational_week_min") is not None:
            bits.append(f"gestational week>={applies_if['gestational_week_min']}")
        if applies_if.get("gestational_week_max") is not None:
            bits.append(f"gestational week<={applies_if['gestational_week_max']}")
        return ", ".join(bits) or None


def highest_level(evidence: Iterable[Evidence]) -> str:
    """Highest level among the matched rules (**take the max, no weighted average**: a weighted result is hard to explain)."""

    level = "UNKNOWN"
    for item in evidence:
        if item.kind != KIND_HIT:
            continue
        if _LEVEL_RANK.get(item.level, 0) > _LEVEL_RANK.get(level, 0):
            level = item.level
    return level


__all__ = [
    "KIND_NO_HIT",
    "RuleEngine",
    "default_rules_path",
    "highest_level",
    "load_rules",
    "validate_state_shape",
]
