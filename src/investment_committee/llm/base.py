"""``LLMClient`` protocol, ``LLMRequest`` / ``LLMResponse`` value objects and ``LLMError``."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from investment_committee.security.redaction import redact_secrets

__all__ = [
    "LLMClient",
    "LLMError",
    "LLMRequest",
    "LLMResponse",
]


class LLMError(RuntimeError):
    """Raised on provider HTTP failures, timeouts or irreparable JSON output.

    Every error message is automatically passed through :func:`redact_secrets` so API keys,
    bearer tokens and local paths can never leak into stack traces or CLI stderr.
    """

    def __init__(self, message: str) -> None:
        super().__init__(redact_secrets(message))


@dataclass(frozen=True, slots=True)
class LLMRequest:
    """Provider-agnostic completion request.

    ``context`` carries structured domain objects (:class:`PitchDocument`, :class:`FinancialFacts`,
    agent role, pillar, debate turns...) consumed only by :class:`MockLLMClient`; HTTP providers
    ignore ``context`` and transmit ``system_prompt`` + ``user_prompt`` only.
    """

    system_prompt: str
    user_prompt: str
    temperature: float = 0.2
    json_mode: bool = True
    schema_name: str = ""
    context: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class LLMResponse:
    """Provider-agnostic completion response."""

    content: str
    model: str
    provider: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


@runtime_checkable
class LLMClient(Protocol):
    """Synchronous LLM completion interface shared by mock and real HTTP adapters."""

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Execute ``request`` and return the model completion."""
        ...
