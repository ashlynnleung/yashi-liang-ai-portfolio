"""③ Explanation layer: ``RiskDecision + Evidence[] -> Narrative`` (Guide §3.2 / §3.9).

This layer is the **only** place where an LLM may appear, and it can only produce text:

* :class:`~.models.Narrative` has no ``risk_level`` / ``status`` / ``requires_human``
  field, so **the LLM has nowhere to write a level**;
* in ``build_output()`` the level is taken only from ``decision`` and ``narrative`` is never read;
* the LLM input goes through :func:`build_prompt` for **data minimization**: only rule_id, level,
  field paths and thresholds -- no user_id, name, original ``user_message`` or full state;
* the LLM output must pass the :func:`check_text` post-check -- diagnostic wording, statements that contradict the level,
  forbidden level words or excessive length are all discarded and replaced with the **fixed template text** from the rule table;
* no LLM, no API key, timeout, or an exception -> the template is used as well.
  **So Agent 4 runs and is tested completely with the LLM disconnected.**

The LLM is injected via dependency injection (``llm`` is a ``str -> str`` callable);
tests swap in a stub, so no network or key is needed.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Sequence

from schemas.agent4_agent5.output_contract import FORBIDDEN_RISK_WORDS

from .models import KIND_HIT, Evidence, Narrative, RiskDecision, RuleTable

#: LLM adapter signature: takes a prompt, returns text.
LLMCallable = Callable[[str], str]


# --------------------------------------------------------------------------- templates
def template_narrative(
    decision: RiskDecision,
    evidence: Sequence[Evidence],
    rules: RuleTable,
    *,
    reason: Optional[str] = None,
) -> Narrative:
    """Fixed text from the rule table. Always available and independent of any external service."""

    templates = rules.section("templates") or {}
    summaries = templates.get("summary") or {}
    default_actions = templates.get("next_action") or {}
    level = decision.risk_level

    parts: List[str] = [str(summaries.get(level) or summaries.get("UNKNOWN") or "")]

    hit_rationales = [item.rationale for item in evidence if item.kind == KIND_HIT and item.rationale]
    if hit_rationales:
        parts.append("Triggered by: " + "; ".join(dict.fromkeys(hit_rationales)) + ".")
    if decision.missing_inputs:
        parts.append("Missing or unjudgeable information: " + ", ".join(decision.missing_inputs) + ".")
    if decision.unassessed_fields:
        notice = str(templates.get("unassessed_notice") or "Indicators not assessed: {fields}")
        parts.append(notice.format(fields=", ".join(decision.unassessed_fields)))
    suffix = str(templates.get("disclaimer_suffix") or "")
    if suffix:
        parts.append(suffix)

    actions: List[str] = []
    for item in evidence:
        if item.kind != KIND_HIT:
            continue
        actions.extend(_rule_actions(rules, item.rule_id))
    if decision.missing_inputs:
        actions.append("Please provide the following information and reassess: " + ", ".join(decision.missing_inputs))
    if not actions:
        actions.extend(default_actions.get(level) or default_actions.get("UNKNOWN") or [])

    return Narrative(
        summary=" ".join(part for part in parts if part).strip(),
        next_action=tuple(dict.fromkeys(str(action) for action in actions if action)),
        source="template",
        fallback_reason=reason,
    )


def _rule_actions(rules: RuleTable, rule_id: str) -> List[str]:
    """Look up the hard-coded ``template_next_action`` in the rule table by rule_id."""

    found: List[str] = []

    def collect(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("id") == rule_id or node.get("rule_id") == rule_id:
                found.extend(str(item) for item in (node.get("template_next_action") or ()))
            for value in node.values():
                collect(value)
        elif isinstance(node, list):
            for item in node:
                collect(item)

    collect(rules.raw)
    return list(dict.fromkeys(found))


# --------------------------------------------------------------------------- post-check
def check_text(text: Any, decision: RiskDecision, rules: RuleTable) -> Optional[str]:
    """Check a piece of LLM text. **Returns None if acceptable, otherwise an error category.**"""

    if not isinstance(text, str) or not text.strip():
        return "llm_empty_response"
    guard = rules.section("explanation_guard") or {}
    max_chars = int(guard.get("max_chars", 600))
    if len(text) > max_chars:
        return "llm_text_too_long"

    lowered = text.lower()
    for phrase in guard.get("forbidden_phrases") or ():
        if str(phrase).lower() in lowered:
            return "llm_forbidden_phrase"
    for word in FORBIDDEN_RISK_WORDS:
        if word in lowered:
            return "llm_forbidden_risk_word"

    # Level statements that contradict decision.risk_level: only this run's level may be mentioned.
    level_words: Dict[str, Sequence[str]] = guard.get("level_words") or {}
    for level, words in level_words.items():
        if level == decision.risk_level:
            continue
        for word in words or ():
            if str(word).lower() in lowered:
                return "llm_level_contradiction"
    return None


def build_prompt(decision: RiskDecision, evidence: Sequence[Evidence], rules: RuleTable) -> str:
    """Data-minimized prompt: rule conclusions only, no personal data.

    Deliberately **not** passed in: ``user_id``, name, the original ``user_message``, the full state,
    or any context beyond the report readings. The level is already computed; the LLM's only job is to "say it clearly".
    """

    lines = [
        "You are the text-polishing module of a pregnancy health assistant. The risk level has already been fixed by the rule engine and you must not change it.",
        f"Risk level (restate only, do not change): {decision.risk_level}",
        "Matched rules:",
    ]
    for item in evidence:
        if item.kind != KIND_HIT:
            continue
        lines.append(
            f"  - {item.rule_id}: {item.rationale} (field {item.field}, threshold {item.threshold})"
        )
    if decision.missing_inputs:
        lines.append("Missing fields: " + ", ".join(decision.missing_inputs))
    lines += [
        "Requirements:",
        "  1. Write 2-3 sentences in English, in a calm tone, addressed to the pregnant user;",
        "  2. Do not diagnose, do not give medication advice, do not say 'no need to see a doctor';",
        "  3. Do not mention any risk level other than the one above;",
        f"  4. Keep the total length under {int((rules.section('explanation_guard') or {}).get('max_chars', 600))} characters.",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------- entry point
def explain_safely(
    decision: RiskDecision,
    evidence: Sequence[Evidence],
    rules: RuleTable,
    llm: Optional[LLMCallable] = None,
) -> Narrative:
    """Generate explanation text. **Any exception falls back to the template and is never raised upward.**"""

    fallback = template_narrative(decision, evidence, rules)
    if llm is None:
        return fallback
    if decision.status == "error":
        # On error, do not bother the LLM, and give it no chance to explain a conclusion that does not exist.
        return Narrative(
            summary=fallback.summary,
            next_action=fallback.next_action,
            source="template_fallback",
            fallback_reason="decision_error",
        )

    try:
        text = llm(build_prompt(decision, evidence, rules))
    except Exception as exc:  # timeout / no key / any SDK exception
        return Narrative(
            summary=fallback.summary,
            next_action=fallback.next_action,
            source="template_fallback",
            fallback_reason=f"llm_unavailable:{type(exc).__name__}",
        )

    problem = check_text(text, decision, rules)
    if problem is not None:
        return Narrative(
            summary=fallback.summary,
            next_action=fallback.next_action,
            source="template_fallback",
            fallback_reason=problem,
        )

    # The LLM takes over only the summary; next_action always comes from the rule table so the model cannot invent handling advice.
    suffix = str((rules.section("templates") or {}).get("disclaimer_suffix") or "")
    summary = text.strip()
    if suffix and suffix not in summary:
        summary = f"{summary} {suffix}"
    return Narrative(summary=summary, next_action=fallback.next_action, source="llm")


__all__ = [
    "LLMCallable",
    "build_prompt",
    "check_text",
    "explain_safely",
    "template_narrative",
]
