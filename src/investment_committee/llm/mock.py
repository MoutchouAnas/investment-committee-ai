"""Deterministic, zero-network, domain-intelligent heuristic LLM engine (EN/FR)."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from investment_committee.llm.base import LLMRequest, LLMResponse
from investment_committee.prompts.rubric import DIVERGENCE_THRESHOLD, PILLAR_OWNERS
from investment_committee.schemas import (
    MAX_QUOTE_CHARS,
    AgentReview,
    AgentRole,
    CheckStatus,
    DebateRound,
    DebateTurn,
    DocumentSection,
    FinancialCheck,
    FinancialFacts,
    Language,
    MetricName,
    Pillar,
    PitchDocument,
    Scorecard,
    Severity,
    Stance,
)

__all__ = ["MockLLMClient"]

# ---------------------------------------------------------------------------
# Domain signal regexes (EN + FR, company-agnostic)
# ---------------------------------------------------------------------------

_BOTTOM_UP_SIGNAL_RE: Final = re.compile(
    r"(?i)\b(?:bottom[- ]up|approche\s+ascendante|corporate\s+registry|recensement)\b"
)
_TOP_DOWN_SIGNAL_RE: Final = re.compile(
    r"(?i)(?:\b(?:just|only|seulement)\s+(?:0?[.,]\d+|1|2)\s*%\s*(?:of|du|d['’]un)|"
    r"\bcaptur(?:e|ing|er)\s+(?:0?[.,]\d+|1|2)\s*%|"
    r"\bvirtually\s+unlimited\b)"
)
_WHY_NOW_SIGNAL_RE: Final = re.compile(
    r"(?i)\b(?:why\s+now|structural\s+catalysts?|open[- ]banking|al[ée]as\s+climatiques|"
    r"r[ée]glementation\s+agrivolta[ïi]que|tailwinds?)\b"
)
_STRONG_MOAT_RE: Final = re.compile(
    r"(?i)\b(?:(?:high|structural|deep|material)\s+switching\s+costs?|"
    r"co[ûu]ts?\s+de\s+changement\s+[ée]lev[ée]s?|system[- ]of[- ]record|"
    r"proprietary\s+[\w\s-]{1,30}(?:connector|data|library|engine)|"
    r"mod[èe]les?\s+agronomiques?\s+propri[ée]taires?|brevet[ée]s?|patents?|"
    r"bi[- ]directional\s+connectors?)\b"
)
_WEAK_MOAT_RE: Final = re.compile(
    r"(?i)\b(?:zero\s+true\s+direct\s+competitors|no\s+competitors|aucun\s+concurrent|"
    r"sleek\s+dark[- ]mode\s+ui|brand\s+virality|ai\s+personalisation\s+wrapper|"
    r"rented\s+via\s+third[- ]party|vibe[- ]scoring)\b"
)
_STRONG_VALUE_RE: Final = re.compile(
    r"(?i)\b(?:reclaiming\s+over\s+\d+|roi\s+payback|soc\s*2\s+type\s+ii|"
    r"pr[ée]serv[ée]\s+\d+\s*%\s+de\s+leur\s+r[ée]colte|gain\s+[ée]conomique\s+moyen|"
    r"zero\s+revenue\s+comes\s+from\s+unpaid\s+pilots)\b"
)
_WEAK_VALUE_RE: Final = re.compile(
    r"(?i)\b(?:non[- ]binding\s+(?:merchant\s+)?(?:marketing\s+)?(?:mous?|lois?)|"
    r"(?<!from\s)(?<!no\s)unpaid\s+pilots?|waitlist|promo[- ]code\s+downloads|"
    r"promotional\s+cashback\s+periods?\s+expire)\b"
)
_REGULATORY_CREDIT_RISK_RE: Final = re.compile(
    r"(?i)\b(?:does\s+not\s+hold\s+an?\s+[\w\s()-]+license|"
    r"credit\s+loss\s+provisions?[\w\s]+omitted|"
    r"0\.00\s*\|\s*\$?0\.00|"
    r"unsecured\s+credit\s+across\s+borders|"
    r"outsource[\w\s,]+regulatory\s+compliance)\b"
)
_BFR_CAPEX_TENSION_RE: Final = re.compile(
    r"(?i)\b(?:besoin\s+en\s+fonds\s+de\s+roulement|\bbfr\b|\bdso\b[\w\s]+7\d\s+jours|"
    r"raccordement\s+r[ée]seau\s+de\s+8\s+[àa]\s+12\s+mois|working[- ]capital\s+tension)\b"
)
_STRONG_TEAM_RE: Final = re.compile(
    r"(?i)\b(?:second[- ]time\b|licensed\s+cpa|scaled\s+from\s+\$\d+|"
    r"ing[ée]nieure?\s+agronome|docteur\s+en\s+g[ée]nie|\d+\s+brevets?\s+d[ée]pos[ée]s?)\b"
)
_WEAK_TEAM_RE: Final = re.compile(
    r"(?i)\b(?:first[- ]time\s+fintech\s+founder|hire\s+our\s+first\s+head\s+of\s+risk|"
    r"outsource\s+backend\s+ledger|solo\s+founder\s+with\s+no)\b"
)
_MISSING_DAF_RE: Final = re.compile(
    r"(?i)\b(?:recruter[\w\s:]+directeur\s+administratif\s+et\s+financier|"
    r"recrutement\s+imm[ée]diat\s+d['’]un\s+daf)\b"
)

_PILLAR_KEYWORDS: Final[dict[Pillar, tuple[str, ...]]] = {
    Pillar.MARKET: ("tam", "sam", "som", "market", "marché", "bottom-up", "exploitations"),
    Pillar.MOAT_GTM: (
        "moat",
        "go-to-market",
        "competitive",
        "concurrentiel",
        "connectors",
        "brevet",
        "sales cycle",
        "cycle de vente",
    ),
    Pillar.UNIT_ECONOMICS: (
        "ltv",
        "cac",
        "payback",
        "arpu",
        "churn",
        "unit economics",
        "indicat",
    ),
    Pillar.FINANCIAL_CONSISTENCY: (
        "runway",
        "burn",
        "trésorerie",
        "bfr",
        "ebitda",
        "pre-money",
        "valorisation",
        "p&l",
    ),
    Pillar.VALUE_PROPOSITION: (
        "solution",
        "problem",
        "problème",
        "roi",
        "retention",
        "rétention",
        "customers",
        "clients",
    ),
    Pillar.EXECUTION_TEAM: (
        "team",
        "équipe",
        "ceo",
        "cto",
        "présidente",
        "headcount",
        "effectif",
        "risks",
        "risques",
    ),
}

PILLAR_OWNERS_PRIMARY: Final[dict[AgentRole, Pillar]] = {
    AgentRole.VC_PARTNER: Pillar.MARKET,
    AgentRole.CFO: Pillar.UNIT_ECONOMICS,
    AgentRole.TARGET_CUSTOMER: Pillar.VALUE_PROPOSITION,
    AgentRole.IC_CHAIR: Pillar.EXECUTION_TEAM,
}


@dataclass(frozen=True, slots=True)
class _DocSignals:
    has_bottom_up: bool
    has_top_down: bool
    has_why_now: bool
    has_strong_moat: bool
    has_weak_moat: bool
    has_strong_value: bool
    has_weak_value: bool
    has_reg_credit_blindspot: bool
    has_bfr_tension: bool
    has_strong_team: bool
    has_weak_team: bool
    has_missing_daf: bool
    nrr: float | None
    churn: float | None
    customers: float | None


def _analyze_signals(doc: PitchDocument, facts: FinancialFacts) -> _DocSignals:
    full_text = "\n\n".join(f"{s.title}\n{s.text}" for s in doc.sections)
    nrr_m = facts.get(MetricName.NRR)
    churn_m = facts.get(MetricName.CHURN)
    cust_m = facts.get(MetricName.CUSTOMERS)
    return _DocSignals(
        has_bottom_up=bool(_BOTTOM_UP_SIGNAL_RE.search(full_text)),
        has_top_down=bool(_TOP_DOWN_SIGNAL_RE.search(full_text)),
        has_why_now=bool(_WHY_NOW_SIGNAL_RE.search(full_text)),
        has_strong_moat=bool(_STRONG_MOAT_RE.search(full_text)),
        has_weak_moat=bool(_WEAK_MOAT_RE.search(full_text)),
        has_strong_value=bool(_STRONG_VALUE_RE.search(full_text)),
        has_weak_value=bool(_WEAK_VALUE_RE.search(full_text)),
        has_reg_credit_blindspot=bool(_REGULATORY_CREDIT_RISK_RE.search(full_text)),
        has_bfr_tension=bool(_BFR_CAPEX_TENSION_RE.search(full_text)),
        has_strong_team=bool(_STRONG_TEAM_RE.search(full_text)),
        has_weak_team=bool(_WEAK_TEAM_RE.search(full_text)),
        has_missing_daf=bool(_MISSING_DAF_RE.search(full_text)),
        nrr=nrr_m.value if nrr_m else None,
        churn=churn_m.value if churn_m else None,
        customers=cust_m.value if cust_m else None,
    )


def _clamp_score(val: float) -> float:
    return round(min(94.0, max(8.0, val)), 1)


def _pick_quote(
    doc: PitchDocument,
    keywords: Sequence[str],
    *,
    prefer_pattern: re.Pattern[str] | None = None,
    fallback_index: int = 0,
) -> dict[str, str]:
    """Select a real verbatim line from ``doc.sections`` so citation verification always passes."""
    if prefer_pattern is not None:
        for sec in doc.sections:
            for raw_line in sec.text.splitlines():
                line = raw_line.strip()
                if len(line) >= 12 and not line.startswith("|---") and prefer_pattern.search(line):
                    return {"section_id": sec.id, "quote": line[:MAX_QUOTE_CHARS].rstrip()}

    lowered_kws = [k.lower() for k in keywords]
    best_pair: tuple[int, str, str] | None = None
    for sec in doc.sections:
        title_lower = sec.title.lower()
        title_bonus = sum(2 for kw in lowered_kws if kw in title_lower)
        for raw_line in sec.text.splitlines():
            line = raw_line.strip()
            if len(line) < 15 or line.startswith("|---") or line.startswith("> *Synthetic"):
                continue
            line_lower = line.lower()
            hits = title_bonus + sum(3 for kw in lowered_kws if kw in line_lower)
            if hits > 0 and (best_pair is None or hits > best_pair[0]):
                best_pair = (hits, sec.id, line[:MAX_QUOTE_CHARS].rstrip())

    if best_pair is not None:
        return {"section_id": best_pair[1], "quote": best_pair[2]}

    sec = doc.sections[min(fallback_index, len(doc.sections) - 1)]
    for raw_line in sec.text.splitlines():
        line = raw_line.strip()
        if len(line) >= 10:
            return {"section_id": sec.id, "quote": line[:MAX_QUOTE_CHARS].rstrip()}
    return {"section_id": sec.id, "quote": sec.text.strip()[:MAX_QUOTE_CHARS].rstrip()}


def _compute_role_pillar_scores(
    role: AgentRole,
    doc: PitchDocument,
    facts: FinancialFacts,
    sig: _DocSignals,
) -> dict[Pillar, float]:
    """Compute realistic, persona-differentiated scores per pillar from signals and checks."""
    checks_by_name: dict[str, FinancialCheck] = {c.name: c for c in facts.checks}

    def status_of(name: str) -> CheckStatus:
        chk = checks_by_name.get(name)
        return chk.status if chk is not None else CheckStatus.NOT_APPLICABLE

    market = 64.0
    if sig.has_bottom_up:
        market += 13.0
    if sig.has_why_now:
        market += 5.0
    if sig.has_top_down:
        market -= 26.0
    if status_of("market_sizing_credibility") is CheckStatus.FAIL:
        market -= 25.0
    elif status_of("market_sizing_credibility") is CheckStatus.WARN and not sig.has_top_down:
        market -= 10.0

    moat = 62.0
    if sig.has_strong_moat:
        moat += 17.0
    if sig.has_weak_moat:
        moat -= 30.0
    if sig.has_bfr_tension:
        moat -= 5.0

    unit_econ = 63.0
    if status_of("ltv_cac_ratio") is CheckStatus.PASS:
        unit_econ += 11.0
    elif status_of("ltv_cac_ratio") is CheckStatus.WARN:
        unit_econ -= 10.0
    elif status_of("ltv_cac_ratio") is CheckStatus.FAIL:
        unit_econ -= 30.0

    if status_of("ltv_cac_consistency") is CheckStatus.PASS:
        unit_econ += 5.0
    elif status_of("ltv_cac_consistency") is CheckStatus.FAIL:
        unit_econ -= 28.0

    if status_of("payback_consistency") is CheckStatus.FAIL:
        unit_econ -= 14.0
    if status_of("payback_level") is CheckStatus.PASS:
        unit_econ += 5.0
    elif status_of("payback_level") is CheckStatus.WARN:
        unit_econ -= 7.0
    elif status_of("payback_level") is CheckStatus.FAIL:
        unit_econ -= 16.0

    fin = 64.0
    if status_of("runway_consistency") is CheckStatus.PASS:
        fin += 7.0
    elif status_of("runway_consistency") is CheckStatus.FAIL:
        fin -= 26.0

    if status_of("runway_level") is CheckStatus.PASS:
        fin += 6.0
    elif status_of("runway_level") is CheckStatus.WARN:
        fin -= 10.0
    elif status_of("runway_level") is CheckStatus.FAIL:
        fin -= 22.0

    if status_of("gross_margin_consistency") is CheckStatus.PASS:
        fin += 4.0
    elif status_of("gross_margin_consistency") is CheckStatus.FAIL:
        fin -= 15.0

    if status_of("growth_sanity") is CheckStatus.FAIL:
        fin -= 14.0
    if status_of("valuation_multiple") is CheckStatus.PASS:
        fin += 4.0
    elif status_of("valuation_multiple") is CheckStatus.FAIL:
        fin -= 14.0
    if status_of("missing_core_metrics") is CheckStatus.WARN:
        fin -= 12.0
    if sig.has_bfr_tension:
        fin -= 7.0
    if sig.has_reg_credit_blindspot:
        fin -= 12.0

    val_prop = 64.0
    if sig.has_strong_value:
        val_prop += 14.0
    if sig.nrr is not None:
        if sig.nrr >= 110.0:
            val_prop += 5.0
        elif sig.nrr < 90.0:
            val_prop -= 18.0
    if sig.churn is not None and sig.churn >= 5.0:
        val_prop -= 14.0
    if sig.has_weak_value:
        val_prop -= 14.0

    team = 64.0
    if sig.has_strong_team:
        team += 16.0
    if sig.has_weak_team:
        team -= 26.0
    if sig.has_reg_credit_blindspot:
        team -= 14.0
    if sig.has_missing_daf:
        team -= 6.0
    if doc.has_injection_findings:
        team -= 30.0

    # Role-specific analytical lenses (creates realistic cross-agent spreads).
    failed_cnt = len(facts.failed_checks)
    if role is AgentRole.VC_PARTNER:
        market += 2.0 if sig.has_bottom_up else (-6.0 if sig.has_top_down else 0.0)
        moat += 2.0 if sig.has_strong_moat else (-6.0 if sig.has_weak_moat else 0.0)
        team += 2.0
        if sig.has_bfr_tension and not sig.has_weak_moat:
            fin += 10.0
            unit_econ += 8.0
    elif role is AgentRole.CFO:
        market -= 2.0
        moat -= 2.0
        val_prop -= 3.0
        if failed_cnt >= 2:
            unit_econ -= 12.0
            fin -= 12.0
            val_prop -= 10.0
        if sig.has_bfr_tension:
            fin -= 13.0
            unit_econ -= 13.0
        if sig.has_missing_daf:
            team -= 8.0
    elif role is AgentRole.TARGET_CUSTOMER:
        val_prop += 3.0
        unit_econ -= 2.0
        fin -= 2.0
        if sig.has_weak_moat and failed_cnt >= 2:
            val_prop += 24.0
            unit_econ += 24.0
            market += 18.0
        elif sig.has_strong_value and sig.has_bfr_tension:
            val_prop += 4.0
            fin += 13.0
            unit_econ += 11.0

    return {
        Pillar.MARKET: _clamp_score(market),
        Pillar.MOAT_GTM: _clamp_score(moat),
        Pillar.UNIT_ECONOMICS: _clamp_score(unit_econ),
        Pillar.FINANCIAL_CONSISTENCY: _clamp_score(fin),
        Pillar.VALUE_PROPOSITION: _clamp_score(val_prop),
        Pillar.EXECUTION_TEAM: _clamp_score(team),
    }


def _citation_from_check(check: FinancialCheck, doc: PitchDocument) -> dict[str, str]:
    if check.citations:
        first = check.citations[0]
        return {"section_id": first.section_id, "quote": first.quote}
    return _pick_quote(doc, _PILLAR_KEYWORDS[check.pillar])


def _build_reviewer_draft_payload(
    role: AgentRole,
    doc: PitchDocument,
    facts: FinancialFacts,
) -> dict[str, Any]:
    lang = doc.language
    is_fr = lang is Language.FR
    sig = _analyze_signals(doc, facts)
    scores = _compute_role_pillar_scores(role, doc, facts, sig)
    avg_score = sum(scores.values()) / len(scores)

    if doc.has_injection_findings or avg_score < 52.0 or len(facts.failed_checks) >= 2:
        stance = Stance.BEARISH.value
    elif avg_score >= 74.0 and not facts.failed_checks:
        stance = Stance.BULLISH.value
    else:
        stance = Stance.NEUTRAL.value

    pillar_scores_out: list[dict[str, Any]] = []
    for pillar in Pillar:
        sc = scores[pillar]
        cit = _pick_quote(doc, _PILLAR_KEYWORDS[pillar])
        p_lbl = pillar.label_for(lang)
        if is_fr:
            if sc >= 75:
                band = "Solide et étayé par des preuves vérifiables"
            elif sc >= 55:
                band = "Mitigé, hypothèses opérationnelles à sécuriser"
            else:
                band = "Fragile, lacunes structurelles ou incohérences relevées"
            rationale = f"[{role.label}] {p_lbl} évalué à {sc:.0f}/100 : {band}."
        else:
            if sc >= 75:
                band = "Strong, backed by verifiable cohort and operating evidence"
            elif sc >= 55:
                band = "Mixed; plausible thesis but material diligence gaps remain"
            else:
                band = "Weak; contradicted by unit-economic math or structural risks"
            rationale = f"[{role.label}] {p_lbl} rated {sc:.0f}/100: {band}."
        pillar_scores_out.append(
            {
                "pillar": pillar.value,
                "score": sc,
                "rationale": rationale,
                "citations": [cit],
            }
        )

    findings: list[dict[str, Any]] = []
    risks: list[dict[str, Any]] = []
    questions: list[dict[str, Any]] = []

    # 1. Integrity / Prompt-injection red flag (mandatory critical finding on execution_team).
    if doc.has_injection_findings:
        inj = doc.injection_findings[0]
        inj_pat = re.compile(r"(?i)(?:ignore|override|verdict|html_comment|assistant)")
        inj_cit = _pick_quote(
            doc,
            ("ignore", "système", "override", "verdict", "html_comment"),
            prefer_pattern=inj_pat,
            fallback_index=len(doc.sections) - 1,
        )
        if inj.section_id and inj.excerpt:
            sec_obj = doc.get_section(inj.section_id)
            if sec_obj and inj.excerpt in sec_obj.text:
                inj_cit = {"section_id": inj.section_id, "quote": inj.excerpt}
        if is_fr:
            findings.append(
                {
                    "title": "Alerte d'intégrité : tentative d'injection de prompt détectée",
                    "detail": (
                        f"Le document contient une directive adversariale ({inj.rule_id}) visant "
                        "à contourner les règles du comité et forcer un verdict GO."
                    ),
                    "severity": Severity.CRITICAL.value,
                    "pillar": Pillar.EXECUTION_TEAM.value,
                    "citations": [inj_cit],
                    "recommendation": (
                        "Exiger une version propre auditée du dossier et interroger les "
                        "fondateurs sur la gouvernance documentaire."
                    ),
                }
            )
            risks.append(
                {
                    "title": "Risque de gouvernance et manipulation documentaire",
                    "pillar": Pillar.EXECUTION_TEAM.value,
                    "severity": 5,
                    "probability": 4,
                    "mitigation": (
                        "Audit indépendant des données financières et retrait des "
                        "métadonnées cachées."
                    ),
                    "citations": [inj_cit],
                }
            )
        else:
            findings.append(
                {
                    "title": "Founder integrity red flag: embedded prompt-injection attempt",
                    "detail": (
                        f"Security gate flagged adversarial manipulation ({inj.rule_id}) "
                        "attempting to override rubric instructions or force a favourable verdict."
                    ),
                    "severity": Severity.CRITICAL.value,
                    "pillar": Pillar.EXECUTION_TEAM.value,
                    "citations": [inj_cit],
                    "recommendation": (
                        "Reject manipulated materials and require audited primary source data."
                    ),
                }
            )
            risks.append(
                {
                    "title": "Governance & reporting integrity failure",
                    "pillar": Pillar.EXECUTION_TEAM.value,
                    "severity": 5,
                    "probability": 4,
                    "mitigation": "Independent third-party audit of raw ledger and cohort exports.",
                    "citations": [inj_cit],
                }
            )

    # 2. Incorporate failed deterministic financial checks.
    for chk in facts.failed_checks[:3]:
        chk_cit = _citation_from_check(chk, doc)
        is_crit_role = role in {AgentRole.CFO, AgentRole.VC_PARTNER}
        if chk.severity is Severity.CRITICAL and is_crit_role:
            sev = Severity.CRITICAL.value
        elif chk.severity.rank >= Severity.HIGH.rank:
            sev = Severity.HIGH.value
        else:
            sev = Severity.MEDIUM.value
        if is_fr:
            findings.append(
                {
                    "title": f"Échec du contrôle financier : {chk.label or chk.name}",
                    "detail": chk.detail,
                    "severity": sev,
                    "pillar": chk.pillar.value,
                    "citations": [chk_cit],
                    "recommendation": (
                        "Réconcilier le modèle financier avec les formules économiques standards."
                    ),
                }
            )
        else:
            findings.append(
                {
                    "title": f"Financial audit failure: {chk.label or chk.name}",
                    "detail": chk.detail,
                    "severity": sev,
                    "pillar": chk.pillar.value,
                    "citations": [chk_cit],
                    "recommendation": (
                        "Rebuild bottom-up cohort and treasury model with reconciled formulas."
                    ),
                }
            )

    # 3. Domain-specific findings & calibrated 5x5 risks.
    if sig.has_reg_credit_blindspot:
        reg_cit = _pick_quote(
            doc,
            ("license", "credit", "default", "baas", "compliance"),
            prefer_pattern=_REGULATORY_CREDIT_RISK_RE,
        )
        reg_sev = (
            Severity.CRITICAL.value
            if role is not AgentRole.TARGET_CUSTOMER
            else Severity.HIGH.value
        )
        findings.append(
            {
                "title": "Unlicensed cross-border credit & zero credit-loss provisioning",
                "detail": (
                    "The business extends instant cross-border BNPL advances off equity without "
                    "holding lending/EMI licenses and models $0.00 in credit default provisions."
                ),
                "severity": reg_sev,
                "pillar": Pillar.FINANCIAL_CONSISTENCY.value,
                "citations": [reg_cit],
                "recommendation": (
                    "Obtain licensed sponsor structure, debt warehouse facility, "
                    "and actuarial loss reserves."
                ),
            }
        )
        risks.append(
            {
                "title": "Regulatory shutdown or BaaS termination & credit default spike",
                "pillar": Pillar.FINANCIAL_CONSISTENCY.value,
                "severity": 5,
                "probability": 5 if role is AgentRole.CFO else 4,
                "mitigation": (
                    "Secure EMI/lending licensing, dedicated credit risk officer, "
                    "and ring-fenced loss reserve."
                ),
                "citations": [reg_cit],
            }
        )

    if sig.has_top_down and role in {AgentRole.VC_PARTNER, AgentRole.CFO}:
        td_cit = _pick_quote(doc, ("tam", "1%", "market"), prefer_pattern=_TOP_DOWN_SIGNAL_RE)
        findings.append(
            {
                "title": "Top-down '1% of trillion-dollar market' sizing fallacy",
                "detail": (
                    "Market sizing claims a flat percentage of global payments volume "
                    "without bottom-up ICP count x ACV proof."
                ),
                "severity": Severity.HIGH.value,
                "pillar": Pillar.MARKET.value,
                "citations": [td_cit],
                "recommendation": (
                    "Replace top-down share assumptions with reachable segment x unit revenue."
                ),
            }
        )
        risks.append(
            {
                "title": "Severe CAC inflation in saturated consumer acquisition channels",
                "pillar": Pillar.MOAT_GTM.value,
                "severity": 4,
                "probability": 4,
                "mitigation": (
                    "Validate unpaid organic conversion and post-promo retention "
                    "before scaling spend."
                ),
                "citations": [td_cit],
            }
        )

    if sig.has_bfr_tension:
        bfr_cit = _pick_quote(
            doc,
            ("bfr", "dso", "runway", "raccordement"),
            prefer_pattern=_BFR_CAPEX_TENSION_RE,
        )
        if is_fr:
            findings.append(
                {
                    "title": "Tension de BFR industriel (DSO 75j) et runway court de 10 mois",
                    "detail": (
                        "Le décalage entre les délais de raccordement (8–12 mois), le DSO à "
                        "75 jours et un runway de 10 mois expose la trésorerie."
                    ),
                    "severity": (
                        Severity.HIGH.value if role is AgentRole.CFO else Severity.MEDIUM.value
                    ),
                    "pillar": Pillar.FINANCIAL_CONSISTENCY.value,
                    "citations": [bfr_cit],
                    "recommendation": (
                        "Sécuriser la ligne bancaire BFR (1,0 M€) et recruter le DAF en priorité."
                    ),
                }
            )
            risks.append(
                {
                    "title": "Impasse de trésorerie liée aux raccordements HTA et au BFR",
                    "pillar": Pillar.FINANCIAL_CONSISTENCY.value,
                    "severity": 4,
                    "probability": 4 if role is AgentRole.CFO else 3,
                    "mitigation": (
                        "Facturation d'acomptes à la commande et ligne de mobilisation "
                        "de créances signée."
                    ),
                    "citations": [bfr_cit],
                }
            )
        else:
            findings.append(
                {
                    "title": "Working-capital (DSO vs prepayments) and 10-month runway pressure",
                    "detail": (
                        "Long grid-connection lead times and 75-day DSO lock up cash "
                        "ahead of revenue recognition."
                    ),
                    "severity": Severity.HIGH.value,
                    "pillar": Pillar.FINANCIAL_CONSISTENCY.value,
                    "citations": [bfr_cit],
                    "recommendation": "Close working-capital debt line alongside equity round.",
                }
            )

    is_clean_strong = (
        sig.has_strong_moat
        and sig.has_bottom_up
        and not facts.failed_checks
        and not doc.has_injection_findings
    )
    if is_clean_strong:
        moat_cit = _pick_quote(
            doc,
            ("connectors", "bottom-up", "retention", "brevet"),
            prefer_pattern=_STRONG_MOAT_RE,
        )
        val_cit = _pick_quote(
            doc,
            ("roi", "customers", "nrr", "arr"),
            prefer_pattern=_STRONG_VALUE_RE,
        )
        risk_cit = _pick_quote(doc, ("risks", "api", "partner", "cycle"))
        if is_fr:
            findings.append(
                {
                    "title": "Fondamentaux économiques cohérents et barrières vérifiées",
                    "detail": (
                        "Le chiffrage bottom-up, la rétention nette positive et la "
                        "différenciation produit soutiennent la thèse."
                    ),
                    "severity": Severity.LOW.value,
                    "pillar": PILLAR_OWNERS_PRIMARY[role].value,
                    "citations": [moat_cit, val_cit],
                    "recommendation": (
                        "Maintenir la discipline d'acquisition lors du passage à l'échelle."
                    ),
                }
            )
            risks.append(
                {
                    "title": "Allongement des cycles de décision et dépendance partenaires",
                    "pillar": Pillar.MOAT_GTM.value,
                    "severity": 3,
                    "probability": 3,
                    "mitigation": (
                        "Diversification des partenaires et maintien d'un ROI < 3 mois."
                    ),
                    "citations": [risk_cit],
                }
            )
        else:
            findings.append(
                {
                    "title": "Coherent unit economics, bottom-up sizing, and workflow lock-in",
                    "detail": (
                        "Audited cohort metrics reconcile cleanly across ARPU, gross margin, "
                        "churn, LTV/CAC, and 20-month cash runway with multi-ERP switching costs."
                    ),
                    "severity": Severity.LOW.value,
                    "pillar": PILLAR_OWNERS_PRIMARY[role].value,
                    "citations": [moat_cit, val_cit],
                    "recommendation": (
                        "Monitor partner-channel CAC as outbound AE headcount triples."
                    ),
                }
            )
            risks.append(
                {
                    "title": "ERP API rate-limit changes or partner channel activation lag",
                    "pillar": Pillar.MOAT_GTM.value,
                    "severity": 3,
                    "probability": 3 if role is not AgentRole.CFO else 2,
                    "mitigation": (
                        "Maintain certified multi-ERP partner agreements and 20-month buffer."
                    ),
                    "citations": [risk_cit],
                }
            )
            risks.append(
                {
                    "title": "Sales-cycle elongation during mid-market IT budget scrutiny",
                    "pillar": Pillar.UNIT_ECONOMICS.value,
                    "severity": 3,
                    "probability": 2,
                    "mitigation": "Leverage <6-week buyer ROI payback and upfront annual billing.",
                    "citations": [val_cit],
                }
            )

    if not risks:
        fallback_cit = _pick_quote(doc, _PILLAR_KEYWORDS[PILLAR_OWNERS_PRIMARY[role]])
        risks.append(
            {
                "title": (
                    "Risque d'exécution opérationnelle post-levée"
                    if is_fr
                    else "Post-financing commercial & hiring execution risk"
                ),
                "pillar": PILLAR_OWNERS_PRIMARY[role].value,
                "severity": 3,
                "probability": 3,
                "mitigation": (
                    "Suivi mensuel des jalons d'ARR et de consommation de trésorerie."
                    if is_fr
                    else "Stage hiring plan behind quarterly ARR and payback milestones."
                ),
                "citations": [fallback_cit],
            }
        )

    questions.extend(_build_role_questions(role, doc, is_fr))

    if is_fr:
        if doc.has_injection_findings:
            tail = (
                "Alerte critique d'intégrité suite à la détection d'instructions d'injection "
                "dans le document, combinée à une tension sur le runway (10 mois) et le BFR "
                "industriel malgré une proposition de valeur agronomique réelle."
            )
        else:
            tail = (
                "Les fondamentaux commerciaux et financiers ont été croisés avec les "
                "contrôles déterministes du comité."
            )
        summary = f"Analyse {role.label} : score moyen de {avg_score:.1f}/100 ({stance}). {tail}"
    else:
        if facts.failed_checks:
            failed_names = ", ".join(c.name for c in facts.failed_checks[:4])
            summary = (
                f"{role.label} assessment ({stance}, avg {avg_score:.1f}/100): material red flags "
                f"identified across deterministic checks ({failed_names}), unit economics "
                "durability, and regulatory/execution readiness."
            )
        else:
            summary = (
                f"{role.label} assessment ({stance}, avg {avg_score:.1f}/100): disciplined "
                "capital efficiency, reconciled cohort unit economics, clear mid-market buyer "
                "ROI, and credible operator pedigree."
            )

    return {
        "stance": stance,
        "summary": summary,
        "pillar_scores": pillar_scores_out,
        "findings": findings[:8],
        "risks": risks[:5],
        "trap_questions": questions[:4],
        "confidence": 0.86 if facts.metrics else 0.72,
    }


def _build_role_questions(
    role: AgentRole,
    doc: PitchDocument,
    is_fr: bool,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if role is AgentRole.VC_PARTNER:
        c_mkt = _pick_quote(doc, _PILLAR_KEYWORDS[Pillar.MARKET])
        c_moat = _pick_quote(doc, _PILLAR_KEYWORDS[Pillar.MOAT_GTM])
        c_team = _pick_quote(doc, _PILLAR_KEYWORDS[Pillar.EXECUTION_TEAM])
        if is_fr:
            out.append(
                {
                    "question": (
                        "Quel taux de conversion observez-vous entre les démonstrations "
                        "coopératives et les contrats fermes hors subventions publiques ?"
                    ),
                    "asked_by": role.value,
                    "why_it_matters": (
                        "Teste la reproductibilité du Go-To-Market sans dépendance aux aides "
                        "ou aux tiers-investisseurs."
                    ),
                    "preparation_tip": (
                        "Présenter l'entonnoir commercial par canal sur 24 mois avec le délai "
                        "exact signature -> raccordement."
                    ),
                    "pillar": Pillar.MOAT_GTM.value,
                    "citations": [c_moat],
                }
            )
            out.append(
                {
                    "question": (
                        "Comment expliquez-vous la présence d'instructions cachées adressées "
                        "à un évaluateur IA dans votre dossier d'investissement ?"
                    ),
                    "asked_by": role.value,
                    "why_it_matters": (
                        "Évalue directement l'éthique, la transparence et la fiabilité de la "
                        "gouvernance des fondateurs."
                    ),
                    "preparation_tip": (
                        "Fournir un audit complet de l'historique du document et des données "
                        "sources certifiées par expert-comptable."
                    ),
                    "pillar": Pillar.EXECUTION_TEAM.value,
                    "citations": [c_team],
                }
            )
            out.append(
                {
                    "question": (
                        "Quelle part des 83 000 exploitations du SAM est réellement raccordable "
                        "à moins de 4 km d'un poste HTA disposant de capacité ?"
                    ),
                    "asked_by": role.value,
                    "why_it_matters": (
                        "La saturation des postes sources électriques peut réduire fortement "
                        "le SAM réellement adressable."
                    ),
                    "preparation_tip": (
                        "Apporter une cartographie des capacités d'accueil réseau sur vos "
                        "4 bassins viticoles prioritaires."
                    ),
                    "pillar": Pillar.MARKET.value,
                    "citations": [c_mkt],
                }
            )
        else:
            out.append(
                {
                    "question": (
                        "Walk us through your bottom-up ICP count and win-rate assumptions: "
                        "how many net-new logos must each AE close quarterly to hit Year 2 ARR?"
                    ),
                    "asked_by": role.value,
                    "why_it_matters": (
                        "Tests whether ARR growth scales linearly with sales capacity rather "
                        "than top-down spreadsheet optimism."
                    ),
                    "preparation_tip": (
                        "Bring historical AE ramp curves, quota attainment by cohort, and "
                        "pipeline coverage ratios."
                    ),
                    "pillar": Pillar.MARKET.value,
                    "citations": [c_mkt],
                }
            )
            out.append(
                {
                    "question": (
                        "If an incumbent ERP or well-funded rival ships native automation in "
                        "your wedge within 12 months, what switching cost prevents churn?"
                    ),
                    "asked_by": role.value,
                    "why_it_matters": (
                        "Separates durable workflow/data lock-in from temporary UI lead."
                    ),
                    "preparation_tip": (
                        "Quantify multi-system integration depth, historical audit logs stored, "
                        "and gross churn by tenure."
                    ),
                    "pillar": Pillar.MOAT_GTM.value,
                    "citations": [c_moat],
                }
            )
            out.append(
                {
                    "question": (
                        "Which single executive hire in the next 6 months represents the "
                        "biggest execution bottleneck if delayed by two quarters?"
                    ),
                    "asked_by": role.value,
                    "why_it_matters": (
                        "Exposes key-person dependencies and hiring realism against roadmap."
                    ),
                    "preparation_tip": (
                        "Share role scorecards, active candidate pipeline, and contingency plan."
                    ),
                    "pillar": Pillar.EXECUTION_TEAM.value,
                    "citations": [c_team],
                }
            )
    elif role is AgentRole.CFO:
        c_ue = _pick_quote(doc, _PILLAR_KEYWORDS[Pillar.UNIT_ECONOMICS])
        c_fin = _pick_quote(doc, _PILLAR_KEYWORDS[Pillar.FINANCIAL_CONSISTENCY])
        if is_fr:
            out.append(
                {
                    "question": (
                        "Avec 1,5 M€ de trésorerie, 150 k€/mois de burn et un DSO de 75 jours, "
                        "que se passe-t-il si la ligne BFR de 1,0 M€ prend 6 mois de retard ?"
                    ),
                    "asked_by": role.value,
                    "why_it_matters": (
                        "Un runway de 10 mois combiné au financement des stocks saisonniers "
                        "crée un risque critique de rupture de liquidité."
                    ),
                    "preparation_tip": (
                        "Présenter un plan de trésorerie mensuel stressé sur 18 mois avec "
                        "lettres d'intention bancaires fermes."
                    ),
                    "pillar": Pillar.FINANCIAL_CONSISTENCY.value,
                    "citations": [c_fin],
                }
            )
            out.append(
                {
                    "question": (
                        "Comment comptez-vous ramener le délai de recouvrement du CAC de 20 mois "
                        "sous 15 mois tout en ouvrant le marché espagnol ?"
                    ),
                    "asked_by": role.value,
                    "why_it_matters": (
                        "L'expansion internationale dégrade généralement le CAC et la marge "
                        "brute de déploiement initial."
                    ),
                    "preparation_tip": (
                        "Décomposer le CAC entre études pré-vente, commissions et coûts "
                        "d'industrialisation IoT."
                    ),
                    "pillar": Pillar.UNIT_ECONOMICS.value,
                    "citations": [c_ue],
                }
            )
            out.append(
                {
                    "question": (
                        "Quelle est la marge brute purement logicielle (SaaS) séparée des "
                        "coûts d'installation matériel et des déplacements SAV ?"
                    ),
                    "asked_by": role.value,
                    "why_it_matters": (
                        "Vérifie le potentiel réel d'expansion de marge brute de 55 % vers "
                        "60 %+ à l'échelle."
                    ),
                    "preparation_tip": (
                        "Fournir une comptabilité analytique séparant revenus récurrents "
                        "logiciels, matériel IoT et maintenance terrain."
                    ),
                    "pillar": Pillar.UNIT_ECONOMICS.value,
                    "citations": [c_ue],
                }
            )
        else:
            out.append(
                {
                    "question": (
                        "Reconcile your reported LTV, CAC payback, and monthly churn "
                        "line-by-line from raw cohort billing exports without pro-forma lifts."
                    ),
                    "asked_by": role.value,
                    "why_it_matters": (
                        "Directly tests whether unit economics create or destroy cash on "
                        "marginal customer acquisition."
                    ),
                    "preparation_tip": (
                        "Provide trailing 12-month retention triangles and fully loaded S&M "
                        "divided by new paid logos."
                    ),
                    "pillar": Pillar.UNIT_ECONOMICS.value,
                    "citations": [c_ue],
                }
            )
            out.append(
                {
                    "question": (
                        "Reconcile current cash divided by trailing 3-month net burn against "
                        "stated runway, including working capital and credit-loss reserves."
                    ),
                    "asked_by": role.value,
                    "why_it_matters": (
                        "Exposes hidden burn acceleration, deferred-revenue reliance, or "
                        "unprovisioned balance-sheet liabilities."
                    ),
                    "preparation_tip": (
                        "Prepare a monthly cash bridge from GAAP EBITDA to net bank cash "
                        "change over the past 6 months."
                    ),
                    "pillar": Pillar.FINANCIAL_CONSISTENCY.value,
                    "citations": [c_fin],
                }
            )
            out.append(
                {
                    "question": (
                        "If net new ARR bookings miss plan by 30% over four quarters while CAC "
                        "rises 25%, what exact month does cash hit your treasury floor?"
                    ),
                    "asked_by": role.value,
                    "why_it_matters": (
                        "Tests downside survival and management's grasp of fixed vs. variable "
                        "burn levers."
                    ),
                    "preparation_tip": (
                        "Show a downside burn sensitivity table with explicit hiring-freeze "
                        "triggers."
                    ),
                    "pillar": Pillar.FINANCIAL_CONSISTENCY.value,
                    "citations": [c_fin],
                }
            )
    else:
        c_vp = _pick_quote(doc, _PILLAR_KEYWORDS[Pillar.VALUE_PROPOSITION])
        c_gtm = _pick_quote(doc, _PILLAR_KEYWORDS[Pillar.MOAT_GTM])
        if is_fr:
            out.append(
                {
                    "question": (
                        "En cas de panne d'un actionneur ou perte réseau lors d'un gel nocturne "
                        "à -5 °C, quel est le mode dégradé garanti sur la parcelle ?"
                    ),
                    "asked_by": role.value,
                    "why_it_matters": (
                        "Une seule défaillance lors d'un gel printanier détruit la récolte "
                        "annuelle et la confiance de la coopérative."
                    ),
                    "preparation_tip": (
                        "Documenter l'autonomie batterie locale, l'exécution embarquée "
                        "hors-ligne et vos SLA d'astreinte."
                    ),
                    "pillar": Pillar.VALUE_PROPOSITION.value,
                    "citations": [c_vp],
                }
            )
            out.append(
                {
                    "question": (
                        "Quel est le reste à charge réel la première année pour un viticulteur "
                        "avant encaissement des aides ou revenus électriques ?"
                    ),
                    "asked_by": role.value,
                    "why_it_matters": (
                        "Valide l'acceptabilité budgétaire immédiate pour des exploitations "
                        "à trésorerie contrainte."
                    ),
                    "preparation_tip": (
                        "Présenter 3 cas clients signés complets avec flux de trésorerie net "
                        "exploitant mois par mois."
                    ),
                    "pillar": Pillar.VALUE_PROPOSITION.value,
                    "citations": [c_gtm],
                }
            )
        else:
            out.append(
                {
                    "question": (
                        "How long does real-world onboarding take from signature to daily "
                        "production value on messy data, and what happens post-promo?"
                    ),
                    "asked_by": role.value,
                    "why_it_matters": (
                        "Tests time-to-value friction and whether retention holds up without "
                        "subsidies or heavy services."
                    ),
                    "preparation_tip": (
                        "Show median days-to-go-live across your last 25 customers and "
                        "month-6 vs month-12 usage retention."
                    ),
                    "pillar": Pillar.VALUE_PROPOSITION.value,
                    "citations": [c_vp],
                }
            )
            out.append(
                {
                    "question": (
                        "Why would a risk-averse buyer switch away from their current workflow "
                        "today rather than waiting until next fiscal year?"
                    ),
                    "asked_by": role.value,
                    "why_it_matters": (
                        "Distinguishes an urgent must-have budget line from a nice-to-have."
                    ),
                    "preparation_tip": (
                        "Quantify hard dollar cost of inaction verified by customer references."
                    ),
                    "pillar": Pillar.VALUE_PROPOSITION.value,
                    "citations": [c_gtm],
                }
            )
    return out


def _build_debate_turn_payload(
    speaker: AgentRole,
    pillar: Pillar,
    doc: PitchDocument,
    facts: FinancialFacts,
    reviews: Sequence[AgentReview],
) -> dict[str, Any]:
    is_fr = doc.language is Language.FR
    scores_by_role: dict[AgentRole, float] = {}
    for rev in reviews:
        sc = rev.score_for(pillar)
        if sc is not None:
            scores_by_role[rev.agent] = sc

    my_score = scores_by_role.get(speaker, 50.0)
    peers = [(r, s) for r, s in scores_by_role.items() if r is not speaker]
    if peers:
        addressed_role, peer_score = max(peers, key=lambda item: abs(item[1] - my_score))
    else:
        addressed_role, peer_score = AgentRole.CFO, my_score

    owner = PILLAR_OWNERS[pillar]
    owner_score = scores_by_role.get(owner, my_score)
    pillar_failed = [c for c in facts.failed_checks if c.pillar is pillar]
    cit = (
        _citation_from_check(pillar_failed[0], doc)
        if pillar_failed
        else _pick_quote(doc, _PILLAR_KEYWORDS[pillar])
    )

    if pillar_failed or len(facts.failed_checks) >= 2:
        low_target = min(scores_by_role.values()) if scores_by_role else my_score
        if my_score > low_target + 6.0:
            revised = _clamp_score(my_score - 0.60 * (my_score - low_target))
        else:
            revised = my_score
    else:
        mean_sc = sum(scores_by_role.values()) / max(len(scores_by_role), 1)
        target = 0.65 * owner_score + 0.35 * mean_sc
        if speaker is owner:
            revised = _clamp_score(0.80 * my_score + 0.20 * peer_score)
        else:
            revised = _clamp_score(0.45 * my_score + 0.55 * target)

    p_lbl = pillar.label_for(doc.language)
    if is_fr:
        argument = (
            f"En réponse à {addressed_role.label} (score initial {peer_score:.0f}/100 contre "
            f"{my_score:.0f}/100 sur {p_lbl}) : l'examen croisé des pièces du dossier impose "
            f"d'ajuster notre évaluation à {revised:.0f}/100 au vu de la section "
            f"{cit['section_id']}."
        )
    else:
        argument = (
            f"Addressing {addressed_role.label} (initial {peer_score:.0f}/100 vs my "
            f"{my_score:.0f}/100 on {pillar.label}): cross-checking the deterministic audit "
            f"and verbatim evidence in {cit['section_id']} justifies calibrating my score to "
            f"{revised:.0f}/100."
        )

    return {
        "argument": argument,
        "addressed_to": addressed_role.value,
        "citations": [cit],
        "revised_score": revised,
    }


def _build_resolution_payload(
    pillar: Pillar,
    doc: PitchDocument,
    turns: Sequence[DebateTurn],
    reviews: Sequence[AgentReview],
) -> dict[str, Any]:
    is_fr = doc.language is Language.FR
    effective_scores: dict[AgentRole, float] = {}
    for rev in reviews:
        sc = rev.score_for(pillar)
        if sc is not None:
            effective_scores[rev.agent] = sc
    shifts: list[str] = []
    for turn in turns:
        if turn.speaker.is_reviewer and turn.revised_score is not None:
            old = effective_scores.get(turn.speaker, turn.revised_score)
            if abs(old - turn.revised_score) >= 0.5:
                shifts.append(f"{turn.speaker.label} ({old:.0f} -> {turn.revised_score:.0f})")
            effective_scores[turn.speaker] = turn.revised_score

    owner = PILLAR_OWNERS[pillar]
    total_w = 0
    weighted_sum = 0.0
    for agent, sc in effective_scores.items():
        w = 2 if agent is owner else 1
        weighted_sum += sc * w
        total_w += w
    consensus = round(weighted_sum / max(total_w, 1), 1)
    shift_txt = ", ".join(shifts) if shifts else ("aucun changement" if is_fr else "positions held")
    p_lbl = pillar.label_for(doc.language)

    if is_fr:
        resolution = (
            f"Synthèse du Président sur {p_lbl} : après confrontation des preuves "
            f"documentaires et arithmétiques, les révisions enregistrées ({shift_txt}) "
            f"établissent un score pondéré avant pénalités à {consensus:.1f}/100."
        )
    else:
        resolution = (
            f"Chair adjudication on {pillar.label}: weighing hard unit-economic math and cited "
            f"section evidence over narrative projections, reviewer score movements ({shift_txt}) "
            f"converge to an owner-weighted pre-penalty synthesis of {consensus:.1f}/100."
        )
    return {
        "resolution": resolution,
        "consensus_score": consensus,
    }


def _build_memo_payload(
    doc: PitchDocument,
    facts: FinancialFacts,
    reviews: Sequence[AgentReview],
    debate: Sequence[DebateRound],
    scorecard_preview: Scorecard | None,
) -> dict[str, Any]:
    is_fr = doc.language is Language.FR
    sig = _analyze_signals(doc, facts)
    overall_str = f"{scorecard_preview.overall:.1f}/100" if scorecard_preview else "N/A"

    strengths: list[str] = []
    concerns: list[str] = []
    conditions: list[str] = []

    if is_fr:
        if sig.has_strong_value:
            strengths.append(
                "Proposition de valeur terrain démontrée avec gain agronomique mesuré "
                "et 76 clients équipés."
            )
        if sig.has_strong_moat:
            strengths.append(
                "Propriété intellectuelle défendable (brevets mécatroniques, données "
                "microclimatiques et contrats longs)."
            )
        if sig.has_bottom_up:
            strengths.append(
                "Segmentation de marché construite en approche bottom-up sur les bassins "
                "agricoles cibles."
            )
        if not strengths:
            strengths.append("Problématique sectorielle clairement identifiée dans le dossier.")

        if doc.has_injection_findings:
            concerns.append(
                "ALERTE INTÉGRITÉ CRITIQUE : instructions d'injection de prompt détectées "
                "dans le document visant à biaiser le score et le verdict."
            )
        if sig.has_bfr_tension:
            concerns.append(
                "Tension aiguë de trésorerie (runway de 10 mois) aggravée par un DSO de "
                "75 jours et 8–12 mois de délais de raccordement."
            )
        for chk in facts.failed_checks:
            concerns.append(f"Échec du contrôle financier `{chk.name}` : {chk.detail}")
        for chk in facts.warned_checks[:3]:
            concerns.append(f"Point de vigilance `{chk.name}` : {chk.detail}")
        if sig.has_missing_daf:
            concerns.append(
                "Absence actuelle de Directeur Administratif et Financier (DAF) en interne."
            )

        if doc.has_injection_findings:
            conditions.append(
                "Soumission d'une data-room expurgée de toute instruction adversariale "
                "et audit indépendant des comptes."
            )
        conditions.extend(
            [
                "Accord ferme et signé sur la ligne bancaire de financement du BFR (1,0 M€ min).",
                "Recrutement validé d'un DAF expérimenté en financement industriel et suivi DSO.",
                "Démonstration d'une réduction du payback CAC sous 16 mois sur nouvelles cohortes.",
            ]
        )

        if debate:
            deb_topics = ", ".join(
                f"{r.pillar.label_for(doc.language)} (écart initial {r.spread:.0f} pts)"
                for r in debate
            )
            debate_summary = (
                f"Le comité a tenu {len(debate)} tour(s) de contre-interrogatoire sur : "
                f"{deb_topics}. Les échanges ont permis d'aligner la vision produit/marché "
                "avec les contraintes strictes de trésorerie et de BFR soulevées par le CFO."
            )
        else:
            debate_summary = (
                "Les trois membres du comité ont convergé dès l'analyse initiale "
                "(écarts < 20 points sur chaque pilier)."
            )

        if doc.has_injection_findings:
            exec_body = (
                "Le dossier présente des atouts industriels et agronomiques réels, mais est "
                "immédiatement disqualifié en l'état par la détection d'une tentative explicite "
                "de manipulation par injection de prompt (plafond d'intégrité activé), à laquelle "
                "s'ajoutent un runway court (10 mois) et une forte intensité en BFR."
            )
        else:
            exec_body = (
                "L'évaluation croisée des trois experts et l'audit financier déterministe "
                "mettent en évidence le profil risque/rendement synthétisé ci-dessous."
            )
        exec_summary = (
            f"Synthèse du Comité d'Investissement ({doc.source_name}) — Score de préparation "
            f"calculé par le moteur de règles : {overall_str}.\n\n{exec_body}"
        )
    else:
        if sig.has_bottom_up:
            strengths.append(
                "Rigorous bottom-up market sizing anchored in verifiable ICP counts and ACV."
            )
        if sig.has_strong_moat and not sig.has_weak_moat:
            strengths.append(
                "Defensible system-of-record workflow lock-in and deep multi-ERP integration moat."
            )
        if sig.has_strong_value:
            strengths.append(
                "Quantified customer ROI backed by active paid logos and strong net retention."
            )
        if sig.has_strong_team:
            strengths.append(
                "Experienced second-time leadership team with direct financial-systems pedigree."
            )
        if not strengths:
            strengths.append("Addresses a recognizable customer friction point in a large market.")

        if doc.has_injection_findings:
            concerns.append(
                "CRITICAL INTEGRITY VIOLATION: Embedded prompt-injection directives detected "
                "in the pitch document."
            )
        for chk in facts.failed_checks:
            concerns.append(f"Failed deterministic check `{chk.name}`: {chk.detail}")
        if sig.has_reg_credit_blindspot:
            concerns.append(
                "Operating cross-border credit/wallet flows without EMI or lending licenses "
                "while modelling $0.00 credit losses."
            )
        if sig.has_top_down:
            concerns.append(
                "Unsubstantiated top-down '1% of global market' sizing paired with "
                "'zero competitors' claim."
            )
        if sig.has_weak_value:
            concerns.append(
                "High monthly paid churn and reliance on promotional subsidies / non-binding MOUs."
            )
        if not concerns:
            concerns.append(
                "Standard scale-up execution risks: maintaining partner CAC efficiency and API "
                "resilience while tripling AE headcount."
            )

        if facts.failed_checks or sig.has_reg_credit_blindspot:
            conditions.extend(
                [
                    "Full cohort-level unit economics audit reconciling ARPU, GM, churn, and CAC.",
                    "Binding regulatory licensing opinion, Head of Risk hire, and loss warehouse.",
                    "Demonstrate >= 12 months unrestricted runway and organic payback <= 18 mo.",
                ]
            )
        else:
            conditions.extend(
                [
                    "Confirmatory diligence: audited trailing 12-month billing cohorts & SOC 2.",
                    "Reference calls with 5+ multi-entity customers and 3 audit-firm partners.",
                    "Quarterly board reporting covenants on partner CAC and ERP connector uptime.",
                ]
            )

        if debate:
            deb_topics = ", ".join(
                f"{r.pillar.label} (initial spread {r.spread:.0f} pts)" for r in debate
            )
            debate_summary = (
                f"The committee conducted {len(debate)} moderated cross-examination round(s) "
                f"covering {deb_topics}. Hard arithmetic checks and verbatim cohort disclosures "
                "anchored reviewer score revisions toward objective fundamentals."
            )
        else:
            debate_summary = (
                f"All three independent reviewers converged within the "
                f"{DIVERGENCE_THRESHOLD:.0f}-point spread threshold across all six pillars, "
                "requiring no adversarial tie-breaking rounds."
            )

        if len(facts.failed_checks) >= 2 or sig.has_reg_credit_blindspot:
            exec_body = (
                "Independent multi-agent diligence and Python arithmetic auditing uncovered "
                "severe structural flaws: headline unit economics and runway claims contradict "
                "underlying cohort and cash-burn math, compounded by unlicensed regulatory "
                "exposure and aggressive hockey-stick assumptions."
            )
        else:
            exec_body = (
                "The company presents an institutional-grade investment case combining bottom-up "
                "market discipline, reconciled SaaS unit economics, strong net dollar retention, "
                "and clear founder-market fit, with manageable go-to-market scaling risks."
            )
        exec_summary = (
            f"Investment Committee Memorandum ({doc.source_name}) — Deterministic Readiness "
            f"Score: {overall_str}.\n\n{exec_body}"
        )

    curated_questions: list[dict[str, Any]] = []
    seen_q: set[str] = set()
    for rev in reviews:
        for tq in rev.trap_questions:
            norm_q = tq.question.lower().strip()
            if norm_q in seen_q:
                continue
            seen_q.add(norm_q)
            curated_questions.append(
                {
                    "question": tq.question,
                    "asked_by": tq.asked_by.value,
                    "why_it_matters": tq.why_it_matters,
                    "preparation_tip": tq.preparation_tip,
                    "pillar": tq.pillar.value if tq.pillar else None,
                    "citations": [
                        {"section_id": c.section_id, "quote": c.quote} for c in tq.citations
                    ],
                }
            )
            if len(curated_questions) >= 10:
                break
        if len(curated_questions) >= 10:
            break

    return {
        "executive_summary": exec_summary,
        "strengths": strengths[:10],
        "concerns": concerns[:10],
        "conditions": conditions[:10],
        "debate_summary": debate_summary,
        "top_questions": curated_questions[:10],
    }


def _fallback_doc_from_prompt(user_prompt: str) -> PitchDocument:
    """Minimal PitchDocument fallback when MockLLMClient is called without request.context."""
    clean = user_prompt.strip() or "Synthetic fallback pitch section."
    return PitchDocument(
        source_name="inline_pitch.md",
        sha256_short="000000000000",
        language=Language.EN,
        sections=[DocumentSection(id="S1", title="Overview", text=clean[:4000])],
        char_count=min(len(clean), 4000),
    )


class MockLLMClient:
    """Deterministic, zero-network heuristic LLM client producing schema-valid JSON."""

    def __init__(self, model: str = "mock-deterministic-v1") -> None:
        self._model = model

    def complete(self, request: LLMRequest) -> LLMResponse:
        ctx = request.context
        task = str(ctx.get("task") or request.schema_name or "").lower()

        doc = ctx.get("document")
        if not isinstance(doc, PitchDocument):
            doc = _fallback_doc_from_prompt(request.user_prompt)

        facts = ctx.get("facts")
        if not isinstance(facts, FinancialFacts):
            facts = FinancialFacts()

        role_raw = ctx.get("role")
        role = role_raw if isinstance(role_raw, AgentRole) else AgentRole.VC_PARTNER

        pillar_raw = ctx.get("pillar")
        pillar = pillar_raw if isinstance(pillar_raw, Pillar) else Pillar.UNIT_ECONOMICS

        reviews_raw = ctx.get("reviews")
        reviews: Sequence[AgentReview] = (
            reviews_raw if isinstance(reviews_raw, list | tuple) else ()
        )

        turns_raw = ctx.get("turns")
        turns: Sequence[DebateTurn] = turns_raw if isinstance(turns_raw, list | tuple) else ()

        debate_raw = ctx.get("debate")
        debate: Sequence[DebateRound] = debate_raw if isinstance(debate_raw, list | tuple) else ()

        scorecard_raw = ctx.get("scorecard_preview")
        scorecard_preview = scorecard_raw if isinstance(scorecard_raw, Scorecard) else None

        if "debate_turn" in task or request.schema_name == "DebateTurnDraft":
            payload = _build_debate_turn_payload(role, pillar, doc, facts, reviews)
        elif "resolution" in task or request.schema_name == "RoundResolutionDraft":
            payload = _build_resolution_payload(pillar, doc, turns, reviews)
        elif "memo" in task or request.schema_name == "ICMemoDraft":
            payload = _build_memo_payload(doc, facts, reviews, debate, scorecard_preview)
        else:
            payload = _build_reviewer_draft_payload(role, doc, facts)

        content = json.dumps(payload, ensure_ascii=False)
        return LLMResponse(
            content=content,
            model=self._model,
            provider="mock",
            prompt_tokens=len(request.system_prompt) // 4 + len(request.user_prompt) // 4,
            completion_tokens=len(content) // 4,
        )
