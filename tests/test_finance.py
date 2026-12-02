"""Unit tests for EN/FR financial metric extraction and all deterministic checks."""

from __future__ import annotations

from pathlib import Path

import pytest

from investment_committee.finance import (
    detect_dominant_currency,
    extract_metrics,
    extract_pnl_snapshot,
    format_financial_facts_markdown,
    parse_numeric_token,
    run_financial_checks,
)
from investment_committee.ingestion import load_document, load_document_from_text
from investment_committee.schemas import (
    CheckStatus,
    FinancialCheck,
    FinancialMetric,
    Language,
    MetricName,
    MetricUnit,
    Pillar,
    Severity,
)


def _check_map(doc_text: str, *, lang: Language | None = None) -> dict[str, FinancialCheck]:
    doc = load_document_from_text(doc_text, language_override=lang, run_security_scan=False)
    facts = run_financial_checks(doc)
    return {c.name: c for c in facts.checks}


class TestBilingualExtraction:
    def test_parse_numeric_token_en_and_fr_formats(self) -> None:
        assert parse_numeric_token("$2.4M", language=Language.EN) == (
            2_400_000.0,
            MetricUnit.CURRENCY,
            "USD",
        )
        assert parse_numeric_token("$500 per month", language=Language.EN) == (
            500.0,
            MetricUnit.CURRENCY,
            "USD",
        )
        assert parse_numeric_token("1,5 M€", language=Language.FR) == (
            1_500_000.0,
            MetricUnit.CURRENCY,
            "EUR",
        )
        assert parse_numeric_token("150 000 €", language=Language.FR) == (
            150_000.0,
            MetricUnit.CURRENCY,
            "EUR",
        )
        assert parse_numeric_token("6,5 Md€", language=Language.FR) == (
            6_500_000_000.0,
            MetricUnit.CURRENCY,
            "EUR",
        )
        assert parse_numeric_token("4.5x", language=Language.EN) == (
            4.5,
            MetricUnit.RATIO,
            None,
        )
        assert parse_numeric_token("3,3x", language=Language.FR) == (
            3.3,
            MetricUnit.RATIO,
            None,
        )
        assert parse_numeric_token("80%", language=Language.EN) == (
            80.0,
            MetricUnit.PERCENT,
            None,
        )
        assert parse_numeric_token("55 %", language=Language.FR) == (
            55.0,
            MetricUnit.PERCENT,
            None,
        )
        assert parse_numeric_token("2 years", language=Language.EN) == (
            24.0,
            MetricUnit.MONTHS,
            None,
        )
        assert parse_numeric_token("1 234,56 €", language=Language.FR) == (
            1234.56,
            MetricUnit.CURRENCY,
            "EUR",
        )
        assert parse_numeric_token("$1,234.56", language=Language.EN) == (
            1234.56,
            MetricUnit.CURRENCY,
            "USD",
        )
        assert parse_numeric_token("no numbers here") is None

    def test_extract_metrics_en_and_fr_plus_pnl_tables(
        self,
        saas_deck_path: Path,
        greentech_deck_path: Path,
    ) -> None:
        en_doc = load_document(saas_deck_path)
        assert detect_dominant_currency(en_doc) == "USD"
        en_metrics = {m.name: m for m in extract_metrics(en_doc)}
        assert en_metrics[MetricName.ARR].value == pytest.approx(2_400_000.0)
        assert en_metrics[MetricName.ARPU].value == pytest.approx(500.0)
        assert en_metrics[MetricName.ARPU].period == "monthly"
        assert en_metrics[MetricName.GROSS_MARGIN].value == pytest.approx(80.0)
        assert en_metrics[MetricName.LTV_CAC].value == pytest.approx(4.5)

        en_pnl = extract_pnl_snapshot(en_doc)
        assert len(en_pnl.revenue_series) >= 3
        assert en_pnl.implied_gross_margins[0][1] == pytest.approx(80.0, abs=0.5)

        fr_doc = load_document(greentech_deck_path)
        assert detect_dominant_currency(fr_doc) == "EUR"
        fr_metrics = {m.name: m for m in extract_metrics(fr_doc)}
        assert fr_metrics[MetricName.CASH].value == pytest.approx(1_500_000.0)
        assert fr_metrics[MetricName.NET_BURN].value == pytest.approx(150_000.0)
        assert fr_metrics[MetricName.GROSS_MARGIN].value == pytest.approx(55.0)
        assert fr_metrics[MetricName.LTV_CAC].value == pytest.approx(3.3)
        assert fr_metrics[MetricName.TAM].value == pytest.approx(6_500_000_000.0)

        row_table_doc = load_document_from_text(
            "# Financial Projections\n"
            "Burn rate: $1,200,000 per year\n\n"
            "| Year | Revenue ($M) | COGS ($M) |\n"
            "|---|---|---|\n"
            "| 2025A | 2.0 | 0.5 |\n"
            "| 2026E | 4.0 | 0.8 |\n",
            run_security_scan=False,
        )
        m_list = {m.name: m for m in extract_metrics(row_table_doc)}
        assert m_list[MetricName.NET_BURN].value == pytest.approx(100_000.0)
        assert m_list[MetricName.NET_BURN].period == "monthly"
        assert m_list[MetricName.REVENUE].value == pytest.approx(2_000_000.0)
        pnl_b = extract_pnl_snapshot(row_table_doc)
        assert len(pnl_b.revenue_series) == 2
        assert pnl_b.implied_gross_margins[0][1] == pytest.approx(75.0)


class TestDeterministicFinancialChecks:
    def test_fintech_flawed_catches_all_broken_math(self, fintech_deck_path: Path) -> None:
        doc = load_document(fintech_deck_path)
        facts = run_financial_checks(doc)
        by_name = {c.name: c for c in facts.checks}

        assert by_name["ltv_cac_consistency"].status is CheckStatus.FAIL
        assert by_name["ltv_cac_consistency"].severity is Severity.CRITICAL
        assert by_name["ltv_cac_consistency"].observed == pytest.approx(0.66, abs=0.05)

        assert by_name["payback_consistency"].status is CheckStatus.FAIL
        assert by_name["payback_level"].status is CheckStatus.WARN

        assert by_name["runway_consistency"].status is CheckStatus.FAIL
        assert by_name["runway_consistency"].severity is Severity.CRITICAL
        assert by_name["runway_level"].status is CheckStatus.FAIL
        assert by_name["runway_level"].severity is Severity.CRITICAL

        assert by_name["gross_margin_consistency"].status is CheckStatus.FAIL
        assert by_name["gross_margin_consistency"].pillar is Pillar.FINANCIAL_CONSISTENCY

        assert by_name["growth_sanity"].status is CheckStatus.FAIL
        assert by_name["valuation_multiple"].status is CheckStatus.FAIL
        assert by_name["market_sizing_credibility"].status is CheckStatus.WARN

    def test_ltv_cac_ratio_and_direct_consistency_branches(self) -> None:
        c_low = _check_map("LTV/CAC: 0.7x\nLTV: $700\nCAC: $1,000")
        assert c_low["ltv_cac_ratio"].status is CheckStatus.FAIL
        assert c_low["ltv_cac_consistency"].status is CheckStatus.PASS

        c_mid = _check_map("LTV/CAC: 2.2x\nLTV: $1,000\nCAC: $1,000")
        assert c_mid["ltv_cac_ratio"].status is CheckStatus.WARN
        assert c_mid["ltv_cac_consistency"].status is CheckStatus.FAIL

        c_direct_warn = _check_map("LTV/CAC: 2.4x\nLTV: $2,000\nCAC: $1,000")
        assert c_direct_warn["ltv_cac_consistency"].status is CheckStatus.WARN

        # Annual ACV ($12k/yr = $1k/mo) * 80% GM / (~1.06% mo churn) = ~$75.5k; $62k -> ~18% WARN
        c_warn = _check_map(
            "ACV: $12,000 per year\nGross margin: 80%\nAnnual churn: 12%\n"
            "CAC: $16,000\nLTV: $62,000\nCAC payback: 24 months"
        )
        assert c_warn["ltv_cac_consistency"].status is CheckStatus.WARN
        assert c_warn["payback_consistency"].status is CheckStatus.WARN

    def test_payback_runway_margin_growth_valuation_and_market_edge_branches(self) -> None:
        c1 = _check_map(
            "ARPU: $100 per month\nGross margin: 50%\nCAC: $2,000\nCAC payback: 35 months\n"
            "Cash on hand: $800,000\nMonthly net burn: $100,000\nRunway: 9.2 months\n"
            "Revenue growth: 250%\nARR: $1.0M\nPre-money valuation: $25M"
        )
        assert c1["payback_consistency"].status is CheckStatus.PASS
        assert c1["payback_level"].status is CheckStatus.FAIL
        assert c1["runway_consistency"].status is CheckStatus.WARN
        assert c1["runway_level"].status is CheckStatus.WARN
        assert c1["growth_sanity"].status is CheckStatus.WARN
        assert c1["valuation_multiple"].status is CheckStatus.WARN

        c2 = _check_map(
            "Gross margin: 115%\nRevenue growth: -15%\nTAM: $100M\nSAM: $500M\nSOM: $600M"
        )
        assert c2["gross_margin_consistency"].status is CheckStatus.FAIL
        assert c2["growth_sanity"].status is CheckStatus.WARN
        assert c2["market_sizing_credibility"].status is CheckStatus.FAIL
        assert c2["missing_core_metrics"].status is CheckStatus.WARN

        c3 = _check_map(
            "MRR: $100,000\nPre-money valuation: $12M\nGross margin: 82%\n"
            "TAM: $1.0B\nSAM: $100M\nSOM: $40M\n\n"
            "| Metric | 2025A |\n|---|---|\n| Revenue | $1.2M |\n| COGS | $0.3M |\n"
        )
        assert c3["gross_margin_consistency"].status is CheckStatus.WARN
        assert c3["valuation_multiple"].status is CheckStatus.PASS
        assert c3["market_sizing_credibility"].status is CheckStatus.WARN

    def test_missing_all_metrics_and_markdown_formatting(self) -> None:
        doc = load_document_from_text(
            "Pure qualitative product vision with no numbers disclosed yet.",
            run_security_scan=False,
        )
        facts = run_financial_checks(doc, metrics=[])
        by_name = {c.name: c for c in facts.checks}
        assert by_name["ltv_cac_ratio"].status is CheckStatus.NOT_APPLICABLE
        assert by_name["missing_core_metrics"].status is CheckStatus.WARN
        assert by_name["missing_core_metrics"].observed == 7.0

        md_empty = format_financial_facts_markdown(facts, Language.EN)
        assert "No structured metrics extracted" in md_empty

        gm_metric = FinancialMetric(
            name=MetricName.GROSS_MARGIN, value=75.0, unit=MetricUnit.PERCENT
        )
        facts_with_m = facts.model_copy(
            update={
                "currency": "EUR",
                "metrics": [
                    FinancialMetric(
                        name=MetricName.ARR,
                        value=1_500_000,
                        unit=MetricUnit.CURRENCY,
                        currency="EUR",
                        period="annual",
                        section_id="S1",
                    ),
                    gm_metric,
                    FinancialMetric(name=MetricName.LTV_CAC, value=3.5, unit=MetricUnit.RATIO),
                    FinancialMetric(name=MetricName.RUNWAY, value=18.0, unit=MetricUnit.MONTHS),
                    FinancialMetric(name=MetricName.CUSTOMERS, value=80, unit=MetricUnit.COUNT),
                ],
            }
        )
        md_fr = format_financial_facts_markdown(facts_with_m, Language.FR)
        assert "Métriques extraites" in md_fr
        assert "Contrôles déterministes" in md_fr
        assert "1.50M €" in md_fr
