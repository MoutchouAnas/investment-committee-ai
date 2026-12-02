"""Markdown report renderer (bilingual EN/FR executive investment committee memo)."""

from __future__ import annotations

from investment_committee.prompts.rubric import VERDICT_LABELS
from investment_committee.schemas import AgentRole, CommitteeReport, Language
from investment_committee.scoring import compute_verdict_flip_hints

__all__ = ["render_markdown_report"]


def _md_cell(text: str) -> str:
    """Escape pipes and newlines inside a Markdown table cell."""
    return text.replace("|", "\\|").replace("\n", " ").strip()


def render_markdown_report(report: CommitteeReport) -> str:
    """Render ``report`` as a self-contained GitHub-Flavored Markdown executive memo."""
    lang = report.metadata.language
    is_fr = lang is Language.FR
    sc = report.scorecard
    doc = report.document
    verdict_label = VERDICT_LABELS[sc.verdict][lang]

    lines: list[str] = []
    title = (
        f"# Rapport du Comité d'Investissement — `{doc.source_name}`"
        if is_fr
        else f"# Investment Committee Report — `{doc.source_name}`"
    )
    lines.append(title)
    lines.append("")
    v_title = "Verdict calculé" if is_fr else "Computed Verdict"
    lines.append(f"- **{v_title}**: **{verdict_label}** (`{sc.verdict.value}`)")
    cap_str = (
        f" *(plafonné depuis {sc.overall_uncapped:.1f}/100)*"
        if (sc.manipulation_detected and is_fr)
        else (f" *(capped from {sc.overall_uncapped:.1f}/100)*" if sc.manipulation_detected else "")
    )
    sc_title = "Score global" if is_fr else "Overall Readiness Score"
    lines.append(f"- **{sc_title}**: **{sc.overall:.1f} / 100**{cap_str}")
    lines.append(
        f"- **{'Problèmes critiques' if is_fr else 'Critical Issues'}**: `{sc.critical_count}`"
    )
    lines.append(
        f"- **{'Empreinte document' if is_fr else 'Document Fingerprint'}**: "
        f"`sha256:{doc.sha256_short}` | `{lang.value.upper()}` | "
        f"`{report.metadata.provider}/{report.metadata.model}` | `{report.metadata.generated_at}`"
    )
    lines.append("")

    # Security Alert
    if doc.has_injection_findings or sc.manipulation_detected:
        lines.append(
            "## Alerte Sécurité & Intégrité Documentaire"
            if is_fr
            else "## Security & Document Integrity Alert"
        )
        lines.append("")
        if is_fr:
            crit_msg = (
                "> **CRITICAL**: Une tentative d'injection de prompt ou de manipulation "
                "du score a été détectée et neutralisée."
            )
        else:
            crit_msg = (
                "> **CRITICAL**: An embedded prompt-injection or score-manipulation "
                "attempt was detected and neutralised."
            )
        lines.append(crit_msg)
        lines.append("")
        for inj in doc.injection_findings:
            sec = f" (`{inj.section_id}`)" if inj.section_id else ""
            lines.append(
                f"- **`{inj.rule_id}`** ({inj.category.value}, `{inj.severity.value}`){sec}: "
                f"`{inj.excerpt}`"
            )
        lines.append("")

    # Pillar Breakdown Table
    lines.append("## Ventilation par Pilier" if is_fr else "## Pillar Scorecard Breakdown")
    lines.append("")
    if is_fr:
        lines.append(
            "| Pilier | Poids | VC Partner | CFO | Client Cible | Brut | Pénalité | Score Final |"
        )
    else:
        lines.append(
            "| Pillar | Weight | VC Partner | CFO | Target Customer | Raw | Penalty | Final Score |"
        )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
    for pb in sc.pillars:
        vc_s = pb.agent_scores.get(AgentRole.VC_PARTNER)
        cfo_s = pb.agent_scores.get(AgentRole.CFO)
        cus_s = pb.agent_scores.get(AgentRole.TARGET_CUSTOMER)
        lines.append(
            f"| {_md_cell(pb.pillar.label_for(lang))} | {pb.weight}% | "
            f"{f'{vc_s:.0f}' if vc_s is not None else '—'} | "
            f"{f'{cfo_s:.0f}' if cfo_s is not None else '—'} | "
            f"{f'{cus_s:.0f}' if cus_s is not None else '—'} | "
            f"{pb.raw_score:.1f} | -{pb.penalty:g} | **{pb.score:.1f}** |"
        )
    lines.append("")

    # Financial Fact-Checks
    lines.append(
        "## Contrôles Financiers Déterministes"
        if is_fr
        else "## Deterministic Financial Fact-Checks"
    )
    lines.append("")
    if is_fr:
        lines.append("| Contrôle | Pilier | Statut | Sévérité | Détail |")
    else:
        lines.append("| Check | Pillar | Status | Severity | Detail |")
    lines.append("|---|---|---|---|---|")
    for chk in report.facts.checks:
        lines.append(
            f"| `{_md_cell(chk.name)}` | {_md_cell(chk.pillar.label_for(lang))} | "
            f"**{chk.status.value.upper()}** | `{chk.severity.value}` | {_md_cell(chk.detail)} |"
        )
    lines.append("")

    # Independent Reviews & Verified Findings
    lines.append(
        "## Synthèses des Membres du Comité" if is_fr else "## Independent Reviewer Assessments"
    )
    lines.append("")
    for rev in report.reviews:
        stance_up = rev.stance.value.upper()
        lines.append(f"### {rev.agent.label} (`{stance_up}`, confidence `{rev.confidence:.2f}`)")
        lines.append("")
        lines.append(rev.summary)
        lines.append("")
        if rev.findings:
            for fnd in rev.findings:
                lines.append(
                    f"- **[{fnd.severity.value.upper()}] {fnd.title}** "
                    f"*({fnd.pillar.label_for(lang)})*: {fnd.detail}"
                )
                for cit in fnd.citations:
                    lines.append(f'  > `[{cit.section_id}]` "{cit.quote}"')
            lines.append("")

    # Debate Rounds
    if report.debate:
        lines.append(
            "## Débat Contradictoire (Cross-Examination)"
            if is_fr
            else "## Cross-Examination Debate"
        )
        lines.append("")
        for rnd in report.debate:
            lines.append(f"### Round {rnd.round_number}: {rnd.topic}")
            lines.append("")
            for turn in rnd.turns:
                rev_note = (
                    f" *(revised score: {turn.revised_score:.0f}/100)*"
                    if turn.revised_score is not None
                    else ""
                )
                lines.append(f"- **{turn.speaker.label}**{rev_note}: {turn.argument}")
                for cit in turn.citations:
                    lines.append(f'  > `[{cit.section_id}]` "{cit.quote}"')
            lines.append("")
            lines.append(f"**{'Résolution' if is_fr else 'Resolution'}**: {rnd.resolution}")
            lines.append("")

    # Risk Matrix
    if sc.risk_matrix:
        lines.append(
            "## Matrice des Risques Consolidés (5×5)"
            if is_fr
            else "## Consolidated 5×5 Risk Matrix"
        )
        lines.append("")
        if is_fr:
            lines.append(
                "| ID | Pilier | Sévérité | Probabilité | Exposition | Risque | Mitigation |"
            )
        else:
            lines.append("| ID | Pillar | Severity | Probability | Exposure | Risk | Mitigation |")
        lines.append("|---|---|---:|---:|---:|---|---|")
        for rsk in sc.risk_matrix:
            lines.append(
                f"| `{rsk.id}` | {_md_cell(rsk.pillar.label_for(lang))} | {rsk.severity} | "
                f"{rsk.probability} | **{rsk.exposure}** ({rsk.exposure_band.value}) | "
                f"{_md_cell(rsk.title)} | {_md_cell(rsk.mitigation)} |"
            )
        lines.append("")

    # IC Memo
    memo = report.memo
    lines.append(
        "## Mémorandum du Comité d'Investissement"
        if is_fr
        else "## Investment Committee Memorandum"
    )
    lines.append("")
    lines.append(memo.executive_summary)
    lines.append("")

    if memo.strengths:
        lines.append("### Forces Clés" if is_fr else "### Key Strengths")
        lines.extend(f"- {s}" for s in memo.strengths)
        lines.append("")

    if memo.concerns:
        lines.append("### Préoccupations Majeures" if is_fr else "### Key Concerns")
        lines.extend(f"- {c}" for c in memo.concerns)
        lines.append("")

    if memo.conditions:
        lines.append("### Conditions Préalables" if is_fr else "### Conditions Precedent")
        lines.extend(f"- {c}" for c in memo.conditions)
        lines.append("")

    flip_hints = compute_verdict_flip_hints(sc, lang)
    if flip_hints:
        lines.append(
            "### Ce qui ferait basculer le verdict" if is_fr else "### What Would Flip the Verdict?"
        )
        lines.extend(f"- {h}" for h in flip_hints)
        lines.append("")

    # Top-10 Trap Questions
    if memo.top_questions:
        lines.append(
            "## Top Questions Pièges du Comité" if is_fr else "## Top-10 IC Trap Questions"
        )
        lines.append("")
        for idx, tq in enumerate(memo.top_questions, start=1):
            lines.append(f"{idx}. **[{tq.asked_by.label}] {tq.question}**")
            if tq.why_it_matters:
                lines.append(
                    f"   - *{'Enjeu' if is_fr else 'Why it matters'}*: {tq.why_it_matters}"
                )
            if tq.preparation_tip:
                lines.append(
                    f"   - *{'Préparation' if is_fr else 'Preparation tip'}*: {tq.preparation_tip}"
                )
            for cit in tq.citations:
                lines.append(f'   - `[{cit.section_id}]` "{cit.quote}"')
        lines.append("")

    # Triggered Rules Audit Trail
    if sc.rules_triggered:
        lines.append(
            "## Règles de Décision Déclenchées" if is_fr else "## Triggered Rules Audit Trail"
        )
        lines.append("")
        lines.append("| Rule ID | Impact | Description |")
        lines.append("|---|---|---|")
        for rule in sc.rules_triggered:
            lines.append(
                f"| `{rule.rule_id}` | {_md_cell(rule.impact)} | {_md_cell(rule.description)} |"
            )
        lines.append("")

    if report.metadata.warnings:
        lines.append("## Warnings")
        lines.extend(f"- {w}" for w in report.metadata.warnings)
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"
