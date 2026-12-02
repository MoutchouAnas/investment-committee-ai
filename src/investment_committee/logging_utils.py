"""Logging helpers: redacted formatters (secrets, paths) and quiet defaults."""

from __future__ import annotations

import logging
import sys
from typing import Final, TextIO

from investment_committee.security.redaction import RedactingFilter, RedactingFormatter

__all__ = ["LOGGER_NAME", "configure_logging", "get_logger"]

LOGGER_NAME: Final = "investment_committee"
_DEFAULT_FORMAT: Final = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


def configure_logging(
    level: int | str = logging.WARNING,
    stream: TextIO | None = None,
) -> logging.Logger:
    """Configure package-wide logging with secret/path redaction attached."""
    resolved_level = (
        getattr(logging, level.upper(), logging.WARNING) if isinstance(level, str) else level
    )
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(resolved_level)
    logger.propagate = False

    # Replace existing handlers cleanly so repeated CLI invocations never duplicate lines.
    logger.handlers.clear()

    handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    handler.setLevel(resolved_level)
    handler.addFilter(RedactingFilter())
    handler.setFormatter(RedactingFormatter(_DEFAULT_FORMAT, datefmt="%H:%M:%S"))

    logger.addFilter(RedactingFilter())
    logger.addHandler(handler)
    return logger


def get_logger(name: str = LOGGER_NAME) -> logging.Logger:
    """Return a child logger under ``investment_committee`` with a redacting filter."""
    full_name = name if name.startswith(LOGGER_NAME) else f"{LOGGER_NAME}.{name}"
    child = logging.getLogger(full_name)
    if not any(isinstance(f, RedactingFilter) for f in child.filters):
        child.addFilter(RedactingFilter())
    return child
