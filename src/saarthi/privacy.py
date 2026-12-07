import logging
import re
from typing import Any

REDACTED = "[REDACTED]"

DEFAULT_SENSITIVE_FIELDS: frozenset[str] = frozenset(
    {
        "patient_id",
        "mrn",
        "ssn",
        "dob",
        "email",
        "phone",
        "full_name",
        "first_name",
        "last_name",
        "address",
        "token",
        "secret",
        "password",
        "api_key",
        "authorization",
    }
)

TEXT_REDACTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b"),
    re.compile(r"(?:sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})"),
    re.compile(r"-----BEGIN [A-Z0-9 ]+PRIVATE KEY-----"),
    re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"),
)


def mask_text(value: str) -> str:
    """Redact emails, SSNs, phone numbers, JWTs, and API tokens from free-form text."""
    masked = value
    for pattern in TEXT_REDACTION_PATTERNS:
        masked = pattern.sub(REDACTED, masked)
    return masked


def mask_value(value: Any, sensitive_fields: set[str] | frozenset[str]) -> Any:
    """Recursively mask sensitive dictionary keys and regex patterns in arbitrary structures."""
    if isinstance(value, str):
        return mask_text(value)
    if isinstance(value, dict):
        return mask_dict(value, sensitive_fields)
    if isinstance(value, list):
        return [mask_value(item, sensitive_fields) for item in value]
    if isinstance(value, tuple):
        return tuple(mask_value(item, sensitive_fields) for item in value)
    return value


def mask_dict(
    data: dict[str, Any],
    sensitive_fields: set[str] | frozenset[str] = DEFAULT_SENSITIVE_FIELDS,
) -> dict[str, Any]:
    """Return a deep copy of `data` with sensitive keys and free-text PII masked."""
    normalized = {field.lower() for field in sensitive_fields}
    sanitized: dict[str, Any] = {}
    for key, val in data.items():
        if key.lower() in normalized:
            sanitized[key] = REDACTED
        else:
            sanitized[key] = mask_value(val, normalized)
    return sanitized


class PIIMaskingFilter(logging.Filter):
    """Logging filter that masks PII/secrets in log messages and structured arguments."""

    def __init__(
        self,
        sensitive_fields: set[str] | frozenset[str] = DEFAULT_SENSITIVE_FIELDS,
    ) -> None:
        super().__init__()
        self.sensitive_fields = {f.lower() for f in sensitive_fields}

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = mask_text(record.msg)
        elif isinstance(record.msg, dict):
            record.msg = mask_dict(record.msg, self.sensitive_fields)

        if isinstance(record.args, tuple):
            record.args = tuple(mask_value(arg, self.sensitive_fields) for arg in record.args)
        elif isinstance(record.args, dict):
            record.args = mask_dict(record.args, self.sensitive_fields)
        return True


def install_pii_masking(
    logger: logging.Logger | None = None,
    sensitive_fields: set[str] | frozenset[str] = DEFAULT_SENSITIVE_FIELDS,
) -> None:
    """Attach PIIMaskingFilter to the root or target logger handlers."""
    target = logger or logging.getLogger()
    pii_filter = PIIMaskingFilter(sensitive_fields=sensitive_fields)
    target.addFilter(pii_filter)
    for handler in target.handlers:
        handler.addFilter(pii_filter)
