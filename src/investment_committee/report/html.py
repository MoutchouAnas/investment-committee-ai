"""Self-contained HTML5 report (strict CSP, inline CSS/SVG, every dynamic value HTML-escaped)."""

from __future__ import annotations

import html
import math
from typing import Final

from investment_committee.prompts.rubric import VERDICT_LABELS
from investment_committee.schemas import (
    AgentRole,
    CheckStatus,
    Citation,
    CommitteeReport,
    Language,
    Verdict,
)
from investment_committee.scoring import compute_verdict_flip_hints

__all__ = ["render_html_report"]

_CSP_CONTENT: Final = "default-src 'none'; style-src 'unsafe-inline'; img-src data:;"

_VERDICT_COLORS: Final[dict[Verdict, tuple[str, str]]] = {
    Verdict.GO: ("#059669", "#ecfdf5"),
    Verdict.CONDITIONAL_GO: ("#d97706", "#fffbeb"),
    Verdict.NO_GO: ("#dc2626", "#fef2f2"),
}

_CSS: Final = """
:root {
  --bg: #f8fafc;
  --surface: #ffffff;
  --ink: #0f172a;
  --muted: #475569;
  --border: #e2e8f0;
  --accent: #2563eb;
  --good: #059669;
  --warn: #d97706;
  --bad: #dc2626;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  background: var(--bg);
  color: var(--ink);
  line-height: 1.55;
}
.container { max-width: 1120px; margin: 0 auto; padding: 28px 20px 56px; }
.hero {
  background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%);
  color: #f8fafc;
  border-radius: 16px;
  padding: 28px 32px;
  display: flex;
  flex-wrap: wrap;
  gap: 24px;
  align-items: center;
  justify-content: space-between;
  box-shadow: 0 10px 25px rgba(15, 23, 42, 0.12);
}
.hero-main { flex: 1 1 460px; }
.hero h1 { margin: 0 0 8px; font-size: 1.55rem; letter-spacing: -0.02em; }
.meta-row {
  font-size: 0.86rem;
  color: #cbd5e1;
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  margin-top: 10px;
}
.verdict-pill {
  display: inline-block;
  padding: 6px 16px;
  border-radius: 999px;
  font-weight: 700;
  font-size: 0.92rem;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 22px 24px;
  margin-top: 20px;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
}
.card h2 {
  margin: 0 0 14px;
  font-size: 1.15rem;
  border-bottom: 1px solid var(--border);
  padding-bottom: 8px;
}
.alert-danger { background: #fef2f2; border: 2px solid #dc2626; color: #7f1d1d; }
.alert-danger h2 { color: #991b1b; border-bottom-color: #fecaca; }
table { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
th, td {
  padding: 10px;
  text-align: left;
  border-bottom: 1px solid var(--border);
  vertical-align: top;
}
th {
  font-weight: 600;
  color: var(--muted);
  background: #f1f5f9;
  font-size: 0.8rem;
  text-transform: uppercase;
}
.num { text-align: right; font-variant-numeric: tabular-nums; }
.bar-track {
  width: 120px;
  height: 9px;
  background: #e2e8f0;
  border-radius: 999px;
  overflow: hidden;
  display: inline-block;
  vertical-align: middle;
}
.bar-fill { height: 100%; border-radius: 999px; }
.badge {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 6px;
  font-size: 0.75rem;
  font-weight: 700;
  text-transform: uppercase;
}
.b-pass { background: #dcfce7; color: #166534; }
.b-warn { background: #fef3c7; color: #92400e; }
.b-fail { background: #fee2e2; color: #991b1b; }
.b-na { background: #f1f5f9; color: #64748b; }
.cit-badge {
  display: inline-block;
  background: #eff6ff;
  color: #1d4ed8;
  border: 1px solid #bfdbfe;
  border-radius: 5px;
  padding: 1px 6px;
  font-size: 0.74rem;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  margin-left: 4px;
  cursor: help;
}
.grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(310px, 1fr)); gap: 16px; }
.heatmap { width: auto; min-width: 320px; }
.heatmap th, .heatmap td { text-align: center; padding: 8px 12px; border: 1px solid var(--border); }
.hm-crit { background: #fee2e2; color: #991b1b; font-weight: 700; }
.hm-high { background: #ffedd5; color: #9a3412; font-weight: 700; }
.hm-med { background: #fef9c3; color: #854d0e; font-weight: 600; }
.hm-low { background: #dcfce7; color: #166534; }
.debate-round { border-left: 4px solid var(--accent); padding-left: 14px; margin-bottom: 16px; }
.prep-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px 16px;
  margin-bottom: 12px;
  background: #fcfdff;
}
.prep-meta { font-size: 0.78rem; color: var(--muted); margin-bottom: 4px; font-weight: 600; }
.flip-box {
  background: #f5f3ff;
  border: 1px solid #ddd6fe;
  border-radius: 10px;
  padding: 14px 16px;
  margin-top: 14px;
}
footer { margin-top: 28px; text-align: center; font-size: 0.8rem; color: var(--muted); }
@media print {
  body { background: #ffffff; }
  .container { max-width: 100%; padding: 0; }
  .card, .hero { box-shadow: none; break-inside: avoid; }
}
"""


def _e(value: object) -> str:
    """Strict HTML-escaping of every dynamic value (attributes and text nodes)."""
    return html.escape(str(value), quote=True)


def _render_citations(citations: list[Citation]) -> str:
    if not citations:
        return ""
    badges = [
        f'<span class="cit-badge" title="{_e(c.quote)}">✓ {_e(c.section_id)}</span>'
        for c in citations
    ]
    return " ".join(badges)


def _svg_score_gauge(score: float, accent: str) -> str:
    clamped = max(0.0, min(100.0, score))
    radius = 52.0
    circumference = 2.0 * math.pi * radius
    offset = circumference * (1.0 - clamped / 100.0)
    return (
        '<svg width="132" height="132" viewBox="0 0 132 132" '
        'role="img" aria-label="Readiness Score Gauge">'
        '<circle cx="66" cy="66" r="52" fill="none" '
        'stroke="rgba(255,255,255,0.16)" stroke-width="11"/>'
        f'<circle cx="66" cy="66" r="52" fill="none" stroke="{_e(accent)}" stroke-width="11" '
        f'stroke-linecap="round" stroke-dasharray="{circumference:.2f}" '
        f'stroke-dashoffset="{offset:.2f}" transform="rotate(-90 66 66)"/>'
        f'<text x="66" y="64" text-anchor="middle" fill="#ffffff" '
        f'font-size="25" font-weight="700">{clamped:.1f}</text>'
        '<text x="66" y="84" text-anchor="middle" fill="#94a3b8" font-size="11">/ 100</text>'
        "</svg>"
    )


def _status_badge(status: CheckStatus) -> str:
    cls_map = {
        CheckStatus.PASS: "b-pass",
        CheckStatus.WARN: "b-warn",
        CheckStatus.FAIL: "b-fail",
        CheckStatus.NOT_APPLICABLE: "b-na",
    }
    return f'<span class="badge {cls_map[status]}">{_e(status.value.upper())}</span>'


def render_html_report(report: CommitteeReport) -> str:
    """Render ``report`` as a self-contained, CSP-locked, XSS-safe HTML5 document."""
    lang = report.metadata.language
    is_fr = lang is Language.FR
    sc = report.scorecard
    doc = report.document
    verdict_label = VERDICT_LABELS[sc.verdict][lang]
    fg_color, bg_color = _VERDICT_COLORS[sc.verdict]

    cap_banner = ""
    if sc.manipulation_detected:
        cap_word = "Plafonné depuis" if is_fr else "Capped from"
        cap_banner = (
            f' <span style="color:#fca5a5;font-size:0.88rem;">'
            f"({cap_word} {sc.overall_uncapped:.1f}/100)</span>"
        )

    page_title = "Comité d’Investissement" if is_fr else "Investment Committee"
    subtitle = (
        "Comité d’investissement multi-agents & audit financier déterministe"
        if is_fr
        else "Multi-Agent Investment Committee & Deterministic Financial Audit"
    )
    crit_lbl = "Critiques" if is_fr else "Criticals"
    deb_lbl = "Débats" if is_fr else "Debate Rounds"
    prov_lbl = "Modèle" if is_fr else "Provider"
    prov_val = f"{_e(report.metadata.provider)}/{_e(report.metadata.model)}"

    parts: list[str] = [
        "<!DOCTYPE html>",
        f'<html lang="{_e(lang.value)}">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f'<meta http-equiv="Content-Security-Policy" content="{_CSP_CONTENT}">',
        f"<title>{_e(page_title)} — {_e(doc.source_name)}</title>",
        f"<style>{_CSS}</style>",
        "</head>",
        "<body>",
        '<div class="container">',
        '<header class="hero">',
        '<div class="hero-main">',
        f'<span class="verdict-pill" style="background:{_e(bg_color)};color:{_e(fg_color)};">'
        f"{_e(verdict_label)}</span>",
        cap_banner,
        f"<h1>{_e(doc.source_name)}</h1>",
        f'<p style="margin:4px 0 0;color:#e2e8f0;">{_e(subtitle)}</p>',
        '<div class="meta-row">',
        f"<span>SHA-256: <code>{_e(doc.sha256_short)}</code></span>",
        f"<span>{crit_lbl}: <strong>{sc.critical_count}</strong></span>",
        f"<span>{deb_lbl}: <strong>{len(report.debate)}</strong></span>",
        f"<span>{prov_lbl}: <code>{prov_val}</code></span>",
        (
            f"<span>{_e(report.metadata.generated_at)} "
            f"({report.metadata.duration_seconds:.2f}s)</span>"
        ),
        "</div>",
        "</div>",
        _svg_score_gauge(sc.overall, fg_color),
        "</header>",
    ]

    # Security Alert Card
    if doc.has_injection_findings or sc.manipulation_detected:
        sec_hdr = (
            "Alerte Sécurité : Manipulation / Injection Détectée"
            if is_fr
            else "Security Alert: Prompt-Injection / Manipulation Detected"
        )
        parts.append('<section class="card alert-danger">')
        parts.append(f"<h2>{_e(sec_hdr)}</h2><ul>")
        for inj in doc.injection_findings:
            sec_lbl = f" [{_e(inj.section_id)}]" if inj.section_id else ""
            parts.append(
                f"<li><strong><code>{_e(inj.rule_id)}</code></strong> "
                f"({_e(inj.category.value)}, {_e(inj.severity.value)}){sec_lbl}: "
                f"<code>{_e(inj.excerpt)}</code></li>"
            )
        parts.append("</ul></section>")

    # Pillar Breakdown Card
    pil_hdr = "Ventilation du Score par Pilier" if is_fr else "Pillar Scorecard Breakdown"
    parts.append(f'<section class="card"><h2>{_e(pil_hdr)}</h2><table><thead><tr>')
    headers = (
        ("Pilier", "Poids", "VC", "CFO", "Client", "Brut", "Pénalité", "Final", "Progression")
        if is_fr
        else ("Pillar", "Weight", "VC", "CFO", "Customer", "Raw", "Penalty", "Final", "Progress")
    )
    for idx, hdr in enumerate(headers):
        cls = ' class="num"' if 1 <= idx <= 7 else ""
        parts.append(f"<th{cls}>{_e(hdr)}</th>")
    parts.append("</tr></thead><tbody>")
    for pb in sc.pillars:
        vc_s = pb.agent_scores.get(AgentRole.VC_PARTNER)
        cfo_s = pb.agent_scores.get(AgentRole.CFO)
        cus_s = pb.agent_scores.get(AgentRole.TARGET_CUSTOMER)
        bar_col = "#059669" if pb.score >= 75 else ("#d97706" if pb.score >= 55 else "#dc2626")
        pct_w = max(0.0, min(100.0, pb.score))
        parts.append("<tr>")
        parts.append(f"<td><strong>{_e(pb.pillar.label_for(lang))}</strong></td>")
        parts.append(f'<td class="num">{pb.weight}%</td>')
        parts.append(f'<td class="num">{f"{vc_s:.0f}" if vc_s is not None else "—"}</td>')
        parts.append(f'<td class="num">{f"{cfo_s:.0f}" if cfo_s is not None else "—"}</td>')
        parts.append(f'<td class="num">{f"{cus_s:.0f}" if cus_s is not None else "—"}</td>')
        parts.append(f'<td class="num">{pb.raw_score:.1f}</td>')
        parts.append(f'<td class="num">{f"-{pb.penalty:g}" if pb.penalty > 0 else "0"}</td>')
        parts.append(f'<td class="num"><strong>{pb.score:.1f}</strong></td>')
        parts.append(
            f'<td><div class="bar-track"><div class="bar-fill" '
            f'style="width:{pct_w:.1f}%;background:{bar_col};"></div></div></td>'
        )
        parts.append("</tr>")
    parts.append("</tbody></table></section>")

    # Financial Fact-Checks Card
    fin_hdr = (
        "Contrôles Financiers Déterministes" if is_fr else "Deterministic Financial Fact-Checks"
    )
    parts.append(f'<section class="card"><h2>{_e(fin_hdr)}</h2><table><thead><tr>')
    parts.append(
        f"<th>{_e('Contrôle' if is_fr else 'Check')}</th>"
        f"<th>{_e('Pilier' if is_fr else 'Pillar')}</th>"
        f"<th>{_e('Statut' if is_fr else 'Status')}</th>"
        f"<th>{_e('Sévérité' if is_fr else 'Severity')}</th>"
        f"<th>{_e('Détail & Preuves' if is_fr else 'Detail & Citations')}</th>"
        "</tr></thead><tbody>"
    )
    for chk in report.facts.checks:
        chk_title = _e(chk.label or chk.name)
        parts.append(
            "<tr>"
            f"<td><strong>{chk_title}</strong><br><small><code>{_e(chk.name)}</code></small></td>"
            f"<td>{_e(chk.pillar.label_for(lang))}</td>"
            f"<td>{_status_badge(chk.status)}</td>"
            f"<td><code>{_e(chk.severity.value)}</code></td>"
            f"<td>{_e(chk.detail)} {_render_citations(chk.citations)}</td>"
            "</tr>"
        )
    parts.append("</tbody></table></section>")

    # Reviewer Cards
    rev_hdr = "Évaluations Indépendantes des Agents" if is_fr else "Independent Committee Reviews"
    parts.append(f'<section class="card"><h2>{_e(rev_hdr)}</h2><div class="grid-2">')
    for rev in report.reviews:
        parts.append('<div class="prep-card">')
        parts.append(
            f'<div class="prep-meta">{_e(rev.agent.label)} · {_e(rev.stance.value.upper())} · '
            f"Confidence {rev.confidence:.2f}</div>"
        )
        parts.append(f"<p>{_e(rev.summary)}</p>")
        if rev.findings:
            parts.append("<ul>")
            for fnd in rev.findings[:6]:
                parts.append(
                    f"<li><strong>[{_e(fnd.severity.value.upper())}] {_e(fnd.title)}</strong>: "
                    f"{_e(fnd.detail)} {_render_citations(fnd.citations)}</li>"
                )
            parts.append("</ul>")
        parts.append("</div>")
    parts.append("</div></section>")

    # Cross-Examination Debate
    if report.debate:
        deb_hdr = (
            "Débat Contradictoire (Cross-Examination)" if is_fr else "Cross-Examination Debate"
        )
        parts.append(f'<section class="card"><h2>{_e(deb_hdr)}</h2>')
        for rnd in report.debate:
            parts.append('<div class="debate-round">')
            parts.append(
                f'<h3 style="margin:0 0 8px;font-size:1rem;">'
                f"Round {rnd.round_number}: {_e(rnd.topic)}</h3><ul>"
            )
            for turn in rnd.turns:
                rev_tag = (
                    f" <strong>(→ {turn.revised_score:.0f}/100)</strong>"
                    if turn.revised_score is not None
                    else ""
                )
                parts.append(
                    f"<li><strong>{_e(turn.speaker.label)}</strong>{rev_tag}: "
                    f"{_e(turn.argument)} {_render_citations(turn.citations)}</li>"
                )
            parts.append("</ul>")
            parts.append(
                f'<p style="margin:6px 0 0;color:#334155;"><em>{_e(rnd.resolution)}</em></p>'
            )
            parts.append("</div>")
        parts.append("</section>")

    # 5x5 Risk Heatmap + Table
    grid_counts: dict[tuple[int, int], int] = {}
    for rsk in sc.risk_matrix:
        grid_counts[(rsk.severity, rsk.probability)] = (
            grid_counts.get((rsk.severity, rsk.probability), 0) + 1
        )

    risk_hdr = "Matrice des Risques 5×5" if is_fr else "5×5 Risk Heatmap & Consolidated Register"
    parts.append(f'<section class="card"><h2>{_e(risk_hdr)}</h2>')
    parts.append('<table class="heatmap"><thead><tr><th>S \\ P</th>')
    for prob in range(1, 6):
        parts.append(f"<th>P={prob}</th>")
    parts.append("</tr></thead><tbody>")
    for sev in range(5, 0, -1):
        parts.append(f"<tr><th>S={sev}</th>")
        for prob in range(1, 6):
            cnt = grid_counts.get((sev, prob), 0)
            exp = sev * prob
            cell_cls = (
                "hm-crit"
                if exp >= 16
                else ("hm-high" if exp >= 10 else ("hm-med" if exp >= 5 else "hm-low"))
            )
            parts.append(f'<td class="{cell_cls if cnt else ""}">{cnt if cnt else "·"}</td>')
        parts.append("</tr>")
    parts.append("</tbody></table>")

    if sc.risk_matrix:
        parts.append('<table style="margin-top:16px;"><thead><tr>')
        parts.append(
            f"<th>ID</th><th>{_e('Pilier' if is_fr else 'Pillar')}</th>"
            f"<th>S×P</th><th>{_e('Risque & Mitigation' if is_fr else 'Risk & Mitigation')}</th>"
            "</tr></thead><tbody>"
        )
        for rsk in sc.risk_matrix:
            parts.append(
                "<tr>"
                f"<td><code>{_e(rsk.id)}</code></td>"
                f"<td>{_e(rsk.pillar.label_for(lang))}</td>"
                f"<td><strong>{rsk.severity}×{rsk.probability}={rsk.exposure}</strong></td>"
                f"<td><strong>{_e(rsk.title)}</strong> {_render_citations(rsk.citations)}"
                f'<br><small style="color:#475569;">{_e(rsk.mitigation)}</small></td>'
                "</tr>"
            )
        parts.append("</tbody></table>")
    parts.append("</section>")

    # IC Memo & Counterfactuals
    memo = report.memo
    memo_hdr = "Mémorandum du Président (IC Memo)" if is_fr else "Investment Committee Memorandum"
    parts.append(f'<section class="card"><h2>{_e(memo_hdr)}</h2>')
    for para in memo.executive_summary.split("\n\n"):
        if para.strip():
            parts.append(f"<p>{_e(para.strip())}</p>")
    parts.append('<div class="grid-2">')
    if memo.strengths:
        parts.append(f"<div><h3>{_e('Forces Clés' if is_fr else 'Strengths')}</h3><ul>")
        for s in memo.strengths:
            parts.append(f"<li>{_e(s)}</li>")
        parts.append("</ul></div>")
    if memo.concerns:
        parts.append(f"<div><h3>{_e('Points d’Attention' if is_fr else 'Concerns')}</h3><ul>")
        for c in memo.concerns:
            parts.append(f"<li>{_e(c)}</li>")
        parts.append("</ul></div>")
    parts.append("</div>")
    if memo.conditions:
        cond_hdr = "Conditions Préalables" if is_fr else "Diligence Conditions"
        parts.append(f"<h3>{_e(cond_hdr)}</h3><ul>")
        for cond in memo.conditions:
            parts.append(f"<li>{_e(cond)}</li>")
        parts.append("</ul>")

    flip_hints = compute_verdict_flip_hints(sc, lang)
    if flip_hints:
        flip_hdr = (
            "Ce qui ferait basculer le verdict :" if is_fr else "What Would Flip the Verdict?"
        )
        parts.append(f'<div class="flip-box"><strong>{_e(flip_hdr)}</strong><ul>')
        for h in flip_hints:
            parts.append(f"<li>{_e(h)}</li>")
        parts.append("</ul></div>")
    parts.append("</section>")

    # Top-10 Trap Questions
    if memo.top_questions:
        tq_hdr = (
            "Top Questions Pièges (Préparation Fondateurs)" if is_fr else "Top-10 IC Trap Questions"
        )
        parts.append(f'<section class="card"><h2>{_e(tq_hdr)}</h2>')
        for idx, tq in enumerate(memo.top_questions, start=1):
            pillar_str = f" · {_e(tq.pillar.label_for(lang))}" if tq.pillar else ""
            parts.append('<div class="prep-card">')
            parts.append(
                f'<div class="prep-meta">Q{idx} · {_e(tq.asked_by.label)}{pillar_str}</div>'
            )
            parts.append(
                f'<div style="font-weight:600;margin-bottom:6px;">{_e(tq.question)} '
                f"{_render_citations(tq.citations)}</div>"
            )
            if tq.why_it_matters:
                why_lbl = _e("Enjeu" if is_fr else "Why it matters")
                parts.append(
                    f'<div style="font-size:0.86rem;color:#334155;">'
                    f"<strong>{why_lbl}:</strong> {_e(tq.why_it_matters)}</div>"
                )
            if tq.preparation_tip:
                tip_lbl = _e("Préparation" if is_fr else "Prep tip")
                parts.append(
                    f'<div style="font-size:0.86rem;color:#0f766e;margin-top:3px;">'
                    f"<strong>{tip_lbl}:</strong> {_e(tq.preparation_tip)}</div>"
                )
            parts.append("</div>")
        parts.append("</section>")

    # Triggered Rules Audit Trail
    if sc.rules_triggered:
        rules_hdr = (
            "Piste d’Audit des Règles Déclenchées" if is_fr else "Triggered Rules Audit Trail"
        )
        parts.append(f'<section class="card"><h2>{_e(rules_hdr)}</h2>')
        parts.append(
            "<table><thead><tr><th>Rule ID</th><th>Impact</th><th>Description</th></tr>"
            "</thead><tbody>"
        )
        for rule in sc.rules_triggered:
            parts.append(
                "<tr>"
                f"<td><code>{_e(rule.rule_id)}</code></td>"
                f"<td><strong>{_e(rule.impact)}</strong></td>"
                f"<td>{_e(rule.description)}</td>"
                "</tr>"
            )
        parts.append("</tbody></table></section>")

    if report.metadata.warnings:
        parts.append('<section class="card"><h2>Warnings</h2><ul>')
        for w in report.metadata.warnings:
            parts.append(f"<li>{_e(w)}</li>")
        parts.append("</ul></section>")

    parts.append(
        f"<footer>investment-committee-ai v{_e(report.metadata.tool_version)} · "
        f"Schema v{_e(report.metadata.schema_version)} · Deterministic Verdict Engine</footer>"
    )
    parts.append("</div></body></html>\n")
    return "\n".join(parts)
