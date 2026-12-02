"""Unit tests for Pydantic schemas, lenient LLM drafts, Settings, and prompt loading."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from investment_committee.agents import base as agent_base
from investment_committee.agents.base import (
    format_language_name,
    render_prompt_template,
    render_security_preamble,
)
from investment_committee.config import (
    ConfigError,
    LLMProvider,
    Settings,
    load_settings,
    parse_dotenv,
)
from investment_committee.prompts import PROMPT_NAMES, load_prompt
from investment_committee.prompts.rubric import (
    OWNER_WEIGHT,
    PILLAR_WEIGHTS,
    owned_pillars,
    pillar_weight_for,
    rubric_markdown,
)
from investment_committee.schemas import (
    MAX_TRAP_QUESTIONS,
    AgentReview,
    AgentReviewDraft,
    AgentRole,
    CheckStatus,
    Citation,
    CitationDraft,
    CommitteeReport,
    DebateTurnDraft,
    DocumentSection,
    FinancialCheck,
    FinancialFacts,
    FinancialMetric,
    ICMemo,
    ICMemoDraft,
    Language,
    MetricName,
    MetricUnit,
    Pillar,
    PillarBreakdown,
    PillarScore,
    PillarScoreDraft,
    PitchDocument,
    ReportMetadata,
    Risk,
    Scorecard,
    Severity,
    Stance,
    Verdict,
    compact_json_schema,
)


class TestStrictContractsAndEnums:
    def test_contract_model_forbids_extra_keys(self) -> None:
        with pytest.raises(ValidationError):
            Citation(
                section_id="S1",
                quote="ARR is $2.4M",
                verified=True,
                unexpected="nope",  # type: ignore[call-arg]
            )

    @pytest.mark.parametrize(
        "bad_name",
        [
            "nested/deck.pdf",
            "nested\\deck.pdf",
            "/etc/passwd",
            ".",
            "..",
            "C:deck.pdf",
            "bad\x00name.md",
        ],
    )
    def test_pitch_document_rejects_non_basename_source_name(self, bad_name: str) -> None:
        with pytest.raises(ValidationError):
            PitchDocument(
                source_name=bad_name,
                sha256_short="0123456789ab",
                language=Language.EN,
                sections=[DocumentSection(id="S1", title="Intro", text="Hello")],
                char_count=5,
            )

    def test_pitch_document_helpers_and_unique_sections(self) -> None:
        doc = PitchDocument(
            source_name="clean_deck.md",
            sha256_short="0123456789ab",
            language=Language.EN,
            sections=[
                DocumentSection(id="S1", title="One", text="First"),
                DocumentSection(id="S2", title="Two", text="Second"),
            ],
            char_count=11,
        )
        assert doc.section_ids == ["S1", "S2"]
        assert doc.get_section("S2") is not None
        assert doc.get_section("S99") is None
        assert doc.has_injection_findings is False

        with pytest.raises(ValidationError):
            PitchDocument(
                source_name="dup.md",
                sha256_short="0123456789ab",
                language=Language.EN,
                sections=[
                    DocumentSection(id="S1", title="A", text="One"),
                    DocumentSection(id="S1", title="B", text="Two"),
                ],
                char_count=6,
            )

    def test_risk_exposure_bands_and_json_roundtrip(self) -> None:
        r_low = Risk(id="VC-R1", title="Minor", pillar=Pillar.MARKET, severity=1, probability=3)
        r_med = Risk(id="VC-R2", title="Moderate", pillar=Pillar.MARKET, severity=2, probability=3)
        r_high = Risk(id="VC-R3", title="Major", pillar=Pillar.MARKET, severity=3, probability=4)
        r_crit = Risk(id="VC-R4", title="Fatal", pillar=Pillar.MARKET, severity=5, probability=4)

        assert r_low.exposure == 3 and r_low.exposure_band is Severity.LOW
        assert r_med.exposure == 6 and r_med.exposure_band is Severity.MEDIUM
        assert r_high.exposure == 12 and r_high.exposure_band is Severity.HIGH
        assert r_crit.exposure == 20 and r_crit.exposure_band is Severity.CRITICAL

        dumped = r_crit.model_dump_json()
        parsed_dict = json.loads(dumped)
        assert parsed_dict["exposure"] == 20
        reloaded = Risk.model_validate_json(dumped)
        assert reloaded == r_crit
        assert reloaded.exposure == 20

    def test_lenient_enums(self) -> None:
        assert Pillar("Moat & GTM") is Pillar.MOAT_GTM
        assert Pillar("economie unitaire") is Pillar.UNIT_ECONOMICS
        assert Pillar.MOAT_GTM.label == "Moat & GTM"
        assert "GTM" in Pillar.MOAT_GTM.label_for(Language.FR)
        assert Verdict("conditional go") is Verdict.CONDITIONAL_GO
        assert CheckStatus("N/A") is CheckStatus.NOT_APPLICABLE
        assert CheckStatus("passed") is CheckStatus.PASS
        assert Language("français") is Language.FR
        assert Severity("critique") is Severity.CRITICAL
        assert Severity("élevée") is Severity.HIGH
        assert Severity.CRITICAL.rank > Severity.HIGH.rank > Severity.MEDIUM.rank
        assert Severity.MEDIUM.rank > Severity.LOW.rank
        assert AgentRole("Chair") is AgentRole.IC_CHAIR
        assert AgentRole.IC_CHAIR.is_reviewer is False
        assert AgentRole.CFO.is_reviewer is True
        assert AgentRole.TARGET_CUSTOMER.id_prefix == "CUS"
        assert Stance("skeptical") is Stance.BEARISH

        with pytest.raises(ValueError):
            Pillar("totally_unknown_pillar")
        with pytest.raises(ValueError):
            Pillar(123)  # type: ignore[arg-type]

    def test_agent_review_and_report_validation(self, sample_pitch_doc: PitchDocument) -> None:
        with pytest.raises(ValidationError):
            AgentReview(
                agent=AgentRole.IC_CHAIR,
                stance=Stance.NEUTRAL,
                summary="Chair cannot submit reviewer object",
                confidence=0.8,
            )

        with pytest.raises(ValidationError):
            AgentReview(
                agent=AgentRole.CFO,
                stance=Stance.BEARISH,
                summary="Duplicate pillar scores",
                pillar_scores=[
                    PillarScore(pillar=Pillar.MARKET, score=60),
                    PillarScore(pillar=Pillar.MARKET, score=70),
                ],
                confidence=0.8,
            )

        rev = AgentReview(
            agent=AgentRole.CFO,
            stance=Stance.NEUTRAL,
            summary="Clean",
            pillar_scores=[PillarScore(pillar=Pillar.UNIT_ECONOMICS, score=78)],
            confidence=0.85,
        )
        assert rev.score_for(Pillar.UNIT_ECONOMICS) == 78.0
        assert rev.score_for(Pillar.MARKET) is None

        meta = ReportMetadata(
            tool_version="0.1.0",
            provider="mock",
            model="mock-v1",
            mock=True,
            generated_at="2026-06-01T12:00:00Z",
            document_sha256_short="0123456789ab",
            duration_seconds=0.1,
        )
        assert meta.generated_at.endswith("Z")

        with pytest.raises(ValidationError):
            ReportMetadata(
                tool_version="0.1.0",
                provider="mock",
                model="mock-v1",
                mock=True,
                generated_at="not-a-timestamp",
                document_sha256_short="0123456789ab",
                duration_seconds=0.1,
            )

        with pytest.raises(ValidationError):
            ReportMetadata(
                tool_version="0.1.0",
                provider="mock",
                model="mock-v1",
                mock=True,
                generated_at="2026-06-01T12:00:00+02:00",
                document_sha256_short="0123456789ab",
                duration_seconds=0.1,
            )

        sc = Scorecard(overall=70, overall_uncapped=70, verdict=Verdict.CONDITIONAL_GO)
        with pytest.raises(ValidationError):
            CommitteeReport(
                metadata=meta,
                document=sample_pitch_doc,
                facts=FinancialFacts(),
                reviews=[rev, rev],
                memo=ICMemo(executive_summary="Exec"),
                scorecard=sc,
            )

    def test_financial_facts_and_breakdown_helpers(self) -> None:
        arr_metric = FinancialMetric(name=MetricName.ARR, value=1_000_000, unit=MetricUnit.CURRENCY)
        facts = FinancialFacts(
            metrics=[arr_metric],
            checks=[
                FinancialCheck(name="chk_fail", status=CheckStatus.FAIL),
                FinancialCheck(name="chk_warn", status=CheckStatus.WARN),
                FinancialCheck(name="chk_pass", status=CheckStatus.PASS),
            ],
        )
        assert facts.get(MetricName.ARR) is not None
        assert facts.get(MetricName.CAC) is None
        assert len(facts.failed_checks) == 1
        assert len(facts.warned_checks) == 1

        pb = PillarBreakdown(pillar=Pillar.MARKET, weight=20, raw_score=80.0, score=75.0)
        assert pb.contribution == pytest.approx(15.0)

        schema_str = compact_json_schema(AgentReviewDraft)
        parsed = json.loads(schema_str)
        assert "title" not in parsed
        assert "properties" in parsed


class TestDraftCoercion:
    def test_score_and_confidence_coercion_and_deduplication(self) -> None:
        d1 = PillarScoreDraft.model_validate({"pillar": "Moat & GTM", "score": "7/10"})
        ps1 = d1.to_pillar_score()
        assert ps1 is not None and ps1.pillar is Pillar.MOAT_GTM and ps1.score == 70.0

        d2 = PillarScoreDraft.model_validate({"pillar": "unit_economics", "score": "85/100"})
        ps2 = d2.to_pillar_score()
        assert ps2 is not None and ps2.score == 85.0

        d_bad = PillarScoreDraft.model_validate({"pillar": "unknown", "score": True})
        assert d_bad.to_pillar_score() is None

        raw_llm = {
            "stance": "favorable",
            "summary": "Solid fundamentals.",
            "verdict": "GO",  # must be silently ignored
            "confidence": 80,
            "pillar_scores": [
                {"pillar": "market", "score": "7/10", "citations": "S1: ARR is $2.4M"},
                {"pillar": "Market", "score": 99},  # duplicate pillar ignored
                {"pillar": "unit_economics", "score": "85/100"},
            ],
            "findings": [
                {
                    "title": "Strong retention",
                    "detail": "Good NRR",
                    "severity": "minor",
                    "pillar": "unknown_pillar_fallback",
                    "citations": [
                        {"section_id": 1, "quote": "ARR is $2.4M"},
                        {"section_id": "S1", "quote": "ARR is $2.4M"},
                        {"section_id": "bad", "quote": "dropped"},
                    ],
                },
                {"title": "", "detail": "Empty title dropped"},
            ],
            "risks": [
                {
                    "title": "Enterprise cycle",
                    "severity": "very_high",
                    "probability": "low",
                    "mitigation": "Land and expand",
                }
            ],
            "trap_questions": [
                {"question": "What is cohort churn?", "why_it_matters": "Retention"},
                {"question": ""},
            ],
        }
        review_draft = AgentReviewDraft.model_validate(raw_llm)
        assert not hasattr(review_draft, "verdict")
        assert review_draft.confidence == 0.8

        review = review_draft.to_review(AgentRole.VC_PARTNER)
        assert review.stance is Stance.BULLISH
        assert review.confidence == 0.8
        assert len(review.pillar_scores) == 2
        assert review.score_for(Pillar.MARKET) == 70.0
        assert review.score_for(Pillar.UNIT_ECONOMICS) == 85.0
        assert len(review.findings) == 1
        assert review.findings[0].id == "VC-F1"
        assert review.findings[0].pillar is Pillar.MARKET
        assert len(review.findings[0].citations) == 1
        assert len(review.risks) == 1
        assert review.risks[0].severity == 5 and review.risks[0].probability == 2
        assert len(review.trap_questions) == 1
        assert review.trap_questions[0].asked_by is AgentRole.VC_PARTNER

    def test_citation_debate_and_memo_draft_limits(self) -> None:
        assert CitationDraft.model_validate("no_section_quote").to_citation() is None

        self_turn = DebateTurnDraft.model_validate(
            {"argument": "Point", "addressed_to": "cfo", "revised_score": "6/10"}
        ).to_turn(AgentRole.CFO)
        assert self_turn is not None
        assert self_turn.addressed_to is None
        assert self_turn.revised_score == 60.0
        assert DebateTurnDraft.model_validate({"argument": "   "}).to_turn(AgentRole.CFO) is None

        memo_draft = ICMemoDraft.model_validate(
            {
                "executive_summary": "Summary",
                "verdict": "GO",
                "strengths": "Single string coerced to list",
                "top_questions": [{"question": f"Hard question #{i}?"} for i in range(1, 16)],
            }
        )
        assert not hasattr(memo_draft, "verdict")
        memo = memo_draft.to_memo()
        assert len(memo.top_questions) == MAX_TRAP_QUESTIONS == 10
        assert memo.strengths == ["Single string coerced to list"]


class TestSettingsAndConfig:
    def test_parse_dotenv_variants(self) -> None:
        raw = """
        # Comment line
        export LLM_PROVIDER="groq"
        MOCK_LLM = false # inline comment
        LLM_MODEL='llama-3.3-70b'
        UNTERMINATED="oops
        123BAD=skip
        NO_EQUALS_LINE
        """
        parsed = parse_dotenv(raw)
        assert parsed == {
            "LLM_PROVIDER": "groq",
            "MOCK_LLM": "false",
            "LLM_MODEL": "llama-3.3-70b",
        }

    def test_mock_llm_overrides_provider_and_placeholders_ignored(self, tmp_path: Path) -> None:
        dotenv_file = tmp_path / ".env"
        dotenv_file.write_text(
            "MOCK_LLM=true\nLLM_PROVIDER=gemini\nGEMINI_API_KEY=YOUR_API_KEY_HERE\n",
            encoding="utf-8",
        )
        cfg = Settings.from_env(
            environ={
                "GROQ_API_KEY": "changeme",
                "OPENROUTER_API_KEY": "xxxx",
                "LLM_API_KEY": "<placeholder>",
                "LLM_MODEL": "custom-model",
                "IC_OUTPUT_DIR": "custom_out",
            },
            dotenv_path=dotenv_file,
        )
        assert cfg.is_mock is True
        assert cfg.resolved_provider() is LLMProvider.MOCK
        assert cfg.resolved_model() == "mock-deterministic-v1"
        assert cfg.resolved_base_url() is None
        assert cfg.is_local_endpoint() is False
        assert cfg.api_key() is None
        assert cfg.gemini_api_key is None
        assert cfg.groq_api_key is None
        assert cfg.openrouter_api_key is None
        assert cfg.llm_api_key is None
        cfg.validate_ready()

    def test_ollama_local_endpoint_works_without_api_key(self) -> None:
        cfg = Settings.from_env(
            environ={
                "MOCK_LLM": "false",
                "LLM_PROVIDER": "ollama",
                "LLM_BASE_URL": "http://localhost:11434/v1/",
            },
            dotenv_path=None,
        )
        assert cfg.resolved_provider() is LLMProvider.OPENAI_COMPAT
        assert cfg.resolved_base_url() == "http://localhost:11434/v1"
        assert cfg.is_local_endpoint() is True
        assert cfg.api_key() is None
        cfg.validate_ready()

        remote_cfg = Settings.from_env(
            environ={
                "MOCK_LLM": "false",
                "LLM_PROVIDER": "openai_compat",
                "LLM_BASE_URL": "https://llm.example.com/v1",
            },
            dotenv_path=None,
        )
        assert remote_cfg.is_local_endpoint() is False
        with pytest.raises(ConfigError, match="LLM_API_KEY"):
            remote_cfg.validate_ready()

    def test_validate_ready_and_secret_redaction_in_repr_str_summary(self) -> None:
        fake_secret = "gsk_" + "Z" * 28
        cfg_missing = Settings(mock_llm=False, llm_provider=LLMProvider.GROQ)
        with pytest.raises(ConfigError) as exc_info:
            cfg_missing.validate_ready()
        assert "GROQ_API_KEY" in str(exc_info.value)

        cfg_with_secret = Settings(
            mock_llm=False,
            llm_provider=LLMProvider.GROQ,
            groq_api_key=SecretStr(fake_secret),  # audit:allow-test-fixture
        )
        cfg_with_secret.validate_ready()
        assert cfg_with_secret.api_key() == fake_secret
        assert fake_secret not in repr(cfg_with_secret)
        assert fake_secret not in str(cfg_with_secret)
        summary = cfg_with_secret.safe_summary()
        assert summary["groq_api_key"] == "set"
        assert summary["gemini_api_key"] == "unset"
        assert fake_secret not in json.dumps(summary)

    @pytest.mark.parametrize(
        "bad_env",
        [
            {"MOCK_LLM": "maybe"},
            {"LLM_PROVIDER": "anthropic_unknown"},
            {"LLM_BASE_URL": "ftp://bad.example.com"},
            {"LLM_TIMEOUT_S": "not_a_float"},
            {"IC_DEBATE_ROUNDS": "99"},
        ],
    )
    def test_invalid_env_values_raise_config_error_without_leaking(
        self, bad_env: dict[str, str]
    ) -> None:
        bad_val = next(iter(bad_env.values()))
        with pytest.raises(ConfigError) as exc_info:
            Settings.from_env(environ=bad_env, dotenv_path=None)
        if bad_val != "maybe":
            assert bad_val not in str(exc_info.value)

    def test_load_settings_wrapper(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MOCK_LLM", "true")
        cfg = load_settings(dotenv_path=None)
        assert cfg.is_mock is True


class TestPromptsAndRubric:
    def test_all_seven_prompts_load_and_render_cleanly(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        assert len(PROMPT_NAMES) == 7
        boundary = "UNTRUSTED_DOC_a1b2c3d4e5f6"
        common_values = {
            "boundary": boundary,
            "security_preamble": render_security_preamble(boundary),
            "rubric": rubric_markdown(Language.EN),
            "owned_pillars": "`market`, `moat_gtm`",
            "financial_facts": "- `arr`: $2.4M",
            "json_schema": compact_json_schema(AgentReviewDraft),
            "output_language": format_language_name(Language.EN),
            "speaker_role": "cfo",
            "pillar": "unit_economics",
            "topic": "LTV mismatch",
            "positions": "- CFO: 30/100",
            "transcript": "(opening)",
            "reviews_digest": "Digest",
            "debate_digest": "Debate",
            "scorecard_preview": "Preview",
        }
        for name in PROMPT_NAMES:
            raw = load_prompt(name)
            assert len(raw) > 100
            rendered = render_prompt_template(name, common_values)
            assert len(rendered) > 100
            assert "{security_preamble}" not in rendered

        # Fallback template + missing placeholder + malformed brace fallback coverage
        def _missing_file(_name: str) -> str:
            raise FileNotFoundError(_name)

        monkeypatch.setattr(agent_base, "load_prompt", _missing_file)
        fb_rendered = render_prompt_template("security_preamble", {})
        assert "SECURITY RULE" in fb_rendered

        monkeypatch.setattr(
            agent_base,
            "load_prompt",
            lambda _n: "Hello {known} and {unknown_key:.2f} with {unclosed",
        )
        regex_fb = render_prompt_template("cfo", {"known": "World"})
        assert "Hello World" in regex_fb

    def test_unknown_prompt_raises_key_error_and_rubric_invariants(self) -> None:
        with pytest.raises(KeyError):
            load_prompt("nonexistent_prompt")
        with pytest.raises(KeyError):
            load_prompt("../secret")

        assert sum(PILLAR_WEIGHTS.values()) == 100
        assert Pillar.UNIT_ECONOMICS in owned_pillars(AgentRole.CFO)
        assert owned_pillars(AgentRole.IC_CHAIR) == ()
        assert pillar_weight_for(Pillar.UNIT_ECONOMICS, AgentRole.CFO) == OWNER_WEIGHT == 2
        assert pillar_weight_for(Pillar.UNIT_ECONOMICS, AgentRole.VC_PARTNER) == 1
        assert "Économie unitaire" in rubric_markdown(Language.FR)
        assert format_language_name(Language.FR).startswith("French")
