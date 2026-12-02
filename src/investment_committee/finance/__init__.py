"""Deterministic financial fact-check layer (no LLM)."""

from investment_committee.finance.checks import (
    format_financial_facts_markdown,
    run_financial_checks,
)
from investment_committee.finance.extractor import (
    PnLSnapshot,
    detect_dominant_currency,
    extract_metrics,
    extract_pnl_snapshot,
    parse_numeric_token,
)

__all__ = [
    "PnLSnapshot",
    "detect_dominant_currency",
    "extract_metrics",
    "extract_pnl_snapshot",
    "format_financial_facts_markdown",
    "parse_numeric_token",
    "run_financial_checks",
]
