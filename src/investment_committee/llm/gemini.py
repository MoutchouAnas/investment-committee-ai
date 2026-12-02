"""Google Gemini REST client (``generateContent``) via httpx using ``x-goog-api-key`` header."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Final

import httpx

from investment_committee.llm.base import LLMError, LLMRequest, LLMResponse
from investment_committee.logging_utils import get_logger
from investment_committee.security.redaction import redact_secrets

__all__ = ["GeminiClient"]

_RETRYABLE_STATUS: Final = frozenset({429, 500, 502, 503, 504})
_MAX_RETRY_SLEEP_S: Final = 15.0
_LOGGER: Final = get_logger("llm.gemini")


def _compute_backoff(attempt: int, retry_after_header: str | None) -> float:
    if retry_after_header:
        try:
            parsed = float(retry_after_header.strip())
            if parsed > 0:
                return min(parsed, _MAX_RETRY_SLEEP_S)
        except ValueError:
            pass
    return float(min(0.75 * (2**attempt), _MAX_RETRY_SLEEP_S))


class GeminiClient:
    """Synchronous Google Gemini REST client (API key transmitted exclusively via header)."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str,
        timeout_s: float = 60.0,
        max_retries: int = 2,
        http_client: httpx.Client | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key:
            raise LLMError("GeminiClient requires a non-empty API key.")
        self._base_url = base_url.rstrip("/")
        self._model = model.removeprefix("models/")
        self._api_key = api_key
        self._timeout_s = timeout_s
        self._max_retries = max_retries
        self._external_client = http_client
        self._sleep = sleep_fn

    def __repr__(self) -> str:
        return f"GeminiClient(model={self._model!r}, api_key='set')"

    def _scrub(self, text: str) -> str:
        cleaned = text.replace(self._api_key, "[REDACTED_KEY]") if self._api_key else text
        return redact_secrets(cleaned)

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "x-goog-api-key": self._api_key,
        }

    def _build_payload(self, request: LLMRequest) -> dict[str, Any]:
        gen_config: dict[str, Any] = {"temperature": request.temperature}
        if request.json_mode:
            gen_config["responseMimeType"] = "application/json"

        payload: dict[str, Any] = {
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": request.user_prompt}],
                }
            ],
            "generationConfig": gen_config,
        }
        if request.system_prompt:
            payload["systemInstruction"] = {
                "parts": [{"text": request.system_prompt}],
            }
        return payload

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Invoke ``POST {base_url}/models/{model}:generateContent`` with retries and redaction."""
        endpoint = f"{self._base_url}/models/{self._model}:generateContent"
        payload = self._build_payload(request)

        owns_client = self._external_client is None
        client = self._external_client or httpx.Client(timeout=self._timeout_s)

        try:
            for attempt in range(self._max_retries + 1):
                try:
                    resp = client.post(endpoint, headers=self._headers(), json=payload)
                except httpx.TransportError as exc:
                    safe_exc = self._scrub(str(exc))
                    if attempt < self._max_retries:
                        delay = _compute_backoff(attempt, None)
                        _LOGGER.warning(
                            "Gemini transport error (retry %d/%d): %s",
                            attempt + 1,
                            self._max_retries,
                            safe_exc,
                        )
                        self._sleep(delay)
                        continue
                    raise LLMError(f"Network error contacting Gemini API: {safe_exc}") from None

                if resp.status_code in _RETRYABLE_STATUS and attempt < self._max_retries:
                    delay = _compute_backoff(attempt, resp.headers.get("Retry-After"))
                    _LOGGER.warning(
                        "Gemini HTTP %d (retry %d/%d in %.2fs)",
                        resp.status_code,
                        attempt + 1,
                        self._max_retries,
                        delay,
                    )
                    self._sleep(delay)
                    continue

                if resp.status_code >= 400:
                    snippet = self._scrub(resp.text[:300])
                    raise LLMError(f"Gemini API returned HTTP {resp.status_code}: {snippet}")

                try:
                    body = resp.json()
                except ValueError as exc:
                    raise LLMError("Gemini API returned non-JSON HTTP body.") from exc

                candidates = body.get("candidates") if isinstance(body, dict) else None
                if not isinstance(candidates, list) or not candidates:
                    raise LLMError("Gemini API returned no candidates.")

                first = candidates[0]
                content_obj = first.get("content") if isinstance(first, dict) else None
                parts = content_obj.get("parts") if isinstance(content_obj, dict) else None
                if not isinstance(parts, list) or not parts:
                    raise LLMError("Gemini API candidate contained no content parts.")

                text_chunks = [
                    p["text"]
                    for p in parts
                    if isinstance(p, dict) and isinstance(p.get("text"), str)
                ]
                joined = "".join(text_chunks).strip()
                if not joined:
                    raise LLMError("Gemini API returned empty text content.")

                usage = body.get("usageMetadata") if isinstance(body, dict) else None
                prompt_toks = (
                    int(usage["promptTokenCount"])
                    if isinstance(usage, dict) and isinstance(usage.get("promptTokenCount"), int)
                    else None
                )
                comp_toks = (
                    int(usage["candidatesTokenCount"])
                    if isinstance(usage, dict)
                    and isinstance(usage.get("candidatesTokenCount"), int)
                    else None
                )
                return LLMResponse(
                    content=joined,
                    model=self._model,
                    provider="gemini",
                    prompt_tokens=prompt_toks,
                    completion_tokens=comp_toks,
                )

            raise LLMError("Gemini API request exhausted retries.")
        finally:
            if owns_client:
                client.close()
