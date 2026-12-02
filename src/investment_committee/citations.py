"""Citation verifier: keeps only quotes found (normalised) in their source section."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from investment_committee.schemas import (
    AgentReview,
    Citation,
    CommitteeReport,
    DebateRound,
    DebateTurn,
    DocumentSection,
    FinancialCheck,
    FinancialFacts,
    Finding,
    ICMemo,
    Language,
    PillarScore,
    PitchDocument,
    ReportMetadata,
    Risk,
    TrapQuestion,
)

__all__ = [
    "normalize_for_citation",
    "verify_citation",
    "verify_citations",
    "verify_citations_in_report",
    "verify_pipeline_citations",
]

_QUOTE_TRANS: Final = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "‚": "'",
        "“": '"',
        "”": '"',
        "„": '"',
        "«": '"',
        "»": '"',
        "–": "-",
        "—": "-",
        "−": "-",
        "\u00a0": " ",
        "\u202f": " ",
    }
)


def normalize_for_citation(text: str) -> str:
    """Normalise quotes, dashes, whitespace and casing for substring verification."""
    translated = text.translate(_QUOTE_TRANS).casefold()
    collapsed = re.sub(r"\s+", " ", translated).strip()
    # Strip leading/trailing quote marks or ellipsis added by chatty LLMs.
    return collapsed.strip("\"'`… ")


def _section_searchable_text(section: DocumentSection) -> str:
    combined = f"{section.title}\n{section.text}" if section.title else section.text
    return normalize_for_citation(combined)


def verify_citation(
    citation: Citation,
    doc: PitchDocument,
    *,
    _norm_cache: dict[str, str] | None = None,
) -> Citation | None:
    """Verify ``citation`` against ``doc.sections``, relocating ``section_id`` if needed."""
    norm_quote = normalize_for_citation(citation.quote)
    if len(norm_quote) < 3:
        return None

    cache = _norm_cache if _norm_cache is not None else {}

    def get_norm(sec: DocumentSection) -> str:
        if sec.id not in cache:
            cache[sec.id] = _section_searchable_text(sec)
        return cache[sec.id]

    target = doc.get_section(citation.section_id)
    if target is not None and norm_quote in get_norm(target):
        return Citation(section_id=target.id, quote=citation.quote, verified=True)

    # Relocate to the first section containing the exact normalised substring.
    for section in doc.sections:
        if section.id == citation.section_id:
            continue
        if norm_quote in get_norm(section):
            return Citation(section_id=section.id, quote=citation.quote, verified=True)

    return None


def verify_citations(
    citations: Sequence[Citation],
    doc: PitchDocument,
    *,
    _norm_cache: dict[str, str] | None = None,
) -> tuple[list[Citation], int]:
    """Verify a list of citations, returning ``(verified_deduped_citations, dropped_count)``."""
    cache = _norm_cache if _norm_cache is not None else {}
    verified_list: list[Citation] = []
    seen: set[tuple[str, str]] = set()
    dropped = 0

    for cit in citations:
        checked = verify_citation(cit, doc, _norm_cache=cache)
        if checked is None:
            dropped += 1
            continue
        key = (checked.section_id, checked.quote)
        if key not in seen:
            seen.add(key)
            verified_list.append(checked)

    return verified_list, dropped


def verify_pipeline_citations(
    doc: PitchDocument,
    facts: FinancialFacts,
    reviews: Sequence[AgentReview],
    debate: Sequence[DebateRound],
    memo: ICMemo,
) -> tuple[FinancialFacts, list[AgentReview], list[DebateRound], ICMemo, int]:
    """Verify and prune citations across all artefacts before building ``CommitteeReport``."""
    cache: dict[str, str] = {}
    total_dropped = 0

    verified_checks: list[FinancialCheck] = []
    for chk in facts.checks:
        cits, drop = verify_citations(chk.citations, doc, _norm_cache=cache)
        total_dropped += drop
        verified_checks.append(chk.model_copy(update={"citations": cits}))
    new_facts = facts.model_copy(update={"checks": verified_checks})

    verified_reviews: list[AgentReview] = []
    for rev in reviews:
        new_ps: list[PillarScore] = []
        for ps in rev.pillar_scores:
            cits, drop = verify_citations(ps.citations, doc, _norm_cache=cache)
            total_dropped += drop
            new_ps.append(ps.model_copy(update={"citations": cits}))

        new_findings: list[Finding] = []
        for fnd in rev.findings:
            cits, drop = verify_citations(fnd.citations, doc, _norm_cache=cache)
            total_dropped += drop
            new_findings.append(fnd.model_copy(update={"citations": cits}))

        new_risks: list[Risk] = []
        for rsk in rev.risks:
            cits, drop = verify_citations(rsk.citations, doc, _norm_cache=cache)
            total_dropped += drop
            new_risks.append(rsk.model_copy(update={"citations": cits}))

        new_tqs: list[TrapQuestion] = []
        for tq in rev.trap_questions:
            cits, drop = verify_citations(tq.citations, doc, _norm_cache=cache)
            total_dropped += drop
            new_tqs.append(tq.model_copy(update={"citations": cits}))

        verified_reviews.append(
            rev.model_copy(
                update={
                    "pillar_scores": new_ps,
                    "findings": new_findings,
                    "risks": new_risks,
                    "trap_questions": new_tqs,
                }
            )
        )

    verified_debate: list[DebateRound] = []
    for rnd in debate:
        new_turns: list[DebateTurn] = []
        for turn in rnd.turns:
            cits, drop = verify_citations(turn.citations, doc, _norm_cache=cache)
            total_dropped += drop
            new_turns.append(turn.model_copy(update={"citations": cits}))
        verified_debate.append(rnd.model_copy(update={"turns": new_turns}))

    memo_tqs: list[TrapQuestion] = []
    for tq in memo.top_questions:
        cits, drop = verify_citations(tq.citations, doc, _norm_cache=cache)
        total_dropped += drop
        memo_tqs.append(tq.model_copy(update={"citations": cits}))
    new_memo = memo.model_copy(update={"top_questions": memo_tqs})

    return new_facts, verified_reviews, verified_debate, new_memo, total_dropped


def verify_citations_in_report(report: CommitteeReport) -> CommitteeReport:
    """Verify every citation in ``report``, dropping hallucinated quotes and recording a warning."""
    new_facts, new_reviews, new_debate, new_memo, dropped = verify_pipeline_citations(
        report.document,
        report.facts,
        report.reviews,
        report.debate,
        report.memo,
    )
    warnings = list(report.metadata.warnings)
    if dropped > 0:
        msg = (
            f"{dropped} citation(s) non vérifiable(s) supprimée(s)."
            if report.metadata.language is Language.FR
            else (
                f"Dropped {dropped} unverifiable citation(s) not found verbatim in source sections."
            )
        )
        warnings.append(msg)

    new_meta: ReportMetadata = report.metadata.model_copy(update={"warnings": warnings})
    return report.model_copy(
        update={
            "metadata": new_meta,
            "facts": new_facts,
            "reviews": new_reviews,
            "debate": new_debate,
            "memo": new_memo,
        }
    )
