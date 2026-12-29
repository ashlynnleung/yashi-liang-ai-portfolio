"""Transient (this-turn, unconfirmed) risk input for chat messages.

Reuses Agent 4's own symptom catalogue (names/aliases in risk_rules.yaml): no
thresholds or clinical rules live here. Symptoms found in a chat message are passed
to Agent 4 as *unconfirmed* rows (``user_confirmation_status="pending"``, ids
prefixed ``transient-``) and are never written to the health record.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional

from agents.agent4.risk.engine import load_rules
from schemas.shared_state import SharedUserState, SymptomItem

TRANSIENT_ID_PREFIX = "transient-"

_NEGATORS = re.compile(
    r"\b(?:no|not|never|without|denies|deny|don't|dont|doesn't|didn't|haven't|hasn't|free of)\b"
    r"|没有|没|无|不|未|并无",
    re.IGNORECASE,
)
_CLAUSE_BREAK = re.compile(r"[.;!?,，。；！？\n]| but | however |但是|但|不过")
_SEVERE = re.compile(r"\b(?:severe|severely|terrible|intense|intensely|worst|unbearable|excruciating|agonising|agonizing|heavy|heavily|soaking|very bad|really bad)\b|剧烈|严重|非常|很严重|大量", re.I)
_MODERATE = re.compile(r"\b(?:moderate|quite|fairly|noticeable|bad)\b|中度|比较", re.I)
_MILD = re.compile(r"\b(?:mild|slight|little|minor)\b|轻微|有点|一点", re.I)

_BARE_WORDS = {"bleeding", "spotting"}
_OTHER_BLEEDING = re.compile(r"\b(?:gums?|nose|nasal|nosebleed|finger|cut|wound|tooth|teeth|knee|scrape)\b", re.I)

_alias_cache: Optional[list[tuple[str, str]]] = None


def _aliases() -> list[tuple[str, str]]:
    """(alias, canonical) from Agent 4's catalogue, longest alias first."""
    global _alias_cache
    if _alias_cache is None:
        known = (load_rules().section("symptom_catalog") or {}).get("known") or {}
        pairs = []
        for canonical, spec in known.items():
            for alias in (spec or {}).get("aliases") or ():
                pairs.append((str(alias).strip().lower(), str(canonical)))
        _alias_cache = sorted(set(pairs), key=lambda p: len(p[0]), reverse=True)
    return _alias_cache


def _negated(text: str, start: int) -> bool:
    before = text[max(0, start - 30):start]
    parts = _CLAUSE_BREAK.split(before)
    return bool(_NEGATORS.search(parts[-1])) if parts else False


def transient_symptoms(message: str) -> list[dict[str, Any]]:
    """Symptoms mentioned in ``message`` (catalogue aliases, negation-guarded).

    Returns dicts: {symptom (the matched alias), canonical, severity, matched_text}.
    """
    text = (message or "").lower()
    masked = list(text)
    found: dict[str, dict[str, Any]] = {}
    for alias, canonical in _aliases():
        pattern = (
            rf"(?<![a-z]){re.escape(alias)}(?![a-z])" if alias.isascii() else re.escape(alias)
        )
        for m in re.finditer(pattern, "".join(masked)):
            masked[m.start():m.end()] = " " * (m.end() - m.start())  # longest alias wins
            if _negated(text, m.start()):
                continue
            if alias in _BARE_WORDS and _OTHER_BLEEDING.search(text[max(0, m.start() - 25): m.end() + 25]):
                continue   # gums, nose, a cut ...
            if canonical in found:
                continue
            window = text[max(0, m.start() - 25): m.end() + 25]
            severity = ("severe" if _SEVERE.search(window) else "moderate" if _MODERATE.search(window)
                        else "mild" if _MILD.search(window) else "unknown")
            found[canonical] = {
                "symptom": alias, "canonical": canonical,
                "severity": severity, "matched_text": message[m.start():m.end()],
            }
    return list(found.values())


def state_with_transient(
    state: SharedUserState, transient: list[dict[str, Any]], request_id: str
) -> SharedUserState:
    """Copy of ``state`` plus the unconfirmed chat symptoms (never saved)."""
    if not transient:
        return state
    now = datetime.now(timezone.utc)
    rows = [
        SymptomItem(
            symptom_id=f"{TRANSIENT_ID_PREFIX}{request_id}-{i}",
            symptom=t["symptom"], severity=t["severity"], timestamp=now,
            is_pregnancy_related=True, user_confirmation_status="pending",
        )
        for i, t in enumerate(transient)
    ]
    return state.model_copy(update={"symptoms": [*rows, *state.symptoms]})
