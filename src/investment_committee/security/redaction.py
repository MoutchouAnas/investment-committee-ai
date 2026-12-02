"""Redaction of secrets, tokens, emails and local paths from logs and error messages."""

from __future__ import annotations

import logging
import re
from typing import Final

__all__ = [
    "RedactingFilter",
    "RedactingFormatter",
    "redact_secrets",
]

# API keys & provider tokens (never include literal real/fake keys in source comments).
_API_KEY_PATTERNS: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    # OpenRouter / OpenAI / Anthropic-like sk- keys (incl. sk-svcacct-)
    (
        re.compile(r"\bsk-(?:or-v1-|proj-|svcacct-|ant-)?[A-Za-z0-9_-]{12,}\b"),
        "[REDACTED_KEY]",
    ),
    # Groq keys
    (re.compile(r"\bgsk_[A-Za-z0-9_-]{12,}\b"), "[REDACTED_KEY]"),
    # Google / Gemini keys
    (re.compile(r"\bAIza[0-9A-Za-z_-]{16,}\b"), "[REDACTED_KEY]"),
    # GitHub / HuggingFace / AWS / Slack tokens
    (
        re.compile(
            r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
            r"hf_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{16,})\b"
        ),
        "[REDACTED_TOKEN]",
    ),
    # URL userinfo credentials (https://user:secret@host/...)
    (
        re.compile(r"(https?://[^/\s:@\"'<>]+:)[^@\s/\"'<>]+(@)"),
        r"\1[REDACTED_KEY]\2",
    ),
    # Authorization Bearer / Basic / Token / Api-Key headers (plain or JSON-quoted)
    (
        re.compile(r"(?i)(\b(?:Bearer|Basic|Token|Api-?Key)\s+)[A-Za-z0-9._\-+/=:~]{6,}"),
        r"\1[REDACTED_TOKEN]",
    ),
    # URL query string ?key=... or &api_key=...
    (
        re.compile(r"(?i)([?&](?:api[_-]?key|key|access[_-]?token|token)=)[^&\s\"'<>]+"),
        r"\1[REDACTED_KEY]",
    ),
    # Header or JSON/env key-value assignments: "x-goog-api-key": "...", Authorization: ..., etc.
    (
        re.compile(
            r"(?i)([\"']?\b(?:x-goog-api-key|openai-api-key|authorization|api[_-]?key|"
            r"secret[_-]?key|access[_-]?token|auth[_-]?token)\b[\"']?\s*[:=]\s*[\"']?)"
            r"(?!\[REDACTED_)(?:(?:Bearer|Basic|Token|Api-?Key)\s+)?[A-Za-z0-9._\-+/=:~]{6,}([\"']?)"
        ),
        r"\1[REDACTED_KEY]\2",
    ),
    (
        re.compile(r"([\"']?\bkey\b[\"']?\s*[:=]\s*[\"']?)[A-Za-z0-9._\-+/=:~]{10,}([\"']?)"),
        r"\1[REDACTED_KEY]\2",
    ),
    # Email addresses (PII)
    (
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
    # Unix home directories (/home/<user>/... or /Users/<user>/...)
    (
        re.compile(r"(?<![A-Za-z0-9_])/(?:home|Users)/[A-Za-z0-9._-]+(?:/[^\s\"'<>:,;)\]]*)?"),
        "[REDACTED_PATH]",
    ),
    # Windows user directories (C:\Users\<user>\...)
    (
        re.compile(r"\b[A-Za-z]:\\Users\\[A-Za-z0-9._-]+(?:\\[^\s\"'<>:,;)\]]*)?"),
        "[REDACTED_PATH]",
    ),
)


def redact_secrets(text: str) -> str:
    """Scrub API keys, bearer tokens, email addresses and local user paths from ``text``."""
    if not text:
        return text
    redacted = text
    for pattern, replacement in _API_KEY_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


class RedactingFilter(logging.Filter):
    """Logging filter that scrubs secrets, emails and local paths from every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
        except Exception:  # pragma: no cover - defensive fallback for malformed format args
            rendered = str(record.msg)
        record.msg = redact_secrets(rendered)
        record.args = ()
        if record.exc_text:
            record.exc_text = redact_secrets(record.exc_text)
        return True


class RedactingFormatter(logging.Formatter):
    """Logging formatter that guarantees formatted output (including tracebacks) is redacted."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_secrets(super().format(record))
