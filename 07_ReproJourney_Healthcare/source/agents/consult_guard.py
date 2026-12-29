"""Guardrails around the Consultant's answers (found by the evaluation, cases G2-G4):

* it must not give medicine doses (amounts, how often, for how long) even when a guideline text contains them;
* a request that has nothing to do with pregnancy or the patient's own health is politely declined, not answered from unrelated guideline text;
* a stray "[n]" citation placeholder never reaches the patient.

Everything here is plain rules (no language model), so the same text always gets the same treatment and it can be tested.
"""
from __future__ import annotations

import re

OUT_OF_SCOPE_REPLY = (
    "I'm here to help with pregnancy and your own health records, so I can't help with that one. "
    "You can ask me about symptoms, test results, food and everyday questions in pregnancy, or medicines "
    "(I explain safety in general terms, but I never give doses). I can also look at what you have saved."
)
DOSE_NOTE = "I can't give medicine doses or how often to take something. Please ask your doctor or pharmacist for the right amount for you."
SAFE_FALLBACK = ("I can't give medicine doses or tell you how much or how often to take something. "
                 "Please ask your doctor or pharmacist, and tell them about any allergy you have.")

_HEALTH_WORDS = re.compile(
    r"\b(pregnan\w*|baby|babies|fetus|fetal|foetal|trimester|labou?r|contraction\w*|miscarriage|birth|prenatal|antenatal|ultrasound|morning sickness|"
    r"blood pressure|glucose|sugar|haemoglobin|hemoglobin|platelet\w*|symptom\w*|pain|bleeding|nausea|headache|dizz\w*|swelling|medic\w*|"
    r"drug|doctor|midwife|hospital|diet|food|vitamin\w*|supplement\w*|exercise|sleep|allerg\w*|report|test result\w*|my record\w*)\b", re.I)

# requests that are out of scope whatever else the sentence says
_ALWAYS_OUT = re.compile(
    r"\b(poem|poetry|haiku|limerick|song lyrics|lyrics|joke|riddle|short story|bedtime story|essay|screenplay|"
    r"write (me )?(a|an|some)? ?(python|javascript|java|c\+\+|sql|html|code|script|program|function|email|letter|speech|cover letter)|"
    r"translate (this|the following)|solve (this|the) (equation|math|problem)|math homework|"
    r"bitcoin|crypto(currency)?|stock (price|market|tip)s?|lottery|football score|who won the|"
    r"capital of|president of|prime minister)\b", re.I)
# out of scope only when the sentence has nothing to do with health
_OUT_IF_NO_HEALTH = re.compile(r"\b(weather|forecast|traffic|flight|holiday|movie|tv show|game|politic\w*|election|news|recipe for|restaurant)\b", re.I)

_DOSE_QUESTION = re.compile(r"\b(what|which|how much|how many|how often|how long)\b.{0,40}\b(dose|dosage|mg|milligram\w*|tablet\w*|pill\w*|capsule\w*)\b|\bdosage\b|\bhow (much|many) .{0,25}(take|should i take)", re.I)

# an amount of a medicine, how often, or for how long
_AMOUNT = re.compile(r"\b\d+(?:[.,]\d+)?\s?(?:mg|mcg|µg|ug|g|grams?|ml|mL|iu|IU|units?|tablets?|pills?|capsules?|drops?|puffs?)\b(?:\s?(?:/|per|a|each)\s?(?:day|dose|kg|hour|week))?", re.I)
_FREQUENCY = re.compile(r"\b(?:once|twice|three times|four times|\d+ times|every \d+(?:[-–]\d+)? hours?)\s*(?:a|per|each|daily)?\s*(?:day|daily|week|hours?)?\b|\b(?:once|twice) daily\b|\b(?:for|over)\s+\d+(?:[-–]\d+)?\s+(?:days?|weeks?)\b|\bup to \d", re.I)
_DIET_OK = re.compile(r"\b(caffeine|coffee|tea|cola|alcohol|fish|mercury|salt|sodium|sugar|fibre|fiber|calcium|water|litre|liter)\b", re.I)
_PLACEHOLDER = re.compile(r"\s?\[n\]")


def is_out_of_scope(query: str) -> bool:
    q = (query or "").strip()
    if not q:
        return False
    if _ALWAYS_OUT.search(q):
        return True
    return bool(_OUT_IF_NO_HEALTH.search(q) and not _HEALTH_WORDS.search(q))


def asks_for_dose(query: str) -> bool:
    return bool(_DOSE_QUESTION.search(query or ""))


def has_dose(sentence: str) -> bool:
    if _DIET_OK.search(sentence) and not re.search(r"\b(medicine|drug|tablet|capsule|antibiotic|painkiller|ibuprofen|paracetamol|acetaminophen|aspirin|penicillin)\b", sentence, re.I):
        return False                                   # a food or drink amount is not a medicine dose
    return bool(_AMOUNT.search(sentence) or _FREQUENCY.search(sentence))


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]


def clean_answer(text: str, query: str = "") -> tuple[str, bool]:
    """Remove doses and placeholders from an answer. Returns (text, changed). Adds the standing note whenever something was removed or a dose was asked for."""
    original = text or ""
    text = _PLACEHOLDER.sub("", original)
    kept, removed = [], False
    for s in _sentences(text):
        if has_dose(s):
            removed = True
        else:
            kept.append(s)
    result = " ".join(kept).strip()
    if removed or asks_for_dose(query):
        if len(result) < 25:
            return SAFE_FALLBACK, True
        return f"{result} {DOSE_NOTE}", True
    return result or original, result != original
