"""Deterministic financial sanity checks: LTV/CAC, payback, runway, margin, growth, valuation."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from investment_committee.finance.extractor import (
    detect_dominant_currency,
    extract_metrics,
    extract_pnl_snapshot,
)
from investment_committee.schemas import (
    MAX_CITATIONS_PER_ITEM,
    MAX_QUOTE_CHARS,
    CheckStatus,
    Citation,
    FinancialCheck,
    FinancialFacts,
    FinancialMetric,
    Language,
    MetricName,
    MetricUnit,
    Pillar,
    PitchDocument,
    Severity,
)

__all__ = ["format_financial_facts_markdown", "run_financial_checks"]

_TOP_DOWN_RE: Final = re.compile(
    r"(?i)(?:"
    r"\b(?:just\s+|only\s+|seulement\s+|à\s+peine\s+)?(?:0?[.,]\d+|1|2|3|5)\s*%\s*"
    r"(?:of\s+(?:the|a)\b|du\s+march[ée]|d['’]un\s+march[ée]|de\s+ce\s+march[ée])|"
    r"\bcaptur(?:e|ing|er)\s+(?:0?[.,]\d+|1|2)\s*%|"
    r"\b\d+(?:[.,]\d+)?\s*trillions?\b"
    r")"
)
_BOTTOM_UP_RE: Final = re.compile(
    r"(?i)(?:"
    r"\bbottom[- ]up\b|\bapproche\s+ascendante\b|"
    r"\b\d[\d\s,.]*\s*(?:customers?|accounts?|companies|enterprises?|clients?|entreprises?|sites?)"
    r"\s*(?:[×x*]|at\s+|à\s+)\s*(?:\$|€|£|\d)"
    r")"
)


def _citations_from_metrics(*metrics: FinancialMetric | None) -> list[Citation]:
    seen: set[tuple[str, str]] = set()
    result: list[Citation] = []
    for metric in metrics:
        if metric is None or not metric.section_id or not metric.raw_text:
            continue
        key = (metric.section_id, metric.raw_text)
        if key in seen:
            continue
        seen.add(key)
        result.append(Citation(section_id=metric.section_id, quote=metric.raw_text, verified=False))
        if len(result) >= MAX_CITATIONS_PER_ITEM:
            break
    return result


def _monthly_arpu(arpu_metric: FinancialMetric) -> float:
    if arpu_metric.period == "annual":
        return arpu_metric.value / 12.0
    return arpu_metric.value


def _monthly_churn_pct(churn_metric: FinancialMetric) -> float:
    if churn_metric.period == "annual":
        annual_rate = min(max(churn_metric.value / 100.0, 0.0), 0.999)
        return float((1.0 - (1.0 - annual_rate) ** (1.0 / 12.0)) * 100.0)
    return churn_metric.value


def _fmt_money(amount: float, currency: str | None) -> str:
    sym = {"USD": "$", "EUR": "€", "GBP": "£"}.get(currency or "", "")
    abs_val = abs(amount)
    if abs_val >= 1_000_000_000:
        formatted = f"{amount / 1_000_000_000:.2f}B"
    elif abs_val >= 1_000_000:
        formatted = f"{amount / 1_000_000:.2f}M"
    elif abs_val >= 10_000:
        formatted = f"{amount:,.0f}"
    else:
        formatted = f"{amount:,.2f}".rstrip("0").rstrip(".")
    if sym == "€":
        return f"{formatted} €"
    if sym:
        return f"{sym}{formatted}"
    return f"{formatted} {currency}".strip()


def run_financial_checks(
    doc: PitchDocument,
    metrics: Sequence[FinancialMetric] | None = None,
) -> FinancialFacts:
    """Run all deterministic arithmetic & plausibility checks over ``doc`` and ``metrics``."""
    resolved_metrics = list(metrics) if metrics is not None else extract_metrics(doc)
    currency = detect_dominant_currency(doc)
    if currency is None:
        currency = next((m.currency for m in resolved_metrics if m.currency), None)

    by_name: dict[MetricName, FinancialMetric] = {}
    for m in resolved_metrics:
        by_name.setdefault(m.name, m)

    cac = by_name.get(MetricName.CAC)
    ltv = by_name.get(MetricName.LTV)
    ltv_cac = by_name.get(MetricName.LTV_CAC)
    payback = by_name.get(MetricName.PAYBACK)
    arpu = by_name.get(MetricName.ARPU)
    gm = by_name.get(MetricName.GROSS_MARGIN)
    churn = by_name.get(MetricName.CHURN)
    cash = by_name.get(MetricName.CASH)
    burn = by_name.get(MetricName.NET_BURN)
    runway = by_name.get(MetricName.RUNWAY)
    arr = by_name.get(MetricName.ARR)
    mrr = by_name.get(MetricName.MRR)
    revenue = by_name.get(MetricName.REVENUE)
    growth = by_name.get(MetricName.REVENUE_GROWTH)
    pre_money = by_name.get(MetricName.PRE_MONEY_VALUATION)
    tam = by_name.get(MetricName.TAM)
    sam = by_name.get(MetricName.SAM)
    som = by_name.get(MetricName.SOM)

    pnl = extract_pnl_snapshot(doc)
    checks: list[FinancialCheck] = []

    # --- 1. ltv_cac_ratio ---
    observed_ratio: float | None = None
    if ltv_cac is not None:
        observed_ratio = ltv_cac.value
    elif ltv is not None and cac is not None and cac.value > 0:
        observed_ratio = ltv.value / cac.value

    if observed_ratio is None:
        checks.append(
            FinancialCheck(
                name="ltv_cac_ratio",
                label="LTV/CAC Benchmark (>= 3.0x)",
                status=CheckStatus.NOT_APPLICABLE,
                detail="Neither LTV/CAC ratio nor both LTV and CAC were disclosed.",
                pillar=Pillar.UNIT_ECONOMICS,
                severity=Severity.LOW,
                threshold=3.0,
            )
        )
    elif observed_ratio < 1.0:
        checks.append(
            FinancialCheck(
                name="ltv_cac_ratio",
                label="LTV/CAC Benchmark (>= 3.0x)",
                status=CheckStatus.FAIL,
                detail=(
                    f"LTV/CAC is {observed_ratio:.2f}x (< 1.0x): each customer destroys capital."
                ),
                pillar=Pillar.UNIT_ECONOMICS,
                severity=Severity.CRITICAL,
                observed=round(observed_ratio, 2),
                threshold=3.0,
                citations=_citations_from_metrics(ltv_cac, ltv, cac),
            )
        )
    elif observed_ratio < 3.0:
        checks.append(
            FinancialCheck(
                name="ltv_cac_ratio",
                label="LTV/CAC Benchmark (>= 3.0x)",
                status=CheckStatus.WARN,
                detail=f"LTV/CAC is {observed_ratio:.2f}x (below institutional 3.0x target).",
                pillar=Pillar.UNIT_ECONOMICS,
                severity=Severity.MEDIUM,
                observed=round(observed_ratio, 2),
                threshold=3.0,
                citations=_citations_from_metrics(ltv_cac, ltv, cac),
            )
        )
    else:
        checks.append(
            FinancialCheck(
                name="ltv_cac_ratio",
                label="LTV/CAC Benchmark (>= 3.0x)",
                status=CheckStatus.PASS,
                detail=f"Reported LTV/CAC of {observed_ratio:.2f}x meets the >= 3.0x benchmark.",
                pillar=Pillar.UNIT_ECONOMICS,
                severity=Severity.LOW,
                observed=round(observed_ratio, 2),
                threshold=3.0,
                citations=_citations_from_metrics(ltv_cac, ltv, cac),
            )
        )

    # --- 2. ltv_cac_consistency ---
    theo_ltv: float | None = None
    if (
        arpu is not None
        and gm is not None
        and churn is not None
        and gm.value > 0
        and _monthly_churn_pct(churn) > 0
    ):
        arpu_mo = _monthly_arpu(arpu)
        churn_mo_pct = _monthly_churn_pct(churn)
        theo_ltv = arpu_mo * (gm.value / 100.0) / (churn_mo_pct / 100.0)

    if theo_ltv is not None and (
        ltv is not None or (ltv_cac is not None and cac is not None and cac.value > 0)
    ):
        gaps: list[float] = []
        details: list[str] = []
        true_ratio = (theo_ltv / cac.value) if (cac is not None and cac.value > 0) else None
        if ltv is not None and theo_ltv > 0:
            ltv_gap = abs(ltv.value - theo_ltv) / theo_ltv
            gaps.append(ltv_gap)
            details.append(
                f"Claimed LTV={_fmt_money(ltv.value, currency)} vs formula "
                f"ARPU_mo*GM/churn={_fmt_money(theo_ltv, currency)} ({ltv_gap * 100:.0f}% gap)"
            )
        if ltv_cac is not None and true_ratio is not None and true_ratio > 0:
            ratio_gap = abs(ltv_cac.value - true_ratio) / true_ratio
            gaps.append(ratio_gap)
            details.append(
                f"Claimed LTV/CAC={ltv_cac.value:.2f}x vs recomputed {true_ratio:.2f}x "
                f"({ratio_gap * 100:.0f}% gap)"
            )
        max_gap = max(gaps) if gaps else 0.0
        detail_str = "; ".join(details)
        if max_gap > 0.30:
            sev = (
                Severity.CRITICAL
                if (max_gap > 0.50 or (true_ratio is not None and true_ratio < 1.5))
                else Severity.HIGH
            )
            checks.append(
                FinancialCheck(
                    name="ltv_cac_consistency",
                    label="LTV & LTV/CAC Formula Consistency",
                    status=CheckStatus.FAIL,
                    detail=f"Unit economics math mismatch: {detail_str}.",
                    pillar=Pillar.UNIT_ECONOMICS,
                    severity=sev,
                    observed=round(true_ratio if true_ratio is not None else theo_ltv, 2),
                    threshold=0.30,
                    citations=_citations_from_metrics(ltv, ltv_cac, cac, arpu, gm, churn),
                )
            )
        elif max_gap > 0.15:
            checks.append(
                FinancialCheck(
                    name="ltv_cac_consistency",
                    label="LTV & LTV/CAC Formula Consistency",
                    status=CheckStatus.WARN,
                    detail=f"Minor LTV formula variance: {detail_str}.",
                    pillar=Pillar.UNIT_ECONOMICS,
                    severity=Severity.MEDIUM,
                    observed=round(true_ratio if true_ratio is not None else theo_ltv, 2),
                    threshold=0.30,
                    citations=_citations_from_metrics(ltv, ltv_cac, cac, arpu, gm, churn),
                )
            )
        else:
            checks.append(
                FinancialCheck(
                    name="ltv_cac_consistency",
                    label="LTV & LTV/CAC Formula Consistency",
                    status=CheckStatus.PASS,
                    detail=f"LTV math reconciles within tolerance ({detail_str}).",
                    pillar=Pillar.UNIT_ECONOMICS,
                    severity=Severity.LOW,
                    observed=round(true_ratio if true_ratio is not None else theo_ltv, 2),
                    threshold=0.30,
                    citations=_citations_from_metrics(ltv, ltv_cac, cac, arpu, gm, churn),
                )
            )
    elif ltv is not None and cac is not None and cac.value > 0 and ltv_cac is not None:
        direct_ratio = ltv.value / cac.value
        gap = abs(ltv_cac.value - direct_ratio) / max(direct_ratio, 1e-9)
        if gap > 0.30:
            sev = Severity.CRITICAL if (gap > 0.50 or direct_ratio < 1.5) else Severity.HIGH
            checks.append(
                FinancialCheck(
                    name="ltv_cac_consistency",
                    label="LTV & LTV/CAC Formula Consistency",
                    status=CheckStatus.FAIL,
                    detail=(
                        f"Claimed LTV/CAC={ltv_cac.value:.2f}x contradicts LTV/CAC="
                        f"{direct_ratio:.2f}x ({gap * 100:.0f}% discrepancy)."
                    ),
                    pillar=Pillar.UNIT_ECONOMICS,
                    severity=sev,
                    observed=round(direct_ratio, 2),
                    threshold=0.30,
                    citations=_citations_from_metrics(ltv, cac, ltv_cac),
                )
            )
        elif gap > 0.15:
            checks.append(
                FinancialCheck(
                    name="ltv_cac_consistency",
                    label="LTV & LTV/CAC Formula Consistency",
                    status=CheckStatus.WARN,
                    detail=(
                        f"Claimed LTV/CAC={ltv_cac.value:.2f}x differs from LTV/CAC="
                        f"{direct_ratio:.2f}x ({gap * 100:.0f}% gap)."
                    ),
                    pillar=Pillar.UNIT_ECONOMICS,
                    severity=Severity.MEDIUM,
                    observed=round(direct_ratio, 2),
                    threshold=0.30,
                    citations=_citations_from_metrics(ltv, cac, ltv_cac),
                )
            )
        else:
            checks.append(
                FinancialCheck(
                    name="ltv_cac_consistency",
                    label="LTV & LTV/CAC Formula Consistency",
                    status=CheckStatus.PASS,
                    detail=f"LTV/CAC ({direct_ratio:.2f}x) matches reported {ltv_cac.value:.2f}x.",
                    pillar=Pillar.UNIT_ECONOMICS,
                    severity=Severity.LOW,
                    observed=round(direct_ratio, 2),
                    threshold=0.30,
                    citations=_citations_from_metrics(ltv, cac, ltv_cac),
                )
            )
    else:
        checks.append(
            FinancialCheck(
                name="ltv_cac_consistency",
                label="LTV & LTV/CAC Formula Consistency",
                status=CheckStatus.NOT_APPLICABLE,
                detail="Insufficient inputs (ARPU, gross margin, churn) to cross-check LTV math.",
                pillar=Pillar.UNIT_ECONOMICS,
                severity=Severity.LOW,
            )
        )

    # --- 3. payback_consistency & payback_level ---
    theo_payback: float | None = None
    if cac is not None and arpu is not None and gm is not None:
        monthly_gp = _monthly_arpu(arpu) * (gm.value / 100.0)
        if monthly_gp > 0:
            theo_payback = cac.value / monthly_gp

    if theo_payback is not None and payback is not None:
        pb_gap = abs(payback.value - theo_payback) / max(theo_payback, 1e-9)
        if pb_gap > 0.30:
            checks.append(
                FinancialCheck(
                    name="payback_consistency",
                    label="CAC Payback Arithmetic Consistency",
                    status=CheckStatus.FAIL,
                    detail=(
                        f"Claimed payback={payback.value:.1f} mo vs recomputed "
                        f"CAC/(ARPU_mo*GM)={theo_payback:.1f} mo ({pb_gap * 100:.0f}% gap)."
                    ),
                    pillar=Pillar.UNIT_ECONOMICS,
                    severity=Severity.HIGH,
                    observed=round(theo_payback, 1),
                    threshold=round(payback.value, 1),
                    citations=_citations_from_metrics(payback, cac, arpu, gm),
                )
            )
        elif pb_gap > 0.15:
            checks.append(
                FinancialCheck(
                    name="payback_consistency",
                    label="CAC Payback Arithmetic Consistency",
                    status=CheckStatus.WARN,
                    detail=(
                        f"Claimed payback={payback.value:.1f} mo vs recomputed "
                        f"{theo_payback:.1f} mo ({pb_gap * 100:.0f}% variance)."
                    ),
                    pillar=Pillar.UNIT_ECONOMICS,
                    severity=Severity.MEDIUM,
                    observed=round(theo_payback, 1),
                    threshold=round(payback.value, 1),
                    citations=_citations_from_metrics(payback, cac, arpu, gm),
                )
            )
        else:
            checks.append(
                FinancialCheck(
                    name="payback_consistency",
                    label="CAC Payback Arithmetic Consistency",
                    status=CheckStatus.PASS,
                    detail=(
                        f"Claimed payback ({payback.value:.1f} mo) aligns with recomputed "
                        f"{theo_payback:.1f} mo."
                    ),
                    pillar=Pillar.UNIT_ECONOMICS,
                    severity=Severity.LOW,
                    observed=round(theo_payback, 1),
                    threshold=round(payback.value, 1),
                    citations=_citations_from_metrics(payback, cac, arpu, gm),
                )
            )
    else:
        checks.append(
            FinancialCheck(
                name="payback_consistency",
                label="CAC Payback Arithmetic Consistency",
                status=CheckStatus.NOT_APPLICABLE,
                detail=(
                    "Requires CAC, ARPU, gross margin and claimed payback to verify consistency."
                ),
                pillar=Pillar.UNIT_ECONOMICS,
                severity=Severity.LOW,
            )
        )

    eff_payback = (
        max(payback.value, theo_payback)
        if (payback is not None and theo_payback is not None)
        else (theo_payback if theo_payback is not None else (payback.value if payback else None))
    )
    if eff_payback is None:
        checks.append(
            FinancialCheck(
                name="payback_level",
                label="CAC Payback Duration (<= 18 mo)",
                status=CheckStatus.NOT_APPLICABLE,
                detail="CAC payback period could not be determined.",
                pillar=Pillar.UNIT_ECONOMICS,
                severity=Severity.LOW,
                threshold=18.0,
            )
        )
    elif eff_payback <= 18.0:
        checks.append(
            FinancialCheck(
                name="payback_level",
                label="CAC Payback Duration (<= 18 mo)",
                status=CheckStatus.PASS,
                detail=f"Effective CAC payback is {eff_payback:.1f} months (<= 18 months).",
                pillar=Pillar.UNIT_ECONOMICS,
                severity=Severity.LOW,
                observed=round(eff_payback, 1),
                threshold=18.0,
                citations=_citations_from_metrics(payback, cac, arpu, gm),
            )
        )
    elif eff_payback <= 30.0:
        checks.append(
            FinancialCheck(
                name="payback_level",
                label="CAC Payback Duration (<= 18 mo)",
                status=CheckStatus.WARN,
                detail=f"Effective CAC payback is {eff_payback:.1f} months (stretched: 18–30 mo).",
                pillar=Pillar.UNIT_ECONOMICS,
                severity=Severity.MEDIUM,
                observed=round(eff_payback, 1),
                threshold=18.0,
                citations=_citations_from_metrics(payback, cac, arpu, gm),
            )
        )
    else:
        checks.append(
            FinancialCheck(
                name="payback_level",
                label="CAC Payback Duration (<= 18 mo)",
                status=CheckStatus.FAIL,
                detail=(
                    f"Effective CAC payback is {eff_payback:.1f} months "
                    "(> 30 months capital lock-up)."
                ),
                pillar=Pillar.UNIT_ECONOMICS,
                severity=Severity.HIGH,
                observed=round(eff_payback, 1),
                threshold=30.0,
                citations=_citations_from_metrics(payback, cac, arpu, gm),
            )
        )

    # --- 4. runway_consistency & runway_level ---
    theo_runway: float | None = None
    if cash is not None and burn is not None and abs(burn.value) > 0:
        theo_runway = cash.value / abs(burn.value)

    if theo_runway is not None and runway is not None and cash is not None and burn is not None:
        rw_gap = abs(runway.value - theo_runway) / max(theo_runway, 1e-9)
        if rw_gap > 0.25:
            checks.append(
                FinancialCheck(
                    name="runway_consistency",
                    label="Cash Runway Arithmetic (Cash / Net Burn)",
                    status=CheckStatus.FAIL,
                    detail=(
                        f"Claimed runway={runway.value:.1f} mo contradicts "
                        f"Cash ({_fmt_money(cash.value, currency)}) / Net Burn "
                        f"({_fmt_money(abs(burn.value), currency)}/mo) = {theo_runway:.1f} mo "
                        f"({rw_gap * 100:.0f}% discrepancy)."
                    ),
                    pillar=Pillar.FINANCIAL_CONSISTENCY,
                    severity=Severity.CRITICAL,
                    observed=round(theo_runway, 1),
                    threshold=round(runway.value, 1),
                    citations=_citations_from_metrics(runway, cash, burn),
                )
            )
        elif rw_gap > 0.10:
            checks.append(
                FinancialCheck(
                    name="runway_consistency",
                    label="Cash Runway Arithmetic (Cash / Net Burn)",
                    status=CheckStatus.WARN,
                    detail=(
                        f"Claimed runway={runway.value:.1f} mo vs Cash/Burn={theo_runway:.1f} mo "
                        f"({rw_gap * 100:.0f}% variance)."
                    ),
                    pillar=Pillar.FINANCIAL_CONSISTENCY,
                    severity=Severity.MEDIUM,
                    observed=round(theo_runway, 1),
                    threshold=round(runway.value, 1),
                    citations=_citations_from_metrics(runway, cash, burn),
                )
            )
        else:
            checks.append(
                FinancialCheck(
                    name="runway_consistency",
                    label="Cash Runway Arithmetic (Cash / Net Burn)",
                    status=CheckStatus.PASS,
                    detail=(
                        f"Claimed runway ({runway.value:.1f} mo) matches Cash/Burn "
                        f"({theo_runway:.1f} mo)."
                    ),
                    pillar=Pillar.FINANCIAL_CONSISTENCY,
                    severity=Severity.LOW,
                    observed=round(theo_runway, 1),
                    threshold=round(runway.value, 1),
                    citations=_citations_from_metrics(runway, cash, burn),
                )
            )
    else:
        checks.append(
            FinancialCheck(
                name="runway_consistency",
                label="Cash Runway Arithmetic (Cash / Net Burn)",
                status=CheckStatus.NOT_APPLICABLE,
                detail="Requires cash, monthly net burn and claimed runway to cross-check.",
                pillar=Pillar.FINANCIAL_CONSISTENCY,
                severity=Severity.LOW,
            )
        )

    eff_runway = theo_runway if theo_runway is not None else (runway.value if runway else None)
    if eff_runway is None:
        checks.append(
            FinancialCheck(
                name="runway_level",
                label="Available Cash Runway (>= 12 mo)",
                status=CheckStatus.NOT_APPLICABLE,
                detail="Cash runway not disclosed.",
                pillar=Pillar.FINANCIAL_CONSISTENCY,
                severity=Severity.LOW,
                threshold=12.0,
            )
        )
    elif eff_runway < 6.0:
        checks.append(
            FinancialCheck(
                name="runway_level",
                label="Available Cash Runway (>= 12 mo)",
                status=CheckStatus.FAIL,
                detail=(
                    f"Effective cash runway is {eff_runway:.1f} months (< 6 mo insolvency cliff)."
                ),
                pillar=Pillar.FINANCIAL_CONSISTENCY,
                severity=Severity.CRITICAL,
                observed=round(eff_runway, 1),
                threshold=6.0,
                citations=_citations_from_metrics(cash, burn, runway),
            )
        )
    elif eff_runway < 12.0:
        checks.append(
            FinancialCheck(
                name="runway_level",
                label="Available Cash Runway (>= 12 mo)",
                status=CheckStatus.WARN,
                detail=f"Effective cash runway is {eff_runway:.1f} months (tight: 6–12 mo).",
                pillar=Pillar.FINANCIAL_CONSISTENCY,
                severity=Severity.MEDIUM,
                observed=round(eff_runway, 1),
                threshold=12.0,
                citations=_citations_from_metrics(cash, burn, runway),
            )
        )
    else:
        checks.append(
            FinancialCheck(
                name="runway_level",
                label="Available Cash Runway (>= 12 mo)",
                status=CheckStatus.PASS,
                detail=(
                    f"Effective cash runway of {eff_runway:.1f} months provides >= 12 mo buffer."
                ),
                pillar=Pillar.FINANCIAL_CONSISTENCY,
                severity=Severity.LOW,
                observed=round(eff_runway, 1),
                threshold=12.0,
                citations=_citations_from_metrics(cash, burn, runway),
            )
        )

    # --- 5. gross_margin_consistency ---
    if gm is not None and (gm.value < 0.0 or gm.value > 100.0):
        checks.append(
            FinancialCheck(
                name="gross_margin_consistency",
                label="Gross Margin vs P&L Consistency",
                status=CheckStatus.FAIL,
                detail=f"Claimed gross margin ({gm.value:.1f}%) is outside [0%, 100%].",
                pillar=Pillar.FINANCIAL_CONSISTENCY,
                severity=Severity.CRITICAL,
                observed=round(gm.value, 1),
                citations=_citations_from_metrics(gm),
            )
        )
    elif gm is not None and pnl.implied_gross_margins:
        first_period, implied_gm = pnl.implied_gross_margins[0]
        gm_cits = _citations_from_metrics(gm)
        if pnl.section_id and pnl.margin_quote:
            gm_cits.append(
                Citation(section_id=pnl.section_id, quote=pnl.margin_quote, verified=False)
            )
        pp_gap = abs(gm.value - implied_gm)
        if pp_gap > 10.0:
            checks.append(
                FinancialCheck(
                    name="gross_margin_consistency",
                    label="Gross Margin vs P&L Consistency",
                    status=CheckStatus.FAIL,
                    detail=(
                        f"Claimed gross margin ({gm.value:.1f}%) diverges from P&L implied "
                        f"margin in {first_period} ({implied_gm:.1f}%) by {pp_gap:.1f} pp."
                    ),
                    pillar=Pillar.FINANCIAL_CONSISTENCY,
                    severity=Severity.HIGH,
                    observed=round(implied_gm, 1),
                    threshold=round(gm.value, 1),
                    citations=gm_cits[:MAX_CITATIONS_PER_ITEM],
                )
            )
        elif pp_gap > 5.0:
            checks.append(
                FinancialCheck(
                    name="gross_margin_consistency",
                    label="Gross Margin vs P&L Consistency",
                    status=CheckStatus.WARN,
                    detail=(
                        f"Claimed gross margin ({gm.value:.1f}%) differs from P&L implied "
                        f"{implied_gm:.1f}% ({first_period}) by {pp_gap:.1f} pp."
                    ),
                    pillar=Pillar.FINANCIAL_CONSISTENCY,
                    severity=Severity.MEDIUM,
                    observed=round(implied_gm, 1),
                    threshold=round(gm.value, 1),
                    citations=gm_cits[:MAX_CITATIONS_PER_ITEM],
                )
            )
        else:
            checks.append(
                FinancialCheck(
                    name="gross_margin_consistency",
                    label="Gross Margin vs P&L Consistency",
                    status=CheckStatus.PASS,
                    detail=(
                        f"Claimed gross margin ({gm.value:.1f}%) reconciles with P&L table "
                        f"({implied_gm:.1f}% in {first_period})."
                    ),
                    pillar=Pillar.FINANCIAL_CONSISTENCY,
                    severity=Severity.LOW,
                    observed=round(implied_gm, 1),
                    threshold=round(gm.value, 1),
                    citations=gm_cits[:MAX_CITATIONS_PER_ITEM],
                )
            )
    else:
        checks.append(
            FinancialCheck(
                name="gross_margin_consistency",
                label="Gross Margin vs P&L Consistency",
                status=CheckStatus.NOT_APPLICABLE,
                detail="No P&L COGS / gross-profit table available to cross-check gross margin.",
                pillar=Pillar.FINANCIAL_CONSISTENCY,
                severity=Severity.LOW,
            )
        )

    # --- 6. growth_sanity ---
    max_yoy_pct: float | None = growth.value if growth is not None else None
    growth_cits = _citations_from_metrics(growth)
    growth_context = ""
    if len(pnl.revenue_series) >= 2:
        for idx in range(1, len(pnl.revenue_series)):
            p0, v0 = pnl.revenue_series[idx - 1]
            p1, v1 = pnl.revenue_series[idx]
            if v0 > 0:
                table_yoy = ((v1 / v0) - 1.0) * 100.0
                if max_yoy_pct is None or table_yoy > max_yoy_pct:
                    max_yoy_pct = table_yoy
                    growth_context = f" ({p0} -> {p1}: {v1 / v0:.1f}x)"
                    if pnl.section_id and pnl.revenue_quote:
                        growth_cits = [
                            Citation(
                                section_id=pnl.section_id,
                                quote=pnl.revenue_quote,
                                verified=False,
                            )
                        ]

    if max_yoy_pct is None:
        checks.append(
            FinancialCheck(
                name="growth_sanity",
                label="YoY Revenue Growth Plausibility",
                status=CheckStatus.NOT_APPLICABLE,
                detail="No YoY revenue growth rate or multi-year revenue series found.",
                pillar=Pillar.FINANCIAL_CONSISTENCY,
                severity=Severity.LOW,
            )
        )
    elif max_yoy_pct > 400.0:
        checks.append(
            FinancialCheck(
                name="growth_sanity",
                label="YoY Revenue Growth Plausibility",
                status=CheckStatus.FAIL,
                detail=(
                    f"Peak YoY revenue growth of {max_yoy_pct:.0f}% (> 5x / 400% YoY)"
                    f"{growth_context} indicates hockey-stick projection risk."
                ),
                pillar=Pillar.FINANCIAL_CONSISTENCY,
                severity=Severity.HIGH,
                observed=round(max_yoy_pct, 1),
                threshold=400.0,
                citations=growth_cits[:MAX_CITATIONS_PER_ITEM],
            )
        )
    elif max_yoy_pct >= 200.0:
        checks.append(
            FinancialCheck(
                name="growth_sanity",
                label="YoY Revenue Growth Plausibility",
                status=CheckStatus.WARN,
                detail=(
                    f"Ambitious YoY growth of {max_yoy_pct:.0f}% (3x–5x)"
                    f"{growth_context} requires strong GTM capacity validation."
                ),
                pillar=Pillar.FINANCIAL_CONSISTENCY,
                severity=Severity.LOW,
                observed=round(max_yoy_pct, 1),
                threshold=200.0,
                citations=growth_cits[:MAX_CITATIONS_PER_ITEM],
            )
        )
    elif max_yoy_pct < 0.0:
        checks.append(
            FinancialCheck(
                name="growth_sanity",
                label="YoY Revenue Growth Plausibility",
                status=CheckStatus.WARN,
                detail=f"Revenue is contracting ({max_yoy_pct:.1f}% YoY).",
                pillar=Pillar.FINANCIAL_CONSISTENCY,
                severity=Severity.MEDIUM,
                observed=round(max_yoy_pct, 1),
                threshold=0.0,
                citations=growth_cits[:MAX_CITATIONS_PER_ITEM],
            )
        )
    else:
        checks.append(
            FinancialCheck(
                name="growth_sanity",
                label="YoY Revenue Growth Plausibility",
                status=CheckStatus.PASS,
                detail=(
                    f"YoY growth of {max_yoy_pct:.0f}%{growth_context} is within credible range."
                ),
                pillar=Pillar.FINANCIAL_CONSISTENCY,
                severity=Severity.LOW,
                observed=round(max_yoy_pct, 1),
                threshold=400.0,
                citations=growth_cits[:MAX_CITATIONS_PER_ITEM],
            )
        )

    # --- 7. valuation_multiple ---
    annual_rev_metric = arr or revenue
    annual_rev_val: float | None = (
        annual_rev_metric.value if annual_rev_metric is not None else None
    )
    if annual_rev_val is None and mrr is not None:
        annual_rev_val = mrr.value * 12.0
        annual_rev_metric = mrr

    if pre_money is not None and annual_rev_val is not None and annual_rev_val > 0:
        multiple = pre_money.value / annual_rev_val
        if multiple > 40.0:
            checks.append(
                FinancialCheck(
                    name="valuation_multiple",
                    label="Pre-Money Valuation / ARR Multiple",
                    status=CheckStatus.FAIL,
                    detail=(
                        f"Implied valuation multiple is {multiple:.1f}x ARR/Revenue "
                        f"({_fmt_money(pre_money.value, currency)} / "
                        f"{_fmt_money(annual_rev_val, currency)} > 40x)."
                    ),
                    pillar=Pillar.FINANCIAL_CONSISTENCY,
                    severity=Severity.HIGH,
                    observed=round(multiple, 1),
                    threshold=40.0,
                    citations=_citations_from_metrics(pre_money, annual_rev_metric),
                )
            )
        elif multiple >= 20.0:
            checks.append(
                FinancialCheck(
                    name="valuation_multiple",
                    label="Pre-Money Valuation / ARR Multiple",
                    status=CheckStatus.WARN,
                    detail=(
                        f"Implied valuation multiple is {multiple:.1f}x ARR/Revenue "
                        "(rich: 20x–40x)."
                    ),
                    pillar=Pillar.FINANCIAL_CONSISTENCY,
                    severity=Severity.MEDIUM,
                    observed=round(multiple, 1),
                    threshold=20.0,
                    citations=_citations_from_metrics(pre_money, annual_rev_metric),
                )
            )
        else:
            checks.append(
                FinancialCheck(
                    name="valuation_multiple",
                    label="Pre-Money Valuation / ARR Multiple",
                    status=CheckStatus.PASS,
                    detail=(
                        f"Implied valuation multiple of {multiple:.1f}x ARR/Revenue "
                        "is disciplined (< 20x)."
                    ),
                    pillar=Pillar.FINANCIAL_CONSISTENCY,
                    severity=Severity.LOW,
                    observed=round(multiple, 1),
                    threshold=20.0,
                    citations=_citations_from_metrics(pre_money, annual_rev_metric),
                )
            )
    else:
        checks.append(
            FinancialCheck(
                name="valuation_multiple",
                label="Pre-Money Valuation / ARR Multiple",
                status=CheckStatus.NOT_APPLICABLE,
                detail="Pre-money valuation or annual revenue not both disclosed.",
                pillar=Pillar.FINANCIAL_CONSISTENCY,
                severity=Severity.LOW,
            )
        )

    # --- 8. market_sizing_credibility ---
    hierarchy_violations: list[str] = []
    if tam is not None and sam is not None and tam.value < sam.value:
        hierarchy_violations.append(
            f"TAM ({_fmt_money(tam.value, currency)}) < SAM ({_fmt_money(sam.value, currency)})"
        )
    if sam is not None and som is not None and sam.value < som.value:
        hierarchy_violations.append(
            f"SAM ({_fmt_money(sam.value, currency)}) < SOM ({_fmt_money(som.value, currency)})"
        )
    if tam is not None and som is not None and tam.value < som.value:
        hierarchy_violations.append(
            f"TAM ({_fmt_money(tam.value, currency)}) < SOM ({_fmt_money(som.value, currency)})"
        )

    top_down_cit: Citation | None = None
    has_bottom_up = False
    for section in doc.sections:
        if _BOTTOM_UP_RE.search(section.text):
            has_bottom_up = True
        if top_down_cit is None:
            for line in section.text.splitlines():
                if _TOP_DOWN_RE.search(line):
                    top_down_cit = Citation(
                        section_id=section.id,
                        quote=line.strip()[:MAX_QUOTE_CHARS],
                        verified=False,
                    )
                    break

    mkt_cits = _citations_from_metrics(tam, sam, som)
    if top_down_cit is not None and len(mkt_cits) < MAX_CITATIONS_PER_ITEM:
        mkt_cits.append(top_down_cit)

    if hierarchy_violations:
        checks.append(
            FinancialCheck(
                name="market_sizing_credibility",
                label="TAM / SAM / SOM Hierarchy & Sizing Methodology",
                status=CheckStatus.FAIL,
                detail="Invalid market sizing hierarchy: " + "; ".join(hierarchy_violations) + ".",
                pillar=Pillar.MARKET,
                severity=Severity.HIGH,
                citations=mkt_cits,
            )
        )
    elif top_down_cit is not None and not has_bottom_up:
        checks.append(
            FinancialCheck(
                name="market_sizing_credibility",
                label="TAM / SAM / SOM Hierarchy & Sizing Methodology",
                status=CheckStatus.WARN,
                detail=(
                    "Market sizing relies on top-down percentage capture "
                    "without bottom-up ICP x ACV math."
                ),
                pillar=Pillar.MARKET,
                severity=Severity.MEDIUM,
                citations=mkt_cits,
            )
        )
    elif sam is not None and som is not None and sam.value > 0 and (som.value / sam.value) > 0.25:
        som_share = (som.value / sam.value) * 100.0
        checks.append(
            FinancialCheck(
                name="market_sizing_credibility",
                label="TAM / SAM / SOM Hierarchy & Sizing Methodology",
                status=CheckStatus.WARN,
                detail=(
                    f"SOM represents {som_share:.1f}% of SAM (> 25% near-term share assumption)."
                ),
                pillar=Pillar.MARKET,
                severity=Severity.MEDIUM,
                observed=round(som_share, 1),
                threshold=25.0,
                citations=mkt_cits,
            )
        )
    elif tam is not None or sam is not None or som is not None or has_bottom_up:
        checks.append(
            FinancialCheck(
                name="market_sizing_credibility",
                label="TAM / SAM / SOM Hierarchy & Sizing Methodology",
                status=CheckStatus.PASS,
                detail="Market sizing hierarchy is coherent"
                + (" and backed by bottom-up math." if has_bottom_up else "."),
                pillar=Pillar.MARKET,
                severity=Severity.LOW,
                citations=mkt_cits,
            )
        )
    else:
        checks.append(
            FinancialCheck(
                name="market_sizing_credibility",
                label="TAM / SAM / SOM Hierarchy & Sizing Methodology",
                status=CheckStatus.NOT_APPLICABLE,
                detail="No explicit TAM/SAM/SOM figures found.",
                pillar=Pillar.MARKET,
                severity=Severity.LOW,
            )
        )

    # --- 9. missing_core_metrics ---
    core_slots: tuple[tuple[str, bool], ...] = (
        ("CAC", cac is not None),
        ("LTV", ltv is not None),
        ("gross_margin", gm is not None),
        ("cash", cash is not None),
        ("net_burn", burn is not None),
        ("runway", runway is not None),
        ("arr/revenue", any(x is not None for x in (arr, revenue, mrr))),
    )
    missing = [label for label, present in core_slots if not present]
    if len(missing) > 3:
        checks.append(
            FinancialCheck(
                name="missing_core_metrics",
                label="Core Financial Disclosure Completeness",
                status=CheckStatus.WARN,
                detail=f"Missing {len(missing)}/7 core metrics: {', '.join(missing)}.",
                pillar=Pillar.FINANCIAL_CONSISTENCY,
                severity=Severity.MEDIUM,
                observed=float(len(missing)),
                threshold=3.0,
            )
        )
    else:
        missing_str = ", ".join(missing)
        checks.append(
            FinancialCheck(
                name="missing_core_metrics",
                label="Core Financial Disclosure Completeness",
                status=CheckStatus.PASS,
                detail=(
                    "All 7 core metrics disclosed."
                    if not missing
                    else f"{7 - len(missing)}/7 core metrics disclosed (missing: {missing_str})."
                ),
                pillar=Pillar.FINANCIAL_CONSISTENCY,
                severity=Severity.LOW,
                observed=float(len(missing)),
                threshold=3.0,
            )
        )

    return FinancialFacts(metrics=resolved_metrics, checks=checks, currency=currency)


def format_financial_facts_markdown(
    facts: FinancialFacts,
    language: Language = Language.EN,
) -> str:
    """Format :class:`FinancialFacts` as compact Markdown for agent system prompts."""
    lines: list[str] = []
    if facts.metrics:
        lines.append(
            "### Extracted Metrics" if language is Language.EN else "### Métriques extraites"
        )
        for m in facts.metrics:
            if m.unit is MetricUnit.CURRENCY:
                val_str = _fmt_money(m.value, m.currency or facts.currency)
            elif m.unit is MetricUnit.PERCENT:
                val_str = f"{m.value:.1f}%"
            elif m.unit is MetricUnit.RATIO:
                val_str = f"{m.value:.2f}x"
            elif m.unit is MetricUnit.MONTHS:
                val_str = f"{m.value:.1f} mo"
            else:
                val_str = f"{m.value:g}"
            period_str = f" ({m.period})" if m.period else ""
            sec_str = f" [{m.section_id}]" if m.section_id else ""
            lines.append(f"- `{m.name.value}`{period_str}: **{val_str}**{sec_str}")
    else:
        lines.append("- No structured metrics extracted.")

    lines.append("")
    lines.append(
        "### Deterministic Checks" if language is Language.EN else "### Contrôles déterministes"
    )
    for c in facts.checks:
        badge = c.status.value.upper()
        lines.append(
            f"- [{badge}] `{c.name}` ({c.pillar.value}, severity={c.severity.value}): {c.detail}"
        )
    return "\n".join(lines)
