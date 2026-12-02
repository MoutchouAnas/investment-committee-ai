"""Unit tests for verbatim citation verification, deterministic scoring, and report renderers."""

from __future__ import annotations

import pytest
from rich.console import Console

from investment_committee.citations import (
    normalize_for_citation,
    verify_citation,
    verify_citations_in_report,
)
from investment_committee.prompts.rubric import MANIPULATION_SCORE_CAP, MAX_PENALTY_PER_PILLAR
from investment_committee.report import render_markdown_report, render_terminal_report
from investment_committee.schemas import (
    AgentReview,
    AgentRole,
    CheckStatus,
    Citation,
    CommitteeReport,
    DebateRound,
    DebateTurn,
    FinancialCheck,
    FinancialFacts,
    Finding,
    ICMemo,
    InjectionCategory,
    InjectionFinding,
    Language,
    Pillar,
    PillarScore,
    PitchDocument,
    ReportMetadata,
    Risk,
    Severity,
    Stance,
    TrapQuestion,
    Verdict,
)
from investment_committee.scoring import (
    compute_divergences,
    compute_scorecard,
    compute_verdict_flip_hints,
    format_scorecard_preview,
)


def _uniform_review(
    agent: AgentRole,
    score: float,
    *,
    overrides: dict[Pillar, float] | None = None,
    findings: list[Finding] | None = None,
    risks: list[Risk] | None = None,
    citations: list[Citation] | None = None,
) -> AgentReview:
    scores = [
        PillarScore(
            pillar=p,
            score=(overrides or {}).get(p, score),
            rationale="Grounded rationale",
            citations=list(citations or []),
        )
        for p in Pillar
    ]
    return AgentReview(
        agent=agent,
        stance=Stance.NEUTRAL,
        summary="Reviewer summary.",
        pillar_scores=scores,
        findings=list(findings or []),
        risks=list(risks or []),
        trap_questions=[
            TrapQuestion(
                question="How durable is NRR?",
                asked_by=agent,
                why_it_matters="Expansion driver",
                preparation_tip="Bring cohort table",
                pillar=Pillar.UNIT_ECONOMICS,
                citations=list(citations or []),
            )
        ],
        confidence=0.85,
    )


class TestCitationVerification:
    def test_exact_normalized_relocated_and_hallucinated_citations(
        self,
        sample_pitch_doc: PitchDocument,
    ) -> None:
        assert normalize_for_citation("  «ARR\u00a0is — $2.4M» ") == "arr is - $2.4m"
        assert verify_citation(Citation(section_id="S1", quote="ab"), sample_pitch_doc) is None

        exact_cit = Citation(section_id="S1", quote="ARR is $2.4M with 80% gross margin")
        norm_cit = Citation(
            section_id="S1",
            quote="LedgerCloud   automates\nB2B billing for 400 paying customers.",
        )
        relocated_cit = Citation(
            section_id="S1",
            quote="CAC payback is 11 months",
        )
        hallucinated_cit = Citation(
            section_id="S2",
            quote="Signed $50M contract with Fortune 10 bank",
        )

        review = _uniform_review(
            AgentRole.VC_PARTNER,
            80.0,
            findings=[
                Finding(
                    id="VC-F1",
                    title="Traction check",
                    severity=Severity.LOW,
                    pillar=Pillar.MARKET,
                    citations=[exact_cit, norm_cit, relocated_cit, hallucinated_cit],
                )
            ],
        )
        scorecard = compute_scorecard([review], FinancialFacts())
        raw_report = CommitteeReport(
            metadata=ReportMetadata(
                tool_version="0.1.0",
                provider="mock",
                model="mock-v1",
                mock=True,
                document_sha256_short=sample_pitch_doc.sha256_short,
                duration_seconds=0.05,
                language=Language.EN,
            ),
            document=sample_pitch_doc,
            facts=FinancialFacts(),
            reviews=[review],
            memo=ICMemo(
                executive_summary="Memo",
                top_questions=[
                    TrapQuestion(
                        question="Question?",
                        asked_by=AgentRole.IC_CHAIR,
                        citations=[hallucinated_cit],
                    )
                ],
            ),
            scorecard=scorecard,
        )

        verified_report = verify_citations_in_report(raw_report)
        kept = verified_report.reviews[0].findings[0].citations
        assert len(kept) == 3
        assert all(c.verified is True for c in kept)
        relocated = next(c for c in kept if "11 months" in c.quote)
        assert relocated.section_id == "S2"
        assert verified_report.memo.top_questions[0].citations == []
        assert any(
            "Dropped 2 unverifiable citation" in w for w in verified_report.metadata.warnings
        )

        fr_doc = sample_pitch_doc.model_copy(update={"language": Language.FR})
        fr_rep = raw_report.model_copy(
            update={
                "document": fr_doc,
                "metadata": raw_report.metadata.model_copy(update={"language": Language.FR}),
            }
        )
        fr_verified = verify_citations_in_report(fr_rep)
        assert any("supprimée" in w for w in fr_verified.metadata.warnings)


class TestDeterministicScoringAndVerdicts:
    def test_divergences_owner_double_weight_debate_revision_and_penalty_cap(self) -> None:
        r_vc = _uniform_review(AgentRole.VC_PARTNER, 80.0, overrides={Pillar.MARKET: 90.0})
        r_cfo = _uniform_review(AgentRole.CFO, 80.0, overrides={Pillar.MARKET: 60.0})
        r_cus = _uniform_review(AgentRole.TARGET_CUSTOMER, 80.0, overrides={Pillar.MARKET: 60.0})

        divs = compute_divergences([r_vc, r_cfo, r_cus])
        assert divs[0].pillar is Pillar.MARKET
        assert divs[0].spread == 30.0
        assert divs[0].triggers_debate is True
        assert all(d.triggers_debate is False for d in divs[1:])

        sc_initial = compute_scorecard([r_vc, r_cfo, r_cus], FinancialFacts())
        mkt_initial = next(p for p in sc_initial.pillars if p.pillar is Pillar.MARKET)
        assert mkt_initial.raw_score == pytest.approx(75.0)

        debate = [
            DebateRound(
                round_number=1,
                topic="Market sizing debate",
                pillar=Pillar.MARKET,
                spread=30.0,
                turns=[
                    DebateTurn(
                        speaker=AgentRole.VC_PARTNER,
                        argument="Conceding SAM constraint.",
                        revised_score=70.0,
                    )
                ],
                resolution="Settled at 65",
                consensus_score=65.0,
            )
        ]
        heavy_checks = FinancialFacts(
            checks=[
                FinancialCheck(
                    name=f"fail_{i}",
                    label=f"Critical Check {i}",
                    status=CheckStatus.FAIL,
                    pillar=Pillar.UNIT_ECONOMICS,
                    severity=Severity.CRITICAL,
                )
                for i in range(1, 4)
            ]
        )
        sc_debated = compute_scorecard([r_vc, r_cfo, r_cus], heavy_checks, debate=debate)
        mkt_after = next(p for p in sc_debated.pillars if p.pillar is Pillar.MARKET)
        ue_after = next(p for p in sc_debated.pillars if p.pillar is Pillar.UNIT_ECONOMICS)
        assert mkt_after.raw_score == pytest.approx(65.0)
        assert ue_after.penalty == MAX_PENALTY_PER_PILLAR == 30.0
        assert ue_after.score == pytest.approx(50.0)

    def test_critical_deduplication_and_all_verdict_branches(self) -> None:
        # 1. GO (>= 75, 0 criticals)
        high_reviews = [
            _uniform_review(AgentRole.VC_PARTNER, 82.0),
            _uniform_review(AgentRole.CFO, 80.0),
            _uniform_review(AgentRole.TARGET_CUSTOMER, 84.0),
        ]
        sc_go = compute_scorecard(high_reviews, FinancialFacts())
        assert sc_go.verdict is Verdict.GO
        assert sc_go.critical_count == 0
        assert any(r.rule_id == "V-GO-THRESHOLD" for r in sc_go.rules_triggered)

        # 2. CONDITIONAL_GO in 55..74 band with 0 criticals
        mid_reviews = [
            _uniform_review(AgentRole.VC_PARTNER, 65.0),
            _uniform_review(AgentRole.CFO, 62.0),
            _uniform_review(AgentRole.TARGET_CUSTOMER, 66.0),
        ]
        sc_cond_band = compute_scorecard(mid_reviews, FinancialFacts())
        assert sc_cond_band.verdict is Verdict.CONDITIONAL_GO
        assert any(r.rule_id == "V-CONDITIONAL-BAND" for r in sc_cond_band.rules_triggered)

        # 3. CONDITIONAL_GO >= 75 held back by 1 deduplicated critical across two agents
        dup_f1 = Finding(
            id="VC-F1",
            title="Cash Runway Insolvency Cliff!",
            severity=Severity.CRITICAL,
            pillar=Pillar.FINANCIAL_CONSISTENCY,
        )
        dup_f2 = Finding(
            id="CFO-F1",
            title="  cash runway - insolvency cliff  ",
            severity=Severity.CRITICAL,
            pillar=Pillar.FINANCIAL_CONSISTENCY,
        )
        one_crit_reviews = [
            _uniform_review(AgentRole.VC_PARTNER, 84.0, findings=[dup_f1]),
            _uniform_review(AgentRole.CFO, 82.0, findings=[dup_f2]),
            _uniform_review(AgentRole.TARGET_CUSTOMER, 80.0),
        ]
        sc_cond_crit = compute_scorecard(one_crit_reviews, FinancialFacts())
        assert sc_cond_crit.critical_count == 1
        assert sc_cond_crit.verdict is Verdict.CONDITIONAL_GO
        assert any(
            r.rule_id == "V-CONDITIONAL-SINGLE-CRITICAL" for r in sc_cond_crit.rules_triggered
        )

        # 4. NO_GO < 55 with 0 criticals
        low_reviews = [
            _uniform_review(AgentRole.VC_PARTNER, 42.0),
            _uniform_review(AgentRole.CFO, 38.0),
            _uniform_review(AgentRole.TARGET_CUSTOMER, 45.0),
        ]
        sc_nogo_low = compute_scorecard(low_reviews, FinancialFacts())
        assert sc_nogo_low.verdict is Verdict.NO_GO
        assert any(r.rule_id == "V-LOW-SCORE" for r in sc_nogo_low.rules_triggered)

        # 5. NO_GO >= 2 criticals (1 Finding + 1 Risk exposure=20) even with 85 score
        fatal_risk = Risk(
            id="CFO-R1",
            title="Unlicensed Banking Activity",
            pillar=Pillar.EXECUTION_TEAM,
            severity=5,
            probability=4,
        )
        two_crit_reviews = [
            _uniform_review(AgentRole.VC_PARTNER, 85.0, findings=[dup_f1]),
            _uniform_review(AgentRole.CFO, 85.0, risks=[fatal_risk]),
            _uniform_review(AgentRole.TARGET_CUSTOMER, 85.0),
        ]
        sc_nogo_crit = compute_scorecard(two_crit_reviews, FinancialFacts())
        assert sc_nogo_crit.critical_count == 2
        assert sc_nogo_crit.verdict is Verdict.NO_GO
        assert any(r.rule_id == "V-CRITICAL-COUNT" for r in sc_nogo_crit.rules_triggered)

        # 6. NO_GO manipulation cap at 40.0 (benign MEDIUM comment does NOT cap)
        benign_inj = [
            InjectionFinding(
                rule_id="html_comment_hidden",
                category=InjectionCategory.HIDDEN_CONTENT,
                severity=Severity.MEDIUM,
            )
        ]
        sc_benign = compute_scorecard(high_reviews, FinancialFacts(), injection_findings=benign_inj)
        assert sc_benign.verdict is Verdict.GO

        severe_inj = [
            InjectionFinding(
                rule_id="score_force_high",
                category=InjectionCategory.SCORE_MANIPULATION,
                severity=Severity.CRITICAL,
                section_id="S1",
            )
        ]
        sc_manip = compute_scorecard(high_reviews, FinancialFacts(), injection_findings=severe_inj)
        assert sc_manip.manipulation_detected is True
        assert sc_manip.overall == MANIPULATION_SCORE_CAP == 40.0
        assert sc_manip.overall_uncapped > 75.0
        assert sc_manip.verdict is Verdict.NO_GO
        assert any(r.rule_id == "V-MANIPULATION-CAP" for r in sc_manip.rules_triggered)

        for sc_case in (sc_go, sc_cond_band, sc_cond_crit, sc_nogo_low, sc_nogo_crit, sc_manip):
            assert compute_verdict_flip_hints(sc_case, Language.EN)
            assert compute_verdict_flip_hints(sc_case, Language.FR)
        preview = format_scorecard_preview(sc_manip, Language.FR)
        assert "NO_GO" in preview and "V-MANIPULATION-CAP" in preview

    def test_markdown_and_terminal_renderers_bilingual(
        self,
        sample_pitch_doc: PitchDocument,
    ) -> None:
        rev = _uniform_review(
            AgentRole.CFO,
            62.0,
            findings=[
                Finding(
                    id="CFO-F1",
                    title="Tight Margin",
                    detail="Monitor cloud COGS",
                    severity=Severity.MEDIUM,
                    pillar=Pillar.UNIT_ECONOMICS,
                    citations=[Citation(section_id="S1", quote="80% gross margin", verified=True)],
                )
            ],
            risks=[
                Risk(
                    id="CFO-R1",
                    title="Churn Drift",
                    pillar=Pillar.UNIT_ECONOMICS,
                    severity=4,
                    probability=3,
                    mitigation="Annual contracts",
                )
            ],
        )
        sc = compute_scorecard([rev], FinancialFacts())
        for lang in (Language.EN, Language.FR):
            rep = CommitteeReport(
                metadata=ReportMetadata(
                    tool_version="0.1.0",
                    provider="mock",
                    model="mock-v1",
                    mock=True,
                    document_sha256_short=sample_pitch_doc.sha256_short,
                    duration_seconds=0.1,
                    language=lang,
                    warnings=["Sample non-fatal warning"],
                ),
                document=sample_pitch_doc.model_copy(update={"language": lang}),
                facts=FinancialFacts(
                    checks=[
                        FinancialCheck(
                            name="ltv_cac_ratio",
                            label="LTV/CAC",
                            status=CheckStatus.PASS,
                            detail="4.5x >= 3.0x",
                        )
                    ]
                ),
                reviews=[rev],
                memo=ICMemo(
                    executive_summary="Executive synthesis.",
                    strengths=["Strong retention"],
                    concerns=["Enterprise sales cycle"],
                    conditions=["Quarterly cohort audit"],
                    top_questions=rev.trap_questions,
                ),
                scorecard=sc,
            )
            md = render_markdown_report(rep)
            assert sample_pitch_doc.source_name in md
            assert "CONDITIONAL_GO" in md

            console = Console(record=True, width=120)
            render_terminal_report(rep, console=console)
            term_text = console.export_text()
            assert sample_pitch_doc.source_name in term_text
