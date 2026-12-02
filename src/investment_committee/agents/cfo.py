"""CFO reviewer (owns Unit Economics, Financial Consistency)."""

from __future__ import annotations

from investment_committee.agents.base import ReviewerAgent
from investment_committee.schemas import AgentRole

__all__ = ["CFOAgent"]


class CFOAgent(ReviewerAgent):
    """Forensic CFO evaluating Unit Economics and Financial Consistency."""

    role = AgentRole.CFO
    prompt_name = "cfo"
