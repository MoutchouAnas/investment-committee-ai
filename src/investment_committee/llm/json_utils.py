"""Robust JSON extraction from LLM output (code fences, trailing prose) + draft validation."""

from __future__ import annotations

import json
import re
from typing import Any, Final, TypeVar

from pydantic import ValidationError

from investment_committee.llm.base import LLMClient, LLMError, LLMRequest
from investment_committee.logging_utils import get_logger
from investment_committee.schemas import DraftModel, compact_json_schema

__all__ = [
    "JSONExtractionError",
    "complete_structured",
    "extract_json_object",
    "parse_draft",
]

TDraft = TypeVar("TDraft", bound=DraftModel)

_FENCE_STRIP_RE: Final = re.compile(
    r"^\s*```(?:json|JSON)?\s*\n?(.*?)\n?\s*```\s*$",
    re.DOTALL,
)
_TRAILING_COMMA_RE: Final = re.compile(r",\s*([}\]])")
_LOGGER: Final = get_logger("llm.json_utils")


class JSONExtractionError(LLMError):
    """Raised when no valid JSON object can be extracted or validated from LLM text."""


def _find_balanced_braces(text: str) -> str | None:
    """Extract the first balanced ``{ ... }`` substring while respecting JSON string literals."""
    start = text.find("{")
    while start != -1:
        depth = 0
        in_string = False
        escaped = False
        for idx in range(start, len(text)):
            ch = text[idx]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                continue
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start : idx + 1]
        start = text.find("{", start + 1)
    return None


def _try_loads_dict(candidate: str) -> dict[str, Any] | None:
    for attempt in (candidate, _TRAILING_COMMA_RE.sub(r"\1", candidate)):
        try:
            parsed = json.loads(attempt)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def extract_json_object(raw: str) -> dict[str, Any]:
    """Extract a JSON object ``dict`` from raw LLM output, stripping fences and prose."""
    if not raw or not raw.strip():
        raise JSONExtractionError("LLM returned an empty response instead of JSON.")

    stripped = raw.strip()
    fence_match = _FENCE_STRIP_RE.match(stripped)
    if fence_match:
        stripped = fence_match.group(1).strip()

    direct = _try_loads_dict(stripped)
    if direct is not None:
        return direct

    balanced = _find_balanced_braces(stripped)
    if balanced is not None:
        extracted = _try_loads_dict(balanced)
        if extracted is not None:
            return extracted

    raise JSONExtractionError("Could not locate a valid JSON object in LLM response.")


def parse_draft(raw: str, draft_cls: type[TDraft]) -> TDraft:
    """Extract JSON from ``raw`` and validate it into ``draft_cls``."""
    payload = extract_json_object(raw)
    try:
        return draft_cls.model_validate(payload)
    except ValidationError as exc:
        summary = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()[:5]
        )
        raise JSONExtractionError(
            f"JSON failed {draft_cls.__name__} validation: {summary}"
        ) from exc


def complete_structured(
    client: LLMClient,
    request: LLMRequest,
    draft_cls: type[TDraft],
    max_repairs: int = 1,
    *,
    warnings: list[str] | None = None,
) -> TDraft:
    """Complete ``request`` and validate into ``draft_cls``, retrying once with repair feedback."""
    response = client.complete(request)
    last_error: JSONExtractionError | None = None

    for attempt in range(max_repairs + 1):
        try:
            return parse_draft(response.content, draft_cls)
        except JSONExtractionError as exc:
            last_error = exc
            if attempt >= max_repairs:
                break
            _LOGGER.warning(
                "Malformed JSON for %s (attempt %d/%d): %s",
                draft_cls.__name__,
                attempt + 1,
                max_repairs + 1,
                exc,
            )
            if warnings is not None:
                warnings.append(f"Repaired malformed JSON output for {draft_cls.__name__}.")
            repair_prompt = (
                f"{request.user_prompt}\n\n"
                "---\n"
                "JSON REPAIR INSTRUCTION: Your previous output could not be parsed:\n"
                f"Error: {exc}\n"
                "Return ONLY a single valid JSON object conforming strictly to this JSON Schema "
                "(no markdown fences, no commentary):\n"
                f"{compact_json_schema(draft_cls)}"
            )
            repair_request = LLMRequest(
                system_prompt=request.system_prompt,
                user_prompt=repair_prompt,
                temperature=0.0,
                json_mode=request.json_mode,
                schema_name=request.schema_name or draft_cls.__name__,
                context=request.context,
            )
            response = client.complete(repair_request)

    raise last_error or JSONExtractionError(f"Failed to parse {draft_cls.__name__} JSON.")
