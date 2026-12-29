"""The simplest login for patients: create a profile with an email and password, sign in, a signed session cookie.

Deliberately small, but not pretend:
* passwords are stored only as a salted scrypt hash and compared in constant time;
* a wrong email and a wrong password give the same answer (no way to find out which emails exist), and repeated failures are slowed down;
* the session is a signed, expiring token in an HttpOnly cookie (stateless: "log out" removes the cookie in that browser, it does not revoke the token);
* no email is ever sent and the address is not verified; there is no password reset yet. These are the honest limits of a prototype.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time
import uuid
from datetime import date, timedelta
from typing import Any, Optional

from config import settings
from db.connection import get_conn

SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}
MIN_PASSWORD, MAX_PASSWORD = 8, 72
SESSION_SECONDS = 7 * 24 * 3600
MAX_NAME = 60
LOCK_AFTER, LOCK_SECONDS = 5, 300
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")
ALLERGEN_TYPES = ("drug", "food", "other")
REACTION_SEVERITIES = ("mild", "moderate", "severe", "unknown")


class AuthError(Exception):
    def __init__(self, code: str, message: str, status: int):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


# ---------------------------------------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT["n"], r=SCRYPT["r"], p=SCRYPT["p"], dklen=32)
    return f"scrypt${SCRYPT['n']}${SCRYPT['r']}${SCRYPT['p']}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: Optional[str]) -> bool:
    try:
        scheme, n, r, p, salt, digest = (stored or "").split("$")
        if scheme != "scrypt":
            return False
        test = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(test, bytes.fromhex(digest))
    except (ValueError, TypeError):
        # still spend the time of a hash, so "no such account" and "wrong password" cost the same
        hashlib.scrypt(b"x", salt=b"0" * 16, n=SCRYPT["n"], r=SCRYPT["r"], p=SCRYPT["p"], dklen=32)
        return False


def normalise_email(email: Any) -> str:
    e = str(email or "").strip().lower()
    if len(e) > 254 or not _EMAIL.match(e):
        raise AuthError("bad_email", "Please enter a valid email address.", 422)
    return e


def check_password(password: Any, email: str = "") -> str:
    p = str(password or "")
    if not MIN_PASSWORD <= len(p) <= MAX_PASSWORD:
        raise AuthError("bad_password", f"Your password needs {MIN_PASSWORD} to {MAX_PASSWORD} characters.", 422)
    if p.lower() == email.lower() or p.strip() == "":
        raise AuthError("bad_password", "Please choose a password that is not your email address.", 422)
    return p


# ---------------------------------------------------------------------------------------------- sessions
def _secret() -> bytes:
    global _generated
    if settings.session_secret:
        return settings.session_secret.encode("utf-8")
    if not _generated:
        _generated.append(secrets.token_hex(32))     # no SESSION_SECRET in .env: valid until the server restarts
    return _generated[0].encode("utf-8")


_generated: list[str] = []


def issue_session(user_id: str, now: Optional[float] = None) -> str:
    expires = int((now if now is not None else time.time()) + SESSION_SECONDS)
    body = base64.urlsafe_b64encode(f"{user_id}|{expires}".encode()).decode().rstrip("=")
    sig = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def read_session(token: Optional[str], now: Optional[float] = None) -> Optional[str]:
    """The user id in a valid, unexpired token, else None."""
    try:
        body, sig = (token or "").rsplit(".", 1)
        if not hmac.compare_digest(hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest(), sig):
            return None
        user_id, expires = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode().split("|")
        if int(expires) < (now if now is not None else time.time()):
            return None
        return str(uuid.UUID(user_id))
    except (ValueError, TypeError, UnicodeDecodeError):
        return None


# ---------------------------------------------------------------------------------------------- slowing down guessing
_failures: dict[str, list[float]] = {}


def _check_not_locked(key: str, now: float) -> None:
    recent = [t for t in _failures.get(key, []) if now - t < LOCK_SECONDS]
    _failures[key] = recent
    if len(recent) >= LOCK_AFTER:
        raise AuthError("too_many_attempts", "Too many tries. Please wait a few minutes and try again.", 429)


def reset_failures() -> None:
    _failures.clear()


# ---------------------------------------------------------------------------------------------- profiles
def _clean_text(value: Any, label: str, *, required: bool = False, limit: int = MAX_NAME) -> Optional[str]:
    s = re.sub(r"\s+", " ", str(value or "")).strip()
    if not s:
        if required:
            raise AuthError("missing_field", f"Please enter {label}.", 422)
        return None
    if len(s) > limit:
        raise AuthError("too_long", f"{label[0].upper() + label[1:]} is too long (at most {limit} characters).", 422)
    return s


def _number(value: Any, label: str, low: float, high: float, *, required: bool = False) -> Optional[float]:
    if value is None or value == "":
        if required:
            raise AuthError("missing_field", f"Please enter {label}.", 422)
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        raise AuthError("bad_number", f"{label[0].upper() + label[1:]} must be a number.", 422)
    if not low <= x <= high:
        raise AuthError("out_of_range", f"{label[0].upper() + label[1:]} should be between {low:g} and {high:g}.", 422)
    return x


def pregnancy_dates(week: Optional[float], due: Optional[str], today: Optional[date] = None) -> dict:
    """From either the current week or the due date: week, day, due date and last period (due = last period + 280 days)."""
    today = today or date.today()
    if due:
        try:
            due_date = date.fromisoformat(str(due)[:10])
        except ValueError:
            raise AuthError("bad_date", "The due date must look like 2027-01-08.", 422)
        lmp = due_date - timedelta(days=280)
        days = (today - lmp).days
    elif week is not None:
        days = int(week) * 7
        lmp = today - timedelta(days=days)
        due_date = lmp + timedelta(days=280)
    else:
        raise AuthError("missing_field", "Please tell me your due date or how many weeks pregnant you are.", 422)
    if not 4 * 7 <= days <= 42 * 7 + 6:
        raise AuthError("out_of_range", "That does not match a current pregnancy (between week 4 and week 42).", 422)
    return {"week": days // 7, "day": days % 7, "due": due_date, "lmp": lmp}


def validate_profile(data: dict) -> dict:
    """Everything the profile form may send, checked and cleaned."""
    allergies = []
    for a in (data.get("allergies") or [])[:5]:
        name = _clean_text(a.get("allergen"), "the allergy", limit=100)
        if not name:
            continue
        kind = a.get("allergen_type") if a.get("allergen_type") in ALLERGEN_TYPES else "other"
        sev = a.get("reaction_severity") if a.get("reaction_severity") in REACTION_SEVERITIES else "unknown"
        allergies.append({"allergen": name, "allergen_type": kind, "reaction_type": _clean_text(a.get("reaction_type"), "the reaction", limit=50),
                          "reaction_severity": sev})
    week = _number(data.get("gestational_week"), "your pregnancy week", 4, 42)
    return {
        "display_name": _clean_text(data.get("display_name"), "your name", required=True),
        "age": int(_number(data.get("age"), "your age", 12, 60, required=True)),
        "height_cm": _number(data.get("height_cm"), "your height", 100, 220),
        "weight_kg": _number(data.get("weight_kg"), "your weight", 30, 200),
        "preg": pregnancy_dates(week, data.get("due_date")),
        "gravida": int(_number(data.get("gravida"), "the number of pregnancies", 1, 20) or 1),
        "para": int(_number(data.get("para"), "the number of births", 0, 20) or 0),
        "allergies": allergies,
        "allow_record_storage": True,                                   # keeping her records is what the app is for
        "allow_external_escalation": bool(data.get("allow_external_escalation")),
        "preferred_language": "en",
    }


def create_profile(email: Optional[str], password_hash: Optional[str], clean: dict, *, data_source: str = "user_input") -> str:
    """Insert the user, the active pregnancy and the allergies in one transaction. Returns the new user id."""
    uid, pid = str(uuid.uuid4()), str(uuid.uuid4())
    preg = clean["preg"]
    with get_conn() as conn:
        if email and conn.execute("SELECT 1 FROM users WHERE email = %s", (email,)).fetchone():
            raise AuthError("email_taken", "There is already a profile with this email. Please log in instead.", 409)
        conn.execute(
            """INSERT INTO users (user_id, email, password_hash, preferred_language, timezone, age, display_name, height_cm, weight_kg,
                   allow_record_storage, allow_external_escalation, allow_family_notification, consent_given_at, consent_version, data_source, last_login_at)
               VALUES (%s,%s,%s,%s,'Asia/Singapore',%s,%s,%s,%s,%s,%s,FALSE,NOW(),'v1',%s,NOW())""",
            (uid, email, password_hash, clean["preferred_language"], clean["age"], clean["display_name"], clean["height_cm"], clean["weight_kg"],
             clean["allow_record_storage"], clean["allow_external_escalation"], data_source))
        conn.execute(
            """INSERT INTO pregnancy_status (pregnancy_id, user_id, gestational_week, gestational_day, estimated_due_date, last_menstrual_period,
                   is_active, pregnancy_type, gravida, para, is_high_risk, data_source)
               VALUES (%s,%s,%s,%s,%s,%s,TRUE,'singleton',%s,%s,FALSE,%s)""",
            (pid, uid, preg["week"], preg["day"], preg["due"], preg["lmp"], clean["gravida"], clean["para"],
             "demo_seed" if data_source == "demo_seed" else "user_input"))
        for a in clean["allergies"]:
            conn.execute(
                """INSERT INTO medical_history (user_id, record_type, allergen, allergen_type, reaction_type, reaction_severity, data_source)
                   VALUES (%s,'allergy',%s,%s,%s,%s,%s)""",
                (uid, a["allergen"], a["allergen_type"], a["reaction_type"], a["reaction_severity"], data_source))
    return uid


def register(data: dict) -> str:
    email = normalise_email(data.get("email"))
    password = check_password(data.get("password"), email)
    clean = validate_profile(data)
    return create_profile(email, hash_password(password), clean)


def login(email: Any, password: Any, now: Optional[float] = None) -> str:
    now = now if now is not None else time.time()
    key = str(email or "").strip().lower()[:254]
    _check_not_locked(key, now)
    with get_conn() as conn:
        row = conn.execute("SELECT user_id, password_hash, account_status FROM users WHERE email = %s", (key,)).fetchone()
    ok = verify_password(str(password or ""), row[1] if row else None)
    if not (ok and row and row[2] == "active"):
        _failures.setdefault(key, []).append(now)
        raise AuthError("bad_login", "That email and password do not match.", 401)
    _failures.pop(key, None)
    with get_conn() as conn:
        conn.execute("UPDATE users SET last_login_at = NOW() WHERE user_id = %s", (str(row[0]),))
    return str(row[0])


def display_name(user_id: str) -> Optional[str]:
    with get_conn() as conn:
        row = conn.execute("SELECT display_name FROM users WHERE user_id = %s AND account_status = 'active'", (user_id,)).fetchone()
    return row[0] if row else None
