"""VC Partner reviewer (owns Market, Moat & GTM, Execution & Team)."""

from __future__ import annotations

from investment_committee.agents.base import ReviewerAgent
from investment_committee.schemas import AgentRole

__all__ = ["VCPartnerAgent"]


class VCPartnerAgent(ReviewerAgent):
    """Institutional VC Partner evaluating Market, Moat & GTM, and Execution & Team."""

    role = AgentRole.VC_PARTNER
    prompt_name = "vc_partner"
