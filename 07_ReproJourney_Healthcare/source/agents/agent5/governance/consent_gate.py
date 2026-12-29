"""Agent 5 · Consent Gate (Guide §4.5).

**Pure function: reads/writes no files, calls no LLM.** Each of the three high-impact actions maps to one consent field:

==========================  ==============================  ==========================
``context.action``          Consent field checked           After allowed
==========================  ==============================  ==========================
``external_escalation``     ``allow_external_escalation``   Trigger simulated notification
``family_notification``     ``allow_family_notification``   Trigger simulated notification
``record_storage``          ``allow_record_storage``        Only returns allowed; saving is done by Agent 2
==========================  ==============================  ==========================

**fail closed: only a real ``True`` counts as consent.**

==========================  ==========  ============  ========
Value of consent field      Result      status        Run?
==========================  ==========  ============  ========
``True`` (boolean)          allowed     success       Yes
``False``                   denied      success       No
``None`` / field missing    pending     needs_info    No; orchestrator must ask the user first
``"true"`` / ``1`` / ``yes``  —           error         No
action not on allow-list    —           error         No
==========================  ==========  ============  ========

**Database-shaped consent (the ``users`` table, alignment gap G7).** In the data
dictionary the three flags ``allow_record_storage`` / ``allow_external_escalation``
/ ``allow_family_notification`` are all ``NOT NULL DEFAULT FALSE`` and there is an
extra column ``consent_given_at TIMESTAMPTZ``. Looking at the booleans alone,
"the user was never asked" and "the user refused" are both ``False``, so the
"ask the user first" branch would be unreachable. Therefore:

* ``consent_given_at`` **present but empty** -> all three ``allow_*`` are treated
  as ``None`` (``pending`` / ``needs_info``); **even a ``True`` flag does not
  execute**;
* ``consent_given_at`` **present and non-empty** -> judge by the real ``TRUE`` /
  ``FALSE`` boolean values;
* ``consent_given_at`` **absent** (the plain SharedUserState shape) -> the table
  above applies unchanged.

No coercion happens here: ``"true"`` does not become ``True`` and ``"false"`` is
never read as an approval -- the Gate authorises real actions, so it prefers
``error`` over guessing.

Two rules that are easy to forget:

* **denied uses ``status="success"``**: the Gate worked normally; it is not an Agent 5 failure.
  The caller decides whether it may continue from the ``result`` of the ``kind="consent_check"`` evidence item.
* **Refusing external contact ≠ hiding the risk**: when ``external_escalation`` is denied, Agent 4's warning
  must still be shown to the user in the app. Consent governs "may we contact outsiders",
  not "may we alert the user".

**The consent check is done only here** (Guide §2 boundary rule): any other Agent that wants to perform these three kinds of action
must go through the orchestrator and call ``check_and_execute``, and must not read the consent fields itself.
Agent 5 only reads consent and never writes it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Tuple

#: Action -> consent field. The three fields are **not interchangeable**:
#: authorizing only allow_family_notification does not permit external_escalation.
ACTION_TO_FIELD: Dict[str, str] = {
    "external_escalation": "allow_external_escalation",
    "family_notification": "allow_family_notification",
    "record_storage": "allow_record_storage",
}

#: The ``users`` column that says whether the consent question was ever answered
#: (alignment gap G7).
CONSENT_GIVEN_AT_FIELD = "consent_given_at"

#: The two kinds that require a real external "action" (record_storage is only a gate; saving is done by Agent 2).
NOTIFY_ACTIONS = ("external_escalation", "family_notification")

RESULT_ALLOWED = "allowed"
RESULT_DENIED = "denied"
RESULT_PENDING = "pending"


class ConsentError(Exception):
    """Consent-related structural problem -> ``status="error"``; the action is never executed."""


class UnknownActionError(ConsentError):
    """The action is not on the allow-list. Allow-list only, no guessing."""


class ConsentTypeError(ConsentError):
    """The consent field has the wrong type (``"true"`` / ``1`` / ``"yes"`` do not count as consent)."""


@dataclass(frozen=True)
class ConsentDecision:
    action: str
    field: str
    result: str  # allowed | denied | pending
    #: Consent paths this decision actually read, for the audit event. Contains
    #: ``consent.consent_given_at`` when the database-shaped row (and therefore
    #: the "has the user answered at all" signal) decided the outcome.
    data_accessed: Tuple[str, ...] = ()

    @property
    def status(self) -> str:
        """The corresponding standard status: pending must ask the user first; everything else means the Gate completed normally."""

        return "needs_info" if self.result == RESULT_PENDING else "success"

    @property
    def executes(self) -> bool:
        return self.result == RESULT_ALLOWED

    @property
    def audit_paths(self) -> Tuple[str, ...]:
        """``data_accessed`` for the audit event (falls back to the consent flag)."""

        return self.data_accessed or (f"consent.{self.field}",)

    def to_evidence(self) -> Dict[str, Any]:
        return {
            "kind": "consent_check",
            "action": self.action,
            "consent_field": self.field,
            "result": self.result,
        }


def consent_answered(consent_row: Any) -> bool:
    """Has the user ever answered the consent question? (data dictionary G7)

    ``users.consent_given_at`` is a nullable ``TIMESTAMPTZ``. ``None`` means the
    question was never asked; an empty string is treated the same way because a
    row that was never filled in can look like that after a dump/restore.
    """

    if not isinstance(consent_row, dict):
        return False
    given_at = consent_row.get(CONSENT_GIVEN_AT_FIELD)
    if given_at is None:
        return False
    return str(given_at).strip() != ""


def check_consent(state: Any, action: Any) -> ConsentDecision:
    """Decide by the fail-closed rules whether an action may be executed."""

    if not isinstance(action, str) or action not in ACTION_TO_FIELD:
        raise UnknownActionError(f"unknown_action: {action!r}")
    field = ACTION_TO_FIELD[action]

    if state is not None and not isinstance(state, dict):
        raise ConsentTypeError("state_not_a_mapping")
    consent = (state or {}).get("consent")
    if consent is not None and not isinstance(consent, dict):
        raise ConsentTypeError("consent")

    row: Dict[str, Any] = consent or {}
    if CONSENT_GIVEN_AT_FIELD in row:
        # Database-shaped ``users`` row: the consent flags are NOT NULL DEFAULT
        # FALSE, so an unanswered question looks exactly like a refusal. Only
        # ``consent_given_at`` can tell the two apart.
        if not consent_answered(row):
            return ConsentDecision(
                action,
                field,
                RESULT_PENDING,
                (f"consent.{CONSENT_GIVEN_AT_FIELD}",),
            )
        accessed: Tuple[str, ...] = (
            f"consent.{CONSENT_GIVEN_AT_FIELD}",
            f"consent.{field}",
        )
    else:
        accessed = (f"consent.{field}",)

    # No coercion here on purpose: "true" is not True, and "false" must never
    # become an approval.
    value = row.get(field)
    if value is True:  # must be the boolean True; bool is checked before int
        return ConsentDecision(action, field, RESULT_ALLOWED, accessed)
    if value is False:
        return ConsentDecision(action, field, RESULT_DENIED, accessed)
    if value is None:  # field missing or explicit null -> no decision given
        return ConsentDecision(action, field, RESULT_PENDING, accessed)
    raise ConsentTypeError(field)


def next_actions_for(decision: ConsentDecision) -> list[str]:
    """Next-step suggestions for the orchestrator / frontend."""

    if decision.result == RESULT_ALLOWED:
        if decision.action in NOTIFY_ACTIONS:
            return ["In-app notice: notification simulated; please still contact your doctor soon"]
        return ["Consent granted; the Agent that owns this data may perform the save"]
    if decision.result == RESULT_DENIED:
        if decision.action == "external_escalation":
            # Refusing external contact ≠ hiding the risk.
            return [
                "Do not perform the external escalation",
                "Show the warning to the user in-app and advise contacting a doctor soon",
            ]
        return [f"Do not perform {decision.action}; obtain the user's consent first if it needs to be performed"]
    return [f"Ask the user whether this action is allowed ({decision.field})"]


__all__ = [
    "ACTION_TO_FIELD",
    "CONSENT_GIVEN_AT_FIELD",
    "NOTIFY_ACTIONS",
    "RESULT_ALLOWED",
    "RESULT_DENIED",
    "RESULT_PENDING",
    "ConsentDecision",
    "ConsentError",
    "ConsentTypeError",
    "UnknownActionError",
    "check_consent",
    "consent_answered",
    "next_actions_for",
]
