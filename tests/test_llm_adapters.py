"""Unit tests for JSON extraction/repair, OpenAICompatClient, GeminiClient, and factory."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import Field, SecretStr

from investment_committee.config import ConfigError, LLMProvider, Settings
from investment_committee.llm import (
    GeminiClient,
    JSONExtractionError,
    LLMError,
    LLMRequest,
    LLMResponse,
    MockLLMClient,
    OpenAICompatClient,
    complete_structured,
    create_llm_client,
    extract_json_object,
    parse_draft,
)
from investment_committee.schemas import DraftModel, RoundResolutionDraft


class _StrictStepDraft(DraftModel):
    step: int = Field(ge=1, le=5)


class _SequencedClient:
    def __init__(self, outputs: list[str]) -> None:
        self._outputs = list(outputs)
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        content = self._outputs.pop(0)
        return LLMResponse(content=content, model="seq", provider="test")


class TestJSONExtractionAndRepair:
    def test_extract_json_object_fences_prose_and_trailing_comma(self) -> None:
        fenced = '```json\n{"resolution": "Clear math win", "consensus_score": 62,}\n```'
        assert extract_json_object(fenced) == {
            "resolution": "Clear math win",
            "consensus_score": 62,
        }

        prose = (
            "Here is my committee synthesis (note {unbalanced brace in prose):\n"
            '{"resolution": "Quoted {braces} and \\"quotes\\" work", "consensus_score": 71}\n'
            "Hope this helps!"
        )
        extracted = extract_json_object(prose)
        assert extracted["resolution"] == 'Quoted {braces} and "quotes" work'

        with pytest.raises(JSONExtractionError, match="empty"):
            extract_json_object("   ")

        with pytest.raises(JSONExtractionError, match="Could not locate"):
            extract_json_object("No JSON object anywhere [1, 2, 3]")

    def test_complete_structured_repairs_malformed_and_validation_error(self) -> None:
        seq = _SequencedClient(
            ["not valid json at all", '{"resolution": "Fixed", "consensus_score": 55}']
        )
        warnings: list[str] = []
        req = LLMRequest(system_prompt="sys", user_prompt="usr", schema_name="RoundResolutionDraft")
        draft = complete_structured(
            seq, req, RoundResolutionDraft, max_repairs=1, warnings=warnings
        )
        assert draft.resolution == "Fixed"
        assert draft.consensus_score == 55.0
        assert len(seq.requests) == 2
        assert seq.requests[1].temperature == 0.0
        assert "JSON REPAIR INSTRUCTION" in seq.requests[1].user_prompt
        assert len(warnings) == 1

        seq_val = _SequencedClient(['{"step": 99}', '{"step": 3}'])
        step_draft = complete_structured(seq_val, req, _StrictStepDraft, max_repairs=1)
        assert step_draft.step == 3

        with pytest.raises(JSONExtractionError, match="validation"):
            parse_draft('{"step": 99}', _StrictStepDraft)

        seq_fail = _SequencedClient(["broken 1", "broken 2"])
        with pytest.raises(JSONExtractionError):
            complete_structured(seq_fail, req, RoundResolutionDraft, max_repairs=1)


class TestOpenAICompatClient:
    def test_bearer_header_400_response_format_fallback_and_429_retry(self) -> None:
        tok = "sk-proj-" + ("K" * 28)
        calls: list[httpx.Request] = []
        sleeps: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            body = json.loads(request.content.decode("utf-8"))
            if len(calls) == 1:
                assert request.headers["Authorization"] == f"Bearer {tok}"
                assert body.get("response_format") == {"type": "json_object"}
                return httpx.Response(400, json={"error": "response_format unsupported"})
            if len(calls) == 2:
                assert "response_format" not in body
                return httpx.Response(429, headers={"Retry-After": "0"}, text="rate limited")
            assert "response_format" not in body
            return httpx.Response(
                200,
                json={
                    "model": "llama-3.3-70b",
                    "choices": [{"message": {"content": [{"text": '{"ok": true}'}]}}],
                    "usage": {"prompt_tokens": 42, "completion_tokens": 11},
                },
            )

        http_client = httpx.Client(transport=httpx.MockTransport(handler))
        client = OpenAICompatClient(
            base_url="https://api.groq.example.com/openai/v1/",
            model="llama-3.3-70b",
            provider="groq",
            api_key=tok,  # audit:allow-test-fixture
            max_retries=2,
            http_client=http_client,
            sleep_fn=sleeps.append,
        )
        resp = client.complete(LLMRequest(system_prompt="sys", user_prompt="user", json_mode=True))
        assert resp.content == '{"ok": true}'
        assert resp.prompt_tokens == 42 and resp.completion_tokens == 11
        assert len(calls) == 3
        assert len(sleeps) == 1

    def test_error_messages_never_expose_api_keys(self) -> None:
        leaked_key = "sk-proj-" + ("S" * 28)

        def fail_401(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, text=f"Invalid key {leaked_key} for /chat/completions")

        client = OpenAICompatClient(
            base_url="https://api.example.com/v1",
            model="gpt-test",
            api_key=leaked_key,  # audit:allow-test-fixture
            max_retries=0,
            http_client=httpx.Client(transport=httpx.MockTransport(fail_401)),
            sleep_fn=lambda _: None,
        )
        with pytest.raises(LLMError) as exc_info:
            client.complete(LLMRequest(system_prompt="s", user_prompt="u"))
        assert leaked_key not in str(exc_info.value)
        assert "[REDACTED_KEY]" in str(exc_info.value)

        attempts = 0

        def fail_transport(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            raise httpx.ConnectError(f"Connection failed with Bearer {leaked_key}")

        client_net = OpenAICompatClient(
            base_url="https://api.example.com/v1",
            model="gpt-test",
            api_key=leaked_key,  # audit:allow-test-fixture
            max_retries=1,
            http_client=httpx.Client(transport=httpx.MockTransport(fail_transport)),
            sleep_fn=lambda _: None,
        )
        with pytest.raises(LLMError) as net_exc:
            client_net.complete(LLMRequest(system_prompt="s", user_prompt="u"))
        assert attempts == 2
        assert leaked_key not in str(net_exc.value)

    @pytest.mark.parametrize(
        "bad_payload",
        [
            "not-json",
            {"choices": []},
            {"choices": [{"message": {"content": "   "}}]},
        ],
    )
    def test_malformed_provider_bodies_raise_llm_error(self, bad_payload: Any) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if isinstance(bad_payload, str):
                return httpx.Response(200, content=bad_payload.encode("utf-8"))
            return httpx.Response(200, json=bad_payload)

        client = OpenAICompatClient(
            base_url="http://localhost:11434/v1",
            model="llama3.1",
            max_retries=0,
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        )
        with pytest.raises(LLMError):
            client.complete(LLMRequest(system_prompt="s", user_prompt="u"))


class TestGeminiClientAndFactory:
    def test_gemini_sends_header_never_query_param_and_formats_payload(self) -> None:
        gem_key = "AIza" + ("G" * 35)
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            assert request.headers["x-goog-api-key"] == gem_key
            assert gem_key not in str(request.url)
            assert request.url.query == b""
            body = json.loads(request.content.decode("utf-8"))
            assert body["systemInstruction"] == {"parts": [{"text": "System rule"}]}
            assert body["generationConfig"]["responseMimeType"] == "application/json"
            if len(captured) == 1:
                return httpx.Response(503, headers={"Retry-After": "0.01"}, text="busy")
            return httpx.Response(
                200,
                json={
                    "candidates": [{"content": {"parts": [{"text": '{"ok": 1}'}]}}],
                    "usageMetadata": {"promptTokenCount": 30, "candidatesTokenCount": 8},
                },
            )

        client = GeminiClient(
            base_url="https://generativelanguage.googleapis.com/v1beta/",
            model="models/gemini-2.5-flash",
            api_key=gem_key,  # audit:allow-test-fixture
            max_retries=1,
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
            sleep_fn=lambda _: None,
        )
        resp = client.complete(LLMRequest(system_prompt="System rule", user_prompt="Hello"))
        assert resp.content == '{"ok": 1}'
        assert resp.model == "gemini-2.5-flash"
        assert resp.provider == "gemini"
        assert resp.prompt_tokens == 30 and resp.completion_tokens == 8
        assert len(captured) == 2

    def test_gemini_redacts_errors_and_handles_edge_cases(self) -> None:
        with pytest.raises(LLMError, match="non-empty API key"):
            GeminiClient(
                base_url="https://example.com",
                model="gemini-2.5-flash",
                api_key="",  # audit:allow-test-fixture
            )

        gem_key = "AIza" + ("B" * 35)

        def fail_403(request: httpx.Request) -> httpx.Response:
            return httpx.Response(403, text=f"Forbidden for key={gem_key}")

        client = GeminiClient(
            base_url="https://generativelanguage.googleapis.com/v1beta",
            model="gemini-2.5-flash",
            api_key=gem_key,  # audit:allow-test-fixture
            max_retries=0,
            http_client=httpx.Client(transport=httpx.MockTransport(fail_403)),
        )
        with pytest.raises(LLMError) as exc_info:
            client.complete(LLMRequest(system_prompt="", user_prompt="hi", json_mode=False))
        assert gem_key not in str(exc_info.value)
        assert "[REDACTED_KEY]" in str(exc_info.value)

        # Transport retry + malformed candidate bodies
        net_calls = 0

        def fail_net(request: httpx.Request) -> httpx.Response:
            nonlocal net_calls
            net_calls += 1
            raise httpx.ConnectError(f"Down key={gem_key}")

        net_client = GeminiClient(
            base_url="https://generativelanguage.googleapis.com/v1beta",
            model="gemini-2.5-flash",
            api_key=gem_key,  # audit:allow-test-fixture
            max_retries=1,
            http_client=httpx.Client(transport=httpx.MockTransport(fail_net)),
            sleep_fn=lambda _: None,
        )
        with pytest.raises(LLMError) as net_err:
            net_client.complete(LLMRequest(system_prompt="s", user_prompt="u"))
        assert net_calls == 2
        assert gem_key not in str(net_err.value)

        for bad_body in (
            "not-json",
            {"candidates": []},
            {"candidates": [{"content": {"parts": []}}]},
            {"candidates": [{"content": {"parts": [{"text": "   "}]}}]},
        ):

            def _bad_h(request: httpx.Request, _b: Any = bad_body) -> httpx.Response:
                if isinstance(_b, str):
                    return httpx.Response(200, content=_b.encode("utf-8"))
                return httpx.Response(200, json=_b)

            bad_client = GeminiClient(
                base_url="https://generativelanguage.googleapis.com/v1beta",
                model="gemini-2.5-flash",
                api_key=gem_key,  # audit:allow-test-fixture
                max_retries=0,
                http_client=httpx.Client(transport=httpx.MockTransport(_bad_h)),
            )
            with pytest.raises(LLMError):
                bad_client.complete(LLMRequest(system_prompt="s", user_prompt="u"))

    def test_create_llm_client_factory_all_providers(self) -> None:
        assert isinstance(create_llm_client(Settings(mock_llm=True)), MockLLMClient)

        gem = create_llm_client(
            Settings(
                mock_llm=False,
                llm_provider=LLMProvider.GEMINI,
                gemini_api_key=SecretStr("AIza" + ("1" * 35)),  # audit:allow-test-fixture
            )
        )
        assert isinstance(gem, GeminiClient)

        groq = create_llm_client(
            Settings(
                mock_llm=False,
                llm_provider=LLMProvider.GROQ,
                groq_api_key=SecretStr("gsk_" + ("2" * 28)),  # audit:allow-test-fixture
            )
        )
        assert isinstance(groq, OpenAICompatClient)

        openrouter = create_llm_client(
            Settings(
                mock_llm=False,
                llm_provider=LLMProvider.OPENROUTER,
                openrouter_api_key=SecretStr("sk-or-v1-" + ("3" * 36)),  # audit:allow-test-fixture
            )
        )
        assert isinstance(openrouter, OpenAICompatClient)

        ollama = create_llm_client(
            Settings(
                mock_llm=False,
                llm_provider=LLMProvider.OPENAI_COMPAT,
                llm_base_url="http://localhost:11434/v1",
            )
        )
        assert isinstance(ollama, OpenAICompatClient)

        with pytest.raises(ConfigError):
            create_llm_client(Settings(mock_llm=False, llm_provider=LLMProvider.GEMINI))
