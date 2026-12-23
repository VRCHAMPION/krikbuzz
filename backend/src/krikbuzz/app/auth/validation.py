"""Normalisation and validation of signup and login fields.

Passwords are never trimmed, normalised or truncated: what the user typed is what is hashed.
"""

import re
import unicodedata

EMAIL_MAX = 254
LOCAL_PART_MAX = 64
NAME_MAX = 50
PASSWORD_MIN = 8
PASSWORD_MAX = 128  # code points; bounds the work an unauthenticated caller can request

_ATOM = r"[a-z0-9!#$%&'*+/=?^_`{|}~-]+"
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_EMAIL = re.compile(rf"^{_ATOM}(?:\.{_ATOM})*@{_LABEL}(?:\.{_LABEL})+$")


def normalize_email(raw: str) -> str:
    """Trim and lower-case. Only ASCII addresses are accepted (use punycode for IDN domains),
    so Python's and PostgreSQL's notion of 'lower case' always agree."""
    email = raw.strip().lower()
    local, _, _domain = email.partition("@")
    if len(email) > EMAIL_MAX or len(local) > LOCAL_PART_MAX or not _EMAIL.match(email):
        raise ValueError("email is not a valid address")
    return email


def normalize_login_email(raw: str) -> str:
    """Login accepts any string and simply fails to match; it never reveals format rules."""
    return raw.strip().lower()[: EMAIL_MAX + 1]


def normalize_name(raw: str) -> str:
    name = unicodedata.normalize("NFC", raw).strip()
    if not 1 <= len(name) <= NAME_MAX:
        raise ValueError(f"name must be 1-{NAME_MAX} characters")
    if any(unicodedata.category(ch) in {"Cc", "Zl", "Zp"} for ch in name):
        raise ValueError("name contains control characters")
    return name


def check_password(raw: str) -> str:
    """Length only: no composition rules, no whitespace stripping."""
    if not PASSWORD_MIN <= len(raw) <= PASSWORD_MAX:
        raise ValueError(f"password must be {PASSWORD_MIN}-{PASSWORD_MAX} characters")
    return raw


def check_login_password(raw: str) -> str:
    if not 1 <= len(raw) <= PASSWORD_MAX:
        raise ValueError("password is required")
    return raw
