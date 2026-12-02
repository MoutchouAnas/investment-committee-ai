"""Target Customer reviewer (owns Value Proposition)."""

from __future__ import annotations

from investment_committee.agents.base import ReviewerAgent
from investment_committee.schemas import AgentRole

__all__ = ["TargetCustomerAgent"]


class TargetCustomerAgent(ReviewerAgent):
    """Pragmatic Target Customer evaluating Value Proposition, ROI, and adoption friction."""

    role = AgentRole.TARGET_CUSTOMER
    prompt_name = "target_customer"
