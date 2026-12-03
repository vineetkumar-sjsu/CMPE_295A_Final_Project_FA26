"""Redaction of personal data and secrets in logs, progress, errors (docs/plan/07 §3.6)."""

import re
from typing import Any

_SECRETS = [
    (re.compile(r"Bearer\s+\S+"), "Bearer [REDACTED]"),
    (re.compile(r"\b(?:sk|rk|pk)_(?:live|test)_\w+"), "[REDACTED]"),
    (re.compile(r"sk-ant-\S+"), "[REDACTED]"),
    (
        re.compile(r"([?&](?:token|api_key|secret|password|key)=)[^&\s#]+", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
]
_EMAIL = re.compile(r"\b([A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]*@([A-Za-z0-9.\-]+\.[A-Za-z]{2,})\b")
_PHONE = re.compile(r"(?<![\w+])(\+?)(\d(?:[ \-.()]{0,2}\d){9,14})(?![\w])")
_SECRET_KEY = re.compile(r"(?i)(token|secret|password|api_?key|authorization|cookie|card)")
REDACTED = "[REDACTED]"


def _phone(m: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", m.group(2))
    return f"{m.group(1)}***{digits[-4:]}"


def redact_text(text: str) -> str:
    """Mask emails (`a***@domain`), phone numbers (last 4 kept), bearer tokens, API keys and
    secret query parameters."""
    for pattern, repl in _SECRETS:
        text = pattern.sub(repl, text)
    text = _EMAIL.sub(lambda m: f"{m.group(1)}***@{m.group(2)}", text)
    return _PHONE.sub(_phone, text)


def redact_value(value: Any) -> Any:
    """Recursive redaction: values under secret-looking keys become `[REDACTED]`; strings are
    passed through `redact_text`."""
    if isinstance(value, dict):
        return {
            k: REDACTED if _SECRET_KEY.search(str(k)) else redact_value(v) for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact_value(v) for v in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


__all__ = ["REDACTED", "redact_text", "redact_value"]
