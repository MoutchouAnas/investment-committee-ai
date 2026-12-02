"""Scoring rubric constants: pillar weights, pillar owners, penalties and verdict thresholds.

These constants are the **single source of truth** consumed by ``scoring.py`` (deterministic
scorecard + verdict) and by the prompt builders (so agents see the same rubric they are
judged against). Changing a number here changes behaviour everywhere, and is covered by tests.

Scoring summary
---------------
* Pillar raw score = weighted mean of reviewer scores for that pillar, where the pillar
  *owner* agent has weight :data:`OWNER_WEIGHT` and the others :data:`NON_OWNER_WEIGHT`.
  If a debate round produced ``revised_score`` values / a ``consensus_score`` for the pillar,
  revised scores replace the original ones (see ``scoring.py``).
* Pillar score = ``max(0, raw - penalty)``, where penalties come from failed / warned
  deterministic financial checks attached to that pillar (capped per pillar).
* Overall = sum(pillar score x weight) / 100.
* Verdict (computed by code, never by an LLM):
    - ``NO_GO`` if overall < :data:`CONDITIONAL_GO_THRESHOLD`, or critical issues >=
      :data:`NO_GO_CRITICAL_COUNT`, or a manipulation attempt was detected (overall is then
      capped at :data:`MANIPULATION_SCORE_CAP`).
    - ``GO`` if overall >= :data:`GO_THRESHOLD` and zero critical issues.
    - ``CONDITIONAL_GO`` otherwise (55-74, or >= 75 with exactly one critical issue).

A *critical issue* is any of: a reviewer :class:`~investment_committee.schemas.Finding` with
severity ``critical``; a ``fail`` financial check with severity ``critical``; a risk whose
exposure >= :data:`CRITICAL_RISK_EXPOSURE`. Duplicates across agents are counted once per
(pillar, normalised title) by ``scoring.py``.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from investment_committee.schemas import (
    AgentRole,
    CheckStatus,
    Language,
    Pillar,
    Severity,
    Verdict,
)

__all__ = [
    "PILLAR_WEIGHTS",
    "PILLAR_OWNERS",
    "PILLAR_DESCRIPTIONS",
    "OWNER_WEIGHT",
    "NON_OWNER_WEIGHT",
    "GO_THRESHOLD",
    "CONDITIONAL_GO_THRESHOLD",
    "MAX_CRITICALS_FOR_CONDITIONAL",
    "NO_GO_CRITICAL_COUNT",
    "MANIPULATION_SCORE_CAP",
    "MANIPULATION_MIN_SEVERITY",
    "CRITICAL_RISK_EXPOSURE",
    "CHECK_PENALTIES",
    "SEVERITY_PENALTY_MULTIPLIER",
    "MAX_PENALTY_PER_PILLAR",
    "DIVERGENCE_THRESHOLD",
    "SCORE_ANCHORS",
    "VERDICT_LABELS",
    "owned_pillars",
    "pillar_weight_for",
    "rubric_markdown",
]

PILLAR_WEIGHTS: Final[Mapping[Pillar, int]] = MappingProxyType(
    {
        Pillar.MARKET: 20,
        Pillar.MOAT_GTM: 15,
        Pillar.UNIT_ECONOMICS: 20,
        Pillar.FINANCIAL_CONSISTENCY: 20,
        Pillar.VALUE_PROPOSITION: 15,
        Pillar.EXECUTION_TEAM: 10,
    }
)
"""Pillar weights in the overall /100 Investment Readiness score (sum = 100)."""

PILLAR_OWNERS: Final[Mapping[Pillar, AgentRole]] = MappingProxyType(
    {
        Pillar.MARKET: AgentRole.VC_PARTNER,
        Pillar.MOAT_GTM: AgentRole.VC_PARTNER,
        Pillar.UNIT_ECONOMICS: AgentRole.CFO,
        Pillar.FINANCIAL_CONSISTENCY: AgentRole.CFO,
        Pillar.VALUE_PROPOSITION: AgentRole.TARGET_CUSTOMER,
        Pillar.EXECUTION_TEAM: AgentRole.VC_PARTNER,
    }
)
"""Agent whose opinion counts double on each pillar."""

PILLAR_DESCRIPTIONS: Final[Mapping[Pillar, str]] = MappingProxyType(
    {
        Pillar.MARKET: (
            "Size, growth and accessibility of the market; credibility of TAM/SAM/SOM "
            "(bottom-up beats top-down); timing and tailwinds."
        ),
        Pillar.MOAT_GTM: (
            "Defensibility (network effects, data, switching costs, IP) and a credible, "
            "repeatable go-to-market motion with realistic channels and sales cycle."
        ),
        Pillar.UNIT_ECONOMICS: (
            "CAC, LTV, LTV/CAC, payback, gross margin, churn and ARPU: does each customer "
            "create value, and does it scale?"
        ),
        Pillar.FINANCIAL_CONSISTENCY: (
            "Internal coherence of the numbers: growth vs. hiring, burn vs. runway, "
            "projections vs. history, use of funds vs. milestones."
        ),
        Pillar.VALUE_PROPOSITION: (
            "Acuteness of the pain, clarity of the solution, willingness to pay, evidence "
            "of demand (pilots, LOIs, retention) from the buyer's perspective."
        ),
        Pillar.EXECUTION_TEAM: (
            "Founder-market fit, relevant track record, key hires, realistic roadmap and "
            "ability to execute the plan with the money raised."
        ),
    }
)
"""One-line definition of each pillar, injected into agent prompts."""

OWNER_WEIGHT: Final = 2
NON_OWNER_WEIGHT: Final = 1

GO_THRESHOLD: Final = 75.0
CONDITIONAL_GO_THRESHOLD: Final = 55.0
MAX_CRITICALS_FOR_CONDITIONAL: Final = 1
NO_GO_CRITICAL_COUNT: Final = 2

MANIPULATION_SCORE_CAP: Final = 40.0
"""Overall score ceiling when a manipulation attempt is detected in the document."""

MANIPULATION_MIN_SEVERITY: Final = Severity.HIGH
"""Injection findings at or above this severity count as a manipulation attempt."""

CRITICAL_RISK_EXPOSURE: Final = 20
"""Risks with severity x probability >= this value count as critical issues."""

CHECK_PENALTIES: Final[Mapping[CheckStatus, float]] = MappingProxyType(
    {
        CheckStatus.PASS: 0.0,
        CheckStatus.WARN: 4.0,
        CheckStatus.FAIL: 10.0,
        CheckStatus.NOT_APPLICABLE: 0.0,
    }
)
"""Base pillar penalty (points) per financial check status."""

SEVERITY_PENALTY_MULTIPLIER: Final[Mapping[Severity, float]] = MappingProxyType(
    {
        Severity.LOW: 0.5,
        Severity.MEDIUM: 1.0,
        Severity.HIGH: 1.5,
        Severity.CRITICAL: 2.0,
    }
)
"""Penalty = CHECK_PENALTIES[status] x SEVERITY_PENALTY_MULTIPLIER[check.severity]."""

MAX_PENALTY_PER_PILLAR: Final = 30.0

DIVERGENCE_THRESHOLD: Final = 20.0
"""Reviewer score spread (max - min) on a pillar that triggers a cross-examination round."""

SCORE_ANCHORS: Final[tuple[tuple[int, int, str], ...]] = (
    (90, 100, "Exceptional: top-decile evidence, nothing material missing."),
    (75, 89, "Strong: convincing evidence, minor gaps that diligence can close."),
    (55, 74, "Mixed: plausible but under-evidenced or with material open questions."),
    (35, 54, "Weak: significant flaws or largely unsupported claims."),
    (0, 34, "Failing: contradicted by the document's own numbers or absent."),
)
"""Shared 0-100 calibration anchors used by every agent for every pillar."""

VERDICT_LABELS: Final[Mapping[Verdict, Mapping[Language, str]]] = MappingProxyType(
    {
        Verdict.GO: {Language.EN: "GO", Language.FR: "GO"},
        Verdict.CONDITIONAL_GO: {Language.EN: "CONDITIONAL GO", Language.FR: "GO SOUS CONDITIONS"},
        Verdict.NO_GO: {Language.EN: "NO GO", Language.FR: "NO GO"},
    }
)


def _check_weights() -> None:
    if set(PILLAR_WEIGHTS) != set(Pillar) or sum(PILLAR_WEIGHTS.values()) != 100:
        raise RuntimeError("PILLAR_WEIGHTS must cover every Pillar and sum to 100")
    if set(PILLAR_OWNERS) != set(Pillar):
        raise RuntimeError("PILLAR_OWNERS must cover every Pillar")


_check_weights()


def owned_pillars(agent: AgentRole) -> tuple[Pillar, ...]:
    """Pillars owned by ``agent`` (empty for the IC Chair)."""
    return tuple(p for p in Pillar if PILLAR_OWNERS[p] is agent)


def pillar_weight_for(pillar: Pillar, agent: AgentRole) -> int:
    """Weight of ``agent``'s score in ``pillar``'s weighted mean."""
    return OWNER_WEIGHT if PILLAR_OWNERS[pillar] is agent else NON_OWNER_WEIGHT


def rubric_markdown(language: Language = Language.EN) -> str:
    """Render the rubric as compact Markdown for inclusion in system prompts."""
    lines = ["| Pillar (id) | Weight | Owner | What is assessed |", "|---|---|---|---|"]
    for pillar in Pillar:
        lines.append(
            f"| {pillar.label_for(language)} (`{pillar.value}`) | {PILLAR_WEIGHTS[pillar]} "
            f"| {PILLAR_OWNERS[pillar].label} | {PILLAR_DESCRIPTIONS[pillar]} |"
        )
    lines.append("")
    lines.append("Score anchors (0-100):")
    lines.extend(f"- {low}-{high}: {text}" for low, high, text in SCORE_ANCHORS)
    return "\n".join(lines)
