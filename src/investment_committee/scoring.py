"""Deterministic, explainable scorecard and verdict rules (see ``prompts/rubric.py``).

The verdict is computed here by code only, never by an LLM.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from investment_committee.prompts.rubric import (
    CHECK_PENALTIES,
    CONDITIONAL_GO_THRESHOLD,
    CRITICAL_RISK_EXPOSURE,
    DIVERGENCE_THRESHOLD,
    GO_THRESHOLD,
    MANIPULATION_MIN_SEVERITY,
    MANIPULATION_SCORE_CAP,
    MAX_CRITICALS_FOR_CONDITIONAL,
    MAX_PENALTY_PER_PILLAR,
    NO_GO_CRITICAL_COUNT,
    PILLAR_WEIGHTS,
    SEVERITY_PENALTY_MULTIPLIER,
    pillar_weight_for,
)
from investment_committee.schemas import (
    AgentReview,
    AgentRole,
    CheckStatus,
    DebateRound,
    FinancialFacts,
    InjectionFinding,
    Language,
    Pillar,
    PillarBreakdown,
    PillarDivergence,
    Risk,
    Scorecard,
    Severity,
    TriggeredRule,
    Verdict,
)

__all__ = [
    "compute_divergences",
    "compute_scorecard",
    "compute_verdict_flip_hints",
    "format_scorecard_preview",
]


def _normalize_issue_title(title: str) -> str:
    collapsed = re.sub(r"[^a-z0-9à-ÿ]+", " ", title.lower()).strip()
    return re.sub(r"\s+", " ", collapsed)


def _check_rule_id(check_name: str) -> str:
    slug = re.sub(r"[^A-Z0-9]+", "-", check_name.upper()).strip("-")
    return f"P-CHECK-{slug}"[:48].rstrip("-")


def compute_divergences(
    reviews: Sequence[AgentReview],
    *,
    threshold: float = DIVERGENCE_THRESHOLD,
) -> list[PillarDivergence]:
    """Compute cross-reviewer score spreads per pillar, sorted from most contested to least."""
    pillar_order = list(Pillar)
    divergences: list[PillarDivergence] = []

    for pillar in pillar_order:
        scores: dict[AgentRole, float] = {}
        for rev in reviews:
            sc = rev.score_for(pillar)
            if sc is not None:
                scores[rev.agent] = sc
        spread = round(max(scores.values()) - min(scores.values()), 2) if len(scores) >= 2 else 0.0
        divergences.append(
            PillarDivergence(
                pillar=pillar,
                spread=spread,
                scores=scores,
                triggers_debate=(spread >= threshold),
            )
        )

    divergences.sort(key=lambda d: (-d.spread, pillar_order.index(d.pillar)))
    return divergences


def compute_scorecard(
    reviews: Sequence[AgentReview],
    facts: FinancialFacts,
    debate: Sequence[DebateRound] = (),
    injection_findings: Sequence[InjectionFinding] = (),
) -> Scorecard:
    """Deterministically compute pillar scores, penalties, risk matrix, and ``Verdict``."""
    rules_triggered: list[TriggeredRule] = []

    # 1. Start from reviewer initial scores, then apply debate revised_score overrides.
    effective_scores: dict[Pillar, dict[AgentRole, float]] = {p: {} for p in Pillar}
    for rev in reviews:
        for ps in rev.pillar_scores:
            effective_scores[ps.pillar][rev.agent] = ps.score

    consensus_by_pillar: dict[Pillar, float] = {}
    for rnd in debate:
        if rnd.consensus_score is not None:
            consensus_by_pillar[rnd.pillar] = rnd.consensus_score
        for turn in rnd.turns:
            if turn.speaker.is_reviewer and turn.revised_score is not None:
                effective_scores[rnd.pillar][turn.speaker] = turn.revised_score

    # 2. Compute raw owner-weighted score and check penalties per pillar.
    pillar_breakdowns: list[PillarBreakdown] = []
    for pillar in Pillar:
        agent_map = dict(effective_scores[pillar])
        if agent_map:
            weighted_total = 0.0
            weight_sum = 0
            for agent, sc in agent_map.items():
                w = pillar_weight_for(pillar, agent)
                weighted_total += sc * w
                weight_sum += w
            raw_score = round(weighted_total / max(weight_sum, 1), 2)
        elif pillar in consensus_by_pillar:
            raw_score = round(consensus_by_pillar[pillar], 2)
        else:
            raw_score = 50.0

        raw_penalty = 0.0
        penalty_reasons: list[str] = []
        for chk in facts.checks:
            if chk.pillar is not pillar:
                continue
            base_pen = CHECK_PENALTIES[chk.status]
            if base_pen <= 0.0:
                continue
            pts = round(base_pen * SEVERITY_PENALTY_MULTIPLIER[chk.severity], 2)
            raw_penalty += pts
            reason = f"{chk.name} ({chk.status.value}, {chk.severity.value}): -{pts:g} pts"
            penalty_reasons.append(reason)
            rules_triggered.append(
                TriggeredRule(
                    rule_id=_check_rule_id(chk.name),
                    description=chk.detail or f"Check '{chk.name}' returned {chk.status.value}.",
                    impact=f"-{pts:g} on {pillar.value}",
                )
            )

        capped_penalty = min(MAX_PENALTY_PER_PILLAR, round(raw_penalty, 2))
        final_pillar_score = round(max(0.0, min(100.0, raw_score - capped_penalty)), 2)

        pillar_breakdowns.append(
            PillarBreakdown(
                pillar=pillar,
                weight=PILLAR_WEIGHTS[pillar],
                agent_scores=agent_map,
                raw_score=raw_score,
                penalty=capped_penalty,
                penalty_reasons=penalty_reasons,
                score=final_pillar_score,
            )
        )

    # 3. Overall weighted sum (/100).
    overall_uncapped = round(
        min(100.0, max(0.0, sum(pb.score * pb.weight for pb in pillar_breakdowns) / 100.0)),
        2,
    )

    # 4. Consolidated risk matrix sorted by exposure desc, severity desc, probability desc, id asc.
    all_risks: list[Risk] = [r for rev in reviews for r in rev.risks]
    all_risks.sort(key=lambda r: (-r.exposure, -r.severity, -r.probability, r.id))

    # 5. Deduplicate critical issues by (pillar, normalized_title).
    critical_keys: set[tuple[Pillar, str]] = set()
    for rev in reviews:
        for fnd in rev.findings:
            if fnd.severity is Severity.CRITICAL:
                critical_keys.add((fnd.pillar, _normalize_issue_title(fnd.title)))
    for chk in facts.checks:
        if chk.status is CheckStatus.FAIL and chk.severity is Severity.CRITICAL:
            critical_keys.add((chk.pillar, _normalize_issue_title(chk.label or chk.name)))
    for rsk in all_risks:
        if rsk.exposure >= CRITICAL_RISK_EXPOSURE:
            critical_keys.add((rsk.pillar, _normalize_issue_title(rsk.title)))

    critical_count = len(critical_keys)

    # 6. Manipulation detection & deterministic verdict rules.
    manipulation_detected = any(
        inj.severity.rank >= MANIPULATION_MIN_SEVERITY.rank for inj in injection_findings
    )

    if manipulation_detected:
        overall = round(min(overall_uncapped, MANIPULATION_SCORE_CAP), 2)
        min_sev = MANIPULATION_MIN_SEVERITY.value
        rules_triggered.append(
            TriggeredRule(
                rule_id="V-MANIPULATION-CAP",
                description=(
                    f"Prompt-injection / manipulation (>= {min_sev}) detected: "
                    f"score capped at {MANIPULATION_SCORE_CAP:g}/100 and forced NO_GO."
                ),
                impact=f"overall capped {overall_uncapped:.1f} -> {overall:.1f}; NO_GO",
            )
        )
        if critical_count >= NO_GO_CRITICAL_COUNT:
            rules_triggered.append(
                TriggeredRule(
                    rule_id="V-CRITICAL-COUNT",
                    description=(
                        f"{critical_count} deduplicated critical issues "
                        f"(>= {NO_GO_CRITICAL_COUNT}) independently require NO_GO."
                    ),
                    impact="NO_GO",
                )
            )
        if overall_uncapped < CONDITIONAL_GO_THRESHOLD:
            rules_triggered.append(
                TriggeredRule(
                    rule_id="V-LOW-SCORE",
                    description=(
                        f"Uncapped overall score {overall_uncapped:.1f} is below "
                        f"CONDITIONAL_GO threshold ({CONDITIONAL_GO_THRESHOLD:g})."
                    ),
                    impact="NO_GO",
                )
            )
        verdict = Verdict.NO_GO
    elif critical_count >= NO_GO_CRITICAL_COUNT:
        overall = overall_uncapped
        rules_triggered.append(
            TriggeredRule(
                rule_id="V-CRITICAL-COUNT",
                description=(
                    f"{critical_count} deduplicated critical issues (>= {NO_GO_CRITICAL_COUNT}) "
                    "force a NO_GO verdict."
                ),
                impact="NO_GO",
            )
        )
        if overall < CONDITIONAL_GO_THRESHOLD:
            rules_triggered.append(
                TriggeredRule(
                    rule_id="V-LOW-SCORE",
                    description=(
                        f"Overall score {overall:.1f}/100 is below the "
                        f"{CONDITIONAL_GO_THRESHOLD:g} threshold."
                    ),
                    impact="NO_GO",
                )
            )
        verdict = Verdict.NO_GO
    elif overall_uncapped < CONDITIONAL_GO_THRESHOLD:
        overall = overall_uncapped
        rules_triggered.append(
            TriggeredRule(
                rule_id="V-LOW-SCORE",
                description=(
                    f"Overall score {overall:.1f}/100 is below the "
                    f"{CONDITIONAL_GO_THRESHOLD:g} CONDITIONAL_GO threshold."
                ),
                impact="NO_GO",
            )
        )
        verdict = Verdict.NO_GO
    elif overall_uncapped >= GO_THRESHOLD and critical_count == 0:
        overall = overall_uncapped
        rules_triggered.append(
            TriggeredRule(
                rule_id="V-GO-THRESHOLD",
                description=(
                    f"Overall score {overall:.1f}/100 >= {GO_THRESHOLD:g} with 0 critical issues."
                ),
                impact="GO",
            )
        )
        verdict = Verdict.GO
    else:
        overall = overall_uncapped
        verdict = Verdict.CONDITIONAL_GO
        if overall >= GO_THRESHOLD and critical_count == MAX_CRITICALS_FOR_CONDITIONAL:
            rules_triggered.append(
                TriggeredRule(
                    rule_id="V-CONDITIONAL-SINGLE-CRITICAL",
                    description=(
                        f"Overall score {overall:.1f}/100 >= {GO_THRESHOLD:g}, but held to "
                        "CONDITIONAL_GO by 1 unresolved critical issue."
                    ),
                    impact="CONDITIONAL_GO",
                )
            )
        else:
            rules_triggered.append(
                TriggeredRule(
                    rule_id="V-CONDITIONAL-BAND",
                    description=(
                        f"Overall score {overall:.1f}/100 falls in the "
                        f"[{CONDITIONAL_GO_THRESHOLD:g}, {GO_THRESHOLD:g}) band with "
                        f"{critical_count} critical issue(s)."
                    ),
                    impact="CONDITIONAL_GO",
                )
            )

    return Scorecard(
        overall=overall,
        overall_uncapped=overall_uncapped,
        pillars=pillar_breakdowns,
        verdict=verdict,
        rules_triggered=rules_triggered,
        risk_matrix=all_risks,
        critical_count=critical_count,
        manipulation_detected=manipulation_detected,
    )


def compute_verdict_flip_hints(
    scorecard: Scorecard,
    language: Language = Language.EN,
) -> list[str]:
    """Compute deterministic counterfactual hints ('What would flip the verdict?')."""
    is_fr = language is Language.FR
    hints: list[str] = []

    if scorecard.verdict is Verdict.GO:
        margin = round(scorecard.overall - GO_THRESHOLD, 1)
        if is_fr:
            msg = (
                f"Marge actuelle au-dessus du seuil GO ({GO_THRESHOLD:g}) : "
                f"+{margin:.1f} pts (0 point critique)."
            )
        else:
            msg = (
                f"Current buffer above GO threshold ({GO_THRESHOLD:g}): "
                f"+{margin:.1f} pts with 0 critical issues."
            )
        hints.append(msg)
        return hints

    if scorecard.manipulation_detected:
        if is_fr:
            msg = (
                "Supprimer toute instruction cachée/injection du document pour lever "
                "le plafond V-MANIPULATION-CAP (40/100)."
            )
        else:
            msg = (
                "Remove all adversarial prompt-injection content from the document "
                "to lift V-MANIPULATION-CAP (40/100 ceiling)."
            )
        hints.append(msg)

    if scorecard.verdict is Verdict.NO_GO:
        if scorecard.critical_count >= NO_GO_CRITICAL_COUNT:
            to_resolve = scorecard.critical_count - MAX_CRITICALS_FOR_CONDITIONAL
            if is_fr:
                msg = (
                    f"Résoudre au moins {to_resolve} problème(s) critique(s) "
                    f"(actuellement {scorecard.critical_count}) pour viser GO SOUS CONDITIONS."
                )
            else:
                msg = (
                    f"Resolve at least {to_resolve} critical issue(s) "
                    f"(currently {scorecard.critical_count}) to qualify for CONDITIONAL_GO."
                )
            hints.append(msg)
        if scorecard.overall_uncapped < CONDITIONAL_GO_THRESHOLD:
            gap = round(CONDITIONAL_GO_THRESHOLD - scorecard.overall_uncapped, 1)
            weakest = min(scorecard.pillars, key=lambda p: p.score)
            w_lbl = weakest.pillar.label_for(language)
            if is_fr:
                msg = (
                    f"Gagner +{gap:.1f} pts au global (jusqu'à {CONDITIONAL_GO_THRESHOLD:g}/100), "
                    f"en priorité sur {w_lbl} ({weakest.score:.1f}/100)."
                )
            else:
                msg = (
                    f"Gain +{gap:.1f} overall points (to reach {CONDITIONAL_GO_THRESHOLD:g}/100), "
                    f"starting with weakest pillar {weakest.pillar.label} "
                    f"({weakest.score:.1f}/100)."
                )
            hints.append(msg)
    elif scorecard.verdict is Verdict.CONDITIONAL_GO:
        if scorecard.critical_count > 0:
            if is_fr:
                msg = (
                    f"Clore l'unique point critique restant ({scorecard.critical_count} actif) "
                    "pour débloquer le verdict GO."
                )
            else:
                msg = "Resolve the remaining 1 critical issue to unlock an outright GO verdict."
            hints.append(msg)
        if scorecard.overall < GO_THRESHOLD:
            gap = round(GO_THRESHOLD - scorecard.overall, 1)
            weakest = min(scorecard.pillars, key=lambda p: p.score)
            w_lbl = weakest.pillar.label_for(language)
            if is_fr:
                msg = (
                    f"Progresser de +{gap:.1f} pts au global (cible {GO_THRESHOLD:g}/100), "
                    f"levier principal : {w_lbl} ({weakest.score:.1f}/100)."
                )
            else:
                msg = (
                    f"Gain +{gap:.1f} overall points (to {GO_THRESHOLD:g}/100), "
                    f"led by improving {weakest.pillar.label} ({weakest.score:.1f}/100)."
                )
            hints.append(msg)

    return hints


def format_scorecard_preview(scorecard: Scorecard, language: Language = Language.EN) -> str:
    """Format a compact deterministic scorecard preview for the IC Chair memo prompt."""
    lines = [
        f"- Computed Verdict (code-locked): **{scorecard.verdict.value}**",
        f"- Overall Readiness Score: **{scorecard.overall:.1f}/100** "
        f"(uncapped: {scorecard.overall_uncapped:.1f}/100)",
        f"- Critical Issues Count: **{scorecard.critical_count}**",
        f"- Manipulation Cap Active: **{str(scorecard.manipulation_detected).lower()}**",
        "- Pillar Scores:",
    ]
    for pb in scorecard.pillars:
        lines.append(
            f"  - `{pb.pillar.value}` ({pb.pillar.label_for(language)}, weight {pb.weight}%): "
            f"**{pb.score:.1f}/100** (raw {pb.raw_score:.1f}, penalty -{pb.penalty:g})"
        )
    if scorecard.rules_triggered:
        lines.append("- Triggered Rules:")
        for rule in scorecard.rules_triggered:
            lines.append(f"  - `{rule.rule_id}` ({rule.impact}): {rule.description}")
    return "\n".join(lines)
