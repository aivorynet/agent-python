"""Removes secrets before data leaves the process."""

from __future__ import annotations

import re
from typing import Any

HIDDEN = '[hidden]'

SECRET_NAME = re.compile(
    r'pass(word|wd|phrase)?$|pwd|secret|token|api_?key|access_?key|private_?key|credential|authorization|cookie|session_?id|dsn$|connection_?string',
    re.IGNORECASE,
)

SECRET_TEXT = [
    # user:password@host in a URL
    (re.compile(r'(\b[a-z][a-z0-9+.-]*://[^\s:/@]*:)[^\s@/]+(@)', re.IGNORECASE), r'\1' + HIDDEN + r'\2'),
    (re.compile(r'\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}', re.IGNORECASE), r'\1 ' + HIDDEN),
    (re.compile(r'\b((?:password|passwd|pwd|secret|token|api_?key)["\']?\s*[=:]\s*["\']?)[^\s"\'&,;}]+', re.IGNORECASE), r'\1' + HIDDEN),
    (re.compile(r'\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*'), HIDDEN),
    (re.compile(r'\b(?:sk|pk|rk|ghp|gho|ghs|glpat|xox[abpr]|aiv_mon|AKIA)[-_]?[A-Za-z0-9_-]{12,}'), HIDDEN),
    (re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)', re.DOTALL), HIDDEN),
]


def is_secret_name(name: Any) -> bool:
    return bool(SECRET_NAME.search(str(name)))


def scrub_text(text: str) -> str:
    for pattern, replacement in SECRET_TEXT:
        text = pattern.sub(replacement, text)
    return text


def scrub(value: Any, depth: int = 0) -> Any:
    """A JSON-safe copy of context data without secrets."""
    if depth > 6:
        return '<max depth exceeded>'
    if isinstance(value, dict):
        return {str(k): HIDDEN if is_secret_name(k) and v else scrub(v, depth + 1) for k, v in list(value.items())[:100]}
    if isinstance(value, (list, tuple, set)):
        return [scrub(v, depth + 1) for v in list(value)[:100]]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    try:
        return scrub_text(str(value)[:5000])
    except Exception:
        return f'<{type(value).__name__}>'
