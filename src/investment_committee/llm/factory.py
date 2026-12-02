"""Build the right ``LLMClient`` from :class:`~investment_committee.config.Settings`."""

from __future__ import annotations

from typing import TypedDict

from investment_committee.config import LLMProvider, Settings
from investment_committee.llm.base import LLMClient
from investment_committee.llm.gemini import GeminiClient
from investment_committee.llm.mock import MockLLMClient
from investment_committee.llm.openai_compat import OpenAICompatClient

__all__ = ["create_llm_client"]


class _GeminiAuth(TypedDict):
    api_key: str


class _OpenAIAuth(TypedDict):
    api_key: str | None


def create_llm_client(settings: Settings) -> LLMClient:
    """Validate ``settings`` and instantiate the configured :class:`LLMClient`."""
    settings.validate_ready()
    provider = settings.resolved_provider()
    model = settings.resolved_model()

    if provider is LLMProvider.MOCK:
        return MockLLMClient(model=model)

    base_url = settings.resolved_base_url() or ""
    resolved_key = settings.api_key()

    if provider is LLMProvider.GEMINI:
        gemini_auth: _GeminiAuth = {"api_key": resolved_key or ""}
        return GeminiClient(
            base_url=base_url,
            model=model,
            timeout_s=settings.llm_timeout_s,
            max_retries=settings.llm_max_retries,
            **gemini_auth,
        )

    openai_auth: _OpenAIAuth = {"api_key": resolved_key}
    return OpenAICompatClient(
        base_url=base_url,
        model=model,
        provider=provider.value,
        timeout_s=settings.llm_timeout_s,
        max_retries=settings.llm_max_retries,
        **openai_auth,
    )
