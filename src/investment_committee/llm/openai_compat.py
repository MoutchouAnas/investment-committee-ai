"""OpenAI-compatible chat completions client (Groq, OpenRouter, OpenAI, Ollama) via httpx."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Final

import httpx

from investment_committee.llm.base import LLMError, LLMRequest, LLMResponse
from investment_committee.logging_utils import get_logger
from investment_committee.security.redaction import redact_secrets

__all__ = ["OpenAICompatClient"]

_RETRYABLE_STATUS: Final = frozenset({429, 500, 502, 503, 504})
_MAX_RETRY_SLEEP_S: Final = 15.0
_LOGGER: Final = get_logger("llm.openai_compat")


def _compute_backoff(attempt: int, retry_after_header: str | None) -> float:
    if retry_after_header:
        try:
            parsed = float(retry_after_header.strip())
            if parsed > 0:
                return min(parsed, _MAX_RETRY_SLEEP_S)
        except ValueError:
            pass
    return float(min(0.75 * (2**attempt), _MAX_RETRY_SLEEP_S))


class OpenAICompatClient:
    """Synchronous client for ``POST {base_url}/chat/completions`` endpoints."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        provider: str = "openai_compat",
        api_key: str | None = None,
        timeout_s: float = 60.0,
        max_retries: int = 2,
        http_client: httpx.Client | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._provider = provider
        self._api_key = api_key
        self._timeout_s = timeout_s
        self._max_retries = max_retries
        self._external_client = http_client
        self._sleep = sleep_fn

    def __repr__(self) -> str:
        key_state = "set" if self._api_key else "unset"
        return (
            f"OpenAICompatClient(provider={self._provider!r}, "
            f"model={self._model!r}, api_key={key_state!r})"
        )

    def _scrub(self, text: str) -> str:
        cleaned = text.replace(self._api_key, "[REDACTED_KEY]") if self._api_key else text
        return redact_secrets(cleaned)

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _build_payload(self, request: LLMRequest, *, use_response_format: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            "temperature": request.temperature,
        }
        if use_response_format and request.json_mode:
            payload["response_format"] = {"type": "json_object"}
        return payload

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Send chat completion request with HTTP 400 ``response_format`` fallback and retries."""
        endpoint = f"{self._base_url}/chat/completions"
        use_response_format = request.json_mode
        retried_without_format = False

        owns_client = self._external_client is None
        client = self._external_client or httpx.Client(timeout=self._timeout_s)

        try:
            attempt = 0
            while True:
                payload = self._build_payload(request, use_response_format=use_response_format)
                try:
                    resp = client.post(endpoint, headers=self._headers(), json=payload)
                except httpx.TransportError as exc:
                    safe_exc = self._scrub(str(exc))
                    if attempt < self._max_retries:
                        delay = _compute_backoff(attempt, None)
                        _LOGGER.warning(
                            "Transport error calling %s (retry %d/%d): %s",
                            self._provider,
                            attempt + 1,
                            self._max_retries,
                            safe_exc,
                        )
                        self._sleep(delay)
                        attempt += 1
                        continue
                    raise LLMError(
                        f"Network error contacting provider '{self._provider}': {safe_exc}"
                    ) from None

                # Fallback for endpoints that reject response_format={"type": "json_object"}.
                if resp.status_code == 400 and use_response_format and not retried_without_format:
                    use_response_format = False
                    retried_without_format = True
                    _LOGGER.info(
                        "Provider '%s' rejected response_format (HTTP 400); retrying without it.",
                        self._provider,
                    )
                    continue

                if resp.status_code in _RETRYABLE_STATUS and attempt < self._max_retries:
                    delay = _compute_backoff(attempt, resp.headers.get("Retry-After"))
                    _LOGGER.warning(
                        "HTTP %d from %s (retry %d/%d in %.2fs)",
                        resp.status_code,
                        self._provider,
                        attempt + 1,
                        self._max_retries,
                        delay,
                    )
                    self._sleep(delay)
                    attempt += 1
                    continue

                if resp.status_code >= 400:
                    snippet = self._scrub(resp.text[:300])
                    raise LLMError(
                        f"Provider '{self._provider}' returned HTTP {resp.status_code}: {snippet}"
                    )

                try:
                    body = resp.json()
                except ValueError as exc:
                    raise LLMError(
                        f"Provider '{self._provider}' returned non-JSON HTTP body."
                    ) from exc

                choices = body.get("choices") if isinstance(body, dict) else None
                if not isinstance(choices, list) or not choices:
                    raise LLMError(f"Provider '{self._provider}' returned empty choices.")

                first = choices[0]
                msg = first.get("message") if isinstance(first, dict) else None
                content = msg.get("content") if isinstance(msg, dict) else None
                if isinstance(content, list):
                    content = "".join(
                        part.get("text", "")
                        for part in content
                        if isinstance(part, dict) and isinstance(part.get("text"), str)
                    )
                if not isinstance(content, str) or not content.strip():
                    raise LLMError(f"Provider '{self._provider}' returned empty message content.")

                usage = body.get("usage") if isinstance(body, dict) else None
                prompt_toks = (
                    int(usage["prompt_tokens"])
                    if isinstance(usage, dict) and isinstance(usage.get("prompt_tokens"), int)
                    else None
                )
                comp_toks = (
                    int(usage["completion_tokens"])
                    if isinstance(usage, dict) and isinstance(usage.get("completion_tokens"), int)
                    else None
                )
                model_used = (
                    str(body["model"])
                    if isinstance(body, dict) and isinstance(body.get("model"), str)
                    else self._model
                )
                return LLMResponse(
                    content=content,
                    model=model_used,
                    provider=self._provider,
                    prompt_tokens=prompt_toks,
                    completion_tokens=comp_toks,
                )
        finally:
            if owns_client:
                client.close()
