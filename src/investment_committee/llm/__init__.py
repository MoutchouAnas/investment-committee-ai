"""LLM client abstraction and provider adapters."""

from investment_committee.llm.base import LLMClient, LLMError, LLMRequest, LLMResponse
from investment_committee.llm.factory import create_llm_client
from investment_committee.llm.gemini import GeminiClient
from investment_committee.llm.json_utils import (
    JSONExtractionError,
    complete_structured,
    extract_json_object,
    parse_draft,
)
from investment_committee.llm.mock import MockLLMClient
from investment_committee.llm.openai_compat import OpenAICompatClient

__all__ = [
    "GeminiClient",
    "JSONExtractionError",
    "LLMClient",
    "LLMError",
    "LLMRequest",
    "LLMResponse",
    "MockLLMClient",
    "OpenAICompatClient",
    "complete_structured",
    "create_llm_client",
    "extract_json_object",
    "parse_draft",
]
