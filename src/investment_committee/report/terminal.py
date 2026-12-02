"""Rich terminal dashboard (banner, scorecard, checks, 5x5 risk matrix, debate, memo)."""

from __future__ import annotations

from typing import Final

from rich import box
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from investment_committee.prompts.rubric import VERDICT_LABELS
from investment_committee.schemas import (
    AgentRole,
    CheckStatus,
    CommitteeReport,
    Language,
    Severity,
    Verdict,
)
from investment_committee.scoring import compute_verdict_flip_hints

__all__ = ["render_terminal_report"]

_VERDICT_STYLES: Final[dict[Verdict, str]] = {
    Verdict.GO: "bold white on green",
    Verdict.CONDITIONAL_GO: "bold black on yellow",
    Verdict.NO_GO: "bold white on red",
}

_VERDICT_BORDER: Final[dict[Verdict, str]] = {
    Verdict.GO: "green",
    Verdict.CONDITIONAL_GO: "yellow",
    Verdict.NO_GO: "red",
}

_STATUS_MARKUP: Final[dict[CheckStatus, str]] = {
    CheckStatus.PASS: "[bold green]PASS[/bold green]",
    CheckStatus.WARN: "[bold yellow]WARN[/bold yellow]",
    CheckStatus.FAIL: "[bold red]FAIL[/bold red]",
    CheckStatus.NOT_APPLICABLE: "[dim]N/A[/dim]",
}

_SEVERITY_COLOR: Final[dict[Severity, str]] = {
    Severity.LOW: "green",
    Severity.MEDIUM: "yellow",
    Severity.HIGH: "dark_orange",
    Severity.CRITICAL: "bold red",
}


def _score_bar(score: float, width: int = 20) -> str:
    filled = int(round(max(0.0, min(100.0, score)) / 100.0 * width))
    empty = max(0, width - filled)
    color = "green" if score >= 75.0 else ("yellow" if score >= 55.0 else "red")
    return f"[{color}]{'█' * filled}[/{color}][dim]{'░' * empty}[/dim]"


def render_terminal_report(
    report: CommitteeReport,
    console: Console | None = None,
) -> Console:
    """Render an executive multi-panel Investment Committee report to ``console``."""
    out = console if console is not None else Console()
    lang = report.metadata.language
    is_fr = lang is Language.FR
    sc = report.scorecard
    doc = report.document
    verdict_label = VERDICT_LABELS[sc.verdict][lang]

    # 1. Executive Banner
    badge_style = _VERDICT_STYLES[sc.verdict]
    border_style = _VERDICT_BORDER[sc.verdict]
    cap_note = (
        f" [bold red](plafonné depuis {sc.overall_uncapped:.1f})[/bold red]"
        if (sc.manipulation_detected and is_fr)
        else (
            f" [bold red](capped from {sc.overall_uncapped:.1f})[/bold red]"
            if sc.manipulation_detected
            else ""
        )
    )
    score_lbl = "Score global" if is_fr else "Readiness Score"
    header_lines = [
        f"[{badge_style}]  {escape(verdict_label)}  [/{badge_style}]   "
        f"[bold]{score_lbl}: {sc.overall:.1f}/100[/bold]{cap_note}   "
        f"{_score_bar(sc.overall, 24)}",
        "",
        f"[bold]{'Dossier' if is_fr else 'Document'}:[/bold] {escape(doc.source_name)} "
        f"[dim](sha256:{escape(doc.sha256_short)}, lang={escape(lang.value)}, "
        f"sections={len(doc.sections)})[/dim]",
        f"[bold]{'Moteur' if is_fr else 'Engine'}:[/bold] {escape(report.metadata.provider)} / "
        f"{escape(report.metadata.model)}   "
        f"[bold]{'Critiques' if is_fr else 'Criticals'}:[/bold] {sc.critical_count}   "
        f"[bold]{'Débats' if is_fr else 'Debate Rounds'}:[/bold] {len(report.debate)}   "
        f"[dim]({report.metadata.duration_seconds:.2f}s)[/dim]",
    ]
    out.print(
        Panel(
            "\n".join(header_lines),
            title=(
                "[bold]COMITÉ D'INVESTISSEMENT IA — VERDICT EXÉCUTIF[/bold]"
                if is_fr
                else "[bold]INVESTMENT COMMITTEE AI — EXECUTIVE VERDICT[/bold]"
            ),
            border_style=border_style,
            padding=(1, 2),
        )
    )

    # 2. Security / Manipulation Alert Panel (if any injection findings)
    if doc.has_injection_findings or sc.manipulation_detected:
        if is_fr:
            sec_lead = (
                "[bold red]Tentative de manipulation / injection de prompt "
                "détectée et neutralisée ![/bold red]"
            )
        else:
            sec_lead = (
                "[bold red]Adversarial prompt-injection / manipulation attempt "
                "detected and neutralised![/bold red]"
            )
        alert_lines = [sec_lead]
        for inj in doc.injection_findings:
            sec_tag = f"[{escape(inj.section_id)}] " if inj.section_id else ""
            alert_lines.append(
                f"• [bold]{escape(inj.rule_id)}[/bold] ({escape(inj.category.value)}, "
                f'severity={escape(inj.severity.value)}): {sec_tag}"{escape(inj.excerpt)}"'
            )
        out.print(
            Panel(
                "\n".join(alert_lines),
                title=(
                    "[bold red]ALERTE SÉCURITÉ & INTÉGRITÉ FONDATEUR[/bold red]"
                    if is_fr
                    else "[bold red]SECURITY & FOUNDER INTEGRITY ALERT[/bold red]"
                ),
                border_style="bright_red",
            )
        )

    # 3. Pillar Scorecard Breakdown Table
    p_table = Table(
        title=("Ventilation par Pilier (/100)" if is_fr else "Pillar Scorecard Breakdown (/100)"),
        box=box.ROUNDED,
        expand=True,
    )
    p_table.add_column("Pilier" if is_fr else "Pillar", style="bold")
    p_table.add_column("Poids" if is_fr else "Wt", justify="right")
    p_table.add_column("VC", justify="right")
    p_table.add_column("CFO", justify="right")
    p_table.add_column("Client" if is_fr else "Cust.", justify="right")
    p_table.add_column("Brut" if is_fr else "Raw", justify="right")
    p_table.add_column("Pénalité" if is_fr else "Pen.", justify="right")
    p_table.add_column("Final", justify="right", style="bold")
    p_table.add_column("Jauge" if is_fr else "Gauge")

    for pb in sc.pillars:
        vc_s = pb.agent_scores.get(AgentRole.VC_PARTNER)
        cfo_s = pb.agent_scores.get(AgentRole.CFO)
        cus_s = pb.agent_scores.get(AgentRole.TARGET_CUSTOMER)
        pen_str = f"[red]-{pb.penalty:g}[/red]" if pb.penalty > 0 else "[dim]0[/dim]"
        p_table.add_row(
            escape(pb.pillar.label_for(lang)),
            f"{pb.weight}%",
            f"{vc_s:.0f}" if vc_s is not None else "—",
            f"{cfo_s:.0f}" if cfo_s is not None else "—",
            f"{cus_s:.0f}" if cus_s is not None else "—",
            f"{pb.raw_score:.1f}",
            pen_str,
            f"{pb.score:.1f}",
            _score_bar(pb.score, 12),
        )
    out.print(p_table)

    # 4. Deterministic Financial Checks Table
    f_table = Table(
        title=(
            "Contrôles Financiers Déterministes (Python)"
            if is_fr
            else "Deterministic Financial Fact-Checks (Python)"
        ),
        box=box.SIMPLE_HEAVY,
        expand=True,
    )
    f_table.add_column("Contrôle" if is_fr else "Check", style="cyan")
    f_table.add_column("Statut" if is_fr else "Status", justify="center")
    f_table.add_column("Sévérité" if is_fr else "Severity", justify="center")
    f_table.add_column("Détail" if is_fr else "Detail")

    for chk in report.facts.checks:
        sev_style = _SEVERITY_COLOR[chk.severity]
        f_table.add_row(
            escape(chk.label or chk.name),
            _STATUS_MARKUP[chk.status],
            f"[{sev_style}]{escape(chk.severity.value.upper())}[/{sev_style}]",
            escape(chk.detail),
        )
    out.print(f_table)

    # 5. 5x5 Risk Matrix Grid + Top Risks
    grid_counts: dict[tuple[int, int], int] = {}
    for rsk in sc.risk_matrix:
        key = (rsk.severity, rsk.probability)
        grid_counts[key] = grid_counts.get(key, 0) + 1

    matrix_table = Table(
        title=(
            "Matrice des Risques 5×5 (Sévérité × Probabilité)"
            if is_fr
            else "5×5 Risk Heatmap (Severity × Probability)"
        ),
        box=box.SQUARE,
    )
    matrix_table.add_column("S \\ P", justify="center", style="bold")
    for prob in range(1, 6):
        matrix_table.add_column(f"P={prob}", justify="center")

    for sev in range(5, 0, -1):
        row_cells: list[str] = [f"S={sev}"]
        for prob in range(1, 6):
            cnt = grid_counts.get((sev, prob), 0)
            exp = sev * prob
            if cnt == 0:
                row_cells.append("[dim]·[/dim]")
            elif exp >= 16:
                row_cells.append(f"[bold white on red] {cnt} [/bold white on red]")
            elif exp >= 10:
                row_cells.append(f"[bold black on yellow] {cnt} [/bold black on yellow]")
            else:
                row_cells.append(f"[bold green] {cnt} [/bold green]")
        matrix_table.add_row(*row_cells)
    out.print(matrix_table)

    if sc.risk_matrix:
        r_table = Table(
            title="Principaux Risques Consolidés" if is_fr else "Top Consolidated Risks",
            box=box.SIMPLE,
            expand=True,
        )
        r_table.add_column("ID", style="dim")
        r_table.add_column("S×P", justify="center")
        r_table.add_column("Pilier" if is_fr else "Pillar")
        r_table.add_column("Risque & Mitigation" if is_fr else "Risk & Mitigation")
        for rsk in sc.risk_matrix[:8]:
            band_col = _SEVERITY_COLOR[rsk.exposure_band]
            mit = f"\n[dim]↳ {escape(rsk.mitigation)}[/dim]" if rsk.mitigation else ""
            r_table.add_row(
                escape(rsk.id),
                f"[{band_col}]{rsk.severity}×{rsk.probability}={rsk.exposure}[/{band_col}]",
                escape(rsk.pillar.label_for(lang)),
                f"[bold]{escape(rsk.title)}[/bold]{mit}",
            )
        out.print(r_table)

    # 6. Cross-Examination Debate Summary
    if report.debate:
        deb_lines: list[str] = []
        for rnd in report.debate:
            deb_lines.append(
                f"[bold cyan]Round {rnd.round_number} — {escape(rnd.topic)}[/bold cyan]"
            )
            for turn in rnd.turns:
                rev_badge = (
                    f" [bold yellow](-> {turn.revised_score:.0f}/100)[/bold yellow]"
                    if turn.revised_score is not None
                    else ""
                )
                cits = " ".join(f"[dim][{escape(c.section_id)}][/dim]" for c in turn.citations)
                deb_lines.append(
                    f"  • [bold]{escape(turn.speaker.label)}[/bold]{rev_badge}: "
                    f"{escape(turn.argument)} {cits}".rstrip()
                )
            deb_lines.append(f"  [italic]↳ {escape(rnd.resolution)}[/italic]\n")
        out.print(
            Panel(
                "\n".join(deb_lines).strip(),
                title=(
                    "[bold]DÉBAT CONTRADICTOIRE DU COMITÉ[/bold]"
                    if is_fr
                    else "[bold]CROSS-EXAMINATION DEBATE[/bold]"
                ),
                border_style="cyan",
            )
        )

    # 7. IC Memo & Counterfactuals
    memo = report.memo
    memo_parts: list[str] = [escape(memo.executive_summary), ""]
    if memo.strengths:
        memo_parts.append(
            f"[bold green]{'Forces clés' if is_fr else 'Key Strengths'}:[/bold green]"
        )
        memo_parts.extend(f"  + {escape(s)}" for s in memo.strengths)
    if memo.concerns:
        memo_parts.append(
            f"\n[bold red]{'Points de blocage' if is_fr else 'Key Concerns'}:[/bold red]"
        )
        memo_parts.extend(f"  - {escape(c)}" for c in memo.concerns)
    if memo.conditions:
        cond_hdr = "Conditions préalables" if is_fr else "Diligence Conditions"
        memo_parts.append(f"\n[bold yellow]{cond_hdr}:[/bold yellow]")
        memo_parts.extend(f"  • {escape(c)}" for c in memo.conditions)

    flip_hints = compute_verdict_flip_hints(sc, lang)
    if flip_hints:
        flip_hdr = "Ce qui ferait basculer le verdict" if is_fr else "What Would Flip the Verdict?"
        memo_parts.append(f"\n[bold magenta]{flip_hdr}:[/bold magenta]")
        memo_parts.extend(f"  → {escape(h)}" for h in flip_hints)

    out.print(
        Panel(
            "\n".join(memo_parts),
            title=(
                "[bold]MÉMORANDUM DU PRÉSIDENT DU COMITÉ (IC MEMO)[/bold]"
                if is_fr
                else "[bold]INVESTMENT COMMITTEE MEMORANDUM[/bold]"
            ),
            border_style="blue",
        )
    )

    # 8. Top-10 Trap Questions
    if memo.top_questions:
        q_table = Table(
            title=(
                "Top Questions Pièges du Comité (Préparation Fondateurs)"
                if is_fr
                else "Top-10 IC Trap Questions (Founder Prep Sheet)"
            ),
            box=box.ROUNDED,
            expand=True,
        )
        q_table.add_column("#", justify="right", style="bold")
        q_table.add_column("Membre" if is_fr else "Asked By", style="cyan")
        q_table.add_column("Question & Préparation" if is_fr else "Question & Preparation Tip")
        for idx, tq in enumerate(memo.top_questions, start=1):
            cits = " ".join(f"[{escape(c.section_id)}]" for c in tq.citations)
            tip = (
                f"\n[dim]{'Conseil' if is_fr else 'Prep'}: {escape(tq.preparation_tip)}[/dim]"
                if tq.preparation_tip
                else ""
            )
            q_table.add_row(
                str(idx),
                escape(tq.asked_by.label),
                f"[bold]{escape(tq.question)}[/bold] [dim]{cits}[/dim]{tip}",
            )
        out.print(q_table)

    # 9. Triggered Rules Audit Trail
    if sc.rules_triggered:
        rules_table = Table(
            title=(
                "Piste d'Audit des Règles Déclenchées"
                if is_fr
                else "Triggered Scoring & Verdict Rules Audit Trail"
            ),
            box=box.SIMPLE,
            expand=True,
        )
        rules_table.add_column("Rule ID", style="bold magenta")
        rules_table.add_column("Impact", style="yellow")
        rules_table.add_column("Description")
        for rule in sc.rules_triggered:
            rules_table.add_row(
                escape(rule.rule_id),
                escape(rule.impact),
                escape(rule.description),
            )
        out.print(rules_table)

    if report.metadata.warnings:
        warn_text = Text()
        for w in report.metadata.warnings:
            warn_text.append(f"⚠ {w}\n", style="yellow")
        out.print(warn_text)

    return out
